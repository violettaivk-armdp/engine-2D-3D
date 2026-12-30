import unittest

from resources.core import ImageData


class ImageDataTests(unittest.TestCase):
    def test_rgb_payload_is_validated(self):
        image = ImageData(2, 1, bytes((255, 0, 0, 0, 255, 0)))
        self.assertEqual((image.width, image.height), (2, 1))
        self.assertEqual(image.pixel_format, "RGB")

    def test_rejects_invalid_payload_size(self):
        with self.assertRaises(ValueError):
            ImageData(2, 1, b"\\x00\\x00\\x00")

    def test_rejects_unsupported_pixel_format(self):
        with self.assertRaises(ValueError):
            ImageData(1, 1, b"\\x00\\x00\\x00", pixel_format="RGBA")


if __name__ == "__main__":
    unittest.main()
