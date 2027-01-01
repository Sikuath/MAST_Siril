import tempfile
import unittest
import urllib.request
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from core.dictionary import product_quality_score, product_type_score
from core.mast import (
    _RomanDownloadRedirectHandler,
    _open_product,
    download_product,
    prepare_science_image_product,
    roman_primary_product,
)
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
            with patch("core.mast._open_product", return_value=response):
                status, path = download_product(product, Path(folder))
            self.assertEqual(status, "Téléchargé")
            self.assertEqual(path.read_bytes(), content)
            with patch("core.mast.remote_product_size", return_value=len(content)):
                status, _ = download_product(product, Path(folder))
            self.assertEqual(status, "Déjà présent")
            path.write_bytes(b"not an ASDF file")
            with patch("core.mast.remote_product_size", return_value=len(content)):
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
            with patch("core.mast._open_product", return_value=response):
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
            with patch("core.mast._open_product", return_value=response):
                status, _ = download_product(product, Path(folder))
            self.assertEqual(status, "Déjà présent")
            response = BytesIO(b"#")
            response.status = 206
            response.headers = {"Content-Range": f"bytes 0-0/{len(content) + 10}"}
            with patch("core.mast._open_product", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "Taille incomplète"):
                    download_product(product, Path(folder))
            self.assertTrue(path.exists())

    def test_asdf_truncated_against_response_size_is_rejected(self):
        content = b"#ASDF 1.0.0\n#ASDF_STANDARD 1.5.0\n"
        product = {
            "dataURI": "mast:ROMAN/product/r_cal.asdf",
            "productFilename": "r_cal.asdf",
        }
        def truncated_response(request, timeout):
            offset = len(content) if request.get_header("Range") else 0
            result = BytesIO(b"" if offset else content)
            result.status = 206 if offset else 200
            result.headers = {"Content-Length": str(len(content) + 10 - offset)}
            if offset:
                result.headers["Content-Range"] = (
                    f"bytes {offset}-{len(content) + 9}/{len(content) + 10}"
                )
            return result
        with tempfile.TemporaryDirectory() as folder:
            with patch("core.mast._open_product", side_effect=truncated_response):
                with self.assertRaisesRegex(RuntimeError, "Téléchargement interrompu"):
                    download_product(product, Path(folder))
            self.assertEqual((Path(folder) / "r_cal.asdf.part").read_bytes(), content)

    def test_s3_redirect_omits_default_port_but_preserves_range(self):
        request = urllib.request.Request(
            "https://mast.stsci.edu/api/v0.1/Download/file",
            headers={"Range": "bytes=123-"},
        )
        handler = _RomanDownloadRedirectHandler()
        signed_url = "https://roman.s3.us-east-1.amazonaws.com:443/file?signature=value"
        redirected = handler.redirect_request(request, None, 302, "", {}, signed_url)
        self.assertEqual(redirected.get_header("Host"), "roman.s3.us-east-1.amazonaws.com")
        self.assertEqual(redirected.get_header("Range"), "bytes=123-")
        self.assertEqual(redirected.full_url, signed_url)

        for url in (
            "https://roman.s3.us-east-1.amazonaws.com:8443/file",
            "https://other.example.com:443/file",
            "https://roman.s3.us-east-1.amazonaws.com/file",
        ):
            with self.subTest(url=url):
                redirected = handler.redirect_request(request, None, 302, "", {}, url)
                self.assertIsNone(redirected.get_header("Host"))

    def test_redirect_handler_is_used_only_for_roman_products(self):
        request = urllib.request.Request("https://mast.stsci.edu/file")
        with (
            patch("core.mast.urllib.request.build_opener") as build_opener,
            patch("core.mast.urllib.request.urlopen") as urlopen,
        ):
            _open_product(request, "mast:ROMAN/product/r_cal.asdf")
            self.assertIsInstance(build_opener.call_args.args[0], _RomanDownloadRedirectHandler)
            build_opener.return_value.open.assert_called_once_with(request, timeout=300)
            urlopen.assert_not_called()
            _open_product(request, "mast:JWST/product/image.fits")
            urlopen.assert_called_once_with(request, timeout=300)


if __name__ == "__main__":
    unittest.main()
