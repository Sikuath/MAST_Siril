import threading
from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

from core.mast import (
    MISSIONS,
    MastRequestCancellation,
    MastRequestCancelled,
    IMAGE_PRODUCTS,
    is_preview_product,
    is_science_image_observation,
    is_science_image_product,
    mast_request,
    observation_instrument_score,
    prepare_science_image_product,
    product_quality_score,
    preview_product_priority,
    product_preference_score,
    product_preview_url,
    resize_preview_image,
)


class MastProductTests(unittest.TestCase):
    def test_dictionary_scores_file_types_and_instruments(self):
        self.assertEqual(len(MISSIONS), len(set(MISSIONS)))
        combined_image = {
            "_mission": "HST",
            "productFilename": "hst_123_drc.fits",
        }
        calibrated_exposure = {
            "_mission": "Hubble",
            "productFilename": "hst_123_flc.fits",
        }
        self.assertGreater(
            product_preference_score(combined_image),
            product_preference_score(calibrated_exposure),
        )
        self.assertEqual(product_preference_score({
            "_mission": "JWST",
            "productFilename": "jwst_product_uncategorized.fits",
        }), 0)
        self.assertEqual(IMAGE_PRODUCTS["JWST"][0], "_i2d.fits")
        self.assertGreater(
            observation_instrument_score({
                "obs_collection": "HST",
                "instrument_name": "WFC3/UVIS",
            }),
            observation_instrument_score({
                "obs_collection": "HST",
                "instrument_name": "WFC3/IR",
            }),
        )
        self.assertGreater(
            observation_instrument_score({
                "obs_collection": "TESS",
                "instrument_name": "Photometer CCD2",
            }),
            0,
        )

    def test_science_observation_requires_image_and_calibration_level_2_or_3(self):
        self.assertTrue(is_science_image_observation({
            "dataproduct_type": "image",
            "calib_level": "2.0",
        }))
        self.assertTrue(is_science_image_observation({
            "dataproduct_type": "IMAGE",
            "calib_level": 3,
        }))
        for observation in (
            {"dataproduct_type": "SPECTRUM", "calib_level": 2},
            {"dataproduct_type": "IMAGE", "calib_level": 1},
            {"dataproduct_type": "IMAGE", "calib_level": 2.5},
            {"dataproduct_type": "IMAGE"},
        ):
            with self.subTest(observation=observation):
                self.assertFalse(is_science_image_observation(observation))

    def test_science_products_exclude_previews_and_non_fits(self):
        self.assertTrue(is_science_image_product({
            "productType": "SCIENCE",
            "productFilename": "observation.fits.gz",
        }))
        self.assertFalse(is_science_image_product({
            "productType": "PREVIEW",
            "productFilename": "observation.jpg",
        }))
        self.assertFalse(is_science_image_product({
            "productType": "SCIENCE",
            "productFilename": "observation.jpg",
        }))
        self.assertFalse(is_science_image_product({
            "productType": "SCIENCE",
            "productFilename": "observation.fit",
        }))

    def test_photo_product_pipeline_filters_and_scores_products(self):
        observation = {
            "obs_collection": "JWST",
            "dataproduct_type": "IMAGE",
            "calib_level": 3,
            "instrument_name": "NIRCAM",
        }
        mosaic = prepare_science_image_product({
            "productType": "SCIENCE",
            "productFilename": "jwst_nircam_f090w_i2d.fits",
        }, observation)
        spectrum = prepare_science_image_product({
            "productType": "SCIENCE",
            "productFilename": "jwst_nircam_x1d.fits",
        }, observation)

        self.assertIsNotNone(mosaic)
        self.assertEqual(mosaic["obs_collection"], "JWST")
        self.assertEqual(product_quality_score(mosaic), 100)
        self.assertIsNone(spectrum)

    def test_preview_products_are_ranked_and_use_mast_download_uri(self):
        preview = {
            "productType": "PREVIEW",
            "productFilename": "observation.jpg",
            "dataURI": "mast:JWST/product/observation.jpg",
        }
        thumbnail = {
            "productType": "THUMBNAIL",
            "productFilename": "observation.png",
        }
        self.assertTrue(is_preview_product(preview))
        self.assertLess(
            preview_product_priority(preview),
            preview_product_priority(thumbnail),
        )
        self.assertEqual(
            product_preview_url(preview),
            "https://mast.stsci.edu/api/v0.1/Download/file"
            "?uri=mast%3AJWST%2Fproduct%2Fobservation.jpg",
        )
        self.assertEqual(product_preview_url({
            **preview,
            "dataURI": "mast://unexpected/product/observation.jpg",
        }), "")

    def test_preview_image_is_resized_for_streamlit_display(self):
        source = BytesIO()
        Image.new("RGB", (2500, 1500)).save(source, format="JPEG")

        resized = resize_preview_image(source.getvalue())

        with Image.open(BytesIO(resized)) as image:
            self.assertEqual(image.size, (2048, 1229))

    def test_cancelling_mast_request_closes_active_response(self):
        response_reading = threading.Event()
        response_closed = threading.Event()

        class BlockingResponse:
            headers = {"Content-Type": "application/json"}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

            def read(self):
                response_reading.set()
                response_closed.wait(timeout=2)
                raise OSError("response closed")

            def close(self):
                response_closed.set()

        cancellation = MastRequestCancellation()
        errors = []

        def request():
            try:
                mast_request("Mast.Caom.Cone", {}, cancellation=cancellation)
            except Exception as exc:
                errors.append(exc)

        with patch("core.mast.urllib.request.urlopen", return_value=BlockingResponse()):
            worker = threading.Thread(target=request)
            worker.start()
            self.assertTrue(response_reading.wait(timeout=2))
            cancellation.cancel()
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], MastRequestCancelled)


if __name__ == "__main__":
    unittest.main()
