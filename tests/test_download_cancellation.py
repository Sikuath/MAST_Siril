import tempfile
import threading
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.downloads import DownloadJob, load_pending_download
from core.mast import DownloadCancellation, DownloadCancelled, download_product


FITS_DATA = (b"SIMPLE  =".ljust(80) + b"END".ljust(80)).ljust(2880, b" ")


def product(name):
    return {
        "dataURI": f"mast:JWST/product/{name}",
        "productFilename": name,
        "size": len(FITS_DATA),
        "_mission": "JWST",
        "_obsid": "123",
    }


def response(data):
    result = BytesIO(data)
    result.headers = {"Content-Length": str(len(data))}
    return result


class DownloadCancellationTests(unittest.TestCase):
    def test_cancel_before_download_does_not_open_network(self):
        cancellation = DownloadCancellation()
        cancellation.cancel()
        with tempfile.TemporaryDirectory() as folder:
            with patch("core.mast.urllib.request.urlopen") as urlopen:
                with self.assertRaises(DownloadCancelled):
                    download_product(product("a.fits"), Path(folder), cancellation=cancellation)
            urlopen.assert_not_called()

    def test_cancel_during_batch_keeps_completed_file_and_removes_partial(self):
        reading = threading.Event()
        resume = threading.Event()

        class BlockingResponse(BytesIO):
            headers = {"Content-Length": str(len(FITS_DATA))}

            def read1(self, size):
                if self.tell():
                    reading.set()
                    if not resume.wait(5):
                        raise TimeoutError("test timed out")
                return super().read1(min(size, 1024))

        products = [product("first.fits"), product("second.fits"), product("third.fits")]
        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob(products, folder, "M16")
            with patch("core.mast.urllib.request.urlopen", side_effect=[
                response(FITS_DATA), BlockingResponse(FITS_DATA),
            ]) as urlopen:
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(reading.wait(5))
                    destination = Path(folder) / "M16" / "JWST" / "123"
                    self.assertTrue((destination / "second.fits.part").exists())
                    job.cancel()
                finally:
                    resume.set()
                    worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(urlopen.call_count, 2)
            self.assertEqual((destination / "first.fits").read_bytes(), FITS_DATA)
            self.assertFalse((destination / "second.fits").exists())
            self.assertFalse((destination / "second.fits.part").exists())
            self.assertFalse((destination / "third.fits").exists())
            state = job.snapshot()
            self.assertEqual(state["status"], "cancelled")
            self.assertEqual(state["downloaded"], 1)
            self.assertEqual(state["errors"], [])

    def test_pause_keeps_partial_file_and_resume_requests_the_remaining_bytes(self):
        reading = threading.Event()
        resume = threading.Event()
        split = 1024

        class BlockingResponse(BytesIO):
            headers = {"Content-Length": str(len(FITS_DATA))}

            def read1(self, size):
                if self.tell():
                    reading.set()
                    if not resume.wait(5):
                        raise TimeoutError("test timed out")
                return super().read1(min(size, split))

        class RangeResponse(BytesIO):
            status = 206
            headers = {"Content-Length": str(len(FITS_DATA) - split)}

        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "state" / "pending.json"
            job = DownloadJob([product("a.fits")], folder, "M16", state_file)
            with patch("core.mast.urllib.request.urlopen", return_value=BlockingResponse(FITS_DATA)):
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(reading.wait(5))
                    job.pause()
                finally:
                    resume.set()
                    worker.join(5)
            part = Path(folder) / "M16" / "JWST" / "123" / "a.fits.part"
            self.assertEqual(job.snapshot()["status"], "paused")
            self.assertEqual(part.stat().st_size, split)
            pending = load_pending_download(state_file)
            self.assertEqual(pending["status"], "paused")

            resumed = DownloadJob(pending["products"], pending["root"], pending["target"], state_file)
            with patch(
                "core.mast.urllib.request.urlopen",
                return_value=RangeResponse(FITS_DATA[split:]),
            ) as urlopen:
                resumed.run()
            self.assertEqual(urlopen.call_args.args[0].get_header("Range"), f"bytes={split}-")
            self.assertEqual(resumed.snapshot()["status"], "completed")
            self.assertEqual((part.parent / "a.fits").read_bytes(), FITS_DATA)
            self.assertFalse(part.exists())
            self.assertIsNone(load_pending_download(state_file))

    def test_failure_is_reported_and_next_product_is_downloaded(self):
        broken = product("broken.fits")
        del broken["dataURI"]
        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob([broken, product("valid.fits")], folder, "M16")
            with patch("core.mast.urllib.request.urlopen", return_value=response(FITS_DATA)):
                job.run()
            state = job.snapshot()
            self.assertEqual(state["status"], "completed")
            self.assertEqual(state["downloaded"], 1)
            self.assertEqual(len(state["errors"]), 1)
            self.assertIn("dataURI", state["errors"][0])

    def test_cancel_during_connection_timeout_is_not_reported_as_failure(self):
        connecting = threading.Event()
        resume = threading.Event()

        def delayed_timeout(*args, **kwargs):
            connecting.set()
            if not resume.wait(5):
                raise RuntimeError("test timed out")
            raise TimeoutError("MAST ne répond pas")

        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob([product("image.fits")], folder, "M16")
            with patch("core.mast.urllib.request.urlopen", side_effect=delayed_timeout):
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(connecting.wait(5))
                    job.cancel()
                finally:
                    resume.set()
                    worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(job.snapshot()["status"], "cancelled")
            self.assertEqual(job.snapshot()["errors"], [])

    def test_stop_button_cancels_the_active_download(self):
        reading = threading.Event()
        resume = threading.Event()

        class BlockingResponse(BytesIO):
            headers = {"Content-Length": str(len(FITS_DATA))}

            def read1(self, size):
                reading.set()
                if not resume.wait(5):
                    raise TimeoutError("test timed out")
                return super().read1(size)

        with tempfile.TemporaryDirectory() as folder:
            page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
            app = AppTest.from_file(str(page), default_timeout=10)
            app.session_state["products"] = [product("image_i2d.fits")]
            app.session_state["products_key"] = "123"
            app.session_state["product_editor_123"] = {
                "edited_rows": {0: {"Télécharger": True}},
                "added_rows": [],
                "deleted_rows": [],
            }
            app.session_state["download_root"] = folder
            app.run()
            with patch(
                "core.mast.urllib.request.urlopen",
                return_value=BlockingResponse(FITS_DATA),
            ):
                try:
                    next(b for b in app.button if "Télécharger la sélection" in b.label).click().run()
                    self.assertTrue(reading.wait(5))
                    next(b for b in app.button if "Arrêter le téléchargement" in b.label).click().run()
                    job = app.session_state["download_job"]
                    self.assertTrue(job.cancellation.cancelled)
                finally:
                    resume.set()
                deadline = time.monotonic() + 5
                while job.snapshot()["status"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.01)
                app.run()
                self.assertEqual(job.snapshot()["status"], "cancelled")
                self.assertTrue(any("Téléchargement arrêté" in w.value for w in app.warning))
                self.assertFalse(app.exception)


if __name__ == "__main__":
    unittest.main()
