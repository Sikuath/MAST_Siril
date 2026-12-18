import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image, ImageDraw

from core.mast import fetch_preview_image, resize_preview_image


def solid_jpeg(width, height):
    def segment(marker, data):
        return b"\xff" + bytes([marker]) + (len(data) + 2).to_bytes(2, "big") + data

    frame = (
        b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
        + b"\x01\x01\x11\x00"
    )
    huffman = b"\x01" + b"\x00" * 15 + b"\x00"
    blocks = ((width + 7) // 8) * ((height + 7) // 8)
    bits = blocks * 2
    data = b"\x00" * (bits // 8)
    if bits % 8:
        data += bytes([(1 << (8 - bits % 8)) - 1])
    return (
        b"\xff\xd8"
        + segment(0xDB, b"\x00" + b"\x01" * 64)
        + segment(0xC0, frame)
        + segment(0xC4, b"\x00" + huffman + b"\x10" + huffman)
        + segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + data + b"\xff\xd9"
    )


class PreviewFetchTests(unittest.TestCase):
    def test_preview_is_fetched_and_can_be_displayed(self):
        source = BytesIO()
        Image.new("RGB", (10, 10)).save(source, format="JPEG")
        image_data = source.getvalue()
        with patch("core.mast.urllib.request.urlopen", return_value=BytesIO(image_data)):
            fetched = fetch_preview_image("https://mast.stsci.edu/preview.jpg")
        self.assertEqual(fetched, image_data)
        with Image.open(BytesIO(resize_preview_image(fetched))) as image:
            self.assertEqual(image.size, (10, 10))

    def test_large_jpeg_is_reduced_before_decoding(self):
        data = solid_jpeg(15741, 19806)
        self.assertEqual(15741 * 19806, 311766246)
        with Image.open(BytesIO(resize_preview_image(data))) as image:
            self.assertEqual(image.size, (1628, 2048))

    def test_oversized_jpeg_and_png_remain_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "400 millions"):
            resize_preview_image(solid_jpeg(20001, 20000))

        source = BytesIO()
        Image.new("RGB", (20, 20)).save(source, format="PNG")
        with patch.object(Image, "MAX_IMAGE_PIXELS", 100):
            with self.assertRaisesRegex(RuntimeError, "Decompression bomb|decompression bomb"):
                resize_preview_image(source.getvalue())

    def test_large_progressive_jpeg_is_rejected(self):
        source = BytesIO()
        Image.new("RGB", (20, 20)).save(source, format="JPEG", progressive=True)
        with patch.object(Image, "MAX_IMAGE_PIXELS", 100):
            with self.assertRaisesRegex(RuntimeError, "progressif"):
                resize_preview_image(source.getvalue())

    def test_white_border_is_cropped_and_only_outer_background_becomes_transparent(self):
        source = BytesIO()
        original = Image.new("RGB", (200, 150), "white")
        draw = ImageDraw.Draw(original)
        draw.polygon([(150, 10), (190, 10), (190, 60)], fill="black")
        draw.point((182, 20), fill="white")
        original.save(source, format="PNG")

        with Image.open(BytesIO(resize_preview_image(source.getvalue()))) as preview:
            self.assertEqual(preview.size, (41, 51))
            self.assertEqual(preview.getpixel((0, 50))[3], 0)
            self.assertEqual(preview.getpixel((32, 10)), (255, 255, 255, 255))

    def test_nonwhite_and_all_white_images_keep_their_dimensions(self):
        for color in ("black", "white"):
            with self.subTest(color=color):
                source = BytesIO()
                Image.new("RGB", (20, 10), color).save(source, format="PNG")
                with Image.open(BytesIO(resize_preview_image(source.getvalue()))) as preview:
                    self.assertEqual(preview.size, (20, 10))

    def test_jpeg_background_is_cropped_despite_compression(self):
        source = BytesIO()
        original = Image.new("RGB", (300, 200), "white")
        ImageDraw.Draw(original).polygon([(200, 20), (270, 20), (270, 100)], fill="black")
        original.save(source, format="JPEG", quality=85)
        with Image.open(BytesIO(resize_preview_image(source.getvalue()))) as preview:
            self.assertLess(preview.width, 100)
            self.assertLess(preview.height, 110)
            self.assertEqual(preview.mode, "RGBA")


if __name__ == "__main__":
    unittest.main()
