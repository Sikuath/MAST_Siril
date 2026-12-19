import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from core.dictionary import instrument_score, is_imaging_product, product_type_score
from core.mast import download_product, prepare_science_image_product, product_quality_score


class JWSTRulesTests(unittest.TestCase):
    def setUp(self):
        self.observation = {
            "obs_collection": "JWST",
            "dataproduct_type": "IMAGE",
            "calib_level": 3,
            "instrument_name": "NIRCAM/NRCA1",
        }

    def test_jwst_products_are_filtered_and_scored_through_shared_pipeline(self):
        for filename, quality, preference in (
            ("jw_image_i2d.fits", 100, 100),
            ("jw_exposure_cal.fits", 70, 85),
        ):
            with self.subTest(filename=filename):
                product = prepare_science_image_product({
                    "productType": "SCIENCE",
                    "productFilename": filename,
                }, self.observation)
                self.assertIsNotNone(product)
                self.assertEqual(product_quality_score(product), quality)
                self.assertEqual(product_type_score("JWST", filename), preference)
        self.assertEqual(instrument_score("JWST", "NIRCAM/NRCA1"), 100)

        for filename, description in (
            ("jw_spectrum_i2d.fits", ""),
            ("jw_image_cal.fits", "grism exposure"),
            ("jw_image_rate.fits", ""),
        ):
            with self.subTest(filename=filename, description=description):
                self.assertIsNone(prepare_science_image_product({
                    "productType": "SCIENCE",
                    "productFilename": filename,
                    "description": description,
                }, self.observation))

    def test_other_missions_keep_their_own_rules(self):
        product = {
            "obs_collection": "HST",
            "dataproduct_type": "IMAGE",
            "productType": "SCIENCE",
            "productFilename": "hst_image_drc.fits",
        }
        self.assertTrue(is_imaging_product(product))
        self.assertEqual(product_quality_score(product), 100)
        self.assertEqual(product_type_score("HST", product["productFilename"]), 100)

    def test_hst_only_keeps_interesting_calibrated_images(self):
        observation = {
            "obs_collection": "HST",
            "dataproduct_type": "IMAGE",
            "calib_level": 2,
            "instrument_name": "ACS/WFC",
        }
        for filename in (
            "hst_observation_drc.fits",
            "hst_observation_drz.fits",
            "hst_observation_drw.fits",
            "hst_observation_flc.fits",
            "hst_observation_flt.fits",
            "hst_observation_drc.fits.gz",
        ):
            with self.subTest(filename=filename):
                prepared = prepare_science_image_product({
                    "productType": "SCIENCE",
                    "productFilename": filename,
                }, observation)
                self.assertIsNotNone(prepared)

        for filename in (
            "hst_observation_dark.fits",
            "hst_observation_bias.fits",
            "hst_observation_raw.fits",
            "hst_observation_c0f.fits",
            "hst_observation.fits",
        ):
            with self.subTest(filename=filename):
                prepared = prepare_science_image_product({
                    "productType": "SCIENCE",
                    "productFilename": filename,
                }, observation)
                self.assertIsNone(prepared)

    def test_hst_rules_preserve_filtering_and_scores(self):
        observation = {
            "obs_collection": "HST",
            "dataproduct_type": "IMAGE",
            "calib_level": 2,
            "instrument_name": "ACS/WFC",
        }
        for suffix, quality, preference in (
            ("_drc.fits", 100, 100),
            ("_drz.fits", 95, 95),
            ("_drw.fits", 90, 0),
            ("_flc.fits", 70, 85),
            ("_flt.fits", 65, 80),
            ("_drc.fits.gz", 50, 100),
        ):
            with self.subTest(suffix=suffix):
                filename = f"hst_observation{suffix}"
                product = prepare_science_image_product({
                    "productType": "SCIENCE", "productFilename": filename,
                }, observation)
                self.assertIsNotNone(product)
                self.assertEqual(product_quality_score(product), quality)
                self.assertEqual(product_type_score("HST", filename), preference)
        self.assertEqual(instrument_score("HST", "ACS/WFC"), 100)
        self.assertEqual(instrument_score("HST", "WFC3/IR"), 85)
        for changes in ({"productType": "CALIBRATION"}, {"description": "grism"}):
            product = {
                "productType": "SCIENCE",
                "productFilename": "hst_observation_drc.fits",
                **changes,
            }
            self.assertIsNone(prepare_science_image_product(product, observation))

    def test_shared_pipeline_delegates_hst_rules(self):
        product = {
            "obs_collection": "HST",
            "dataproduct_type": "IMAGE",
            "productType": "SCIENCE",
            "productFilename": "HST_image_DRC.FITS",
        }
        with patch("telescope.HST.download_HST.is_imaging_product", return_value=True) as imaging:
            with patch("telescope.HST.download_HST.product_quality_score", return_value=42) as quality:
                self.assertEqual(product_quality_score(product), 42)
        imaging.assert_called_once_with("hst_image_drc.fits")
        quality.assert_called_once_with("hst_image_drc.fits")

    def test_selected_jwst_file_uses_shared_verified_download(self):
        header = b"SIMPLE  =".ljust(80) + b"END".ljust(80)
        fits_data = header.ljust(2880, b" ")
        response = BytesIO(fits_data)
        response.headers = {"Content-Length": str(len(fits_data))}
        product = {
            "dataURI": "mast:JWST/product/jw_image_i2d.fits",
            "productFilename": "jw_image_i2d.fits",
            "size": len(fits_data),
        }
        with tempfile.TemporaryDirectory() as folder:
            with patch("core.mast.urllib.request.urlopen", return_value=response):
                status, path = download_product(product, Path(folder))
            self.assertEqual(status, "Téléchargé")
            self.assertEqual(path.read_bytes(), fits_data)
            with patch("core.mast.urllib.request.urlopen") as urlopen:
                status, existing_path = download_product(product, Path(folder))
            self.assertEqual(status, "Déjà présent")
            self.assertEqual(existing_path, path)
            urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
