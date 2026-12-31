import base64
import io
import json
import unittest
import urllib.error
import urllib.request

from bamboo import cloud


def _make_jwt(payload: dict) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256"}').decode().rstrip("=")
    bdy = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{bdy}.sig"


class _FakeResp:
    def __init__(self, status: int, body: str, headers: dict | None = None):
        self.status = status
        self._body = body.encode("utf-8")
        self.headers = headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _MockOpener:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def open(self, req, timeout=12.0):
        body = req.data.decode("utf-8") if req.data else ""
        self.calls.append((req.get_method(), req.full_url, body, dict(req.header_items())))
        status, resp_body, headers = self.handler(req.get_method(), req.full_url, body)
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "err", headers or {}, io.BytesIO(resp_body.encode()))
        return _FakeResp(status, resp_body, headers)


class TestCloudClient(unittest.TestCase):
    def test_china_direct_login_and_bind(self):
        tok = _make_jwt({"username": "u_987654", "exp": 4000000000})

        def handler(method, url, body):
            if url.endswith("/user/login"):
                self.assertIn("api.bambulab.cn", url)
                return 200, json.dumps({"accessToken": tok}), {}
            if url.endswith("/user/bind"):
                return 200, json.dumps({
                    "devices": [{
                        "dev_id": "01P00X123456789",
                        "name": "My P2S",
                        "dev_product_name": "Bambu Lab P2S",
                        "dev_access_code": "12345678",
                        "online": True,
                    }]
                }), {}
            return 404, "{}", {}

        op = _MockOpener(handler)
        c = cloud.BambuCloudClient(region="china", opener=op)
        sess = c.login("user@example.com", "secret")
        self.assertEqual(sess["username"], "u_987654")
        self.assertEqual(sess["uid"], "987654")
        self.assertEqual(cloud.mqtt_host_for_region("china"), "cn.mqtt.bambulab.com")
        devs = c.get_bound_devices()
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]["model"], "P2S")
        self.assertEqual(devs[0]["access_code"], "12345678")

    def test_global_verify_code_flow(self):
        tok = _make_jwt({"username": "u_111", "exp": 4000000000})

        def handler(method, url, body):
            self.assertIn("bambulab.com", url)
            d = json.loads(body) if body else {}
            if "password" in d:
                return 200, json.dumps({"loginType": "verifyCode"}), {}
            if d.get("code") == "000000":
                return 400, json.dumps({"code": 2}), {}
            if d.get("code") == "654321":
                return 200, json.dumps({"accessToken": tok}), {}
            return 400, "{}", {}

        op = _MockOpener(handler)
        c = cloud.BambuCloudClient(region="global", opener=op)
        with self.assertRaises(cloud.CodeRequiredError):
            c.login("g@example.com", "pw")
        with self.assertRaises(cloud.CodeIncorrectError):
            c.login_with_verification_code("000000")
        sess = c.login_with_verification_code("654321")
        self.assertEqual(sess["username"], "u_111")

    def test_token_expiry_raises_cloud_auth_error(self):
        def handler(method, url, body):
            return 401, '{"message":"unauthorized"}', {}

        c = cloud.BambuCloudClient(region="china", token="expired", opener=_MockOpener(handler))
        with self.assertRaises(cloud.CloudAuthError):
            c.get_bound_devices()


if __name__ == "__main__":
    unittest.main()
