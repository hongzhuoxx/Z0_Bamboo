"""Z0_Bamboo (竹子监控) 320x170 LCD UI and main application loop."""

from __future__ import annotations

import argparse
import datetime
import math
import os
import socket
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import camera as cam_mod
from . import card_menu
from . import cloud as cloud_mod
from . import i18n, storage
from .fb import Framebuffer

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/z0bamboo/fonts/DroidSansFallbackFull.ttf",
    str(Path(__file__).resolve().parent.parent / "assets" / "fonts" / "DroidSansFallbackFull.ttf"),
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/z0bamboo/fonts/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
from .hub import PrinterHub
from .input import KeyboardInput as Keyboard
from .lifecycle import Lifecycle as LifecycleManager
from .ssdp import SSDPScanner
from .state import PrinterState

W, H = 320, 170
BG = (9, 12, 21)
HDR = (14, 18, 29)
LINE = (34, 42, 62)
PANEL = (20, 25, 40)
TEXT = (241, 245, 249)
MUTED = (164, 176, 196)
DIM = (100, 116, 139)
SKY = (56, 189, 248)
GREEN = (52, 211, 153)
ROSE = (244, 63, 94)
AMBER = (245, 158, 11)
ORANGE = (251, 146, 60)
PURPLE = (167, 139, 250)


def mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(round(a[0] * (1 - t) + b[0] * t)),
        int(round(a[1] * (1 - t) + b[1] * t)),
        int(round(a[2] * (1 - t) + b[2] * t)),
    )


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("192.168.1.1", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return ""


def _fmt_duration(minutes: int) -> str:
    if minutes <= 0:
        return "0m"
    h, m = divmod(minutes, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m"


def _fmt_eta(minutes: int) -> str:
    if minutes <= 0:
        return ""
    dt = datetime.datetime.now() + datetime.timedelta(minutes=minutes)
    return dt.strftime("%H:%M")


def _state_color(st: str) -> tuple[int, int, int]:
    if st in ("RUNNING", "PREPARE"):
        return SKY
    if st == "FINISH":
        return GREEN
    if st in ("FAILED", "ERROR", "AUTH_ERR"):
        return ROSE
    if st == "PAUSE":
        return AMBER
    return MUTED


class FontBank:
    def __init__(self) -> None:
        self._path = next((p for p in FONT_CANDIDATES if os.path.exists(p)), None)
        self._index = 2 if (self._path and self._path.endswith(".ttc") and "NotoSansCJK" in self._path) else 0
        self._cache: dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    def __call__(self, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        f = self._cache.get(size)
        if f is None:
            if self._path:
                try:
                    f = ImageFont.truetype(self._path, size, index=self._index)
                except Exception:
                    f = ImageFont.truetype(self._path, size)
            else:
                f = ImageFont.load_default()
            self._cache[size] = f
        return f


def fit_text(d: ImageDraw.ImageDraw, text: str, font, max_w: float) -> str:
    if d.textlength(text, font=font) <= max_w:
        return text
    s = text
    while s and d.textlength(s + "…", font=font) > max_w:
        s = s[:-1]
    return (s + "…") if s else ""


class BambooApp:
    """Main Z0_Bamboo controller and renderer."""

    def __init__(self, preview: bool = False) -> None:
        self.preview = preview
        self.fonts = FontBank()
        self.settings = storage.load_settings()
        self.lang = i18n.get_lang()
        self.page = "lang_picker" if not i18n.has_saved_lang() else "menu"
        self.lang_pick_idx = 0

        self.menu_idx = 0
        self.overview_idx = 0
        self.detail_serial: str | None = None
        self.detail_tab = 0  # 0=progress, 1=ams, 2=hms, 3=camera
        self.hms_idx = 0
        self.alert_idx = 0
        self.settings_idx = 0

        # Add / Discovery / Manual / Cloud state
        self.ssdp = SSDPScanner()
        self.add_idx = 0
        self.manual_editing_serial: str | None = None
        self.manual_fields = {"name": "", "ip": "", "serial": "", "access_code": "", "model": "P2S"}
        self.manual_idx = 0
        self.manual_text_active = False
        self.manual_show_code = False
        self.confirm_delete = False

        self.cloud_region = "china"
        self.cloud_fields = {"email": "", "password": "", "code": ""}
        self.cloud_idx = 0
        self.cloud_text_active = False
        self.cloud_pending_mode: str | None = None  # None | "verify" | "tfa"
        self.cloud_client: cloud_mod.BambuCloudClient | None = None
        self.cloud_status_msg = ""
        self.cloud_busy = False

        # Camera state
        self.cam_img: Image.Image | None = None
        self.cam_ts: str = ""
        self.cam_err: str = ""
        self.cam_busy: bool = False
        self.cam_serial: str = ""
        self.cam_last_auto: float = 0.0

        # Flash alert & toast
        self.flash_alert: dict[str, Any] | None = None
        self.flash_until: float = 0.0
        self.toast_msg: str = ""
        self.toast_until: float = 0.0

        self.hub = PrinterHub()
        self.ip_str = local_ip()
        self.running = True
        self._ssdp_bg_done = False

    def start_services(self) -> None:
        if not self.preview:
            self.hub.reload_printers()
            # Brief SSDP listen at startup to fill LAN IPs for cloud printers
            self.ssdp.start()

    def stop_services(self) -> None:
        self.ssdp.stop()
        self.hub.stop_all()

    def show_toast(self, msg: str, dur: float = 2.4) -> None:
        self.toast_msg = msg
        self.toast_until = time.monotonic() + dur

    def _active_toast(self) -> str:
        if self.toast_msg and time.monotonic() < self.toast_until:
            return self.toast_msg
        return ""

    def _t(self, key: str, **kw: Any) -> str:
        return i18n.t(key, self.lang, **kw)

    def _enter_page(self, name: str) -> None:
        prev = self.page
        self.page = name
        self.manual_text_active = False
        self.cloud_text_active = False
        self.confirm_delete = False
        if name == "add":
            self.add_idx = 0
            if not self.preview:
                self.ssdp.start()
        elif prev == "add" and name != "manual":
            if not self.preview:
                self.ssdp.stop()
        if name == "cloud":
            cs = storage.get_cloud_session()
            if cs:
                self.cloud_region = cs.get("region", "china")
                self.cloud_fields["email"] = cs.get("email", "")
            self.cloud_fields["password"] = ""
            self.cloud_fields["code"] = ""
            self.cloud_pending_mode = None
            self.cloud_idx = 0
            self.cloud_status_msg = ""

    def _is_text_mode(self) -> bool:
        return (self.page == "manual" and self.manual_text_active) or (
            self.page == "cloud" and self.cloud_text_active
        )

    def _poll_background(self) -> None:
        if self.preview:
            return
        # Update known printer IPs from SSDP if running
        devs = self.ssdp.devices()
        if devs:
            self.hub.update_ip_from_ssdp(devs)
            if not self._ssdp_bg_done and self.page != "add":
                self._ssdp_bg_done = True
                self.ssdp.stop()
        # Check for new flash alert
        a = self.hub.pop_flash_alert()
        if a and self.settings.get("flash_alerts", True):
            self.flash_alert = a
            self.flash_until = time.monotonic() + 8.0
        # Camera auto-refresh only while on camera tab
        if (
            self.page == "detail"
            and self.detail_tab == 3
            and self.settings.get("camera_auto_refresh", False)
            and not self.cam_busy
        ):
            interval = max(5, int(self.settings.get("camera_interval_s", 10)))
            if time.monotonic() - self.cam_last_auto >= interval:
                self._trigger_camera_capture()

    def _trigger_camera_capture(self) -> None:
        st = self._current_detail_state()
        if not st or self.cam_busy:
            return
        printers = {p["serial"]: p for p in storage.load_printers()}
        cfg = printers.get(st.serial, {})
        ip = cfg.get("ip") or st.ip
        code = cfg.get("access_code", "")
        if not ip or not code:
            self.cam_err = self._t("cam_need_lan")
            return
        if not cam_mod.is_jpeg_model(st.model) and not cam_mod.ffmpeg_available():
            self.cam_err = self._t("cam_need_ffmpeg")
            return
        self.cam_busy = True
        self.cam_err = ""
        self.cam_serial = st.serial
        self.cam_last_auto = time.monotonic()

        def worker():
            try:
                im = cam_mod.capture_snapshot(st.model, ip, code)
                self.cam_img = im
                self.cam_ts = time.strftime("%H:%M:%S")
                self.cam_err = ""
            except FileNotFoundError:
                self.cam_err = self._t("cam_need_ffmpeg")
            except Exception as e:
                self.cam_err = self._t("cam_err", msg=str(e)[:38])
            finally:
                self.cam_busy = False

        threading.Thread(target=worker, name="bamboo-cam", daemon=True).start()

    def _current_detail_state(self) -> PrinterState | None:
        states = self.hub.states()
        if not states:
            return None
        if self.detail_serial:
            for s in states:
                if s.serial == self.detail_serial:
                    return s
        self.detail_serial = states[0].serial
        return states[0]

    # ------------------------------------------------------------------ Input
    def handle_event(self, ev: tuple[str, str]) -> None:
        etype, val = ev
        if etype == "KEY" and val in ("QUIT", "ESC_LONG"):
            self.running = False
            return

        # Dismiss flash alert on any key
        if self.flash_alert and time.monotonic() < self.flash_until:
            self.flash_alert = None
            self.flash_until = 0.0
            if etype == "KEY" and val == "ESC_SHORT":
                return

        if self.page == "lang_picker":
            self._key_lang_picker(etype, val)
        elif self.page == "menu":
            self._key_menu(etype, val)
        elif self.page == "overview":
            self._key_overview(etype, val)
        elif self.page == "detail":
            self._key_detail(etype, val)
        elif self.page == "add":
            self._key_add(etype, val)
        elif self.page == "manual":
            self._key_manual(etype, val)
        elif self.page == "cloud":
            self._key_cloud(etype, val)
        elif self.page == "alerts":
            self._key_alerts(etype, val)
        elif self.page == "settings":
            self._key_settings(etype, val)

    def _key_lang_picker(self, etype: str, val: str) -> None:
        if etype != "KEY":
            return
        if val in ("LEFT", "RIGHT", "UP", "DOWN"):
            self.lang_pick_idx = 1 - self.lang_pick_idx
        elif val == "ENTER":
            self.lang = i18n.save_lang("zh" if self.lang_pick_idx == 0 else "en")
            self.settings = storage.load_settings()
            self._enter_page("menu")
        elif val == "ESC_SHORT":
            self.lang = "zh"
            self._enter_page("menu")

    def _key_menu(self, etype: str, val: str) -> None:
        if etype != "KEY":
            return
        n = len(card_menu.CARD_DEFS)
        if val == "LEFT":
            self.menu_idx = (self.menu_idx - 1) % n
        elif val == "RIGHT":
            self.menu_idx = (self.menu_idx + 1) % n
        elif val in ("1", "2", "3", "4", "5"):
            self.menu_idx = int(val) - 1
        elif val == "ENTER":
            sid = card_menu.CARD_DEFS[self.menu_idx][0]
            if sid == "home":
                self.lang = i18n.save_lang("en" if self.lang == "zh" else "zh")
                self.show_toast("English" if self.lang == "en" else "已切换为中文")
            else:
                self._enter_page(sid)

    def _key_overview(self, etype: str, val: str) -> None:
        if etype != "KEY":
            return
        states = self.hub.states()
        if val == "ESC_SHORT":
            self._enter_page("menu")
        elif val == "UP" and states:
            self.overview_idx = (self.overview_idx - 1) % len(states)
        elif val == "DOWN" and states:
            self.overview_idx = (self.overview_idx + 1) % len(states)
        elif val == "ENTER" and states:
            self.overview_idx = min(self.overview_idx, len(states) - 1)
            self.detail_serial = states[self.overview_idx].serial
            self.detail_tab = 0
            self.cam_img = None
            self.cam_err = ""
            self._enter_page("detail")
        elif val == "A":
            self._enter_page("add")
        elif val == "E" and states:
            st = states[min(self.overview_idx, len(states) - 1)]
            cfg = next((p for p in storage.load_printers() if p["serial"] == st.serial), None)
            if cfg:
                self._open_manual(cfg, editing_serial=cfg["serial"])
        elif val == "R":
            self.hub.refresh_all()
            self.show_toast(self._t("refreshed"))

    def _key_detail(self, etype: str, val: str) -> None:
        if etype != "KEY":
            return
        states = self.hub.states()
        if val == "ESC_SHORT":
            self._enter_page("overview")
            return
        if val == "LEFT":
            self.detail_tab = (self.detail_tab - 1) % 4
            if self.detail_tab == 3 and self.cam_img is None and not self.cam_busy:
                self._trigger_camera_capture()
        elif val == "RIGHT":
            self.detail_tab = (self.detail_tab + 1) % 4
            if self.detail_tab == 3 and self.cam_img is None and not self.cam_busy:
                self._trigger_camera_capture()
        elif val in ("UP", "DOWN") and len(states) > 1:
            cur = next((i for i, s in enumerate(states) if s.serial == self.detail_serial), 0)
            nxt = (cur + (-1 if val == "UP" else 1)) % len(states)
            self.detail_serial = states[nxt].serial
            self.overview_idx = nxt
            self.cam_img = None
            self.cam_err = ""
        elif val == "R":
            if self.detail_tab == 3:
                self._trigger_camera_capture()
            elif self.detail_serial:
                self.hub.refresh_one(self.detail_serial)
                self.show_toast(self._t("refreshed"))
        elif val == "A" and self.detail_tab == 3:
            self.settings["camera_auto_refresh"] = not self.settings.get("camera_auto_refresh", False)
            storage.save_settings(self.settings)

    def _open_manual(self, prefill: dict[str, Any] | None = None, editing_serial: str | None = None) -> None:
        self.manual_editing_serial = editing_serial
        p = prefill or {}
        self.manual_fields = {
            "name": str(p.get("name") or ""),
            "ip": str(p.get("ip") or ""),
            "serial": str(p.get("serial") or ""),
            "access_code": str(p.get("access_code") or ""),
            "model": str(p.get("model") or "P2S"),
        }
        # If prefilled from SSDP, jump cursor directly to access_code
        self.manual_idx = 3 if (p.get("ip") and p.get("serial") and not p.get("access_code")) else 0
        self.manual_show_code = False
        self.confirm_delete = False
        self._enter_page("manual")

    def _key_add(self, etype: str, val: str) -> None:
        if etype != "KEY":
            return
        devs = self.ssdp.devices()
        total_items = len(devs) + 2  # discovered + manual + cloud
        if val == "ESC_SHORT":
            self._enter_page("menu")
        elif val == "UP":
            self.add_idx = (self.add_idx - 1) % total_items
        elif val == "DOWN":
            self.add_idx = (self.add_idx + 1) % total_items
        elif val == "R":
            self.ssdp.clear()
            self.show_toast(self._t("add_scanning"))
        elif val == "ENTER":
            if self.add_idx < len(devs):
                d = devs[self.add_idx]
                existing = next((p for p in storage.load_printers() if p["serial"] == d["serial"]), None)
                self._open_manual(existing or d, editing_serial=existing["serial"] if existing else None)
            elif self.add_idx == len(devs):
                self._open_manual()
            else:
                self._enter_page("cloud")

    def _key_manual(self, etype: str, val: str) -> None:
        keys = ["name", "ip", "serial", "access_code", "model", "_save"]
        if self.manual_editing_serial:
            keys.append("_delete")

        if self.confirm_delete:
            if etype == "KEY" and val == "ENTER" and self.manual_editing_serial:
                storage.delete_printer(self.manual_editing_serial)
                self.hub.reload_printers()
                self.show_toast(self._t("deleted"))
                self._enter_page("overview")
            elif etype == "KEY" and val == "ESC_SHORT":
                self.confirm_delete = False
            return

        if self.manual_text_active:
            k = keys[self.manual_idx]
            if etype == "CHAR":
                self.manual_fields[k] = (self.manual_fields[k] + val)[:40]
            elif etype == "KEY" and val == "BACK":
                self.manual_fields[k] = self.manual_fields[k][:-1]
            elif etype == "KEY" and val in ("ENTER", "ESC_SHORT"):
                self.manual_text_active = False
            return

        if etype != "KEY":
            return
        if val == "ESC_SHORT":
            self._enter_page("overview" if self.manual_editing_serial else "add")
        elif val == "UP":
            self.manual_idx = (self.manual_idx - 1) % len(keys)
        elif val == "DOWN":
            self.manual_idx = (self.manual_idx + 1) % len(keys)
        elif val == "V":
            self.manual_show_code = not self.manual_show_code
        elif val == "ENTER":
            k = keys[self.manual_idx]
            if k == "_save":
                sn = self.manual_fields["serial"].strip().upper()
                if not sn:
                    self.show_toast("Serial required" if self.lang == "en" else "请填写序列号")
                    return
                storage.upsert_printer({
                    "serial": sn,
                    "name": self.manual_fields["name"].strip() or sn,
                    "ip": self.manual_fields["ip"].strip(),
                    "access_code": self.manual_fields["access_code"].strip(),
                    "model": self.manual_fields["model"].strip() or "Bambu",
                    "source": "lan",
                })
                self.hub.reload_printers()
                self.show_toast(self._t("saved"))
                self._enter_page("overview")
            elif k == "_delete":
                self.confirm_delete = True
            else:
                self.manual_text_active = True

    def _key_cloud(self, etype: str, val: str) -> None:
        cs = storage.get_cloud_session()
        rows = ["_region", "email", "password", "code", "_submit"]
        if cs:
            rows.extend(["_sync", "_logout"])

        if self.cloud_text_active:
            k = rows[self.cloud_idx]
            if etype == "CHAR":
                self.cloud_fields[k] = (self.cloud_fields[k] + val)[:64]
            elif etype == "KEY" and val == "BACK":
                self.cloud_fields[k] = self.cloud_fields[k][:-1]
            elif etype == "KEY" and val in ("ENTER", "ESC_SHORT"):
                self.cloud_text_active = False
            return

        if etype != "KEY" or self.cloud_busy:
            return
        if val == "ESC_SHORT":
            self._enter_page("add")
        elif val == "UP":
            self.cloud_idx = (self.cloud_idx - 1) % len(rows)
        elif val == "DOWN":
            self.cloud_idx = (self.cloud_idx + 1) % len(rows)
        elif val == "ENTER":
            k = rows[self.cloud_idx]
            if k == "_region":
                self.cloud_region = "global" if self.cloud_region == "china" else "china"
            elif k in ("email", "password", "code"):
                self.cloud_text_active = True
            elif k == "_submit":
                self._start_cloud_login()
            elif k == "_sync":
                self._start_cloud_sync()
            elif k == "_logout":
                storage.clear_cloud_session()
                self.hub.cloud_token_expired = False
                self.hub.reload_printers()
                self.cloud_status_msg = self._t("set_not_logged")
                self.show_toast(self._t("set_not_logged"))

    def _start_cloud_login(self) -> None:
        self.cloud_busy = True
        self.cloud_status_msg = "…"
        region = self.cloud_region
        email = self.cloud_fields["email"].strip()
        password = self.cloud_fields["password"]
        code = self.cloud_fields["code"].strip()
        pending = self.cloud_pending_mode

        def worker():
            try:
                client = self.cloud_client
                if client is None or client.region != region or client.email != email:
                    client = cloud_mod.BambuCloudClient(region=region, email=email)
                    self.cloud_client = client
                if pending == "verify" and code:
                    sess = client.login_with_verification_code(code)
                elif pending == "tfa" and code:
                    sess = client.login_with_2fa_code(code)
                else:
                    sess = client.login(email, password)
                # Clear password from memory immediately; never persisted
                self.cloud_fields["password"] = ""
                self.cloud_fields["code"] = ""
                self.cloud_pending_mode = None
                storage.save_cloud_session(
                    sess["region"], sess["email"], sess["uid"],
                    sess["username"], sess["token"], sess.get("expires_at", 0.0),
                )
                self.hub.cloud_token_expired = False
                devs = client.get_bound_devices()
                for d in devs:
                    storage.upsert_printer(d)
                self.hub.reload_printers()
                self.cloud_status_msg = self._t("cloud_ok", n=len(devs))
                self.show_toast(self.cloud_status_msg)
            except cloud_mod.CodeRequiredError:
                self.cloud_pending_mode = "verify"
                self.cloud_status_msg = self._t("cloud_need_code")
            except cloud_mod.TfaCodeRequiredError:
                self.cloud_pending_mode = "tfa"
                self.cloud_status_msg = self._t("cloud_need_tfa")
            except cloud_mod.IncorrectPasswordError:
                self.cloud_status_msg = self._t("cloud_bad_pass")
            except cloud_mod.CodeIncorrectError:
                self.cloud_status_msg = self._t("cloud_bad_code")
            except cloud_mod.CodeExpiredError:
                self.cloud_status_msg = self._t("cloud_code_expired")
            except Exception as e:
                self.cloud_status_msg = self._t("cloud_err", msg=str(e)[:34])
            finally:
                self.cloud_busy = False

        threading.Thread(target=worker, name="bamboo-cloud-login", daemon=True).start()

    def _start_cloud_sync(self) -> None:
        cs = storage.get_cloud_session()
        if not cs:
            return
        self.cloud_busy = True
        self.cloud_status_msg = "…"

        def worker():
            try:
                c = cloud_mod.BambuCloudClient(
                    region=cs.get("region", "china"),
                    email=cs.get("email", ""),
                    token=cs.get("token", ""),
                    username=cs.get("username", ""),
                )
                devs = c.get_bound_devices()
                for d in devs:
                    storage.upsert_printer(d)
                self.hub.cloud_token_expired = False
                self.hub.reload_printers()
                self.cloud_status_msg = self._t("cloud_ok", n=len(devs))
                self.show_toast(self.cloud_status_msg)
            except cloud_mod.CloudAuthError:
                self.hub.cloud_token_expired = True
                self.cloud_status_msg = self._t("cloud_expired")
            except Exception as e:
                self.cloud_status_msg = self._t("cloud_err", msg=str(e)[:34])
            finally:
                self.cloud_busy = False

        threading.Thread(target=worker, name="bamboo-cloud-sync", daemon=True).start()

    def _key_alerts(self, etype: str, val: str) -> None:
        if etype != "KEY":
            return
        alerts = self.hub.alerts()
        if val == "ESC_SHORT":
            self._enter_page("menu")
        elif val == "UP" and alerts:
            self.alert_idx = max(0, self.alert_idx - 1)
        elif val == "DOWN" and alerts:
            self.alert_idx = min(len(alerts) - 1, self.alert_idx + 1)
        elif val == "C":
            self.hub.clear_alerts()
            self.alert_idx = 0

    def _key_settings(self, etype: str, val: str) -> None:
        if etype != "KEY":
            return
        n = 5
        if val == "ESC_SHORT":
            self._enter_page("menu")
        elif val == "UP":
            self.settings_idx = (self.settings_idx - 1) % n
        elif val == "DOWN":
            self.settings_idx = (self.settings_idx + 1) % n
        elif val == "ENTER":
            if self.settings_idx == 0:
                self.lang = i18n.save_lang("en" if self.lang == "zh" else "zh")
            elif self.settings_idx == 1:
                self.settings["flash_alerts"] = not self.settings.get("flash_alerts", True)
                storage.save_settings(self.settings)
            elif self.settings_idx == 2:
                self.settings["camera_auto_refresh"] = not self.settings.get("camera_auto_refresh", False)
                storage.save_settings(self.settings)
            elif self.settings_idx == 3:
                choices = [5, 10, 20, 30]
                cur = int(self.settings.get("camera_interval_s", 10))
                nxt = choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else 10
                self.settings["camera_interval_s"] = nxt
                storage.save_settings(self.settings)
            elif self.settings_idx == 4:
                self._enter_page("cloud")

    # ------------------------------------------------------------------ Render
    def render(self, phase: float | None = None) -> Image.Image:
        img = Image.new("RGB", (W, H), BG)
        if self.page == "lang_picker":
            self._render_lang_picker(img)
        elif self.page == "menu":
            states = self.hub.states()
            cs = storage.get_cloud_session()
            stats = {
                "total": len(states),
                "printing": sum(1 for s in states if s.gcode_state in ("RUNNING", "PREPARE")),
                "errors": sum(1 for s in states if s.display_state() in ("ERROR", "FAILED", "AUTH_ERR")),
                "alerts": len(self.hub.alerts()),
                "cloud_email": cs.get("email", "") if cs else "",
            }
            card_menu.render_card_menu(
                img, self.menu_idx, self.lang, stats, self.fonts,
                phase=phase, ip_str=self.ip_str, toast=self._active_toast(),
            )
        elif self.page == "overview":
            self._render_overview(img)
        elif self.page == "detail":
            self._render_detail(img)
        elif self.page == "add":
            self._render_add(img)
        elif self.page == "manual":
            self._render_manual(img)
        elif self.page == "cloud":
            self._render_cloud(img)
        elif self.page == "alerts":
            self._render_alerts(img)
        elif self.page == "settings":
            self._render_settings(img)

        self._render_flash_overlay(img)
        return img

    def _draw_header(self, d: ImageDraw.ImageDraw, badge: str, bcol: tuple[int, int, int],
                     right: str = "", rcol: tuple[int, int, int] = MUTED) -> None:
        d.rectangle((0, 0, 319, 18), fill=HDR)
        d.line((0, 18, 319, 18), fill=LINE)
        brand = self._t("brand")
        f12, f10 = self.fonts(12), self.fonts(10)
        d.text((6, 9), brand, font=f12, fill=(240, 244, 255), anchor="lm")
        bx = 6 + int(d.textlength(brand, font=f12)) + 6
        bw = int(d.textlength(badge, font=f10)) + 10
        d.rounded_rectangle((bx, 3, bx + bw, 16), radius=4, fill=mix(HDR, bcol, 0.25), outline=bcol)
        d.text((bx + 5, 9.5), badge, font=f10, fill=bcol, anchor="lm")
        if right:
            d.text((314, 9), right, font=f10, fill=rcol, anchor="rm")

    def _draw_footer(self, d: ImageDraw.ImageDraw, hint: str, dots: int = 0, sel: int = 0) -> None:
        d.line((0, 152, 319, 152), fill=LINE)
        toast = self._active_toast()
        f9, f10 = self.fonts(9), self.fonts(10)
        if toast:
            tw = int(d.textlength(toast, font=f10))
            tx0 = max(6, (320 - tw - 18) // 2)
            d.rounded_rectangle((tx0, 153, tx0 + tw + 18, 168), radius=5,
                                fill=mix(BG, SKY, 0.2), outline=SKY)
            d.text((160, 160.5), toast, font=f10, fill=TEXT, anchor="mm")
            return
        if dots:
            x = 8
            for i in range(dots):
                if i == sel:
                    d.rounded_rectangle((x, 159, x + 9, 163), radius=2, fill=SKY)
                    x += 12
                else:
                    d.ellipse((x, 160, x + 3, 163), fill=(60, 72, 96))
                    x += 6
        d.text((315, 161), hint, font=f9, fill=(145, 158, 185), anchor="rm")

    def _draw_bar(self, d: ImageDraw.ImageDraw, x0: float, y0: float, x1: float, y1: float,
                  pct: int, col: tuple[int, int, int]) -> None:
        r = (y1 - y0) / 2.0
        d.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=(38, 46, 66))
        if pct > 0:
            w = max(y1 - y0, (x1 - x0) * pct / 100.0)
            d.rounded_rectangle((x0, y0, x0 + w, y1), radius=r, fill=col)

    def _render_lang_picker(self, img: Image.Image) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        d.rectangle((0, 0, 319, 18), fill=HDR)
        d.line((0, 18, 319, 18), fill=LINE)
        d.text((8, 9), "Z0_Bamboo", font=self.fonts(12), fill=GREEN, anchor="lm")
        d.text((160, 34), self._t("choose_lang"), font=self.fonts(12), fill=TEXT, anchor="mm")
        for i, (big, sub) in enumerate([("中文", "Chinese"), ("English", "英文")]):
            x0 = 14 + i * 150
            x1 = x0 + 142
            sel = self.lang_pick_idx == i
            d.rounded_rectangle(
                (x0, 52, x1, 118), radius=8,
                fill=mix(PANEL, GREEN, 0.16) if sel else PANEL,
                outline=GREEN if sel else (52, 62, 86), width=2 if sel else 1,
            )
            d.text(((x0 + x1) / 2, 76), big, font=self.fonts(16), fill=TEXT, anchor="mm")
            d.text(((x0 + x1) / 2, 99), sub, font=self.fonts(10), fill=GREEN if sel else MUTED, anchor="mm")
        d.text((160, 134), self._t("lang_later"), font=self.fonts(10), fill=MUTED, anchor="mm")
        self._draw_footer(d, self._t("lang_footer"))

    def _render_overview(self, img: Image.Image) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        states = self.hub.states()
        printing = sum(1 for s in states if s.gcode_state in ("RUNNING", "PREPARE"))
        self._draw_header(
            d, self._t("menu_overview"), SKY,
            right=self._t("overview_header", n=len(states), p=printing), rcol=MUTED,
        )
        if not states:
            d.text((160, 74), self._t("no_printers_short"), font=self.fonts(13), fill=TEXT, anchor="mm")
            d.text((160, 96), self._t("no_printers_hint"), font=self.fonts(10), fill=MUTED, anchor="mm")
            if self.hub.cloud_token_expired:
                d.text((160, 118), self._t("cloud_expired"), font=self.fonts(10), fill=ROSE, anchor="mm")
            self._draw_footer(d, self._t("overview_footer"))
            return

        self.overview_idx = min(self.overview_idx, len(states) - 1)
        start = max(0, min(self.overview_idx - 1, len(states) - 3))
        visible = states[start:start + 3]
        f12, f10, f9 = self.fonts(12), self.fonts(10), self.fonts(9)
        y = 23
        for idx_off, st in enumerate(visible):
            real_i = start + idx_off
            sel = real_i == self.overview_idx
            ds = st.display_state()
            scol = _state_color(ds)
            h = 40
            d.rounded_rectangle(
                (5, y, 315, y + h), radius=5,
                fill=mix(PANEL, SKY, 0.13) if sel else PANEL,
                outline=SKY if sel else (40, 48, 70), width=1,
            )
            d.rounded_rectangle((5, y + 6, 8, y + h - 6), radius=1, fill=scol)
            nm = fit_text(d, st.name, f12, 112)
            d.text((14, y + 11), nm, font=f12, fill=TEXT, anchor="lm")
            nx = 14 + int(d.textlength(nm, font=f12)) + 5
            mw = int(d.textlength(st.model, font=f9)) + 6
            if nx + mw < 218:
                d.rounded_rectangle((nx, y + 5, nx + mw, y + 17), radius=3, outline=DIM)
                d.text((nx + 3, y + 11), st.model, font=f9, fill=MUTED, anchor="lm")
                nx += mw + 4
            # Connection path badge (LAN / 云)
            ptxt = self._t(f"path_{st.conn_path}")
            pcol = GREEN if st.conn_path == "lan" else (PURPLE if st.conn_path == "cloud" else DIM)
            pw = int(d.textlength(ptxt, font=f9)) + 6
            if nx + pw < 252:
                d.rounded_rectangle((nx, y + 5, nx + pw, y + 17), radius=3, outline=pcol)
                d.text((nx + 3, y + 11), ptxt, font=f9, fill=pcol, anchor="lm")
            # Status pill
            stxt = self._t(f"state_{ds}")
            sw = int(d.textlength(stxt, font=f10)) + 10
            d.rounded_rectangle((309 - sw, y + 4, 309, y + 17), radius=4,
                                fill=mix(PANEL, scol, 0.25), outline=scol)
            d.text((309 - sw / 2, y + 10.5), stxt, font=f10, fill=scol, anchor="mm")

            # Bottom row: job + progress or HMS or temps
            job = fit_text(d, st.job_name or st.ip or st.serial[-8:], f10, 122)
            d.text((14, y + 29), job, font=f10, fill=MUTED, anchor="lm")
            if ds in ("ERROR", "FAILED") and st.hms_list:
                d.text((140, y + 29), fit_text(d, st.hms_list[0]["code"], f10, 168), font=f10, fill=ROSE, anchor="lm")
            elif ds in ("RUNNING", "PREPARE", "PAUSE") and st.percent > 0:
                self._draw_bar(d, 140, y + 26, 226, y + 32, st.percent, scol)
                d.text((231, y + 29), f"{st.percent}%", font=f10, fill=scol, anchor="lm")
                d.text((309, y + 29), _fmt_duration(st.remaining_min), font=f10, fill=MUTED, anchor="rm")
            else:
                temp_s = f"{self._t('detail_nozzle')} {int(round(st.nozzle))}°  {self._t('detail_bed')} {int(round(st.bed))}°"
                d.text((140, y + 29), temp_s, font=f10, fill=DIM, anchor="lm")
            y += h + 3

        self._draw_footer(d, self._t("overview_footer"))

    def _render_detail(self, img: Image.Image) -> None:
        st = self._current_detail_state()
        if not st:
            self._enter_page("overview")
            self._render_overview(img)
            return
        if self.detail_tab == 0:
            self._render_detail_progress(img, st)
        elif self.detail_tab == 1:
            self._render_detail_ams(img, st)
        elif self.detail_tab == 2:
            self._render_detail_hms(img, st)
        else:
            self._render_detail_camera(img, st)

    def _render_detail_progress(self, img: Image.Image, st: PrinterState) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        ptxt = self._t(f"path_{st.conn_path}")
        right = f"{ptxt} {st.wifi_signal}".strip()
        rcol = GREEN if st.conn_path == "lan" else (PURPLE if st.conn_path == "cloud" else DIM)
        self._draw_header(d, fit_text(d, st.name, self.fonts(10), 140), SKY, right=right, rcol=rcol)

        # Progress ring
        cx, cy, r = 50, 84, 33
        ds = st.display_state()
        scol = _state_color(ds)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(38, 46, 66), width=6)
        if st.percent > 0:
            d.arc((cx - r, cy - r, cx + r, cy + r), -90, -90 + 360 * st.percent / 100.0, fill=scol, width=6)
        d.text((cx, cy - 4), f"{st.percent}%", font=self.fonts(18), fill=TEXT, anchor="mm")
        d.text((cx, cy + 13), self._t(f"state_{ds}"), font=self.fonts(10), fill=scol, anchor="mm")

        x = 96
        f11, f10, f9 = self.fonts(11), self.fonts(10), self.fonts(9)
        d.text((x, 25), fit_text(d, st.job_name or st.model, f11, 165), font=f11, fill=TEXT)
        spd = self._t(f"speed_{st.speed_level}")
        d.text((314, 26), spd, font=f10, fill=PURPLE, anchor="ra")

        eta = _fmt_eta(st.remaining_min)
        rem_txt = _fmt_duration(st.remaining_min) + (f" · {eta}" if eta else "")
        rows = [
            (self._t("detail_layer"), f"{st.layer} / {st.total_layers}" if st.total_layers else "-", TEXT),
            (self._t("detail_remain"), rem_txt if st.remaining_min else "-", AMBER),
            (self._t("detail_nozzle"), f"{int(round(st.nozzle))}° / {int(round(st.nozzle_target))}°", ORANGE),
            (self._t("detail_bed"), f"{int(round(st.bed))}° / {int(round(st.bed_target))}°", ORANGE),
            (self._t("detail_chamber"), f"{int(round(st.chamber))}°" if st.chamber is not None else "-", MUTED),
            (self._t("detail_fans"),
             f"{self._t('detail_part_fan')} {st.part_fan}% · {self._t('detail_aux_fan')} {st.aux_fan}%", MUTED),
        ]
        y = 43
        for k, v, c in rows:
            d.text((x, y), k, font=f9, fill=DIM)
            d.text((x + 36, y - 1), v, font=f10, fill=c)
            y += 16
        self._draw_bar(d, 96, 141, 314, 146, st.percent, scol)
        self._draw_footer(d, self._t("detail_footer"), dots=4, sel=0)

    def _render_detail_ams(self, img: Image.Image, st: PrinterState) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        ams = st.primary_ams()
        right = ""
        if ams:
            right = f"AMS {self._t('ams_humidity')} {ams.get('humidity', '-')}/5  {int(round(ams.get('temp', 0)))}°"
        self._draw_header(d, f"{fit_text(d, st.name, self.fonts(10), 95)} · {self._t('ams_title')}", PURPLE,
                          right=right, rcol=GREEN)
        f11, f10, f9 = self.fonts(11), self.fonts(10), self.fonts(9)
        x = 6
        w = 60
        trays_map = (ams or {}).get("trays", {})
        for slot in range(4):
            y0, y1 = 24, 124
            tr = trays_map.get(str(slot))
            active = st.tray_now == slot
            d.rounded_rectangle(
                (x, y0, x + w, y1), radius=5, fill=PANEL,
                outline=GREEN if active else (40, 48, 70), width=2 if active else 1,
            )
            d.text((x + 5, y0 + 4), self._t("ams_slot", n=slot + 1), font=f9, fill=GREEN if active else MUTED)
            if active:
                d.text((x + w - 4, y0 + 4), self._t("ams_active"), font=f9, fill=GREEN, anchor="ra")
            cx, cy = x + w / 2.0, y0 + 38
            if tr and tr.get("type"):
                col = tr["color"]
                d.ellipse((cx - 16, cy - 16, cx + 16, cy + 16), fill=col, outline=(120, 130, 150))
                d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=PANEL, outline=(120, 130, 150))
                d.text((cx, y0 + 64), fit_text(d, tr["type"], f11, w - 6), font=f11, fill=TEXT, anchor="mm")
                rem = tr.get("remain", -1)
                if rem >= 0:
                    bar_col = mix(col, (255, 255, 255), 0.3) if sum(col) < 120 else col
                    self._draw_bar(d, x + 7, y0 + 76, x + w - 7, y0 + 81, rem, bar_col)
                    d.text((cx, y0 + 91), self._t("ams_remain", n=rem), font=f9, fill=MUTED, anchor="mm")
            else:
                d.ellipse((cx - 15, cy - 15, cx + 15, cy + 15), outline=DIM)
                d.text((cx, cy), "—", font=f11, fill=DIM, anchor="mm")
                d.text((cx, y0 + 68), self._t("ams_empty"), font=f9, fill=DIM, anchor="mm")
            x += w + 4

        # External spool
        ext = st.external_spool
        ext_active = st.tray_now == 254
        d.rounded_rectangle((x, 24, 314, 124), radius=5, fill=PANEL,
                            outline=GREEN if ext_active else (40, 48, 70), width=2 if ext_active else 1)
        d.text((x + 5, 28), self._t("ams_external"), font=f9, fill=GREEN if ext_active else MUTED)
        cx = x + (314 - x) / 2.0
        if ext and ext.get("type"):
            col = ext["color"]
            d.ellipse((cx - 14, 46, cx + 14, 74), fill=col, outline=(120, 130, 150))
            d.ellipse((cx - 4, 56, cx + 4, 64), fill=PANEL)
            d.text((cx, 88), fit_text(d, ext["type"], f10, 48), font=f10, fill=TEXT, anchor="mm")
        else:
            d.ellipse((cx - 14, 46, cx + 14, 74), outline=DIM)
            d.text((cx, 60), "—", font=f11, fill=DIM, anchor="mm")
            d.text((cx, 88), self._t("ams_empty"), font=f9, fill=DIM, anchor="mm")

        foot_note = self._t("ams_legend") if ams else self._t("ams_none")
        d.text((8, 131), foot_note, font=f9, fill=DIM)
        self._draw_footer(d, self._t("detail_footer"), dots=4, sel=1)

    def _render_detail_hms(self, img: Image.Image, st: PrinterState) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        n = len(st.hms_list)
        self._draw_header(
            d, f"{fit_text(d, st.name, self.fonts(10), 110)} · {self._t('hms_title')}",
            ROSE if n else GREEN,
            right=self._t("hms_count", n=n) if n else "OK",
            rcol=ROSE if n else GREEN,
        )
        f11, f10, f9 = self.fonts(11), self.fonts(10), self.fonts(9)
        if not n:
            d.text((160, 78), self._t("hms_none"), font=self.fonts(12), fill=GREEN, anchor="mm")
        else:
            y = 24
            for h in st.hms_list[:3]:
                sev = h.get("severity", "info")
                col = ROSE if sev in ("fatal", "serious") else AMBER
                d.rounded_rectangle((5, y, 315, y + 36), radius=5, fill=mix(PANEL, col, 0.12), outline=col)
                d.text((11, y + 4), h["code"], font=f10, fill=col)
                d.text((309, y + 4), self._t(f"hms_sev_{sev}"), font=f9, fill=col, anchor="ra")
                desc = h["text_zh"] if self.lang == "zh" else h["text_en"]
                d.text((11, y + 20), fit_text(d, desc, f10, 296), font=f10, fill=TEXT)
                y += 39
            d.text((8, 138), self._t("hms_wiki_hint"), font=f9, fill=DIM)
        self._draw_footer(d, self._t("detail_footer"), dots=4, sel=2)

    def _render_detail_camera(self, img: Image.Image, st: PrinterState) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        right = self.cam_ts or (self._t("cam_refreshing") if self.cam_busy else "")
        self._draw_header(
            d, f"{fit_text(d, st.name, self.fonts(10), 105)} · {self._t('cam_title')}",
            ORANGE, right=right, rcol=MUTED,
        )
        x0, y0, x1, y1 = 6, 23, 214, 148
        d.rectangle((x0, y0, x1, y1), fill=(26, 30, 42), outline=(40, 48, 70))
        if self.cam_img is not None and self.cam_serial == st.serial:
            iw, ih = self.cam_img.size
            px = x0 + (x1 - x0 - iw) // 2
            py = y0 + (y1 - y0 - ih) // 2
            img.paste(self.cam_img, (px, py))
        else:
            msg = self._t("cam_refreshing") if self.cam_busy else (self.cam_err or self._t("cam_wait"))
            # Wrap short message in box
            f10 = self.fonts(10)
            lines = [msg[i:i + 18] for i in range(0, len(msg), 18)][:3]
            yy = 72 - len(lines) * 8
            for ln in lines:
                d.text(((x0 + x1) / 2, yy), ln, font=f10, fill=AMBER if self.cam_err else MUTED, anchor="mm")
                yy += 16
        rx = 222
        f10, f9 = self.fonts(10), self.fonts(9)
        d.text((rx, 26), self._t("tab_progress"), font=f9, fill=DIM)
        d.text((rx, 38), f"{st.percent}%", font=self.fonts(15), fill=SKY)
        self._draw_bar(d, rx, 58, 314, 63, st.percent, SKY)
        d.text((rx, 70), f"{self._t('detail_layer')} {st.layer}/{st.total_layers}", font=f9, fill=TEXT)
        d.text((rx, 85), f"{self._t('detail_remain')} {_fmt_duration(st.remaining_min)}", font=f9, fill=AMBER)
        d.text((rx, 101), f"{self._t('detail_nozzle')} {int(round(st.nozzle))}°", font=f9, fill=ORANGE)
        d.text((rx, 116), f"{self._t('detail_bed')} {int(round(st.bed))}°", font=f9, fill=ORANGE)
        auto_s = self._t("cam_auto_on") if self.settings.get("camera_auto_refresh") else self._t("cam_auto_off")
        self._draw_footer(d, self._t("cam_footer", auto=auto_s), dots=4, sel=3)

    def _render_add(self, img: Image.Image) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        devs = self.ssdp.devices()
        known = {p["serial"] for p in storage.load_printers()}
        self._draw_header(d, self._t("add_title"), GREEN, right=self._t("add_scanning"), rcol=AMBER)
        f11, f10, f9 = self.fonts(11), self.fonts(10), self.fonts(9)
        d.text((8, 22), self._t("add_ssdp_hdr"), font=f9, fill=MUTED)
        y = 35
        if not devs:
            d.text((12, y + 6), self._t("add_ssdp_none"), font=f10, fill=DIM)
            y += 26
        for i, dev in enumerate(devs[:3]):
            sel = i == self.add_idx
            added = dev["serial"] in known
            d.rounded_rectangle((5, y, 315, y + 23), radius=4,
                                fill=mix(PANEL, GREEN, 0.14) if sel else PANEL,
                                outline=GREEN if sel else (40, 48, 70))
            d.text((11, y + 11.5), fit_text(d, dev["name"], f10, 110), font=f10, fill=TEXT, anchor="lm")
            d.text((126, y + 11.5), dev["model"], font=f9, fill=PURPLE, anchor="lm")
            d.text((172, y + 11.5), dev["ip"], font=f9, fill=MUTED, anchor="lm")
            d.text((309, y + 11.5), self._t("add_added") if added else self._t("add_enter_add"),
                   font=f9, fill=DIM if added else GREEN, anchor="rm")
            y += 25

        # Manual & Cloud buttons
        for off, (key, col) in enumerate([("add_manual", SKY), ("add_cloud", PURPLE)]):
            idx = len(devs) + off
            sel = self.add_idx == idx
            d.rounded_rectangle((5, y, 315, y + 23), radius=4,
                                fill=mix(PANEL, col, 0.16) if sel else PANEL,
                                outline=col if sel else (40, 48, 70))
            d.text((12, y + 11.5), self._t(key), font=f10, fill=col, anchor="lm")
            y += 25

        self._draw_footer(d, self._t("add_footer"))

    def _render_manual(self, img: Image.Image) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        title = self._t("edit_title") if self.manual_editing_serial else self._t("manual_title")
        self._draw_header(d, title, GREEN)
        rows = [
            ("name", self._t("field_name")),
            ("ip", self._t("field_ip")),
            ("serial", self._t("field_serial")),
            ("access_code", self._t("field_code")),
            ("model", self._t("field_model")),
            ("_save", self._t("field_save")),
        ]
        if self.manual_editing_serial:
            rows.append(("_delete", self._t("field_delete")))

        f10, f9 = self.fonts(10), self.fonts(9)
        start = max(0, min(self.manual_idx - 2, max(0, len(rows) - 5)))
        y = 22
        for i, (k, lab) in enumerate(rows[start:start + 5], start=start):
            sel = i == self.manual_idx
            col = ROSE if k == "_delete" else (GREEN if k == "_save" else SKY)
            d.rounded_rectangle((5, y, 315, y + 21), radius=4,
                                fill=mix(PANEL, col, 0.16) if sel else PANEL,
                                outline=col if sel else (40, 48, 70))
            if k in ("_save", "_delete"):
                d.text((160, y + 10.5), lab, font=f10, fill=col, anchor="mm")
            else:
                d.text((11, y + 10.5), lab, font=f9, fill=MUTED, anchor="lm")
                val = self.manual_fields[k]
                if k == "access_code" and not self.manual_show_code:
                    val = "●" * len(val)
                if sel and self.manual_text_active:
                    val += "▏"
                d.text((70, y + 10.5), fit_text(d, val, f10, 234), font=f10, fill=TEXT, anchor="lm")
            y += 23
        d.text((8, 139), self._t("code_hint"), font=f9, fill=DIM)
        if self.confirm_delete:
            d.rounded_rectangle((16, 56, 304, 114), radius=7, fill=(24, 16, 26), outline=ROSE, width=2)
            d.text((160, 85), self._t("confirm_delete", name=self.manual_fields["name"]),
                   font=f10, fill=TEXT, anchor="mm")
        self._draw_footer(d, self._t("manual_footer"))

    def _render_cloud(self, img: Image.Image) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        cs = storage.get_cloud_session()
        self._draw_header(d, self._t("cloud_title"), PURPLE,
                          right=("● " + cs["region"].upper()) if cs else "", rcol=GREEN)
        f10, f9 = self.fonts(10), self.fonts(9)
        rows = [
            ("_region", self._t("cloud_region"), self._t(f"region_{self.cloud_region}")),
            ("email", self._t("cloud_email"), self.cloud_fields["email"]),
            ("password", self._t("cloud_pass"), "●" * len(self.cloud_fields["password"])),
            ("code", self._t("cloud_code"), self.cloud_fields["code"]),
            ("_submit", self._t("cloud_login_btn"), ""),
        ]
        if cs:
            rows.append(("_sync", self._t("cloud_sync_btn"), ""))
            rows.append(("_logout", self._t("cloud_logout_btn"), ""))

        start = max(0, min(self.cloud_idx - 2, max(0, len(rows) - 5)))
        y = 22
        for i, (k, lab, val) in enumerate(rows[start:start + 5], start=start):
            sel = i == self.cloud_idx
            col = ROSE if k == "_logout" else (GREEN if k in ("_submit", "_sync") else PURPLE)
            d.rounded_rectangle((5, y, 315, y + 21), radius=4,
                                fill=mix(PANEL, col, 0.16) if sel else PANEL,
                                outline=col if sel else (40, 48, 70))
            if k in ("_submit", "_sync", "_logout"):
                d.text((160, y + 10.5), lab, font=f10, fill=col, anchor="mm")
            else:
                d.text((11, y + 10.5), fit_text(d, lab, f9, 108), font=f9, fill=MUTED, anchor="lm")
                shown = val + ("▏" if (sel and self.cloud_text_active) else "")
                d.text((122, y + 10.5), fit_text(d, shown, f10, 186), font=f10, fill=TEXT, anchor="lm")
            y += 23

        status = self.cloud_status_msg
        if not status and self.hub.cloud_token_expired:
            status = self._t("cloud_expired")
        if not status and cs:
            status = self._t("cloud_logged_in", email=cs.get("email", ""), region=cs.get("region", ""))
        if status:
            d.text((8, 139), fit_text(d, status, f9, 304), font=f9,
                   fill=ROSE if self.hub.cloud_token_expired else AMBER)
        self._draw_footer(d, self._t("cloud_footer"))

    def _render_alerts(self, img: Image.Image) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        alerts = self.hub.alerts()
        self._draw_header(d, self._t("alerts_title"), AMBER, right=str(len(alerts)), rcol=MUTED)
        f10, f9 = self.fonts(10), self.fonts(9)
        if not alerts:
            d.text((160, 82), self._t("alerts_none"), font=self.fonts(12), fill=DIM, anchor="mm")
        else:
            start = max(0, min(self.alert_idx - 1, max(0, len(alerts) - 4)))
            y = 24
            for i, a in enumerate(alerts[start:start + 4], start=start):
                sel = i == self.alert_idx
                kind = a.get("kind", "hms")
                col = GREEN if kind == "finished" else ROSE
                d.rounded_rectangle((5, y, 315, y + 29), radius=4,
                                    fill=mix(PANEL, col, 0.14) if sel else PANEL,
                                    outline=col if sel else (40, 48, 70))
                if kind == "finished":
                    msg = self._t("alert_finished", name=a.get("printer_name", ""))
                elif kind == "failed":
                    msg = self._t("alert_failed", name=a.get("printer_name", ""))
                else:
                    msg = self._t("alert_hms", name=a.get("printer_name", ""), code=a.get("code", ""))
                ts = time.strftime("%H:%M", time.localtime(a.get("time", 0)))
                d.text((11, y + 14.5), fit_text(d, msg, f10, 250), font=f10, fill=col, anchor="lm")
                d.text((309, y + 14.5), ts, font=f9, fill=DIM, anchor="rm")
                y += 31
        self._draw_footer(d, self._t("alerts_footer"))

    def _render_settings(self, img: Image.Image) -> None:
        d = ImageDraw.Draw(img, "RGBA")
        self._draw_header(d, self._t("settings_title"), PURPLE)
        cs = storage.get_cloud_session()
        cloud_val = (cs.get("email", "")[:16] if cs else self._t("set_not_logged"))
        items = [
            (self._t("set_lang"), "中文" if self.lang == "zh" else "English"),
            (self._t("set_flash"), self._t("set_on" if self.settings.get("flash_alerts", True) else "set_off")),
            (self._t("set_cam_auto"), self._t("set_on" if self.settings.get("camera_auto_refresh") else "set_off")),
            (self._t("set_cam_int"), f"{int(self.settings.get('camera_interval_s', 10))}s"),
            (self._t("set_cloud"), cloud_val),
        ]
        f10, f9 = self.fonts(10), self.fonts(9)
        y = 24
        for i, (k, v) in enumerate(items):
            sel = i == self.settings_idx
            d.rounded_rectangle((5, y, 315, y + 22), radius=4,
                                fill=mix(PANEL, PURPLE, 0.16) if sel else PANEL,
                                outline=PURPLE if sel else (40, 48, 70))
            d.text((12, y + 11), k, font=f10, fill=TEXT, anchor="lm")
            d.text((308, y + 11), v, font=f10, fill=PURPLE if sel else MUTED, anchor="rm")
            y += 24
        self._draw_footer(d, self._t("settings_footer"))

    def _render_flash_overlay(self, img: Image.Image) -> None:
        if not self.flash_alert or time.monotonic() >= self.flash_until:
            return
        d = ImageDraw.Draw(img, "RGBA")
        kind = self.flash_alert.get("kind", "hms")
        col = GREEN if kind == "finished" else ROSE
        # Flashing border
        if int(time.monotonic() * 4) % 2 == 0:
            d.rectangle((0, 0, W - 1, H - 1), outline=col, width=4)
        # Top banner
        if kind == "finished":
            msg = self._t("alert_finished", name=self.flash_alert.get("printer_name", ""))
        elif kind == "failed":
            msg = self._t("alert_failed", name=self.flash_alert.get("printer_name", ""))
        else:
            msg = self._t("alert_hms", name=self.flash_alert.get("printer_name", ""),
                          code=self.flash_alert.get("code", ""))
        d.rounded_rectangle((12, 20, 308, 44), radius=6, fill=mix(BG, col, 0.35), outline=col, width=2)
        d.text((160, 32), fit_text(d, msg, self.fonts(11), 280), font=self.fonts(11), fill=TEXT, anchor="mm")


def render_demo_screenshots(out_dir: str) -> list[str]:
    """Render deterministic store screenshots (zh & en) without touching real user config."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    app = BambooApp(preview=True)
    app.ip_str = "192.168.2.172"

    # Inject sample states for preview screenshots
    s1 = PrinterState(serial="01P00X000000001", name="工作室 P2S", model="P2S", ip="192.168.2.101",
                      conn_path="lan", conn_status="online", last_seen=time.time())
    s1.apply_report({"print": {
        "gcode_state": "RUNNING", "subtask_name": "dragon_v3.gcode.3mf",
        "mc_percent": 47, "layer_num": 112, "total_layer_num": 240, "mc_remaining_time": 83,
        "nozzle_temper": 220, "nozzle_target_temper": 220, "bed_temper": 55, "bed_target_temper": 55,
        "chamber_temper": 34, "cooling_fan_speed": "12", "big_fan1_speed": "5", "spd_lvl": 2,
        "wifi_signal": "-48dBm",
        "ams": {"tray_now": "1", "ams": [{"id": "0", "humidity": "2", "temp": "26.0", "tray": [
            {"id": "0", "tray_type": "PLA", "tray_color": "F0F0F0FF", "remain": 78},
            {"id": "1", "tray_type": "PETG", "tray_color": "202024FF", "remain": 45},
            {"id": "2", "tray_type": "PLA", "tray_color": "F95959FF", "remain": 62},
            {"id": "3", "tray_type": "TPU", "tray_color": "388CF8FF", "remain": 20},
        ]}]},
    }})
    s2 = PrinterState(serial="03090X000000002", name="桌面 A1 mini", model="A1 mini", ip="192.168.2.105",
                      conn_path="cloud", conn_status="online", last_seen=time.time())
    s2.apply_report({"print": {
        "gcode_state": "IDLE", "subtask_name": "phone_stand.3mf",
        "nozzle_temper": 24, "bed_temper": 23,
    }})
    s3 = PrinterState(serial="00M00X000000003", name="样机 X1C", model="X1C", ip="192.168.2.108",
                      conn_path="lan", conn_status="online", last_seen=time.time())
    s3.apply_report({"print": {
        "gcode_state": "PAUSE", "subtask_name": "gear_box_v2.3mf", "mc_percent": 63,
        "layer_num": 150, "total_layer_num": 238,
        "hms": [
            {"attr": 0x03000D00, "code": 0x0001000B},
            {"attr": 0x07002000, "code": 0x00020004},
        ],
    }})
    app.hub._states = {s.serial: s for s in (s1, s2, s3)}
    app.hub._order = [s1.serial, s2.serial, s3.serial]
    app.ssdp._found = {
        s1.serial: {"serial": s1.serial, "ip": s1.ip, "model": "P2S", "name": "工作室 P2S"},
        "01S00X000000004": {"serial": "01S00X000000004", "ip": "192.168.2.112", "model": "P1S", "name": "Bambu P1S"},
    }

    saved: list[str] = []
    specs = [
        ("01_home_menu.png", "zh", "menu", lambda: setattr(app, "menu_idx", 0)),
        ("01b_home_menu_en.png", "en", "menu", lambda: setattr(app, "menu_idx", 0)),
        ("02_overview.png", "zh", "overview", lambda: setattr(app, "overview_idx", 0)),
        ("03_detail_progress.png", "zh", "detail", lambda: (setattr(app, "detail_serial", s1.serial), setattr(app, "detail_tab", 0))),
        ("04_detail_ams.png", "zh", "detail", lambda: (setattr(app, "detail_serial", s1.serial), setattr(app, "detail_tab", 1))),
        ("05_detail_hms.png", "zh", "detail", lambda: (setattr(app, "detail_serial", s3.serial), setattr(app, "detail_tab", 2))),
        ("06_add_printer.png", "zh", "add", lambda: setattr(app, "add_idx", 0)),
        ("07_cloud_login.png", "zh", "cloud", lambda: setattr(app, "cloud_idx", 0)),
        ("08_lang_picker.png", "zh", "lang_picker", lambda: setattr(app, "lang_pick_idx", 0)),
    ]
    for fname, lang, page, setup in specs:
        app.lang = lang
        app.page = page
        setup()
        im = app.render(phase=0.18)
        p = out / fname
        im.save(p)
        saved.append(str(p))
    return saved


def main() -> None:
    parser = argparse.ArgumentParser(description="Z0_Bamboo (竹子监控) - Bambu Lab multi-printer monitor")
    parser.add_argument("--screenshot-dir", help="Render demo screenshots to directory and exit")
    parser.add_argument("--lang", choices=["zh", "en"], help="Override display language for this run")
    args = parser.parse_args()

    if args.screenshot_dir:
        render_demo_screenshots(args.screenshot_dir)
        return

    lm = LifecycleManager(hard_exit=True)
    lm.install()
    app = BambooApp(preview=False)
    if args.lang:
        app.lang = args.lang
        app.page = "menu"

    fb = Framebuffer()
    kb = Keyboard(long_press_s=0.75)

    def cleanup() -> None:
        app.running = False
        app.stop_services()
        try:
            kb.close()
        except Exception:
            pass
        try:
            fb.close()
        except Exception:
            pass

    lm.set_cleanup(cleanup)
    app.start_services()
    try:
        while app.running:
            app._poll_background()
            im = app.render()
            fb.blit_pil(im)
            timeout = 0.10 if (app.page == "menu" and app.menu_idx == 0) else 0.18
            ev = kb.read_event(timeout=timeout, text_mode=app._is_text_mode())
            if ev:
                try:
                    app.handle_event(ev)
                except Exception:
                    storage.log_crash(traceback.format_exc())
                    app.show_toast("Error logged")
                    app.page = "menu"
    except KeyboardInterrupt:
        pass
    except Exception:
        storage.log_crash(traceback.format_exc())
    finally:
        lm.shutdown()


if __name__ == "__main__":
    main()
