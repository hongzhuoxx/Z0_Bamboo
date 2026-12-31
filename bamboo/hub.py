"""Multi-printer MQTT hub: LAN-preferred with Cloud fallback, strictly read-only."""

from __future__ import annotations

import json
import random
import threading
import time
from typing import Any, Callable

from . import cloud as cloud_mod
from . import storage
from .mqtt_client import MQTTAuthError, MQTTError, SimpleTLSClient
from .state import PrinterState

# Strictly read-only commands allowed to be sent to a printer.
ALLOWED_READ_COMMANDS = frozenset({"pushall", "get_version"})


def build_pushall_payload(seq: int = 1) -> bytes:
    return json.dumps({
        "pushing": {
            "sequence_id": str(seq),
            "command": "pushall",
            "version": 1,
            "push_target": 1,
        }
    }).encode("utf-8")


def build_get_version_payload(seq: int = 2) -> bytes:
    return json.dumps({
        "info": {
            "sequence_id": str(seq),
            "command": "get_version",
        }
    }).encode("utf-8")


class PrinterWorker:
    """One background MQTT thread per printer (prefers LAN, falls back to Cloud)."""

    def __init__(
        self,
        cfg: dict[str, Any],
        state: PrinterState,
        lock: threading.Lock,
        on_alerts: Callable[[list[dict[str, Any]]], None],
        get_cloud_session: Callable[[], dict[str, Any] | None],
        on_cloud_auth_error: Callable[[], None],
    ) -> None:
        self.cfg = dict(cfg)
        self.state = state
        self._lock = lock
        self._on_alerts = on_alerts
        self._get_cloud = get_cloud_session
        self._on_cloud_auth_error = on_cloud_auth_error
        self._stop = threading.Event()
        self._refresh = threading.Event()
        self._thread: threading.Thread | None = None
        self._client: SimpleTLSClient | None = None
        self._last_pushall = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name=f"mqtt-{self.cfg['serial'][-6:]}", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._refresh.set()
        c = self._client
        if c is not None:
            c.close()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def request_refresh(self) -> None:
        self._refresh.set()

    def update_config(self, cfg: dict[str, Any]) -> None:
        changed = (
            cfg.get("ip") != self.cfg.get("ip")
            or cfg.get("access_code") != self.cfg.get("access_code")
        )
        self.cfg = dict(cfg)
        with self._lock:
            self.state.name = cfg.get("name", self.state.name)
            self.state.model = cfg.get("model", self.state.model)
            self.state.ip = cfg.get("ip", self.state.ip)
        if changed and self._client is not None:
            self._client.close()

    def _is_p1(self) -> bool:
        return self.cfg.get("model", "").upper().startswith("P1")

    def _can_try_lan(self) -> bool:
        return bool(self.cfg.get("ip") and self.cfg.get("access_code"))

    def _run(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            # Decide connection targets: prefer LAN, fallback to Cloud
            attempts: list[tuple[str, str, str, str, bool]] = []
            if self._can_try_lan():
                attempts.append((
                    "lan",
                    self.cfg["ip"],
                    "bblp",
                    self.cfg["access_code"],
                    False,  # self-signed TLS on printer
                ))
            cs = self._get_cloud()
            if cs and cs.get("token") and cs.get("username"):
                attempts.append((
                    "cloud",
                    cloud_mod.mqtt_host_for_region(cs.get("region", "china")),
                    cs["username"],
                    cs["token"],
                    True,   # verify TLS for cloud
                ))

            if not attempts:
                with self._lock:
                    self.state.conn_status = "offline"
                    self.state.conn_path = "offline"
                self._stop.wait(3.0)
                continue

            connected_any = False
            for path, host, user, pwd, verify_tls in attempts:
                if self._stop.is_set():
                    break
                with self._lock:
                    self.state.conn_status = "connecting"
                cid = f"z0bamboo-{self.cfg['serial'][-6:]}-{random.randint(1000, 9999)}"
                client = SimpleTLSClient(
                    host, 8883, user, pwd, cid,
                    verify_tls=verify_tls, keepalive=30, timeout=6.0,
                )
                self._client = client
                try:
                    client.connect()
                    connected_any = True
                    backoff = 2.0
                    serial = self.cfg["serial"]
                    with self._lock:
                        self.state.conn_path = path
                        self.state.conn_status = "online"
                    client.subscribe(f"device/{serial}/report", qos=0)
                    self._send_pushall(client, serial, force=True)
                    self._loop_connected(client, serial)
                except MQTTAuthError:
                    if path == "lan":
                        with self._lock:
                            self.state.conn_status = "auth_error"
                            self.state.conn_path = "offline"
                        # If cloud fallback exists, loop continues to cloud; else wait longer
                        if len(attempts) == 1:
                            self._stop.wait(15.0)
                    else:
                        self._on_cloud_auth_error()
                        with self._lock:
                            self.state.conn_status = "auth_error"
                            self.state.conn_path = "offline"
                        self._stop.wait(15.0)
                except (MQTTError, OSError):
                    pass
                finally:
                    client.close()
                    self._client = None
                if connected_any:
                    break

            if not connected_any and not self._stop.is_set():
                with self._lock:
                    if self.state.conn_status != "auth_error":
                        self.state.conn_status = "offline"
                    self.state.conn_path = "offline"
                self._stop.wait(backoff + random.uniform(0, 1.0))
                backoff = min(60.0, backoff * 2.0)

    def _send_pushall(self, client: SimpleTLSClient, serial: str, force: bool = False) -> None:
        min_gap = 300.0 if self._is_p1() else 10.0
        now = time.monotonic()
        if not force and (now - self._last_pushall) < min_gap:
            return
        client.publish(f"device/{serial}/request", build_pushall_payload(int(now) % 9999))
        self._last_pushall = now

    def _loop_connected(self, client: SimpleTLSClient, serial: str) -> None:
        last_msg = time.monotonic()
        while not self._stop.is_set():
            if self._refresh.is_set():
                self._refresh.clear()
                self._send_pushall(client, serial, force=not self._is_p1())
            msg = client.read_once()
            if msg is None:
                if time.monotonic() - last_msg > (300.0 if self._is_p1() else 90.0):
                    self._send_pushall(client, serial, force=False)
                continue
            last_msg = time.monotonic()
            _, payload = msg
            try:
                data = json.loads(payload.decode("utf-8", errors="ignore"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            with self._lock:
                alerts = self.state.apply_report(data)
            if alerts:
                self._on_alerts(alerts)


class PrinterHub:
    """Coordinates all printer MQTT workers and alert history."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._workers: dict[str, PrinterWorker] = {}
        self._states: dict[str, PrinterState] = {}
        self._order: list[str] = []
        self._alerts: list[dict[str, Any]] = storage.load_alerts()
        self._pending_flash: dict[str, Any] | None = None
        self.cloud_token_expired: bool = False

    def reload_printers(self) -> None:
        printers = storage.load_printers()
        new_serials = [p["serial"] for p in printers]
        new_map = {p["serial"]: p for p in printers}

        # Stop removed workers
        for s in list(self._workers.keys()):
            if s not in new_map:
                self._workers.pop(s).stop()
                with self._lock:
                    self._states.pop(s, None)

        for p in printers:
            s = p["serial"]
            if s in self._workers:
                self._workers[s].update_config(p)
            else:
                st = PrinterState(
                    serial=s,
                    name=p["name"],
                    model=p["model"],
                    ip=p["ip"],
                    source=p["source"],
                )
                with self._lock:
                    self._states[s] = st
                w = PrinterWorker(
                    p, st, self._lock,
                    on_alerts=self._handle_alerts,
                    get_cloud_session=self._get_cloud_session,
                    on_cloud_auth_error=self._mark_cloud_expired,
                )
                self._workers[s] = w
                w.start()
        with self._lock:
            self._order = new_serials

    def update_ip_from_ssdp(self, discovered: list[dict[str, Any]]) -> None:
        """If a known printer is discovered on LAN, fill/update its IP so LAN is preferred."""
        if not discovered:
            return
        by_sn = {d["serial"]: d for d in discovered}
        printers = storage.load_printers()
        changed = False
        for p in printers:
            d = by_sn.get(p["serial"])
            if d and d.get("ip") and p.get("ip") != d["ip"]:
                p["ip"] = d["ip"]
                changed = True
        if changed:
            storage.save_printers(printers)
            self.reload_printers()

    def _get_cloud_session(self) -> dict[str, Any] | None:
        if self.cloud_token_expired:
            return None
        cs = storage.get_cloud_session()
        if cs and cs.get("expires_at") and time.time() >= float(cs["expires_at"]) - 60:
            self.cloud_token_expired = True
            return None
        return cs

    def _mark_cloud_expired(self) -> None:
        self.cloud_token_expired = True

    def _handle_alerts(self, new_alerts: list[dict[str, Any]]) -> None:
        with self._lock:
            for a in new_alerts:
                self._alerts.insert(0, a)
                self._pending_flash = a
            self._alerts = self._alerts[:50]
            snapshot = list(self._alerts)
        storage.save_alerts(snapshot)

    def pop_flash_alert(self) -> dict[str, Any] | None:
        with self._lock:
            a = self._pending_flash
            self._pending_flash = None
            return a

    def alerts(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._alerts)

    def clear_alerts(self) -> None:
        with self._lock:
            self._alerts.clear()
        storage.save_alerts([])

    def states(self) -> list[PrinterState]:
        with self._lock:
            return [self._states[s] for s in self._order if s in self._states]

    def state_for(self, serial: str) -> PrinterState | None:
        with self._lock:
            return self._states.get(serial)

    def refresh_all(self) -> None:
        for w in list(self._workers.values()):
            w.request_refresh()

    def refresh_one(self, serial: str) -> None:
        w = self._workers.get(serial)
        if w:
            w.request_refresh()

    def stop_all(self) -> None:
        for w in list(self._workers.values()):
            w.stop()
        self._workers.clear()
