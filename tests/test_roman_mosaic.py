import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from telescope.ROMAN.ROMAN_Mosaic import create_mosaic, discover_images, load_roman_image


def write_roman_fits(
    path, x_offset=0, telescope="ROMAN", detector="WFI01", filter_name="F062",
    target="NGC 1234", unit="MJy/sr",
):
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
            "INSTRUME": "WFI",
            "DETECTOR": detector,
            "FILTER": filter_name,
            "BUNIT": unit,
            "GWERRPX": 0.01,
        }
    )
    if target is not None:
        header["OBJECT"] = target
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
                self.assertEqual(hdul[0].header["BUNIT"], "MJy/sr")
                self.assertTrue(np.isclose(hdul[0].data, 10, atol=0.01).any())
                self.assertTrue(np.isclose(hdul[0].data, 12, atol=0.01).any())
                self.assertEqual(hdul[0].data.ndim, 2)
            with fits.open(footprints[0]) as hdul:
                self.assertEqual(hdul[0].header["BUNIT"], "1")
                self.assertGreater(np.nanmax(hdul[0].data), 0)

    def test_combines_roman_detectors_and_visits_per_filter(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for filter_name in ("F062", "F158", "F184"):
                for index, detector in enumerate(("WFI01", "WFI02", "WFI10", "WFI11")):
                    directory = source / "NGC_300" / "ROMAN" / str(100 + index)
                    directory.mkdir(parents=True, exist_ok=True)
                    write_roman_fits(
                        directory / f"r{index:04d}_{filter_name}_cal.fits",
                        x_offset=index * 3, detector=detector, filter_name=filter_name,
                        target=None,
                    )
            output = source / "output"
            output.mkdir()
            log = StringIO()
            with redirect_stdout(log):
                groups, ignored = discover_images(source)
                self.assertEqual(ignored, [])
                self.assertEqual(len(groups), 3)
                for metadata, images in groups.items():
                    self.assertEqual(len(images), 4)
                    self.assertTrue(create_mosaic(images, metadata, output))
            mosaics = list(output.glob("*_mosaic.fits"))
            self.assertEqual(len(mosaics), 3)
            for path in mosaics:
                with fits.open(path) as hdul:
                    header, data = hdul[0].header, hdul[0].data
                    self.assertEqual(header["OBJECT"], "NGC_300")
                    self.assertIn(header["FILTER"], {"F062", "F158", "F184"})
                    self.assertEqual(header["DETECTOR"], "MULTIPLE")
                    self.assertEqual(header["NCOMBINE"], 4)
                    self.assertGreater(data.shape[1], 10)
                    for value in (10, 13, 16, 19):
                        self.assertTrue(np.isclose(data, value, atol=0.01).any())

    def test_targets_and_units_remain_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for target, unit in (("NGC_300", "DN/s"), ("NGC_300", "MJy/sr"), ("M_31", "DN/s")):
                directory = source / target / "ROMAN" / unit.replace("/", "_")
                directory.mkdir(parents=True)
                write_roman_fits(directory / "image_cal.fits", target=None, unit=unit)
            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(source)
            self.assertEqual(ignored, [])
            self.assertEqual(len(groups), 3)


if __name__ == "__main__":
    unittest.main()
