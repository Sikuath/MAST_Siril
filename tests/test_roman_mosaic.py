import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from core.lrvb import load_mosaic
from core.mosaic_memory import MosaicScratch
from telescope.ROMAN import ROMAN_Mosaic
from telescope.ROMAN.ROMAN_Mosaic import (
    create_mosaic, discover_images, load_roman_image, output_grid, reproject_valid_mean,
)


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
    def test_reduction_sizes_and_borders(self):
        wcs = WCS(naxis=2)
        wcs.wcs.crpix = [61, 51]
        wcs.wcs.crval = [10, 20]
        wcs.wcs.cdelt = [-0.0001, 0.0001]
        wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
        data = np.full((120, 140), np.nan, dtype=np.float32)
        data[10:110, 10:130] = 4
        image = {"data": data, "wcs": wcs, "filename": Path("test.fits")}
        native_wcs, native = output_grid([image], 1)
        for reduction in (1.5, 2, 3):
            with self.subTest(reduction=reduction):
                reduced_wcs, shape = output_grid([image], reduction)
                self.assertAlmostEqual(
                    abs(reduced_wcs.wcs.cdelt[0] / native_wcs.wcs.cdelt[0]), reduction
                )
                self.assertAlmostEqual(
                    np.prod(shape) / np.prod(native), 1 / reduction**2, delta=0.025
                )
                x, y = reduced_wcs.world_to_pixel(wcs.pixel_to_world(
                    np.array([9.5, 129.5, 129.5, 9.5]),
                    np.array([9.5, 9.5, 109.5, 109.5]),
                ))
                self.assertTrue(np.all((x >= -0.51) & (x <= shape[1] - 0.49)))
                self.assertTrue(np.all((y >= -0.51) & (y <= shape[0] - 0.49)))
        self.assertLess(native[0], data.shape[0])
        self.assertLess(native[1], data.shape[1])

    def test_surface_average_ignores_invalid_pixels(self):
        wcs = WCS(naxis=2)
        wcs.wcs.crpix = [1, 1]
        wcs.wcs.crval = [10, 20]
        wcs.wcs.cdelt = [-0.001, 0.001]
        wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
        target = wcs.deepcopy()
        target.wcs.crpix = [0.75, 0.75]
        target.wcs.cdelt *= 2
        data = np.array([[1, 2], [3, np.nan]], dtype=np.float32)
        with tempfile.TemporaryDirectory() as folder, MosaicScratch(folder) as scratch:
            array, footprint = reproject_valid_mean(scratch)(
                (data, wcs), target, shape_out=(1, 1),
            )
            self.assertAlmostEqual(array[0, 0], 2, places=4)
            self.assertAlmostEqual(footprint[0, 0], 0.75, places=4)

    def test_common_grid_and_lossless_compression(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for index, name in enumerate(("F062", "F158", "F184")):
                write_roman_fits(
                    source / f"{name}_{'coadd' if index == 2 else 'cal'}.fits",
                    x_offset=index * 2, filter_name=name,
                )
            with fits.open(source / "F062_cal.fits", mode="update") as hdul:
                hdul[0].data[:] = np.random.default_rng(42).normal(size=(4, 4))
                hdul[0].data[0, 0] = np.nan
            originals = {path: path.read_bytes() for path in source.glob("*.fits")}
            output = source / "output"
            args = ["mosaic", str(source), "--output", str(output),
                    "--temp-dir", str(source), "--reduction", "1.5", "--gzip2"]
            with patch("sys.argv", args), redirect_stdout(StringIO()):
                ROMAN_Mosaic.main()
            plain_output = source / "plain"
            args = ["mosaic", str(source), "--output", str(plain_output),
                    "--temp-dir", str(source), "--reduction", "1.5"]
            with patch("sys.argv", args), redirect_stdout(StringIO()):
                ROMAN_Mosaic.main()
            mosaics = sorted(output.glob("*_mosaic.fits"))
            self.assertEqual(len(mosaics), 3)
            headers, shapes = [], []
            for path in mosaics:
                with fits.open(path) as hdul:
                    self.assertIsInstance(hdul[1], fits.CompImageHDU)
                    self.assertEqual(hdul[1].compression_type, "GZIP_2")
                    self.assertEqual(hdul[1].header["REDUCT"], 1.5)
                    self.assertEqual(hdul[1].data.dtype.itemsize, 4)
                    data = hdul[1].data.copy()
                    headers.append(WCS(hdul[1].header))
                    shapes.append(data.shape)
                loaded, _, header = load_mosaic(path)
                np.testing.assert_array_equal(loaded, data)
                np.testing.assert_array_equal(loaded, fits.getdata(plain_output / path.name))
                self.assertTrue(np.isnan(loaded).any())
                self.assertEqual(header["BUNIT"], "MJy/sr")
            self.assertTrue(all(shape == shapes[0] for shape in shapes))
            for wcs in headers[1:]:
                np.testing.assert_allclose(wcs.wcs.crpix, headers[0].wcs.crpix)
                np.testing.assert_allclose(wcs.wcs.crval, headers[0].wcs.crval)
                np.testing.assert_allclose(wcs.pixel_scale_matrix, headers[0].pixel_scale_matrix)
            for path, contents in originals.items():
                self.assertEqual(path.read_bytes(), contents)

    def test_conflicting_output_units_fail_without_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            write_roman_fits(source / "one_cal.fits", unit="DN/s")
            write_roman_fits(source / "two_cal.fits", unit="MJy/sr")
            log = StringIO()
            with patch("sys.argv", ["mosaic", str(source), "--temp-dir", str(source)]):
                with redirect_stdout(log), self.assertRaises(SystemExit) as exit_code:
                    ROMAN_Mosaic.main()
            self.assertEqual(exit_code.exception.code, 1)
            self.assertIn("unités multiples", log.getvalue())
            self.assertFalse(list((source / "MOSAICS_ROMAN").glob("*_mosaic.fits")))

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
                self.assertEqual(hdul[0].header["GWERRPX"], 0.01)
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
                    self.assertTrue(create_mosaic(images, metadata, output, reduction=1))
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
