import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from telescope.ROMAN.ROMAN_Mosaic import create_mosaic, discover_images, load_roman_image


def write_roman_fits(path, x_offset=0, telescope="ROMAN"):
    wcs = WCS(naxis=2)
    wcs.wcs.crpix = [2 - x_offset, 2]
    wcs.wcs.crval = [10, 20]
    wcs.wcs.cdelt = [-0.0001, 0.0001]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    header = wcs.to_header()
    header.update(
        {
            "ROMCONV": True,
            "TELESCOP": telescope,
            "OBJECT": "NGC 1234",
            "INSTRUME": "WFI",
            "DETECTOR": "WFI01",
            "FILTER": "F062",
            "BUNIT": "MJy/sr",
            "GWERRPX": 0.01,
        }
    )
    fits.PrimaryHDU(
        data=np.full((4, 4), 10 + x_offset, dtype=np.float32), header=header
    ).writeto(path)


class RomanMosaicTests(unittest.TestCase):
    def test_only_converted_roman_fits_are_accepted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_cal.fits"
            write_roman_fits(path, telescope="JWST")
            image, error = load_roman_image(path)
            self.assertIsNone(image)
            self.assertIn("Télescope Roman absent", error)

            path = Path(folder) / "other_cal.fits"
            fits.PrimaryHDU(data=np.ones((4, 4))).writeto(path)
            image, error = load_roman_image(path)
            self.assertIsNone(image)
            self.assertIn("non identifié", error)

    def test_cal_and_coadd_products_are_grouped_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            write_roman_fits(source / "image_cal.fits")
            write_roman_fits(source / "image_coadd.fits")
            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(source)
            self.assertEqual(ignored, [])
            self.assertEqual({key[0] for key in groups}, {"cal", "coadd"})

    def test_builds_mosaic_and_footprint_from_roman_images(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            write_roman_fits(source / "first_cal.fits")
            write_roman_fits(source / "second_cal.fits", x_offset=2)
            output = source / "output"
            output.mkdir()

            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(source)
                self.assertEqual(ignored, [])
                self.assertEqual(len(groups), 1)
                metadata, images = next(iter(groups.items()))
                self.assertTrue(create_mosaic(images, metadata, output))

            mosaics = list(output.glob("*_mosaic.fits"))
            footprints = list(output.glob("*_mosaic_footprint.fits"))
            self.assertEqual(len(mosaics), 1)
            self.assertEqual(len(footprints), 1)
            with fits.open(mosaics[0]) as hdul:
                self.assertEqual(hdul[0].header["TELESCOP"], "ROMAN")
                self.assertEqual(hdul[0].header["PRODTYPE"], "cal")
                self.assertEqual(hdul[0].header["NCOMBINE"], 2)
                self.assertEqual(hdul[0].data.ndim, 2)
            with fits.open(footprints[0]) as hdul:
                self.assertEqual(hdul[0].header["BUNIT"], "1")
                self.assertGreater(np.nanmax(hdul[0].data), 0)


if __name__ == "__main__":
    unittest.main()
