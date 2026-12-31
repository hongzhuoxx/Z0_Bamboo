import os
import tempfile
import time
import unittest

from bamboo.ui import BambooApp, render_demo_screenshots


class TestUIRender(unittest.TestCase):
    def test_render_all_demo_screenshots(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get("Z0BAMBOO_DATA_DIR")
            os.environ["Z0BAMBOO_DATA_DIR"] = td
            try:
                files = render_demo_screenshots(td)
                self.assertGreaterEqual(len(files), 8)
                for f in files:
                    self.assertTrue(os.path.exists(f))
            finally:
                if old is None:
                    os.environ.pop("Z0BAMBOO_DATA_DIR", None)
                else:
                    os.environ["Z0BAMBOO_DATA_DIR"] = old

    def test_first_launch_picker_and_flash(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get("Z0BAMBOO_DATA_DIR")
            os.environ["Z0BAMBOO_DATA_DIR"] = td
            try:
                app = BambooApp(preview=True)
                self.assertEqual(app.page, "lang_picker")
                app.handle_event(("KEY", "RIGHT"))
                app.handle_event(("KEY", "ENTER"))
                self.assertEqual(app.lang, "en")
                self.assertEqual(app.page, "menu")
                app.flash_alert = {"kind": "finished", "printer_name": "Studio P2S", "code": ""}
                app.flash_until = time.monotonic() + 5.0
                im = app.render(phase=0.2)
                self.assertEqual(im.size, (320, 170))
            finally:
                if old is None:
                    os.environ.pop("Z0BAMBOO_DATA_DIR", None)
                else:
                    os.environ["Z0BAMBOO_DATA_DIR"] = old


if __name__ == "__main__":
    unittest.main()
