"""Bambu Lab Cloud HTTP API client (China & Global, stdlib urllib only)."""

from __future__ import annotations

import base64
import http.cookiejar
import json
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

from .ssdp import map_model_code


class CloudError(Exception):
    pass


class CloudAuthError(CloudError):
    """Token rejected (401/403) — prompt user to re-login."""


class IncorrectPasswordError(CloudError):
    pass


class CodeRequiredError(CloudError):
    """Email or SMS verification code required."""


class TfaCodeRequiredError(CloudError):
    """Two-factor authenticator code required."""


class CodeExpiredError(CloudError):
    pass


class CodeIncorrectError(CloudError):
    pass


REGIONS = {
    "china": {
        "api_base": "https://api.bambulab.cn",
        "web_base": "https://bambulab.cn",
        "mqtt_host": "cn.mqtt.bambulab.com",
    },
    "global": {
        "api_base": "https://api.bambulab.com",
        "web_base": "https://bambulab.com",
        "mqtt_host": "us.mqtt.bambulab.com",
    },
}


def mqtt_host_for_region(region: str) -> str:
    return REGIONS.get(region, REGIONS["china"])["mqtt_host"]


def decode_jwt_info(token: str) -> tuple[str | None, float]:
    """Extract (username like u_12345, exp timestamp) from a JWT without verifying signature."""
    parts = token.split(".")
    if len(parts) != 3:
        return None, 0.0
    try:
        seg = parts[1] + "=" * ((4 - len(parts[1]) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(seg.encode("ascii")).decode("utf-8"))
        username = payload.get("username")
        exp = float(payload.get("exp") or 0.0)
        return (str(username) if username else None), exp
    except Exception:
        return None, 0.0


class BambuCloudClient:
    """Handles Bambu Cloud authentication and bound printer listing."""

    def __init__(
        self,
        region: str = "china",
        email: str = "",
        token: str = "",
        username: str = "",
        opener: urllib.request.OpenerDirector | None = None,
    ) -> None:
        self.region = "global" if region == "global" else "china"
        self.email = email
        self.token = token
        self.username = username
        self.uid = username[2:] if username.startswith("u_") else ""
        self.expires_at = 0.0
        self._tfa_key: str | None = None
        self._jar = http.cookiejar.CookieJar()
        if opener is not None:
            self._opener = opener
        else:
            ctx = ssl.create_default_context()
            self._opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=ctx),
                urllib.request.HTTPCookieProcessor(self._jar),
            )

    def _urls(self) -> dict[str, str]:
        cfg = REGIONS[self.region]
        api = cfg["api_base"]
        web = cfg["web_base"]
        return {
            "login": f"{api}/v1/user-service/user/login",
            "email_code": f"{api}/v1/user-service/user/sendemail/code",
            "sms_code": f"{web}/api/v1/user-service/user/sendsmscode",
            "tfa_login": f"{web}/api/sign-in/tfa",
            "csrf": f"{web}/api/csrf",
            "bind": f"{api}/v1/iot-service/api/user/bind",
            "preference": f"{api}/v1/design-user-service/my/preference",
        }

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "User-Agent": "bambu_network_agent/01.09.05.01",
            "X-BBL-Client-Name": "Z0_Bamboo",
            "X-BBL-Client-Type": "monitor",
            "X-BBL-Client-Version": "00.01.00.00",
            "X-BBL-Language": "zh-CN" if self.region == "china" else "en-US",
            "X-BBL-OS-Type": "linux",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if extra:
            h.update(extra)
        return h

    def _request(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 12.0,
    ) -> tuple[int, str, dict[str, str]]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(extra_headers), method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, body, hdrs
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            hdrs = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
            return e.code, body, hdrs
        except Exception as e:
            raise CloudError(str(e)) from e

    def request_verification_code(self, email: str | None = None) -> None:
        acct = (email or self.email).strip()
        self.email = acct
        urls = self._urls()
        if "@" in acct:
            status, body, _ = self._request("POST", urls["email_code"], {"email": acct, "type": "codeLogin"})
        else:
            status, body, _ = self._request("POST", urls["sms_code"], {"phone": acct, "type": "codeLogin"})
        if status >= 400:
            raise CloudError(f"Send code HTTP {status}")

    def login(self, email: str, password: str) -> dict[str, Any]:
        """Start login with email/phone and password (password may be empty for code login)."""
        self.email = email.strip()
        if not self.email:
            raise CloudError("Email required")
        if password == "":
            self.request_verification_code(self.email)
            raise CodeRequiredError("Verification code sent")

        urls = self._urls()
        status, body, _ = self._request(
            "POST",
            urls["login"],
            {"account": self.email, "password": password, "apiError": ""},
        )
        if status == 400:
            if "Incorrect password" in body or "password" in body.lower():
                raise IncorrectPasswordError("Incorrect password")
            raise CloudError(f"Login rejected (HTTP 400)")
        if status >= 400:
            raise CloudError(f"Login HTTP {status}")

        data = _safe_json(body)
        token = data.get("accessToken")
        if isinstance(token, str) and token:
            return self._finalize_token(token)

        login_type = data.get("loginType")
        if login_type == "verifyCode":
            raise CodeRequiredError("Email/SMS verification code required")
        if login_type == "tfa":
            self._tfa_key = str(data.get("tfaKey") or "")
            raise TfaCodeRequiredError("2FA code required")
        raise CloudError("Unknown login response")

    def login_with_verification_code(self, code: str) -> dict[str, Any]:
        urls = self._urls()
        status, body, _ = self._request(
            "POST",
            urls["login"],
            {"account": self.email, "code": code.strip()},
        )
        if status == 400:
            data = _safe_json(body)
            err_code = data.get("code")
            if err_code == 1:
                try:
                    self.request_verification_code(self.email)
                except CloudError:
                    pass
                raise CodeExpiredError("Code expired")
            if err_code == 2:
                raise CodeIncorrectError("Code incorrect")
            raise CloudError("Verification code rejected")
        if status != 200:
            raise CloudError(f"Verify HTTP {status}")
        data = _safe_json(body)
        token = data.get("accessToken")
        if not isinstance(token, str) or not token:
            raise CloudError("Missing accessToken")
        return self._finalize_token(token)

    def login_with_2fa_code(self, code: str) -> dict[str, Any]:
        if not self._tfa_key:
            raise CloudError("Missing tfaKey; login again")
        urls = self._urls()
        status, _, _ = self._request("GET", urls["csrf"])
        csrf = self._cookie_value("bbl_csrf_token")
        if status not in (200, 204) or not csrf:
            raise CloudError("Failed to obtain CSRF token for 2FA")
        status, body, _ = self._request(
            "POST",
            urls["tfa_login"],
            {"tfaKey": self._tfa_key, "tfaCode": code.strip()},
            extra_headers={"x-bbl-csrf-token": csrf, "Cookie": f"bbl_csrf_token={csrf}"},
        )
        if status == 400:
            if "Incorrect code" in body:
                raise CodeIncorrectError("Incorrect 2FA code")
            raise CloudError("2FA rejected")
        if status != 200:
            raise CloudError(f"2FA HTTP {status}")
        token = self._cookie_value("token") or _safe_json(body).get("accessToken")
        if not isinstance(token, str) or not token:
            raise CloudError("Missing token after 2FA")
        return self._finalize_token(token)

    def _cookie_value(self, name: str) -> str | None:
        for c in self._jar:
            if c.name == name and c.value:
                return c.value
        return None

    def _finalize_token(self, token: str) -> dict[str, Any]:
        self.token = token
        uname, exp = decode_jwt_info(token)
        self.expires_at = exp
        if not uname:
            uname = self._fetch_username_from_preference()
        self.username = uname or ""
        self.uid = self.username[2:] if self.username.startswith("u_") else self.username
        return {
            "region": self.region,
            "email": self.email,
            "uid": self.uid,
            "username": self.username,
            "token": self.token,
            "expires_at": self.expires_at,
        }

    def _fetch_username_from_preference(self) -> str | None:
        status, body, _ = self._request("GET", self._urls()["preference"])
        if status != 200:
            return None
        uid = _safe_json(body).get("uid")
        return f"u_{uid}" if uid else None

    def is_token_expired(self) -> bool:
        return bool(self.expires_at and time.time() >= self.expires_at - 60)

    def get_bound_devices(self) -> list[dict[str, Any]]:
        """Fetch printers bound to the account via /v1/iot-service/api/user/bind."""
        if not self.token:
            raise CloudAuthError("Not logged in")
        status, body, _ = self._request("GET", self._urls()["bind"])
        if status in (401, 403):
            if "cloudflare" in body.lower():
                raise CloudError("Blocked by Cloudflare (HTTP 403)")
            raise CloudAuthError(f"Token rejected (HTTP {status})")
        if status != 200:
            raise CloudError(f"Bind API HTTP {status}")
        data = _safe_json(body)
        devices = data.get("devices")
        if not isinstance(devices, list):
            return []
        out: list[dict[str, Any]] = []
        for d in devices:
            if not isinstance(d, dict) or not d.get("dev_id"):
                continue
            model_raw = str(d.get("dev_product_name") or d.get("dev_model_name") or "Bambu")
            out.append({
                "serial": str(d["dev_id"]).strip().upper(),
                "name": str(d.get("name") or d["dev_id"]).strip(),
                "model": map_model_code(model_raw),
                "access_code": str(d.get("dev_access_code") or "").strip(),
                "online_cloud": bool(d.get("online", False)),
                "source": "cloud",
            })
        return out


def _safe_json(text: str) -> dict[str, Any]:
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}
