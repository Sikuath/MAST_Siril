import contextlib
import io
import json
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import Sip, WCS
from astropy.wcs.utils import pixel_to_pixel
from reproject import reproject_interp
from reproject.mosaicking import find_optimal_celestial_wcs

from core.mosaic_memory import MosaicScratch, coadd_on_disk
from telescope.JWST import JWST_Mosaic
from telescope.JWST import opencl_reproject
from telescope.JWST.opencl_reproject import OpenCLReprojector


def make_wcs():
    wcs = WCS(naxis=2)
    wcs.wcs.crpix = [260, 260]
    wcs.wcs.crval = [10, 20]
    wcs.wcs.cdelt = [-0.0001, 0.0001]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    return wcs


class JWSTMosaicTests(unittest.TestCase):
    def test_tiled_cpu_matches_existing_coadd(self):
        rng = np.random.default_rng(42)
        first = rng.uniform(0, 10, (530, 540)).astype(np.float32)
        second = rng.uniform(0, 10, (530, 540)).astype(np.float32)
        first[100:120, 100:120] = np.nan
        second[300:310, 490:520] = 0
        wcs = make_wcs()
        other = wcs.deepcopy()
        other.wcs.crpix += [40.37, -2.25]
        angle = np.deg2rad(3)
        other.wcs.pc = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
        coefficients = np.zeros((3, 3))
        coefficients[2, 0] = 1e-5
        other.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"]
        other.sip = Sip(coefficients, -coefficients.T, None, None, other.wcs.crpix)
        inputs = [(first, wcs), (second, other)]
        output_wcs, shape = find_optimal_celestial_wcs(inputs, auto_rotate=True)
        with tempfile.TemporaryDirectory() as folder, MosaicScratch(folder) as scratch:
            expected, expected_fp = coadd_on_disk(scratch, inputs, output_wcs, shape)
            actual, actual_fp = JWST_Mosaic.coadd_jwst_in_blocks(
                scratch, inputs, output_wcs, shape
            )
            np.testing.assert_array_equal(actual_fp, expected_fp)
            np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-6)

    def test_large_fits_is_loaded_in_blocks(self):
        if tracemalloc.is_tracing():
            self.skipTest("tracemalloc already in use")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "large_i2d.fits"
            fits.PrimaryHDU(np.ones((2048, 2048), np.float32), header=make_wcs().to_header()).writeto(source)
            with MosaicScratch(root) as scratch:
                tracemalloc.start()
                try:
                    image, error = JWST_Mosaic.load_jwst_image(source, scratch)
                    _, peak = tracemalloc.get_traced_memory()
                finally:
                    tracemalloc.stop()
                self.assertIsNone(error)
                self.assertIsInstance(image["data"], np.memmap)
                self.assertLess(peak, 8 * 1024**2)

    def test_scaled_fits_is_loaded_without_losing_scaling(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scaled_i2d.fits"
            header = make_wcs().to_header()
            header["BSCALE"] = 2
            header["BZERO"] = 10
            original = np.arange(64, dtype=np.int16).reshape(8, 8)
            fits.PrimaryHDU(original, header=header).writeto(path)
            with fits.open(path, memmap=False) as hdul:
                expected = hdul[0].data.copy()
            with MosaicScratch(folder) as scratch:
                image, error = JWST_Mosaic.load_jwst_image(path, scratch)
                self.assertIsNone(error)
                np.testing.assert_array_equal(image["data"], expected)

    def test_invalid_fits_does_not_allocate_a_temporary_image(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "invalid_i2d.fits"
            fits.PrimaryHDU(np.full((32, 32), np.nan), header=make_wcs().to_header()).writeto(path)
            with MosaicScratch(folder) as scratch, patch.object(scratch, "array") as allocate:
                image, error = JWST_Mosaic.load_jwst_image(path, scratch)
                self.assertIsNone(image)
                self.assertIn("valeurs invalides", error)
                allocate.assert_not_called()

    def test_gpu_failure_never_falls_back_to_cpu(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"mosaic_compute_mode": "gpu"}))
            with patch("core.siril.CONFIG_PATH", config), patch(
                "telescope.JWST.opencl_reproject.OpenCLReprojector",
                side_effect=RuntimeError("GPU indisponible"),
            ), patch("sys.argv", ["mosaic", str(root)]), contextlib.redirect_stdout(io.StringIO()) as output:
                with self.assertRaises(SystemExit) as exc:
                    JWST_Mosaic.main()
            self.assertEqual(exc.exception.code, 1)
            self.assertIn("GPU indisponible", output.getvalue())
            self.assertFalse((root / "MOSAICS_JWST").exists())

    def test_real_gpu_matches_cpu_including_nan_edges_and_tiling(self):
        try:
            gpu = OpenCLReprojector()
        except RuntimeError as exc:
            self.skipTest(f"GPU OpenCL double précision indisponible : {exc}")

        rng = np.random.default_rng(35)
        data = rng.uniform(-5, 5, (530, 540)).astype(np.float32)
        data[50:55, 60:65] = np.nan
        data[0:10, 0:10] = 0
        wcs = make_wcs()
        shifted = wcs.deepcopy()
        shifted.wcs.crpix += [2.4, -3.2]
        shape = (530, 540)
        cpu, expected_fp = reproject_interp(
            (data, wcs), shifted, shape_out=shape,
            output_array=np.empty(shape, dtype=np.float32),
        )
        gpu.source_limit = 512
        actual, actual_fp = gpu.reproject((data, wcs), shifted, shape)
        np.testing.assert_array_equal(actual_fp, expected_fp)
        np.testing.assert_allclose(actual, cpu, rtol=1e-6, atol=1e-6, equal_nan=True)

        coefficients = np.zeros((3, 3))
        coefficients[2, 0] = 1e-5
        distorted = wcs.deepcopy()
        distorted.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"]
        distorted.sip = Sip(coefficients, -coefficients.T, None, None, distorted.wcs.crpix)
        cpu, expected_fp = reproject_interp(
            (data, distorted), shifted, shape_out=shape,
            output_array=np.empty(shape, dtype=np.float32),
        )
        actual, actual_fp = gpu.reproject((data, distorted), shifted, shape)
        self.assertTrue(gpu._reported_fallback)
        np.testing.assert_array_equal(actual_fp, expected_fp)
        np.testing.assert_allclose(actual, cpu, rtol=1e-6, atol=1e-6, equal_nan=True)

        other = wcs.deepcopy()
        other.wcs.crpix += [15.3, 5.2]
        inputs = [(data, wcs), (data * 2, other)]
        output_wcs, shape = find_optimal_celestial_wcs(inputs, auto_rotate=True)
        gpu.source_limit = 2 * 1024**2
        with tempfile.TemporaryDirectory() as folder, MosaicScratch(folder) as scratch:
            cpu, expected_fp = JWST_Mosaic.coadd_jwst_in_blocks(scratch, inputs, output_wcs, shape)
            actual, actual_fp = JWST_Mosaic.coadd_jwst_in_blocks(scratch, inputs, output_wcs, shape, gpu)
            np.testing.assert_array_equal(actual_fp, expected_fp)
            np.testing.assert_allclose(actual, cpu, rtol=1e-6, atol=1e-6)

    def test_tan_coordinate_transform_runs_on_gpu_with_bounded_cpu_checks(self):
        try:
            gpu = OpenCLReprojector()
        except RuntimeError as exc:
            self.skipTest(f"GPU OpenCL double précision indisponible : {exc}")

        data = np.random.default_rng(42).random((128, 128), dtype=np.float32)
        for ra, dec in ((10, 20), (359.999, -75), (120, 89.9)):
            with self.subTest(ra=ra, dec=dec):
                wcs = make_wcs()
                wcs.wcs.crpix = [64, 64]
                wcs.wcs.crval = [ra, dec]
                shifted = wcs.deepcopy()
                shifted.wcs.crpix += [1.37, -2.13]
                shifted.wcs.crval = [(ra + 0.0002) % 360, dec - 0.0001]
                angle = np.deg2rad(1.7)
                shifted.wcs.pc = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
                expected, footprint = reproject_interp(
                    (data, wcs), shifted, shape_out=(64, 64),
                    output_array=np.empty((64, 64), dtype=np.float32),
                )
                with patch.object(opencl_reproject, "pixel_to_pixel", wraps=pixel_to_pixel) as transform:
                    actual, actual_footprint = gpu.reproject((data, wcs), shifted, (64, 64))
                self.assertTrue(gpu._reported_fast)
                self.assertLessEqual(max(np.size(call.args[2]) for call in transform.call_args_list), 9)
                np.testing.assert_array_equal(actual_footprint, footprint)
                np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-6, equal_nan=True)

    def test_configured_gpu_and_cpu_override_create_equivalent_fits(self):
        try:
            OpenCLReprojector()
        except RuntimeError as exc:
            self.skipTest(f"GPU OpenCL double précision indisponible : {exc}")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "images"
            source.mkdir()
            config = root / "config.json"
            config.write_text(json.dumps({
                "mosaic_compute_mode": "gpu",
                "mosaic_temp_directory": str(root / "scratch"),
            }))
            for index in range(2):
                wcs = make_wcs()
                wcs.wcs.crpix += [index * 2.3, index * -1.7]
                header = wcs.to_header()
                header.update({
                    "TELESCOP": "JWST", "TARGNAME": "TEST", "INSTRUME": "NIRCAM",
                    "FILTER": "F200W", "EXP_TYPE": "NRC_IMAGE", "BUNIT": "MJy/sr",
                })
                data = np.arange(32 * 32, dtype=np.float32).reshape(32, 32) + index
                data[8:10, 8:10] = np.nan
                fits.PrimaryHDU(data, header=header).writeto(source / f"{index}_i2d.fits")

            for mode in ("cpu", "gpu"):
                arguments = ["mosaic", str(source), "--output", str(root / mode)]
                if mode == "cpu":
                    arguments += ["--compute-mode", "cpu"]
                with patch("core.siril.CONFIG_PATH", config), patch(
                    "sys.argv", arguments
                ), contextlib.redirect_stdout(io.StringIO()) as output:
                    JWST_Mosaic.main()
                self.assertIn(f"Mode de calcul : {'CPU' if mode == 'cpu' else 'GPU OpenCL'}", output.getvalue())

            for name in ("TEST_NIRCAM_F200W_mosaic.fits", "TEST_NIRCAM_F200W_mosaic_footprint.fits"):
                with fits.open(root / "cpu" / name) as cpu, fits.open(root / "gpu" / name) as gpu:
                    self.assertEqual(gpu[0].header["TELESCOP"], "JWST")
                    self.assertIn("JWST interpolation: GPU OpenCL.", gpu[0].header["HISTORY"])
                    np.testing.assert_allclose(gpu[0].data, cpu[0].data, rtol=1e-6, atol=1e-6)
            self.assertFalse(list((root / "scratch").iterdir()))


if __name__ == "__main__":
    unittest.main()
