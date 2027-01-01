import os
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import Sip, WCS
from reproject.mosaicking import find_optimal_celestial_wcs
from scipy.ndimage import distance_transform_edt
from streamlit.testing.v1 import AppTest

from core.mosaic_memory import MosaicScratch, MosaicScratchError, coadd_on_disk
from core.opencl_reproject import OpenCLReprojector
from telescope.HST import HST_Mosaic
from telescope.HST.HST_Mosaic import (
    coadd_hst_gpu, create_mosaic, discover_images, edge_weights, edge_weights_on_disk,
)
from telescope.HST.opencl_weights import OpenCLEdgeWeights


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
    def gpu_helpers(self):
        try:
            gpu = OpenCLReprojector()
            return gpu, OpenCLEdgeWeights(gpu)
        except RuntimeError as exc:
            self.skipTest(f"GPU OpenCL double précision indisponible : {exc}")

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
            self.assertIn("pixels valides=", log.getvalue())
            self.assertIn("zéros finis=", log.getvalue())
            self.assertIn("CRVAL=", log.getvalue())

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

    def test_compressed_hst_science_and_weights_are_read_in_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_drz.fits.gz"
            wcs = WCS(naxis=2)
            wcs.wcs.crpix = [2, 2]
            wcs.wcs.crval = [10, 20]
            wcs.wcs.cdelt = [-0.0001, 0.0001]
            wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
            data = np.arange(600 * 530, dtype=np.float32).reshape(600, 530)
            weights = np.ones_like(data)
            weights[510:515, 520:525] = 0
            fits.HDUList([
                fits.PrimaryHDU(),
                fits.ImageHDU(data, header=wcs.to_header(), name="SCI"),
                fits.ImageHDU(weights, name="WHT"),
            ]).writeto(path)
            with MosaicScratch(folder) as scratch:
                images, errors = HST_Mosaic.load_hst_images(path, scratch)
                self.assertFalse(errors)
                self.assertIsInstance(images[0]["data"], np.memmap)
                data[510:515, 520:525] = np.nan
                np.testing.assert_array_equal(images[0]["data"], data)

    def test_compressed_temporary_write_error_is_not_treated_as_invalid_image(self):
        class FailingTemporaryFile(BytesIO):
            def seek(self, *args):
                raise OSError("disque plein")

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_drz.fits.gz"
            write_hst_image(path)
            with patch("telescope.HST.HST_Mosaic.tempfile.TemporaryFile", return_value=FailingTemporaryFile()):
                with self.assertRaisesRegex(MosaicScratchError, "disque plein"):
                    HST_Mosaic.load_hst_images(path)

    def test_gpu_and_cpu_block_weights_match_full_reference(self):
        _, gpu_weights = self.gpu_helpers()
        rng = np.random.default_rng(42)
        for shape in ((4, 4), (580, 620)):
            with self.subTest(shape=shape), tempfile.TemporaryDirectory() as folder:
                data = rng.random(shape, dtype=np.float32)
                data[rng.random(shape) < 0.01] = np.nan
                data[shape[0] // 2, shape[1] // 2] = np.inf
                expected = edge_weights(data)
                with MosaicScratch(folder) as scratch:
                    cpu = edge_weights_on_disk(data, scratch)
                    gpu = edge_weights_on_disk(data, scratch, gpu_weights)
                    np.testing.assert_array_equal(cpu, expected)
                    np.testing.assert_array_equal(gpu, expected)
        data = np.ones((120, 130), dtype=np.float32)
        data[60, 65] = np.nan
        expected = np.minimum(
            distance_transform_edt(np.pad(np.isfinite(data), 1))[1:-1, 1:-1] / 256, 1
        ).astype(np.float32)
        np.testing.assert_array_equal(gpu_weights.calculate(data, 256), expected)

    def test_gpu_hst_weighted_mosaic_matches_cpu_reference(self):
        gpu, gpu_weights = self.gpu_helpers()
        rng = np.random.default_rng(7)
        data = rng.random((530, 540), dtype=np.float32) * 10
        data[100:120, 110:130] = np.nan
        data[0:3, :] = np.nan
        other_data = data * 2
        other_data[300:310, 490:520] = 0
        wcs = WCS(naxis=2)
        wcs.wcs.crpix = [260, 260]
        wcs.wcs.crval = [10, 20]
        wcs.wcs.cdelt = [-0.0001, 0.0001]
        wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
        second = wcs.deepcopy()
        second.wcs.crpix += [40.37, -2.25]
        angle = np.deg2rad(3)
        second.wcs.pc = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
        inputs = [(data, wcs), (other_data, second)]
        output_wcs, shape = find_optimal_celestial_wcs(inputs, auto_rotate=True)
        with tempfile.TemporaryDirectory() as folder, MosaicScratch(folder) as scratch:
            weights = [edge_weights_on_disk(image, scratch, gpu_weights) for image, _ in inputs]
            cpu, expected_fp = coadd_on_disk(scratch, inputs, output_wcs, shape, weights)
            actual, actual_fp = coadd_hst_gpu(scratch, inputs, weights, output_wcs, shape, gpu, gpu_weights)
            np.testing.assert_allclose(actual_fp, expected_fp, rtol=1e-6, atol=1e-6)
            np.testing.assert_allclose(actual, cpu, rtol=1e-6, atol=1e-6)

    def test_gpu_hst_sip_wcs_preserves_cpu_weighted_mosaic(self):
        gpu, gpu_weights = self.gpu_helpers()
        data = np.arange(64 * 64, dtype=np.float32).reshape(64, 64)
        data[20:25, 30:35] = np.nan
        wcs = WCS(naxis=2)
        wcs.wcs.crpix = [32, 32]
        wcs.wcs.crval = [10, 20]
        wcs.wcs.cdelt = [-0.0001, 0.0001]
        wcs.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"]
        coefficients = np.zeros((3, 3))
        coefficients[2, 0] = 1e-5
        wcs.sip = Sip(coefficients, -coefficients.T, None, None, wcs.wcs.crpix)
        inputs = [(data, wcs)]
        output_wcs, shape = find_optimal_celestial_wcs(inputs, auto_rotate=True)
        with tempfile.TemporaryDirectory() as folder, MosaicScratch(folder) as scratch:
            weights = [edge_weights_on_disk(data, scratch, gpu_weights)]
            expected, expected_fp = coadd_on_disk(scratch, inputs, output_wcs, shape, weights)
            actual, actual_fp = coadd_hst_gpu(scratch, inputs, weights, output_wcs, shape, gpu, gpu_weights)
            self.assertTrue(gpu._reported_fallback)
            np.testing.assert_allclose(actual_fp, expected_fp, rtol=1e-6, atol=1e-6)
            np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-6)

    def test_configured_gpu_and_cpu_hst_create_equivalent_fits(self):
        self.gpu_helpers()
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
                path = source / f"{index}_drz.fits"
                write_hst_image(path)
                with fits.open(path, mode="append") as hdul:
                    weight = np.ones((4, 4), dtype=np.float32)
                    weight[index, index] = 0
                    hdul.append(fits.ImageHDU(weight, name="WHT"))

            for mode in ("cpu", "gpu"):
                arguments = ["mosaic", str(source), "--output", str(root / mode)]
                if mode == "cpu":
                    arguments += ["--compute-mode", "cpu"]
                with patch("core.siril.CONFIG_PATH", config), patch(
                    "sys.argv", arguments
                ), redirect_stdout(StringIO()) as output:
                    HST_Mosaic.main()
                self.assertIn(f"Mode de calcul : {'CPU' if mode == 'cpu' else 'GPU OpenCL'}", output.getvalue())

            names = sorted(path.name for path in (root / "cpu").glob("*.fits"))
            self.assertEqual(len(names), 2)
            for name in names:
                with fits.open(root / "cpu" / name) as cpu, fits.open(root / "gpu" / name) as gpu:
                    self.assertEqual(gpu[0].header["TELESCOP"], "HST")
                    self.assertIn("HST interpolation: GPU OpenCL.", gpu[0].header["HISTORY"])
                    np.testing.assert_allclose(gpu[0].data, cpu[0].data, rtol=1e-6, atol=1e-6)
            self.assertFalse(list((root / "scratch").iterdir()))

    def test_gpu_failure_never_falls_back_to_cpu(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"mosaic_compute_mode": "gpu"}))
            with patch("core.siril.CONFIG_PATH", config), patch(
                "core.opencl_reproject.OpenCLReprojector",
                side_effect=RuntimeError("GPU indisponible"),
            ), patch("sys.argv", ["mosaic", str(root)]), redirect_stdout(StringIO()) as output:
                with self.assertRaises(SystemExit) as exc:
                    HST_Mosaic.main()
            self.assertEqual(exc.exception.code, 1)
            self.assertIn("GPU indisponible", output.getvalue())
            self.assertFalse((root / "MOSAICS_HST").exists())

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
