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
from core import opencl_reproject
from core.opencl_reproject import OpenCLReprojector
from telescope.HST.HST_Mosaic import edge_weights_on_disk


def make_wcs():
    wcs = WCS(naxis=2)
    wcs.wcs.crpix = [260, 260]
    wcs.wcs.crval = [10, 20]
    wcs.wcs.cdelt = [-0.0001, 0.0001]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    return wcs


class JWSTMosaicTests(unittest.TestCase):
    def test_background_offsets_link_overlapping_images_and_preserve_reference(self):
        wcs = make_wcs()
        wcs.wcs.crpix = [32, 32]
        images = []
        for index, value in enumerate((10, 17, 6)):
            shifted = wcs.deepcopy()
            shifted.wcs.crpix[0] -= 50 * index
            data = np.full((64, 64), value, dtype=np.float32)
            images.append({"data": data, "wcs": shifted, "filename": Path(f"{index}.fits")})
        images[1]["data"][30, 50] = 10000
        images[0]["data"][25, 55] = np.nan

        with tempfile.TemporaryDirectory() as folder, MosaicScratch(folder) as scratch:
            offsets, overlaps = JWST_Mosaic.background_offsets(images, scratch)
        np.testing.assert_allclose(offsets, [0, 7, -4], atol=1e-5)
        self.assertEqual([(i, j) for i, j, _, _ in overlaps], [(0, 1), (1, 2)])
        self.assertTrue(all(count >= JWST_Mosaic.MIN_BACKGROUND_OVERLAP for _, _, count, _ in overlaps))
        self.assertEqual(images[1]["data"][30, 50], 10000)

    def test_disconnected_or_insufficient_overlap_stops_mosaic(self):
        wcs = make_wcs()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for label, shifted, shape in (
                ("disconnected", True, (32, 32)),
                ("too_small", False, (9, 9)),
            ):
                with self.subTest(label=label):
                    other = wcs.deepcopy()
                    if shifted:
                        other.wcs.crval[0] += 20
                    images = [
                        {"data": np.ones(shape, np.float32), "wcs": image_wcs,
                         "filename": root / f"{index}.fits"}
                        for index, image_wcs in enumerate((wcs, other))
                    ]
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        success = JWST_Mosaic.create_mosaic(
                            images, ("TARGET", "NIRCAM", "F200W", "NRC_IMAGE", "MJy/sr"), root
                        )
                    self.assertFalse(success)
                    self.assertIn("recouvrements insuffisants", output.getvalue())
                    self.assertFalse(list(root.glob("*_mosaic*.fits")))

    def test_jwst_weight_map_masks_invalid_pixels_and_rejects_bad_maps(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_i2d.fits"
            science = np.ones((16, 16), dtype=np.float32)
            science[0, 0] = 0
            weights = np.ones_like(science)
            weights[1, 1] = 0
            weights[2, 2] = np.nan
            fits.HDUList([
                fits.PrimaryHDU(),
                fits.ImageHDU(science, header=make_wcs().to_header(), name="SCI"),
                fits.ImageHDU(weights, name="WHT"),
            ]).writeto(path)
            image, error = JWST_Mosaic.load_jwst_image(path)
            self.assertIsNone(error)
            self.assertTrue(image["has_weight_map"])
            self.assertEqual(image["data"][0, 0], 0)
            self.assertTrue(np.isnan(image["data"][1, 1]))
            self.assertTrue(np.isnan(image["data"][2, 2]))
            with fits.open(path, mode="update") as hdul:
                hdul["WHT"].data[:] = 0
            image, error = JWST_Mosaic.load_jwst_image(path)
            self.assertIsNone(image)
            self.assertIn("Aucun pixel valide", error)
            fits.HDUList([
                fits.PrimaryHDU(),
                fits.ImageHDU(science, header=make_wcs().to_header(), name="SCI"),
                fits.ImageHDU(np.ones((4, 4), np.float32), name="WHT"),
            ]).writeto(path, overwrite=True)
            image, error = JWST_Mosaic.load_jwst_image(path)
            self.assertIsNone(image)
            self.assertIn("WHT incompatible", error)

    def test_mosaic_corrects_background_and_records_weighted_footprint(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            wcs = make_wcs()
            wcs.wcs.crpix = [16, 16]
            header = wcs.to_header()
            header.update({
                "TELESCOP": "JWST", "TARGNAME": "TEST", "INSTRUME": "NIRCAM",
                "FILTER": "F200W", "EXP_TYPE": "NRC_IMAGE", "BUNIT": "MJy/sr",
            })
            for index, level in enumerate((10, 17)):
                data = np.full((32, 32), level, np.float32)
                if index:
                    data[16, 16] = 117
                fits.PrimaryHDU(data, header=header).writeto(root / f"{index}_i2d.fits")
            with contextlib.redirect_stdout(io.StringIO()) as log:
                groups, ignored = JWST_Mosaic.discover_images(root)
                metadata, images = next(iter(groups.items()))
                self.assertTrue(JWST_Mosaic.create_mosaic(images, metadata, root))
            self.assertFalse(ignored)
            self.assertIn("sans carte WHT", log.getvalue())
            self.assertIn("décalage soustrait = 7", log.getvalue())
            with fits.open(root / "TEST_NIRCAM_F200W_mosaic.fits") as mosaic:
                values = mosaic[0].data
                self.assertAlmostEqual(float(np.median(values[values > 0])), 10, places=4)
                self.assertGreater(float(values.max()), 10)
                history = str(mosaic[0].header["HISTORY"])
                self.assertIn("first image is reference", history)
                self.assertIn("1_i2d.fits = 7", history)
                self.assertEqual(mosaic[0].header["BUNIT"], "MJy/sr")
            with fits.open(root / "TEST_NIRCAM_F200W_mosaic_footprint.fits") as footprint:
                self.assertEqual(footprint[0].header["BUNIT"], "1")
                self.assertIn("sum of reprojected edge weights", str(footprint[0].header["HISTORY"]))

    def test_corrected_shifted_tiles_preserve_a_continuous_sky_gradient(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            wcs = make_wcs()
            wcs.wcs.crpix = [32, 32]
            y, x = np.indices((64, 64), dtype=np.float32)
            for index in range(2):
                shifted = wcs.deepcopy()
                shifted.wcs.crpix[0] -= 24 * index
                header = shifted.to_header()
                header.update({
                    "TELESCOP": "JWST", "TARGNAME": "TEST", "INSTRUME": "NIRCAM",
                    "FILTER": "F200W", "EXP_TYPE": "NRC_IMAGE", "BUNIT": "MJy/sr",
                })
                data = 10 + 0.1 * (x + 24 * index) + 0.03 * y + 7 * index
                fits.PrimaryHDU(data, header=header).writeto(root / f"{index}_i2d.fits")
            with contextlib.redirect_stdout(io.StringIO()):
                groups, _ = JWST_Mosaic.discover_images(root)
                metadata, images = next(iter(groups.items()))
                self.assertTrue(JWST_Mosaic.create_mosaic(images, metadata, root))
            with fits.open(root / "TEST_NIRCAM_F200W_mosaic.fits") as mosaic:
                data = mosaic[0].data
                yy, xx = np.indices(data.shape)
                source_x, source_y = pixel_to_pixel(WCS(mosaic[0].header), wcs, xx, yy)
                valid = (
                    (source_x >= 2) & (source_x <= 85)
                    & (source_y >= 2) & (source_y <= 61)
                )
                expected = 10 + 0.1 * source_x + 0.03 * source_y
                self.assertGreater(np.count_nonzero(valid), 100)
                np.testing.assert_allclose(data[valid], expected[valid], rtol=1e-5, atol=1e-4)

    def test_cpu_coadd_matches_hst_edge_weighted_reference(self):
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
            weights = [edge_weights_on_disk(data, scratch) for data, _ in inputs]
            expected, expected_fp = coadd_on_disk(scratch, inputs, output_wcs, shape, weights)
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
                "core.opencl_reproject.OpenCLReprojector",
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
            np.testing.assert_allclose(actual_fp, expected_fp, rtol=1e-6, atol=1e-6)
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
