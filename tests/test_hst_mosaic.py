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

from telescope.HST.HST_Mosaic import create_mosaic, discover_images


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
            self.assertEqual(command[4:], ["--output", str(Path(output).resolve())])
            self.assertTrue(
                any("Traitement des mosaïques terminé" in item.value for item in app.success)
            )
            self.assertTrue(any("Activité CPU — HST" in item.value for item in app.markdown))
            self.assertFalse(app.exception)


if __name__ == "__main__":
    unittest.main()
