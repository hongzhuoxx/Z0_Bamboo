import unittest

from PIL import Image

from bamboo.logo import draw_bamboo_emblem, make_app_icon


class TestLogo(unittest.TestCase):
    def test_icon_sizes_and_centered_artwork(self):
        for size in (256, 90):
            icon = make_app_icon(size)
            self.assertEqual(icon.size, (size, size))
            self.assertEqual(icon.mode, "RGBA")
            self.assertEqual(icon.getpixel((0, 0))[3], 0)

    def test_home_emblem_animates(self):
        frames = []
        for phase in (0.0, 0.25):
            im = Image.new("RGB", (76, 76), (22, 28, 44))
            draw_bamboo_emblem(im, 38, 38, 76, phase=phase)
            frames.append(im)
        self.assertNotEqual(frames[0].tobytes(), frames[1].tobytes())
        self.assertEqual(frames[0].getpixel((0, 0)), (22, 28, 44))


if __name__ == "__main__":
    unittest.main()
