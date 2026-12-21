import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from reproject.mosaicking import find_optimal_celestial_wcs

from core.lrvb import load_mosaic
from core.opencl_reproject import OpenCLReprojector
from telescope.HST.HST_Mosaic import create_mosaic as create_hst_mosaic
from telescope.HST.opencl_weights import OpenCLEdgeWeights
from telescope.ROMAN import ROMAN_Mosaic
from telescope.ROMAN.ROMAN_Mosaic import (
    create_mosaic, discover_images, load_roman_image, output_grid,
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
        expected_wcs, expected_shape = find_optimal_celestial_wcs([(data, wcs)], auto_rotate=True)
        self.assertEqual(native, expected_shape)
        np.testing.assert_allclose(native_wcs.wcs.crpix, expected_wcs.wcs.crpix)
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
    def test_per_group_grid_and_lossless_compression(self):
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
                    "--temp-dir", str(source), "--reduction", "1.5", "--gzip2", "--compute-mode", "cpu"]
            with patch("sys.argv", args), redirect_stdout(StringIO()):
                ROMAN_Mosaic.main()
            plain_output = source / "plain"
            args = ["mosaic", str(source), "--output", str(plain_output),
                    "--temp-dir", str(source), "--reduction", "1.5", "--compute-mode", "cpu"]
            with patch("sys.argv", args), redirect_stdout(StringIO()):
                ROMAN_Mosaic.main()
            mosaics = sorted(output.glob("*_mosaic.fits"))
            self.assertEqual(len(mosaics), 3)
            headers = []
            for path in mosaics:
                with fits.open(path) as hdul:
                    self.assertIsInstance(hdul[1], fits.CompImageHDU)
                    self.assertEqual(hdul[1].compression_type, "GZIP_2")
                    self.assertEqual(hdul[1].header["REDUCT"], 1.5)
                    self.assertEqual(hdul[1].data.dtype.itemsize, 4)
                    data = hdul[1].data.copy()
                    headers.append(WCS(hdul[1].header))
                loaded, _, header = load_mosaic(path)
                np.testing.assert_array_equal(loaded, data)
                np.testing.assert_array_equal(loaded, fits.getdata(plain_output / path.name))
                self.assertEqual(header["BUNIT"], "MJy/sr")
                self.assertIn("Roman interpolation: CPU.", header["HISTORY"])
            self.assertFalse(all(np.allclose(wcs.wcs.crpix, headers[0].wcs.crpix, rtol=0, atol=1e-8)
                                 for wcs in headers[1:]))
            for path, contents in originals.items():
                self.assertEqual(path.read_bytes(), contents)

    def test_native_cpu_mosaic_matches_hst_pipeline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for index in range(2):
                path = root / f"{index}_cal.fits"
                write_roman_fits(path, x_offset=index * 20)
                with fits.open(path, mode="update") as hdul:
                    data = np.full((64, 64), 10 + index * 10, dtype=np.float32)
                    data[:10, :] = np.nan
                    data[20:26, 30:36] = np.nan
                    data[40:42, 40:42] = 0
                    hdul[0].data = data
            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(root)
                self.assertEqual(ignored, [])
                metadata, images = next(iter(groups.items()))
                hst_metadata = (
                    metadata[0], metadata[1], metadata[2],
                    images[0]["metadata"]["detector"], metadata[3], images[0]["metadata"]["unit"],
                )
                hst, roman = root / "hst", root / "roman"
                hst.mkdir()
                roman.mkdir()
                self.assertTrue(create_hst_mosaic(images, hst_metadata, hst))
                self.assertTrue(create_mosaic(images, metadata, roman, reduction=1))
            for suffix in ("_mosaic.fits", "_mosaic_footprint.fits"):
                hst_data = fits.getdata(next(hst.glob(f"*{suffix}")))
                roman_data = fits.getdata(next(roman.glob(f"*{suffix}")))
                np.testing.assert_array_equal(roman_data, hst_data)
            footprint = fits.getdata(next(roman.glob("*_mosaic_footprint.fits")))
            mosaic = fits.getdata(next(roman.glob("*_mosaic.fits")))
            self.assertTrue((footprint == 0).any())
            self.assertTrue(np.all(mosaic[footprint == 0] == 0))

    def test_configured_gpu_matches_cpu_at_reduced_resolution(self):
        try:
            OpenCLEdgeWeights(OpenCLReprojector())
        except RuntimeError as exc:
            self.skipTest(f"GPU OpenCL double précision indisponible : {exc}")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "images"
            source.mkdir()
            for index in range(2):
                path = source / f"{index}_cal.fits"
                write_roman_fits(path, x_offset=index * 8, detector=f"WFI{index + 1:02}")
                with fits.open(path, mode="update") as hdul:
                    hdul[0].data = np.full((32, 32), 10 + index * 10, dtype=np.float32)
                    hdul[0].data[10:12, 12:14] = np.nan
            config = root / "config.json"
            config.write_text(json.dumps({"mosaic_compute_mode": "gpu"}))
            for mode in ("cpu", "gpu"):
                args = ["mosaic", str(source), "--output", str(root / mode),
                        "--temp-dir", str(root), "--reduction", "1.5"]
                if mode == "cpu":
                    args += ["--compute-mode", "cpu"]
                with patch("core.siril.CONFIG_PATH", config), patch("sys.argv", args), \
                     redirect_stdout(StringIO()) as log:
                    ROMAN_Mosaic.main()
                self.assertIn(f"MOSAIC_GPU_DEVICE:{'CPU' if mode == 'cpu' else 'GPU:'}", log.getvalue())
            names = [path.name for path in (root / "cpu").glob("*.fits")]
            self.assertEqual(len(names), 2)
            for name in names:
                with fits.open(root / "cpu" / name) as cpu, fits.open(root / "gpu" / name) as gpu:
                    np.testing.assert_allclose(gpu[0].data, cpu[0].data, rtol=1e-6, atol=1e-6)
                    self.assertIn("Roman interpolation: GPU OpenCL.", gpu[0].header["HISTORY"])
                    self.assertEqual(gpu[0].header["DETECTOR"], "MULTIPLE")
                    self.assertEqual(gpu[0].header["NCOMBINE"], 2)

    def test_requested_gpu_failure_does_not_fall_back_to_cpu(self):
        with tempfile.TemporaryDirectory() as folder:
            args = ["mosaic", folder, "--compute-mode", "gpu"]
            with patch("sys.argv", args), \
                 patch("core.opencl_reproject.OpenCLReprojector", side_effect=RuntimeError("GPU indisponible")), \
                 redirect_stdout(StringIO()) as log, self.assertRaises(SystemExit) as exc:
                ROMAN_Mosaic.main()
            self.assertEqual(exc.exception.code, 1)
            self.assertIn("GPU indisponible", log.getvalue())

    def test_missing_calibration_fails_without_writing_a_mosaic(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            write_roman_fits(source / "one_cal.fits", unit="DN/s")
            write_roman_fits(source / "two_cal.fits", unit="MJy/sr")
            log = StringIO()
            with patch("sys.argv", ["mosaic", str(source), "--temp-dir", str(source), "--compute-mode", "cpu"]):
                with redirect_stdout(log), self.assertRaises(SystemExit) as exit_code:
                    ROMAN_Mosaic.main()
            self.assertEqual(exit_code.exception.code, 1)
            self.assertIn("ASDF d'origine ou empreinte manquante", log.getvalue())
            self.assertFalse(list((source / "MOSAICS_ROMAN").glob("*_mosaic.fits")))

    def test_calibrated_different_units_and_detectors_form_one_mosaic(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            write_roman_fits(source / "one_cal.fits", detector="WFI01", unit="DN/s")
            write_roman_fits(source / "two_cal.fits", x_offset=4, detector="WFI02", unit="MJy/sr")
            args = ["mosaic", str(source), "--temp-dir", str(source), "--compute-mode", "cpu",
                    "--reduction", "1"]
            with patch("sys.argv", args), patch.object(ROMAN_Mosaic, "photometric_factor", return_value=2) as factor, \
                 redirect_stdout(StringIO()):
                ROMAN_Mosaic.main()
            mosaics = list((source / "MOSAICS_ROMAN").glob("*_mosaic.fits"))
            self.assertEqual(len(mosaics), 1)
            factor.assert_called_once()
            with fits.open(mosaics[0]) as hdul:
                self.assertEqual(hdul[0].header["DETECTOR"], "MULTIPLE")
                self.assertEqual(hdul[0].header["NCOMBINE"], 2)
                self.assertEqual(hdul[0].header["BUNIT"], "MJy/sr")
                self.assertTrue(np.isclose(hdul[0].data, 20, atol=0.01).any())
                self.assertTrue(np.isclose(hdul[0].data, 14, atol=0.01).any())
                history = hdul[0].header["HISTORY"]
                self.assertTrue(any("PHOTMJSR one_cal.fits" in entry for entry in history))
                self.assertFalse(any("PHOTMJSR two_cal.fits" in entry for entry in history))

    def test_warns_about_previous_per_detector_outputs_without_deleting_them(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_roman_fits(root / "image_cal.fits")
            output = root / "output"
            output.mkdir()
            old = output / "NGC_1234_WFI_WFI01_F062_MJy_sr_cal_mosaic.fits"
            old.write_bytes(b"previous output")
            with redirect_stdout(StringIO()) as log:
                groups, _ = discover_images(root)
                metadata, images = next(iter(groups.items()))
                self.assertTrue(create_mosaic(images, metadata, output))
            self.assertIn("anciennes mosaïques par détecteur", log.getvalue())
            self.assertEqual(old.read_bytes(), b"previous output")
            self.assertTrue((output / "NGC_1234_WFI_F062_MJy_sr_cal_mosaic.fits").is_file())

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

    def test_nonfinite_roman_pixels_are_normalized_like_hst(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_cal.fits"
            write_roman_fits(path)
            with fits.open(path, mode="update") as hdul:
                hdul[0].data[0, 0] = np.inf
                hdul[0].data[0, 1] = -np.inf
                hdul[0].data[1, 0] = 0
            image, error = load_roman_image(path)
            self.assertIsNone(error)
            self.assertTrue(np.isnan(image["data"][0, :2]).all())
            self.assertEqual(image["data"][1, 0], 0)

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
                    for value in (10, 13, 16, 19):
                        self.assertTrue(np.isclose(data, value, atol=0.01).any())

    def test_targets_remain_separate_when_units_differ(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for target, unit in (("NGC_300", "DN/s"), ("NGC_300", "MJy/sr"), ("M_31", "DN/s")):
                directory = source / target / "ROMAN" / unit.replace("/", "_")
                directory.mkdir(parents=True)
                write_roman_fits(directory / "image_cal.fits", target=None, unit=unit)
            with redirect_stdout(StringIO()):
                groups, ignored = discover_images(source)
            self.assertEqual(ignored, [])
            self.assertEqual(len(groups), 2)
            self.assertEqual(sorted(len(images) for images in groups.values()), [1, 2])


if __name__ == "__main__":
    unittest.main()
