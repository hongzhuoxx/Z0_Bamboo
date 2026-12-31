"""Bambu Lab LAN SSDP discovery listener (UDP ports 2021 and 1990)."""

from __future__ import annotations

import select
import socket
import threading
import time
from typing import Any

DEV_MODEL_MAP: dict[str, str] = {
    "BL-P001": "X1C",
    "BL-P002": "X1",
    "C11": "P1P",
    "C12": "P1S",
    "C13": "X1E",
    "N1": "A1 mini",
    "N2S": "A1",
    "N7": "P2S",
    "O1D": "H2D",
    "O1S": "H2S",
    "O1C": "H2C",
    "O1E": "H2D Pro",
}


def map_model_code(code: str, fallback: str = "") -> str:
    c = (code or "").strip()
    if c in DEV_MODEL_MAP:
        return DEV_MODEL_MAP[c]
    cu = c.upper()
    if cu in DEV_MODEL_MAP:
        return DEV_MODEL_MAP[cu]
    # Normalize product names like "Bambu Lab P2S"
    for prefix in ("Bambu Lab ", "BAMBU LAB "):
        if c.startswith(prefix):
            return c[len(prefix):].strip()
    return fallback or c or "Bambu"


def parse_ssdp_packet(data: bytes, sender_ip: str = "") -> dict[str, Any] | None:
    """Parse a Bambu Lab SSDP NOTIFY UDP payload."""
    try:
        text = data.decode("utf-8", errors="ignore")
    except Exception:
        return None
    if "bambu" not in text.lower() and "3dprinter" not in text.lower():
        return None
    headers: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()
    serial = headers.get("usn", "").strip().upper()
    ip = headers.get("location", "").strip() or sender_ip
    # Strip http:// or port if any
    if ip.startswith("http://") or ip.startswith("https://"):
        ip = ip.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
    if not serial or not ip:
        return None
    model_raw = headers.get("devmodel.bambu.com", "")
    name = headers.get("devname.bambu.com", "") or f"Bambu {map_model_code(model_raw)}"
    return {
        "serial": serial,
        "ip": ip,
        "model_code": model_raw,
        "model": map_model_code(model_raw),
        "name": name,
        "dev_connect": headers.get("devconnect.bambu.com", ""),
        "dev_bind": headers.get("devbind.bambu.com", ""),
        "seen_at": time.time(),
    }


class SSDPScanner:
    """Listens for Bambu Lab SSDP NOTIFY broadcasts on UDP 2021 and 1990."""

    PORTS = (2021, 1990)

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._found: dict[str, dict[str, Any]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sockets: list[socket.socket] = []

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bamboo-ssdp", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        for s in list(self._sockets):
            try:
                s.close()
            except OSError:
                pass
        self._sockets.clear()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def clear(self) -> None:
        with self._lock:
            self._found.clear()

    def devices(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(self._found.values(), key=lambda d: d["ip"])

    def _open_sockets(self) -> list[socket.socket]:
        socks: list[socket.socket] = []
        for port in self.PORTS:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass
            try:
                s.bind(("", port))
                s.setblocking(False)
                # Try joining SSDP multicast group 239.255.255.250 if supported
                try:
                    mreq = socket.inet_aton("239.255.255.250") + socket.inet_aton("0.0.0.0")
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                except OSError:
                    pass
                socks.append(s)
            except OSError:
                try:
                    s.close()
                except OSError:
                    pass
        return socks

    def _run(self) -> None:
        self._sockets = self._open_sockets()
        if not self._sockets:
            return
        try:
            while not self._stop.is_set():
                try:
                    rlist, _, _ = select.select(self._sockets, [], [], 0.25)
                except (OSError, ValueError):
                    break
                for s in rlist:
                    try:
                        data, addr = s.recvfrom(4096)
                    except OSError:
                        continue
                    parsed = parse_ssdp_packet(data, addr[0])
                    if parsed:
                        with self._lock:
                            self._found[parsed["serial"]] = parsed
        finally:
            for s in list(self._sockets):
                try:
                    s.close()
                except OSError:
                    pass
            self._sockets.clear()


def scan_once(timeout_s: float = 4.0) -> list[dict[str, Any]]:
    sc = SSDPScanner()
    sc.start()
    try:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            time.sleep(0.15)
        return sc.devices()
    finally:
        sc.stop()
