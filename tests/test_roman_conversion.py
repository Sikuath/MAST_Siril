import tempfile
import threading
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
import roman_datamodels
from astropy.io import fits
from astropy.wcs import WCS
from reproject import reproject_interp
from roman_datamodels import _stnode, datamodels

from core.downloads import DownloadJob
from core.mast import DownloadCancelled
from core.opencl_reproject import OpenCLReprojector
from telescope.HST.opencl_weights import OpenCLEdgeWeights
from telescope.ROMAN.convert_ROMAN import convert_roman_asdf
from telescope.ROMAN.ROMAN_Mosaic import create_mosaic, discover_images, load_roman_image, photometric_factor


def write_roman_image(path, mosaic=False, flux=None, photometric_factor=None, scale=1, offset=0):
    model_type = datamodels.MosaicModel if mosaic else datamodels.ImageModel
    step_type = _stnode.L3CalStep if mosaic else _stnode.L2CalStep
    model = model_type.create_fake_data(shape=(32, 32))
    model.meta["cal_step"] = step_type.create_fake_data()
    model.meta.cal_step["flux"] = flux or ("COMPLETE" if mosaic else "INCOMPLETE")
    if photometric_factor is not None:
        model.meta.cal_step["photom"] = "COMPLETE"
        model.meta.photometry["conversion_megajanskys"] = photometric_factor
    if not mosaic:
        model.meta.cal_step["dark_decay"] = "INCOMPLETE"
        model.meta.cal_step["wfi18_transient"] = "INCOMPLETE"
    model.data[:] = np.arange(32 * 32, dtype=np.float32).reshape((32, 32)) * scale + offset
    model.data[4, 5] = np.nan
    model.to_asdf(path)
    model.close()


class RomanConversionTests(unittest.TestCase):
    def test_combines_calibrated_and_already_converted_units_across_detectors(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            asdf = source / "r2026_first_cal.asdf"
            write_roman_image(asdf, photometric_factor=2.0)
            first = convert_roman_asdf(asdf)
            with fits.open(first) as hdul:
                data = hdul[0].data.copy()
                header = hdul[0].header.copy()
            header["DETECTOR"] = "WFI02"
            header["BUNIT"] = "MJy/sr"
            fits.PrimaryHDU(data=data * 2 + 8, header=header).writeto(source / "r2026_second_cal.fits")
            output = source / "output"
            output.mkdir()
            groups, ignored = discover_images(source)
            self.assertEqual(ignored, [])
            self.assertEqual(len(groups), 1)
            metadata, images = next(iter(groups.items()))
            self.assertTrue(create_mosaic(images, metadata, output))
            mosaic = next(output.glob("*_mosaic.fits"))
            with fits.open(mosaic) as hdul:
                self.assertEqual(hdul[0].header["DETECTOR"], "MULTIPLE")
                self.assertEqual(hdul[0].header["NCOMBINE"], 2)
                expected, footprint = reproject_interp(
                    (data * 2 + 4, images[0]["wcs"]),
                    WCS(hdul[0].header), shape_out=hdul[0].data.shape,
                )
                valid = (footprint > 0) & np.isfinite(expected)
                self.assertTrue(valid.any())
                np.testing.assert_allclose(hdul[0].data[valid], expected[valid], atol=0.01)
                history = hdul[0].header["HISTORY"]
                self.assertTrue(any("PHOTMJSR r2026_first" in line for line in history))
                self.assertFalse(any("PHOTMJSR r2026_second" in line for line in history))

    def test_gpu_mosaic_matches_cpu_after_roman_photometric_calibration(self):
        try:
            gpu = OpenCLReprojector()
            gpu_weights = OpenCLEdgeWeights(gpu)
        except RuntimeError as exc:
            self.skipTest(f"GPU OpenCL double précision indisponible : {exc}")
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for name, factor in (("r2026_first", 2.0), ("r2026_second", 1.0)):
                asdf = source / f"{name}_cal.asdf"
                write_roman_image(asdf, photometric_factor=factor)
                convert_roman_asdf(asdf)
            groups, ignored = discover_images(source)
            self.assertEqual(ignored, [])
            metadata, images = next(iter(groups.items()))
            cpu, gpu_output = source / "cpu", source / "gpu"
            cpu.mkdir()
            gpu_output.mkdir()
            self.assertTrue(create_mosaic(images, metadata, cpu))
            self.assertTrue(create_mosaic(images, metadata, gpu_output, gpu=gpu, gpu_weights=gpu_weights))
            paths = list(cpu.glob("*.fits"))
            self.assertEqual(len(paths), 2)
            for path in paths:
                with fits.open(path) as expected, fits.open(gpu_output / path.name) as actual:
                    np.testing.assert_allclose(actual[0].data, expected[0].data, rtol=1e-6, atol=1e-5)
                    self.assertIn("Roman interpolation: GPU OpenCL.", actual[0].header["HISTORY"])

    def test_mosaic_calibrates_existing_fits_using_original_asdf(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for name, factor, scale, offset in (("r2026_first", 2.0, 1, 0), ("r2026_second", 1.0, 2, 8)):
                asdf = source / f"{name}_cal.asdf"
                write_roman_image(asdf, photometric_factor=factor, scale=scale, offset=offset)
                convert_roman_asdf(asdf)
            output = source / "output"
            output.mkdir()
            groups, ignored = discover_images(source)
            self.assertEqual(ignored, [])
            metadata, images = next(iter(groups.items()))
            original = images[0]["data"].copy()
            self.assertTrue(create_mosaic(images, metadata, output))
            mosaic_path = next(output.glob("*_mosaic.fits"))
            with fits.open(mosaic_path) as hdul:
                self.assertEqual(hdul[0].header["BUNIT"], "MJy/sr")
                self.assertEqual(hdul[0].header["NCOMBINE"], 2)
                self.assertTrue(any("no sky matching" in line for line in hdul[0].header["HISTORY"]))
                expected, footprint = reproject_interp(
                    (original * 2 + 4, images[0]["wcs"]),
                    WCS(hdul[0].header), shape_out=hdul[0].data.shape,
                )
                valid = (footprint > 0) & np.isfinite(expected)
                self.assertTrue(valid.any())
                np.testing.assert_allclose(hdul[0].data[valid], expected[valid], atol=0.01)
            np.testing.assert_array_equal(images[0]["data"], original)
            with fits.open(source / "r2026_first_cal.fits") as hdul:
                np.testing.assert_array_equal(hdul[0].data, original)
                self.assertEqual(hdul[0].header["BUNIT"], "DN/s")

    def test_mosaic_refuses_missing_invalid_or_changed_calibration(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "image_cal.asdf"
            write_roman_image(source, photometric_factor=2.0)
            output = convert_roman_asdf(source)
            image, error = load_roman_image(output)
            self.assertIsNone(error)
            self.assertEqual(photometric_factor(image), 2.0)
            with source.open("ab") as stream:
                stream.write(b"changed")
            with self.assertRaisesRegex(ValueError, "modifié ou différent"):
                photometric_factor(image)
            image["asdf_digest"] = None
            with self.assertRaisesRegex(ValueError, "empreinte manquante"):
                photometric_factor(image)
            image["asdf_digest"] = "not-used"
            image["filename"] = Path(folder) / "missing_cal.fits"
            with self.assertRaisesRegex(ValueError, "ASDF d'origine"):
                photometric_factor(image)

            other = Path(folder) / "invalid_cal.asdf"
            write_roman_image(other, photometric_factor=-1.0)
            converted = convert_roman_asdf(other)
            image, error = load_roman_image(converted)
            self.assertIsNone(error)
            with self.assertRaisesRegex(ValueError, "Facteur photométrique"):
                photometric_factor(image)
            output_dir = Path(folder) / "output"
            output_dir.mkdir()
            self.assertFalse(create_mosaic([image], ("cal", "cible", "WFI", "F062"), output_dir))
            self.assertFalse(list(output_dir.iterdir()))

            other = Path(folder) / "incomplete_cal.asdf"
            write_roman_image(other)
            converted = convert_roman_asdf(other)
            image, error = load_roman_image(converted)
            self.assertIsNone(error)
            with self.assertRaisesRegex(ValueError, "Calibration photométrique non effectuée"):
                photometric_factor(image)

    def test_science_and_wcs_are_converted_for_image_and_mosaic(self):
        for suffix, mosaic, unit in (
            ("_cal.asdf", False, "DN/s"),
            ("_coadd.asdf", True, "MJy/sr"),
        ):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / f"image{suffix}"
                write_roman_image(source, mosaic=mosaic)
                output = convert_roman_asdf(source)
                self.assertEqual(convert_roman_asdf(source), output)
                self.assertTrue(source.exists())
                with roman_datamodels.open(source) as model, fits.open(output) as hdul:
                    np.testing.assert_array_equal(hdul[0].data, np.asarray(model.data))
                    header = hdul[0].header
                    self.assertEqual(header["BUNIT"], unit)
                    self.assertEqual(header["TELESCOP"], "ROMAN")
                    self.assertEqual(header["FILTER"], model.meta.instrument.optical_element)
                    self.assertLessEqual(header["GWERRPX"], 0.1)
                    self.assertEqual(hdul[0].verify_checksum(), 1)
                    x = np.array([0, 10, 31])
                    y = np.array([0, 22, 31])
                    world = model.meta.wcs.pixel_to_world_values(x, y)
                    px, py = WCS(header).all_world2pix(*world, 0)
                    self.assertLess(np.max(np.hypot(px - x, py - y)), 0.1)

    def test_rejects_inaccurate_wcs_without_writing_fits(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "image_cal.asdf"
            write_roman_image(source)
            with patch.object(WCS, "all_world2pix", return_value=(0.0, 0.0)):
                with self.assertRaisesRegex(ValueError, "Erreur WCS FITS"):
                    convert_roman_asdf(source)
            self.assertTrue(source.exists())
            self.assertFalse(source.with_suffix(".fits").exists())

    def test_refuses_to_replace_unrelated_existing_fits(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "image_cal.asdf"
            write_roman_image(source)
            output = source.with_suffix(".fits")
            output.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                convert_roman_asdf(source)
            self.assertEqual(output.read_bytes(), b"existing")

    def test_refuses_unknown_units_and_preserves_a_previous_conversion(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "image_cal.asdf"
            write_roman_image(source, flux="FAILED")
            with self.assertRaisesRegex(ValueError, "Unité.*indéterminable"):
                convert_roman_asdf(source)
            self.assertFalse(source.with_suffix(".fits").exists())

            write_roman_image(source)
            output = convert_roman_asdf(source)
            original_fits = output.read_bytes()
            with source.open("ab") as stream:
                stream.write(b"changed")
            with self.assertRaises(FileExistsError):
                convert_roman_asdf(source)
            self.assertEqual(output.read_bytes(), original_fits)

    def test_cancel_during_conversion_removes_partial_fits_only(self):
        class Cancellation:
            def __init__(self):
                self.checks = 0

            def check(self):
                self.checks += 1
                if self.checks == 5:
                    raise DownloadCancelled("Arrêt")

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "image_cal.asdf"
            write_roman_image(source)
            with self.assertRaises(DownloadCancelled):
                convert_roman_asdf(source, cancellation=Cancellation())
            self.assertEqual(list(Path(folder).iterdir()), [source])

    def test_download_converts_and_reuses_original(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "image_cal.asdf"
            write_roman_image(source)
            content = source.read_bytes()
            product = {
                "dataURI": "mast:ROMAN/product/image_cal.asdf",
                "productFilename": "image_cal.asdf",
                "size": len(content),
                "_mission": "ROMAN",
                "_obsid": "123",
            }
            response = BytesIO(content)
            response.headers = {"Content-Length": str(len(content))}
            with patch("core.mast.urllib.request.urlopen", return_value=response):
                job = DownloadJob([product], folder, "NGC300")
                job.run()
            state = job.snapshot()
            self.assertEqual(state["errors"], [])
            self.assertEqual(state["downloaded"], 1)
            self.assertEqual(state["progress"], 1)
            destination = job.destination(product)
            self.assertTrue((destination / "image_cal.asdf").exists())
            self.assertTrue((destination / "image_cal.fits").exists())
            with patch("core.mast.urllib.request.urlopen") as urlopen:
                retry = DownloadJob([product], folder, "NGC300")
                retry.run()
            self.assertEqual(retry.snapshot()["errors"], [])
            self.assertEqual(retry.snapshot()["skipped"], 1)
            urlopen.assert_not_called()

    def test_download_reports_conversion_failure_and_keeps_asdf(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "image_cal.asdf"
            write_roman_image(source)
            content = source.read_bytes()
            product = {
                "dataURI": "mast:ROMAN/product/image_cal.asdf",
                "productFilename": "image_cal.asdf",
                "size": len(content),
                "_mission": "ROMAN",
                "_obsid": "123",
            }
            response = BytesIO(content)
            response.headers = {"Content-Length": str(len(content))}
            with (
                patch("core.mast.urllib.request.urlopen", return_value=response),
                patch("telescope.ROMAN.convert_ROMAN._fits_wcs", side_effect=ValueError("WCS invalide")),
            ):
                job = DownloadJob([product], folder, "NGC300")
                job.run()
            self.assertIn("WCS invalide", job.snapshot()["errors"][0])
            destination = job.destination(product)
            self.assertTrue((destination / "image_cal.asdf").exists())
            self.assertFalse((destination / "image_cal.fits").exists())

    def test_parallel_conversions_are_serialized_and_wait_is_cancellable(self):
        started = threading.Event()
        second_download = threading.Event()
        second_conversion = threading.Event()
        release = threading.Event()
        products = [{
            "dataURI": f"mast:ROMAN/product/image{index}_cal.asdf",
            "productFilename": f"image{index}_cal.asdf",
            "_mission": "ROMAN",
            "_obsid": "123",
        } for index in range(2)]

        def fake_download(product, destination, **kwargs):
            if product["productFilename"] == "image1_cal.asdf":
                second_download.set()
            return "Téléchargé", destination / product["productFilename"]

        def fake_convert(path, cancellation):
            if started.is_set():
                second_conversion.set()
            started.set()
            if not release.wait(5):
                raise TimeoutError("Conversion bloquée dans le test.")
            cancellation.check()

        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob(products, folder, "NGC300", parallel=True)
            with (
                patch("core.downloads.download_product", side_effect=fake_download),
                patch("telescope.ROMAN.convert_ROMAN.convert_roman_asdf", side_effect=fake_convert),
            ):
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(started.wait(5))
                    self.assertTrue(second_download.wait(5))
                    self.assertFalse(second_conversion.wait(0.3))
                    job.cancel()
                finally:
                    release.set()
                    worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertFalse(second_conversion.is_set())
            self.assertEqual(job.snapshot()["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
