"""Per-printer runtime state, P1-safe incremental MQTT merge, and alert deduplication."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from . import hms as hms_mod


def _to_float(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _to_int(v: Any, default: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _fan_pct(v: Any) -> int:
    """Bambu reports fan speeds as '0'..'15' (steps) or 0..100."""
    n = _to_int(v, 0)
    if n <= 15:
        return int(round(n / 15.0 * 100))
    return min(100, max(0, n))


def parse_tray_color(raw: Any) -> tuple[int, int, int]:
    s = str(raw or "").strip().lstrip("#")
    if len(s) >= 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except ValueError:
            pass
    return (140, 150, 170)


@dataclass
class PrinterState:
    serial: str
    name: str
    model: str = "Bambu"
    ip: str = ""
    source: str = "lan"

    conn_path: str = "offline"      # "lan" | "cloud" | "offline"
    conn_status: str = "connecting" # "connecting" | "online" | "auth_error" | "offline"
    last_seen: float = 0.0

    gcode_state: str = "IDLE"
    stg_cur: int = -1
    job_name: str = ""
    percent: int = 0
    layer: int = 0
    total_layers: int = 0
    remaining_min: int = 0

    nozzle: float = 0.0
    nozzle_target: float = 0.0
    bed: float = 0.0
    bed_target: float = 0.0
    chamber: float | None = None

    part_fan: int = 0
    aux_fan: int = 0
    chamber_fan: int = 0
    speed_level: int = 2
    wifi_signal: str = ""
    rtsp_url: str = ""
    print_error: int = 0

    ams_units: dict[str, dict[str, Any]] = field(default_factory=dict)
    tray_now: int = 255
    external_spool: dict[str, Any] | None = None
    hms_list: list[dict[str, Any]] = field(default_factory=list)

    # For alert deduplication
    _prev_gcode_state: str | None = field(default=None, repr=False)
    _seen_hms_codes: set[str] = field(default_factory=set, repr=False)
    _initialized: bool = field(default=False, repr=False)

    def display_state(self) -> str:
        if self.conn_status == "auth_error":
            return "AUTH_ERR"
        if self.conn_status == "offline":
            return "OFFLINE"
        if self.conn_status == "connecting" and self.last_seen == 0:
            return "CONNECTING"
        if self.hms_list and any(h.get("severity") in ("fatal", "serious") for h in self.hms_list):
            if self.gcode_state in ("FAILED", "PAUSE"):
                return "ERROR"
        return self.gcode_state or "IDLE"

    def apply_report(self, payload: dict[str, Any], now: float | None = None) -> list[dict[str, Any]]:
        """Merge a full or incremental MQTT report into state; return new alert dicts."""
        now = now if now is not None else time.time()
        alerts: list[dict[str, Any]] = []
        pr = payload.get("print")
        if not isinstance(pr, dict):
            return alerts

        self.last_seen = now
        self.conn_status = "online"

        if "gcode_state" in pr and pr["gcode_state"]:
            new_state = str(pr["gcode_state"]).upper()
            prev = self._prev_gcode_state
            if self._initialized and prev and prev != new_state:
                if new_state == "FINISH" and prev in ("RUNNING", "PREPARE", "PAUSE"):
                    alerts.append({
                        "time": now,
                        "serial": self.serial,
                        "printer_name": self.name,
                        "kind": "finished",
                        "code": "",
                    })
                elif new_state == "FAILED":
                    alerts.append({
                        "time": now,
                        "serial": self.serial,
                        "printer_name": self.name,
                        "kind": "failed",
                        "code": "",
                    })
            self.gcode_state = new_state
            self._prev_gcode_state = new_state

        if "stg_cur" in pr:
            self.stg_cur = _to_int(pr["stg_cur"], -1)
        if "subtask_name" in pr and pr["subtask_name"]:
            self.job_name = str(pr["subtask_name"])
        elif "gcode_file" in pr and pr["gcode_file"] and not self.job_name:
            self.job_name = str(pr["gcode_file"])
        if "mc_percent" in pr:
            self.percent = max(0, min(100, _to_int(pr["mc_percent"], 0)))
        if "layer_num" in pr:
            self.layer = _to_int(pr["layer_num"], 0)
        if "total_layer_num" in pr:
            self.total_layers = _to_int(pr["total_layer_num"], 0)
        if "mc_remaining_time" in pr:
            self.remaining_min = max(0, _to_int(pr["mc_remaining_time"], 0))

        if "nozzle_temper" in pr:
            self.nozzle = _to_float(pr["nozzle_temper"])
        if "nozzle_target_temper" in pr:
            self.nozzle_target = _to_float(pr["nozzle_target_temper"])
        if "bed_temper" in pr:
            self.bed = _to_float(pr["bed_temper"])
        if "bed_target_temper" in pr:
            self.bed_target = _to_float(pr["bed_target_temper"])
        if "chamber_temper" in pr:
            self.chamber = _to_float(pr["chamber_temper"])

        if "cooling_fan_speed" in pr:
            self.part_fan = _fan_pct(pr["cooling_fan_speed"])
        if "big_fan1_speed" in pr:
            self.aux_fan = _fan_pct(pr["big_fan1_speed"])
        if "big_fan2_speed" in pr:
            self.chamber_fan = _fan_pct(pr["big_fan2_speed"])
        if "spd_lvl" in pr:
            self.speed_level = _to_int(pr["spd_lvl"], 2)
        if "wifi_signal" in pr:
            self.wifi_signal = str(pr["wifi_signal"])
        if "print_error" in pr:
            self.print_error = _to_int(pr["print_error"], 0)

        ipcam = pr.get("ipcam")
        if isinstance(ipcam, dict) and "rtsp_url" in ipcam:
            self.rtsp_url = str(ipcam.get("rtsp_url") or "")

        if "vt_tray" in pr and isinstance(pr["vt_tray"], dict):
            vt = pr["vt_tray"]
            if vt.get("tray_type"):
                self.external_spool = {
                    "type": str(vt.get("tray_type")),
                    "color": parse_tray_color(vt.get("tray_color")),
                    "remain": _to_int(vt.get("remain"), -1),
                }
            else:
                self.external_spool = None

        ams_root = pr.get("ams")
        if isinstance(ams_root, dict):
            if "tray_now" in ams_root:
                self.tray_now = _to_int(ams_root["tray_now"], 255)
            units = ams_root.get("ams")
            if isinstance(units, list):
                for u in units:
                    if not isinstance(u, dict) or "id" not in u:
                        continue
                    uid = str(u["id"])
                    cur = self.ams_units.setdefault(uid, {"id": uid, "humidity": 0, "temp": 0.0, "trays": {}})
                    if "humidity" in u:
                        cur["humidity"] = _to_int(u["humidity"], cur["humidity"])
                    if "temp" in u:
                        cur["temp"] = _to_float(u["temp"], cur["temp"])
                    trays = u.get("tray")
                    if isinstance(trays, list):
                        for tr in trays:
                            if not isinstance(tr, dict) or "id" not in tr:
                                continue
                            tid = str(tr["id"])
                            if tr.get("tray_type"):
                                cur["trays"][tid] = {
                                    "id": tid,
                                    "type": str(tr.get("tray_type")),
                                    "color": parse_tray_color(tr.get("tray_color")),
                                    "remain": _to_int(tr.get("remain"), -1),
                                }
                            elif len(tr) <= 2:
                                cur["trays"][tid] = {"id": tid, "type": "", "color": (70, 80, 100), "remain": 0}

        if "hms" in pr and isinstance(pr["hms"], list):
            decoded: list[dict[str, Any]] = []
            current_codes: set[str] = set()
            for entry in pr["hms"]:
                if not isinstance(entry, dict):
                    continue
                d = hms_mod.decode_hms_entry(entry)
                if not d:
                    continue
                d["seen_at"] = now
                decoded.append(d)
                current_codes.add(d["code"])
                if d["code"] not in self._seen_hms_codes:
                    if self._initialized:
                        alerts.append({
                            "time": now,
                            "serial": self.serial,
                            "printer_name": self.name,
                            "kind": "hms",
                            "code": d["code"],
                            "text_zh": d["text_zh"],
                            "text_en": d["text_en"],
                        })
            self.hms_list = decoded
            # Keep only currently active codes in _seen_hms_codes so if an error clears and re-occurs it alerts again
            self._seen_hms_codes = current_codes

        self._initialized = True
        return alerts

    def primary_ams(self) -> dict[str, Any] | None:
        if not self.ams_units:
            return None
        first_key = sorted(self.ams_units.keys())[0]
        return self.ams_units[first_key]
