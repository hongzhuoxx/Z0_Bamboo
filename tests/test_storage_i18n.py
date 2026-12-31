import os
import stat
import tempfile
import unittest

from bamboo import i18n, storage


class TestStorageAndI18n(unittest.TestCase):
    def test_secrets_0600_and_redaction(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get("Z0BAMBOO_DATA_DIR")
            os.environ["Z0BAMBOO_DATA_DIR"] = td
            try:
                storage.upsert_printer({
                    "serial": "01P00X0001",
                    "name": "My P2S",
                    "ip": "192.168.2.50",
                    "access_code": "87654321",
                    "model": "P2S",
                })
                storage.save_cloud_session("china", "a@b.c", "123", "u_123", "tok_secret_value", 9999999999)
                st_mode = stat.S_IMODE(os.stat(storage.secrets_path()).st_mode)
                self.assertEqual(st_mode, 0o600)

                # Public printers.json must not contain access_code
                raw_pub = storage.printers_path().read_text(encoding="utf-8")
                self.assertNotIn("87654321", raw_pub)

                # Redaction masks secrets
                red = storage.redact_text("connect rtsps://bblp:87654321@192.168.2.50 token=tok_secret_value",
                                          ["87654321", "tok_secret_value"])
                self.assertNotIn("87654321", red)
                self.assertNotIn("tok_secret_value", red)
            finally:
                if old is None:
                    os.environ.pop("Z0BAMBOO_DATA_DIR", None)
                else:
                    os.environ["Z0BAMBOO_DATA_DIR"] = old

    def test_i18n_parity(self):
        zh_keys = set(i18n.STRINGS["zh"].keys())
        en_keys = set(i18n.STRINGS["en"].keys())
        self.assertEqual(zh_keys, en_keys)
        for k in zh_keys:
            self.assertTrue(i18n.STRINGS["zh"][k])
            self.assertTrue(i18n.STRINGS["en"][k])


if __name__ == "__main__":
    unittest.main()
