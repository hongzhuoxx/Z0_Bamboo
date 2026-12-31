"""Persistent settings, printers, alerts, and 0600 secrets storage."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

DATA_DIR_NAME = "z0bamboo"


def data_dir() -> Path:
    base = os.environ.get("Z0BAMBOO_DATA_DIR")
    if base:
        p = Path(base)
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        p = (Path(xdg) if xdg else Path.home() / ".local" / "share") / DATA_DIR_NAME
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def _atomic_write_json(path: Path, data: Any, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default


def settings_path() -> Path:
    return data_dir() / "settings.json"


def printers_path() -> Path:
    return data_dir() / "printers.json"


def secrets_path() -> Path:
    return data_dir() / "secrets.json"


def alerts_path() -> Path:
    return data_dir() / "alerts.json"


def crash_log_path() -> Path:
    return data_dir() / "crash.log"


DEFAULT_SETTINGS: dict[str, Any] = {
    "lang": None,           # None = first-launch picker not yet confirmed
    "flash_alerts": True,
    "camera_auto_refresh": False,
    "camera_interval_s": 10,
}


def load_settings() -> dict[str, Any]:
    raw = _read_json(settings_path(), {})
    out = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        out.update(raw)
    return out


def save_settings(settings: dict[str, Any]) -> None:
    _atomic_write_json(settings_path(), settings, mode=0o600)


def load_secrets() -> dict[str, Any]:
    raw = _read_json(secrets_path(), {})
    if not isinstance(raw, dict):
        raw = {}
    raw.setdefault("access_codes", {})
    raw.setdefault("cloud", None)
    return raw


def save_secrets(secrets: dict[str, Any]) -> None:
    # Never store passwords even if passed accidentally
    cleaned = {
        "access_codes": {
            str(k): str(v) for k, v in (secrets.get("access_codes") or {}).items() if v
        },
        "cloud": None,
    }
    cloud = secrets.get("cloud")
    if isinstance(cloud, dict) and cloud.get("token"):
        cleaned["cloud"] = {
            "region": str(cloud.get("region", "china")),
            "email": str(cloud.get("email", "")),
            "uid": str(cloud.get("uid", "")),
            "username": str(cloud.get("username", "")),
            "token": str(cloud.get("token", "")),
            "expires_at": float(cloud.get("expires_at") or 0),
            "saved_at": float(cloud.get("saved_at") or time.time()),
        }
    _atomic_write_json(secrets_path(), cleaned, mode=0o600)


def get_cloud_session() -> dict[str, Any] | None:
    sec = load_secrets()
    c = sec.get("cloud")
    return c if isinstance(c, dict) and c.get("token") else None


def save_cloud_session(region: str, email: str, uid: str, username: str,
                       token: str, expires_at: float = 0.0) -> None:
    sec = load_secrets()
    sec["cloud"] = {
        "region": region,
        "email": email,
        "uid": uid,
        "username": username,
        "token": token,
        "expires_at": float(expires_at or 0),
        "saved_at": time.time(),
    }
    save_secrets(sec)


def clear_cloud_session() -> None:
    sec = load_secrets()
    sec["cloud"] = None
    save_secrets(sec)


def load_printers() -> list[dict[str, Any]]:
    raw = _read_json(printers_path(), [])
    if not isinstance(raw, list):
        return []
    sec = load_secrets()
    codes = sec.get("access_codes") or {}
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("serial"):
            continue
        p = {
            "serial": str(item["serial"]).strip().upper(),
            "name": str(item.get("name") or item["serial"]).strip(),
            "model": str(item.get("model") or "Bambu").strip(),
            "ip": str(item.get("ip") or "").strip(),
            "source": str(item.get("source") or "lan"),  # "lan" | "cloud" | "both"
            "access_code": str(codes.get(str(item["serial"]).strip().upper(), "")),
        }
        out.append(p)
    return out


def save_printers(printers: list[dict[str, Any]]) -> None:
    sec = load_secrets()
    codes = dict(sec.get("access_codes") or {})
    public_list: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in printers:
        serial = str(p.get("serial") or "").strip().upper()
        if not serial or serial in seen:
            continue
        seen.add(serial)
        code = str(p.get("access_code") or "").strip()
        if code:
            codes[serial] = code
        public_list.append({
            "serial": serial,
            "name": str(p.get("name") or serial).strip(),
            "model": str(p.get("model") or "Bambu").strip(),
            "ip": str(p.get("ip") or "").strip(),
            "source": str(p.get("source") or "lan"),
        })
    # Drop access codes for deleted printers
    sec["access_codes"] = {k: v for k, v in codes.items() if k in seen}
    save_secrets(sec)
    _atomic_write_json(printers_path(), public_list, mode=0o600)


def upsert_printer(printer: dict[str, Any]) -> list[dict[str, Any]]:
    serial = str(printer.get("serial") or "").strip().upper()
    if not serial:
        return load_printers()
    printers = load_printers()
    for existing in printers:
        if existing["serial"] == serial:
            if printer.get("name"):
                existing["name"] = str(printer["name"]).strip()
            if printer.get("model"):
                existing["model"] = str(printer["model"]).strip()
            if printer.get("ip"):
                existing["ip"] = str(printer["ip"]).strip()
            if printer.get("access_code"):
                existing["access_code"] = str(printer["access_code"]).strip()
            src = str(printer.get("source") or existing.get("source") or "lan")
            if existing.get("source") != src and src in ("lan", "cloud"):
                existing["source"] = "both"
            save_printers(printers)
            return printers
    printers.append({
        "serial": serial,
        "name": str(printer.get("name") or serial).strip(),
        "model": str(printer.get("model") or "Bambu").strip(),
        "ip": str(printer.get("ip") or "").strip(),
        "source": str(printer.get("source") or "lan"),
        "access_code": str(printer.get("access_code") or "").strip(),
    })
    save_printers(printers)
    return printers


def delete_printer(serial: str) -> list[dict[str, Any]]:
    serial = serial.strip().upper()
    printers = [p for p in load_printers() if p["serial"] != serial]
    save_printers(printers)
    return printers


def load_alerts(limit: int = 50) -> list[dict[str, Any]]:
    raw = _read_json(alerts_path(), [])
    if not isinstance(raw, list):
        return []
    return raw[:limit]


def save_alerts(alerts: list[dict[str, Any]], limit: int = 50) -> None:
    _atomic_write_json(alerts_path(), alerts[:limit], mode=0o600)


_SECRET_RE = re.compile(
    r'(access[_-]?code|password|token|authorization|bblp:)\s*([=:"]\s*"?)([^\s",\'&}@]+)',
    re.IGNORECASE,
)


def redact_text(text: str, extra_secrets: list[str] | None = None) -> str:
    """Mask tokens, passwords, and access codes before writing logs."""
    out = _SECRET_RE.sub(r"\1\2[REDACTED]", text)
    if extra_secrets:
        for s in extra_secrets:
            if s and len(s) >= 4:
                out = out.replace(s, "[REDACTED]")
    return out


def log_crash(message: str) -> None:
    try:
        sec = load_secrets()
        extras: list[str] = list((sec.get("access_codes") or {}).values())
        cloud = sec.get("cloud")
        if isinstance(cloud, dict) and cloud.get("token"):
            extras.append(str(cloud["token"]))
        safe = redact_text(message, extras)
        p = crash_log_path()
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {safe}\n")
        os.chmod(p, 0o600)
    except OSError:
        pass
