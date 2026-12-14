import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from core.mast import fetch_preview_image, resize_preview_image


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


if __name__ == "__main__":
    unittest.main()
