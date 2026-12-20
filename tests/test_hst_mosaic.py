import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from streamlit.testing.v1 import AppTest

from telescope.HST.HST_Mosaic import create_mosaic, discover_images, edge_weights


def write_hst_image(path, extensions=1):
    primary = fits.Header(
        {
            "TARGNAME": "NGC 1234",
            "INSTRUME": "ACS",
            "DETECTOR": "WFC",
            "FILTER1": "F606W",
            "FILTER2": "CLEAR2L",
            "BUNIT": "ELECTRONS/S",
        }
    )
    wcs = WCS(naxis=2)
    wcs.wcs.crpix = [2, 2]
    wcs.wcs.crval = [10, 20]
    wcs.wcs.cdelt = [-0.0001, 0.0001]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    hdus = [fits.PrimaryHDU(header=primary)]
    for _ in range(extensions):
        hdus.append(
            fits.ImageHDU(
                data=np.ones((4, 4), dtype=np.float32),
                header=wcs.to_header(),
                name="SCI",
            )
        )
    fits.HDUList(hdus).writeto(path)


class HSTMosaicTests(unittest.TestCase):
    def test_edge_weights_use_valid_footprint_and_keep_zero_values(self):
        data = np.zeros((100, 100), dtype=np.float32)
        data[50, 50] = np.nan
        weights = edge_weights(data)

        self.assertAlmostEqual(weights[0, 20], 0.2)
        self.assertEqual(weights[20, 20], 1)
        self.assertEqual(weights[50, 50], 0)
        self.assertAlmostEqual(weights[50, 51], 0.2)

    def test_mosaic_downweights_edges_and_excludes_invalid_wht_pixels(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            primary = fits.Header(
                {
                    "TARGNAME": "TARGET",
                    "INSTRUME": "ACS",
                    "DETECTOR": "WFC",
                    "FILTER": "F606W",
                    "BUNIT": "ELECTRONS/S",
                }
            )
            input_wcs = WCS(naxis=2)
            input_wcs.wcs.crpix = [1, 1]
            input_wcs.wcs.crval = [10, 20]
            input_wcs.wcs.cdelt = [-0.0001, 0.0001]
            input_wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]

            for index, value in enumerate((10, 20)):
                wcs = input_wcs.deepcopy()
                wcs.wcs.crpix[0] -= index * 50
                data = np.full((100, 100), value, dtype=np.float32)
                hdus = [
                    fits.PrimaryHDU(header=primary),
                    fits.ImageHDU(data=data, header=wcs.to_header(), name="SCI"),
                ]
                if index == 0:
                    weights = np.ones_like(data)
                    weights[45:56, 70:81] = 0
                    hdus.append(fits.ImageHDU(data=weights, name="WHT"))
                fits.HDUList(hdus).writeto(source / f"image{index}_drz.fits")

            log = StringIO()
            with redirect_stdout(log):
                groups, ignored = discover_images(source)
                metadata, images = next(iter(groups.items()))
                self.assertTrue(create_mosaic(images, metadata, source))
            self.assertEqual(ignored, [])
            self.assertIn("sans carte WHT", log.getvalue())

            with fits.open(next(source.glob("*_mosaic.fits"))) as hdul:
                mosaic = hdul[0].data
                output_wcs = WCS(hdul[0].header)

                def value_at(x, y):
                    world = input_wcs.pixel_to_world(x, y)
                    out_x, out_y = output_wcs.world_to_pixel(world)
                    return mosaic[round(float(out_y)), round(float(out_x))]

                self.assertAlmostEqual(value_at(25, 50), 10, places=3)
                self.assertAlmostEqual(value_at(75, 50), 20, places=3)
                self.assertGreater(value_at(98, 50), 16)
                self.assertLess(value_at(98, 50), 20)

    def test_incompatible_weight_map_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_drz.fits"
            write_hst_image(path)
            with fits.open(path, mode="append") as hdul:
                hdul.append(fits.ImageHDU(data=np.ones((2, 2)), name="WHT"))
            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(Path(folder))
            self.assertFalse(groups)
            self.assertIn("WHT incompatible", ignored[0][1])

    def test_weight_maps_match_science_extension_versions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_drz.fits"
            write_hst_image(path, extensions=2)
            with fits.open(path, mode="update") as hdul:
                hdul[1].header["EXTVER"] = 1
                hdul[2].header["EXTVER"] = 2
                for version in (2, 1):
                    weights = np.ones((4, 4))
                    weights[version, 0] = 0
                    hdu = fits.ImageHDU(data=weights, name="WHT")
                    hdu.header["EXTVER"] = version
                    hdul.append(hdu)
            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(Path(folder))
            self.assertEqual(ignored, [])
            images = next(iter(groups.values()))
            self.assertTrue(np.isnan(images[0]["data"][1, 0]))
            self.assertTrue(np.isfinite(images[0]["data"][2, 0]))
            self.assertTrue(np.isnan(images[1]["data"][2, 0]))

    def test_science_extensions_are_grouped_without_mixing_product_types(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            write_hst_image(source / "first_flt.fits", extensions=2)
            write_hst_image(source / "second_flt.fits")
            write_hst_image(source / "combined_drc.fits")

            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(source)

            self.assertEqual(len(groups), 2)
            self.assertEqual(ignored, [])
            by_type = {metadata[0]: images for metadata, images in groups.items()}
            self.assertEqual(len(by_type["flt"]), 3)
            self.assertEqual(len(by_type["drc"]), 1)
            self.assertEqual(by_type["flt"][0]["metadata"]["filter"], "F606W")

            output = source / "output"
            output.mkdir()
            with redirect_stdout(StringIO()):
                for metadata, images in groups.items():
                    self.assertTrue(create_mosaic(images, metadata, output))

            mosaics = sorted(output.glob("*_mosaic.fits"))
            self.assertEqual(len(mosaics), 2)
            for mosaic in mosaics:
                with fits.open(mosaic) as hdul:
                    self.assertEqual(hdul[0].header["TELESCOP"], "HST")
                    self.assertEqual(hdul[0].header["PRODTYPE"], mosaic.name.split("_")[-2])
                    self.assertEqual(hdul[0].data.ndim, 2)

    def test_page_launches_hst_script_with_custom_output(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            (Path(source) / "image_FLC.FITS.GZ").touch()
            app.text_input[0].set_value(source)
            app.text_input[1].set_value(output)
            process = type(
                "Process",
                (),
                {
                    "pid": os.getpid(),
                    "stdout": StringIO(
                        "Recherche des images HST...\n"
                        "MOSAIC_PROGRESS:SCAN:1:1\n"
                        "MOSAIC_PROGRESS:CREATE:1:1\n"
                        "Mosaïque créée : test.fits\n"
                    ),
                    "wait": lambda self: 0,
                    "__enter__": lambda self: self,
                    "__exit__": lambda self, *args: None,
                },
            )()
            with patch("subprocess.Popen", return_value=process) as run:
                app.button[0].click().run()

            command = run.call_args.args[0]
            expected_script = (
                Path(__file__).resolve().parents[1]
                / "telescope"
                / "HST"
                / "HST_Mosaic.py"
            )
            self.assertEqual(command[1:3], ["-u", str(expected_script)])
            self.assertEqual(command[3], str(Path(source).resolve()))
            from core.siril import get_mosaic_temp_directory
            self.assertEqual(
                command[4:],
                ["--output", str(Path(output).resolve()), "--temp-dir", get_mosaic_temp_directory()],
            )
            self.assertTrue(
                any("Traitement des mosaïques terminé" in item.value for item in app.success)
            )
            self.assertTrue(any("Activité CPU — HST" in item.value for item in app.markdown))
            self.assertFalse(app.exception)


if __name__ == "__main__":
    unittest.main()
