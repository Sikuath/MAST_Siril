import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from core.dictionary import product_quality_score, product_type_score
from core.mast import download_product, prepare_science_image_product, roman_primary_product
from telescope.ROMAN import download_ROMAN


class RomanRulesTests(unittest.TestCase):
    def setUp(self):
        self.observation = {
            "obs_collection": "Roman",
            "dataproduct_type": "IMAGE",
            "calib_level": 2,
            "instrument_name": "WFI",
            "intentType": "science",
            "filters": "F213",
        }

    def test_selects_calibrated_images_and_excludes_other_products(self):
        for filename in (
            "r0100801001001001001_0001_wfi01_f213_cal.asdf",
            "r01008_p_v01001001001001_082m68x58y32_f213_coadd.asdf",
        ):
            with self.subTest(filename=filename):
                prepared = prepare_science_image_product({
                    "productType": "SCIENCE", "productFilename": filename,
                }, self.observation)
                self.assertIsNotNone(prepared)
                self.assertGreater(product_type_score("Roman", filename), 0)

        for filename in (
            "r_wfi_f213_uncal.asdf", "r_wfi_f213_segm.asdf",
            "r_wfi_f213_wcs.asdf", "r_wfi_f213_cat.parquet",
            "r_wfi_prism_cal.asdf", "r_wfi_grism_cal.asdf",
        ):
            with self.subTest(filename=filename):
                self.assertIsNone(prepare_science_image_product({
                    "productType": "SCIENCE", "productFilename": filename,
                }, self.observation))
        for changes in (
            {"productType": "AUXILIARY"},
            {"calib_level": 1},
            {"filters": "PRISM"},
            {"obs_collection": "JWST"},
        ):
            product = {
                "productType": "SCIENCE",
                "productFilename": "r_wfi_f213_cal.asdf",
                **changes,
            }
            self.assertIsNone(prepare_science_image_product(product, self.observation))

    def test_downloads_and_reuses_asdf_with_signature_and_size_checks(self):
        content = b"#ASDF 1.0.0\n#ASDF_STANDARD 1.5.0\n%YAML 1.1\n"
        product = {
            "dataURI": "mast:ROMAN/product/r_wfi_f213_cal.asdf",
            "productFilename": "r_wfi_f213_cal.asdf",
            "size": len(content),
        }
        response = BytesIO(content)
        response.headers = {"Content-Length": str(len(content))}
        with tempfile.TemporaryDirectory() as folder:
            with patch("core.mast.urllib.request.urlopen", return_value=response):
                status, path = download_product(product, Path(folder))
            self.assertEqual(status, "Téléchargé")
            self.assertEqual(path.read_bytes(), content)
            with patch("core.mast.urllib.request.urlopen") as urlopen:
                status, _ = download_product(product, Path(folder))
            self.assertEqual(status, "Déjà présent")
            urlopen.assert_not_called()
            path.write_bytes(b"not an ASDF file")
            with self.assertRaisesRegex(RuntimeError, "invalide et a été conservé"):
                download_product(product, Path(folder))
            self.assertTrue(path.exists())

    def test_download_rejects_invalid_asdf_and_removes_partial(self):
        content = b"invalid"
        product = {
            "dataURI": "mast:ROMAN/product/r_cal.asdf",
            "productFilename": "r_cal.asdf",
            "size": len(content),
        }
        response = BytesIO(content)
        response.headers = {"Content-Length": str(len(content))}
        with tempfile.TemporaryDirectory() as folder:
            with patch("core.mast.urllib.request.urlopen", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "signature ASDF"):
                    download_product(product, Path(folder))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_primary_image_uses_validated_roman_observation_uri(self):
        observation = {
            **self.observation,
            "dataURL": "mast:ROMAN/product/r01089_p_v03038001001001_014m38x54y49_f158_coadd.asdf",
        }
        product = roman_primary_product(observation)
        self.assertEqual(product["dataURI"], observation["dataURL"])
        self.assertIsNone(roman_primary_product({**observation, "intentType": "calibration"}))
        for uri in (
            "https://example.org/r_cal.asdf", "mast:JWST/product/r_cal.asdf",
            "mast:ROMAN/product/r_uncal.asdf", "mast:ROMAN/product/../r_cal.asdf",
        ):
            with self.subTest(uri=uri):
                self.assertIsNone(roman_primary_product({**observation, "dataURL": uri}))

    def test_shared_pipeline_delegates_roman_rules(self):
        observation = {
            **self.observation,
            "dataURL": "mast:ROMAN/product/r_wfi_f213_cal.asdf",
        }
        with (
            patch.object(download_ROMAN, "primary_product", wraps=download_ROMAN.primary_product) as primary,
            patch.object(download_ROMAN, "is_imaging_product", wraps=download_ROMAN.is_imaging_product) as imaging,
            patch.object(download_ROMAN, "product_quality_score", wraps=download_ROMAN.product_quality_score) as quality,
        ):
            product = roman_primary_product(observation)
            self.assertEqual(product_quality_score(product), 70)
        primary.assert_called_once_with(observation)
        imaging.assert_called_with("r_wfi_f213_cal.asdf", "IMAGE", "F213")
        quality.assert_called_once_with("r_wfi_f213_cal.asdf")

    def test_existing_asdf_without_metadata_size_checks_remote_size(self):
        content = b"#ASDF 1.0.0\n#ASDF_STANDARD 1.5.0\n"
        product = {
            "dataURI": "mast:ROMAN/product/r_cal.asdf",
            "productFilename": "r_cal.asdf",
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "r_cal.asdf"
            path.write_bytes(content)
            response = BytesIO(b"#")
            response.status = 206
            response.headers = {"Content-Range": f"bytes 0-0/{len(content)}"}
            with patch("core.mast.urllib.request.urlopen", return_value=response):
                status, _ = download_product(product, Path(folder))
            self.assertEqual(status, "Déjà présent")
            response = BytesIO(b"#")
            response.status = 206
            response.headers = {"Content-Range": f"bytes 0-0/{len(content) + 10}"}
            with patch("core.mast.urllib.request.urlopen", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "Taille incomplète"):
                    download_product(product, Path(folder))
            self.assertTrue(path.exists())

    def test_asdf_without_metadata_size_checks_download_against_remote_size(self):
        content = b"#ASDF 1.0.0\n#ASDF_STANDARD 1.5.0\n"
        product = {
            "dataURI": "mast:ROMAN/product/r_cal.asdf",
            "productFilename": "r_cal.asdf",
        }
        size_response = BytesIO(b"#")
        size_response.status = 206
        size_response.headers = {"Content-Range": f"bytes 0-0/{len(content) + 10}"}
        download_response = BytesIO(content)
        download_response.headers = {"Content-Length": str(len(content))}
        with tempfile.TemporaryDirectory() as folder:
            with patch(
                "core.mast.urllib.request.urlopen",
                side_effect=[size_response, download_response],
            ):
                with self.assertRaisesRegex(RuntimeError, "Taille incomplète"):
                    download_product(product, Path(folder))
            self.assertEqual(list(Path(folder).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
