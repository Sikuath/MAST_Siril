import json
import tempfile
import threading
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core import database
from core.downloads import DownloadJob, load_pending_download
from core.diagnostics import DiagnosticLog, WorkflowLog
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
    def test_workflow_log_survives_pause_and_records_resumed_download(self):
        with tempfile.TemporaryDirectory() as folder:
            log = WorkflowLog.create(folder)
            DiagnosticLog(workflow_log=log, stage="MAST").info("Recherche M16")
            state_file = Path(folder) / "pending.json"
            job = DownloadJob(
                [product("image.fits")], folder, "M16", state_file, workflow_log=log
            )
            job.pause()
            job.run()
            pending = load_pending_download(state_file)
            self.assertEqual(pending["workflow_log"], str(log.path))
            resumed_log = WorkflowLog(pending["workflow_log"])
            resumed = DownloadJob(
                pending["products"], pending["root"], pending["target"],
                state_file, workflow_log=resumed_log,
            )
            with patch("core.mast.urllib.request.urlopen", return_value=response(FITS_DATA)):
                resumed.run()
            text = log.path.read_text(encoding="utf-8")
            self.assertIn("[MAST] [INFO] Recherche M16", text)
            self.assertIn("état=paused", text)
            self.assertIn("état=completed", text)
            self.assertIn("image.fits", text)
            self.assertIsNone(resumed_log.error)

    def test_workflow_log_reports_write_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            log = WorkflowLog(Path(folder))
            log.write("MAST", "message")
            self.assertIsNotNone(log.error)

    def test_app_offers_to_resume_interrupted_download_on_open(self):
        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "pending.json"
            state_file.write_text(
                json.dumps(
                    {
                        "status": "running",
                        "root": folder,
                        "target": "M16",
                        "products": [product("image.fits")],
                        "parallel": False,
                    }
                ),
                encoding="utf-8",
            )
            app_file = Path(__file__).resolve().parents[1] / "app.py"
            with (
                patch("ui.download_resume.PENDING_DOWNLOAD_FILE", state_file),
                patch("core.downloads.PENDING_DOWNLOAD_FILE", state_file),
            ):
                app = AppTest.from_file(str(app_file), default_timeout=10).run()

        self.assertFalse(app.exception)
        self.assertTrue(any("a été interrompu" in info.value for info in app.info))
        self.assertTrue(
            any(
                "Reprendre le téléchargement" in button.label
                for button in app.button
            )
        )

    def test_app_restores_workflow_log_when_resuming_after_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            log = WorkflowLog.create(folder)
            log.write("MAST", "Recherche précédente")
            state_file = Path(folder) / "pending.json"
            state_file.write_text(json.dumps({
                "status": "paused",
                "root": folder,
                "target": "M16",
                "products": [product("image.fits")],
                "workflow_log": str(log.path),
            }), encoding="utf-8")
            app_file = Path(__file__).resolve().parents[1] / "app.py"
            with (
                patch("ui.download_resume.PENDING_DOWNLOAD_FILE", state_file),
                patch("core.downloads.PENDING_DOWNLOAD_FILE", state_file),
                patch("core.siril.get_data_directory", return_value=folder),
                patch("core.downloads.download_product", return_value=("Téléchargé", Path(folder) / "image.fits")),
            ):
                app = AppTest.from_file(str(app_file), default_timeout=10).run()
                next(button for button in app.button if "Reprendre le téléchargement" in button.label).click().run()
                job = app.session_state["download_job"]
                deadline = time.monotonic() + 5
                while job.snapshot()["status"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(job.snapshot()["status"], "completed")
                self.assertEqual(app.session_state["workflow_log"].path, log.path)
                self.assertFalse(app.exception)
            self.assertIn("image.fits", log.path.read_text(encoding="utf-8"))

    def test_parallel_downloads_are_limited_to_one_hundred_and_progress_is_combined(self):
        started = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        counts = {"active": 0, "max": 0, "started": 0}

        def fake_download(item, destination, progress_callback, cancellation, bytes_callback, size_callback):
            with lock:
                counts["active"] += 1
                counts["started"] += 1
                counts["max"] = max(counts["max"], counts["active"])
            progress_callback(0.5)
            bytes_callback(100)
            with lock:
                if counts["started"] == 100:
                    started.set()
            try:
                if not release.wait(5):
                    raise TimeoutError("test timed out")
                cancellation.check()
                return "Téléchargé", destination / item["productFilename"]
            finally:
                with lock:
                    counts["active"] -= 1

        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob(
                [product(f"{i}.fits") for i in range(101)], folder, "M16", parallel=True
            )
            with patch("core.downloads.download_product", side_effect=fake_download):
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(started.wait(5))
                    state = job.snapshot()
                    self.assertEqual(len(state["active_files"]), 100)
                    self.assertAlmostEqual(state["progress"], 50 / 101)
                    self.assertEqual(counts["started"], 100)
                finally:
                    release.set()
                    worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(counts["max"], 100)
            self.assertEqual(job.snapshot()["downloaded"], 101)
            self.assertAlmostEqual(job.snapshot()["progress"], 1.0)

    def test_parallel_roman_downloads_use_the_same_limit_as_other_missions(self):
        started = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        counts = {"active": 0, "max": 0}
        products = [product(f"{i}.fits") for i in range(8)]
        for item in products:
            item["_mission"] = "ROMAN"

        def fake_download(item, destination, progress_callback, cancellation, bytes_callback, size_callback):
            with lock:
                counts["active"] += 1
                counts["max"] = max(counts["max"], counts["active"])
                if counts["active"] == 8:
                    started.set()
            try:
                if not release.wait(5):
                    raise TimeoutError("test timed out")
                cancellation.check()
                return "Téléchargé", destination / item["productFilename"]
            finally:
                with lock:
                    counts["active"] -= 1

        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob(products, folder, "NGC1433", parallel=True)
            with patch("core.downloads.download_product", side_effect=fake_download):
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(started.wait(5))
                    self.assertEqual(len(job.snapshot()["active_files"]), 8)
                    self.assertEqual(counts["max"], 8)
                finally:
                    release.set()
                    worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(job.snapshot()["downloaded"], 8)

    def test_parallel_duplicate_destinations_do_not_download_simultaneously(self):
        reading = threading.Event()
        release = threading.Event()

        class BlockingResponse(BytesIO):
            headers = {"Content-Length": str(len(FITS_DATA))}

            def read1(self, size):
                reading.set()
                if not release.wait(5):
                    raise TimeoutError("test timed out")
                return super().read1(size)

        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob([product("a.fits"), product("a.fits")], folder, "M16", parallel=True)
            with patch("core.mast.urllib.request.urlopen", return_value=BlockingResponse(FITS_DATA)) as urlopen, \
                 patch("core.mast.remote_product_size", return_value=len(FITS_DATA)):
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(reading.wait(5))
                    self.assertEqual(len(job.snapshot()["active_files"]), 1)
                finally:
                    release.set()
                    worker.join(5)
                self.assertEqual(urlopen.call_count, 1)
            self.assertFalse(worker.is_alive())
            state = job.snapshot()
            self.assertEqual((state["downloaded"], state["skipped"]), (1, 1))
            self.assertEqual(state["errors"], [])

    def test_parallel_failure_does_not_stop_other_files(self):
        broken = product("broken.fits")
        del broken["dataURI"]
        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob(
                [broken, product("a.fits"), product("b.fits")],
                folder, "M16", parallel=True,
            )
            with patch(
                "core.mast.urllib.request.urlopen",
                side_effect=lambda *a, **k: response(FITS_DATA),
            ):
                job.run()
            state = job.snapshot()
            self.assertEqual(state["downloaded"], 2)
            self.assertEqual(len(state["errors"]), 1)
            self.assertIn("dataURI", state["errors"][0])
            self.assertEqual(state["progress"], 1.0)

    def test_parallel_pause_resume_and_cancel_manage_all_partial_files(self):
        split = 1024
        for paused in (True, False):
            with self.subTest(paused=paused), tempfile.TemporaryDirectory() as folder:
                reading = threading.Event()
                release = threading.Event()
                lock = threading.Lock()
                count = [0]

                class BlockingResponse(BytesIO):
                    headers = {"Content-Length": str(len(FITS_DATA))}

                    def read1(self, size):
                        if self.tell():
                            with lock:
                                count[0] += 1
                                if count[0] == 100:
                                    reading.set()
                            if not release.wait(5):
                                raise TimeoutError("test timed out")
                        return super().read1(min(size, split))

                class RangeResponse(BytesIO):
                    status = 206
                    headers = {"Content-Length": str(len(FITS_DATA) - split),
                               "Content-Range": f"bytes {split}-{len(FITS_DATA) - 1}/{len(FITS_DATA)}"}

                state_file = Path(folder) / "pending.json"
                products = [product(f"{i}.fits") for i in range(101)]
                job = DownloadJob(products, folder, "M16", state_file, parallel=True)
                queued_part = job.destination(products[-1]) / "100.fits.part"
                queued_part.parent.mkdir(parents=True)
                queued_part.write_bytes(FITS_DATA[:split])
                with patch("core.mast.urllib.request.urlopen", side_effect=lambda *a, **k: BlockingResponse(FITS_DATA)), \
                     patch("core.mast.remote_product_size", return_value=len(FITS_DATA)):
                    worker = threading.Thread(target=job.run)
                    worker.start()
                    try:
                        self.assertTrue(reading.wait(5))
                        job.pause() if paused else job.cancel()
                    finally:
                        release.set()
                        worker.join(5)
                self.assertFalse(worker.is_alive())
                parts = [job.destination(item) / (item["productFilename"] + ".part") for item in products]
                self.assertEqual([part.exists() for part in parts], [paused] * 101)
                self.assertEqual(job.snapshot()["errors"], [])
                if not paused:
                    self.assertEqual(job.snapshot()["status"], "cancelled")
                    self.assertIsNone(load_pending_download(state_file))
                    continue
                pending = load_pending_download(state_file)
                self.assertTrue(pending["parallel"])
                self.assertEqual(job.snapshot()["status"], "paused")
                resumed = DownloadJob(
                    pending["products"], pending["root"], pending["target"],
                    state_file, parallel=pending["parallel"],
                )
                with patch(
                    "core.mast.urllib.request.urlopen",
                    side_effect=lambda *a, **k: RangeResponse(FITS_DATA[split:]),
                ) as urlopen, patch("core.mast.remote_product_size", return_value=len(FITS_DATA)):
                    resumed.run()
                self.assertEqual(urlopen.call_count, 101)
                self.assertTrue(all(call.args[0].get_header("Range") == f"bytes={split}-"
                                    for call in urlopen.call_args_list))
                self.assertEqual(resumed.snapshot()["downloaded"], 101)
                self.assertEqual(resumed.snapshot()["status"], "completed")
                self.assertTrue(all(part.with_suffix("").read_bytes() == FITS_DATA for part in parts))
                self.assertIsNone(load_pending_download(state_file))

    def test_speed_history_samples_new_bytes_and_stalls(self):
        with patch("core.downloads.time.monotonic", return_value=100) as clock:
            job = DownloadJob([], ".", "M16")
            job._record_bytes(3_000_000)
            clock.return_value = 102
            state = job.snapshot()
            self.assertEqual(state["speed_history"][-1], (0, 1_500_000))

            clock.return_value = 103
            self.assertEqual(job.snapshot()["speed_history"][-1], (0, 0))
            clock.return_value = 165
            history = job.snapshot()["speed_history"]
            self.assertEqual(history, [(0, 0)])

    def test_byte_callback_works_without_a_known_size_and_ignores_existing_files(self):
        data = response(FITS_DATA)
        data.headers = {}
        selected = product("image.fits")
        selected["size"] = 0
        received = []
        with tempfile.TemporaryDirectory() as folder:
            with patch("core.mast.urllib.request.urlopen", return_value=data):
                download_product(selected, Path(folder), bytes_callback=received.append)
            self.assertEqual(sum(received), len(FITS_DATA))
            received.clear()
            with patch("core.mast.remote_product_size", return_value=len(FITS_DATA)):
                download_product(selected, Path(folder), bytes_callback=received.append)
            self.assertEqual(received, [])

    def test_slow_download_does_not_use_the_short_cancellation_timeout(self):
        selected = product("slow-image.fits")

        def delayed_response(request, timeout):
            if timeout < 60:
                raise TimeoutError("timed out")
            return response(FITS_DATA)

        with tempfile.TemporaryDirectory() as folder:
            with patch("core.mast.urllib.request.urlopen", side_effect=delayed_response):
                result, path = download_product(
                    selected,
                    Path(folder),
                    cancellation=DownloadCancellation(),
                )
            self.assertEqual(result, "Téléchargé")
            self.assertEqual(path.read_bytes(), FITS_DATA)

    def test_incomplete_download_resumes_from_received_bytes(self):
        selected = product("interrupted-image.fits")
        split = len(FITS_DATA) // 2
        initial = response(FITS_DATA[:split])
        initial.headers = {"Content-Length": str(len(FITS_DATA))}

        class RangeResponse(BytesIO):
            status = 206
            headers = {"Content-Length": str(len(FITS_DATA) - split),
                       "Content-Range": f"bytes {split}-{len(FITS_DATA) - 1}/{len(FITS_DATA)}"}

        with tempfile.TemporaryDirectory() as folder:
            with patch(
                "core.mast.urllib.request.urlopen",
                side_effect=[initial, RangeResponse(FITS_DATA[split:])],
            ) as urlopen:
                result, path = download_product(selected, Path(folder))

            self.assertEqual(result, "Téléchargé")
            self.assertEqual(path.read_bytes(), FITS_DATA)
            self.assertEqual(urlopen.call_count, 2)
            self.assertEqual(
                urlopen.call_args_list[1].args[0].get_header("Range"),
                f"bytes={split}-",
            )

    def test_complete_partial_with_stale_cached_size_is_reused_and_cache_fixed(self):
        selected = product("image.fits")
        selected["size"] += 100
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(database, "DB_PATH", Path(folder) / "test.db"):
            database.init_database()
            search_id = database.save_search("target", 0.1, "JWST")
            database.save_observations(search_id, [{"obsid": "123"}])
            database.save_observation_products("123", [selected])
            job = DownloadJob([selected], folder, "M16")
            destination = job.destination(selected)
            destination.mkdir(parents=True)
            (destination / "image.fits.part").write_bytes(FITS_DATA)
            with patch("core.mast.remote_product_size", return_value=len(FITS_DATA)), \
                 patch("core.mast.urllib.request.urlopen") as urlopen:
                job.run()
            self.assertEqual(job.snapshot()["status"], "completed")
            self.assertEqual((destination / "image.fits").read_bytes(), FITS_DATA)
            urlopen.assert_not_called()
            self.assertEqual(selected["size"], len(FITS_DATA))
            self.assertEqual(database.get_observation_products("123")[0]["size"], len(FITS_DATA))

    def test_fresh_download_uses_server_size_instead_of_cached_size(self):
        selected = product("image.fits")
        selected["size"] += 100
        sizes = []
        with tempfile.TemporaryDirectory() as folder, \
             patch("core.mast.urllib.request.urlopen", return_value=response(FITS_DATA)):
            _, path = download_product(selected, Path(folder), size_callback=sizes.append)
            self.assertEqual(path.read_bytes(), FITS_DATA)
        self.assertEqual(sizes, [len(FITS_DATA)])

    def test_cache_update_error_is_reported_without_losing_download(self):
        selected = product("image.fits")
        selected["size"] += 100
        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob([selected], folder, "M16")
            with patch("core.mast.urllib.request.urlopen", return_value=response(FITS_DATA)), \
                 patch("core.downloads.update_product_size", side_effect=OSError("SQLite inaccessible")):
                job.run()
            self.assertEqual(job.snapshot()["status"], "error")
            self.assertIn("SQLite inaccessible", job.snapshot()["errors"][0])
            self.assertEqual((job.destination(selected) / "image.fits").read_bytes(), FITS_DATA)
            self.assertEqual(selected["size"], len(FITS_DATA) + 100)

    def test_invalid_content_range_does_not_append_or_delete_partial_file(self):
        selected = product("image.fits")
        partial = FITS_DATA[:1000]
        reply = response(FITS_DATA[1000:])
        reply.status = 206
        reply.headers["Content-Range"] = f"bytes 999-{len(FITS_DATA) - 1}/{len(FITS_DATA)}"
        with tempfile.TemporaryDirectory() as folder:
            part = Path(folder) / "image.fits.part"
            part.write_bytes(partial)
            with patch("core.mast.remote_product_size", return_value=len(FITS_DATA)), \
                 patch("core.mast.urllib.request.urlopen", return_value=reply):
                with self.assertRaisesRegex(RuntimeError, "reprise incohérente"):
                    download_product(selected, Path(folder))
            self.assertEqual(part.read_bytes(), partial)

    def test_partial_file_is_kept_for_resume_after_automatic_retries(self):
        selected = product("interrupted-image.fits")

        def partial_response(request, timeout):
            range_header = request.get_header("Range")
            offset = int(range_header[6:-1]) if range_header else 0
            remaining = FITS_DATA[offset:]
            response_data = BytesIO(remaining[: max(1, len(remaining) // 2)])
            response_data.status = 206 if range_header else 200
            response_data.headers = {"Content-Length": str(len(remaining))}
            if range_header:
                response_data.headers["Content-Range"] = (
                    f"bytes {offset}-{len(FITS_DATA) - 1}/{len(FITS_DATA)}"
                )
            return response_data

        with tempfile.TemporaryDirectory() as folder:
            with patch(
                "core.mast.urllib.request.urlopen",
                side_effect=partial_response,
            ) as urlopen:
                with self.assertRaisesRegex(RuntimeError, "Téléchargement interrompu"):
                    download_product(selected, Path(folder))

            part = Path(folder) / "interrupted-image.fits.part"
            self.assertTrue(part.exists())
            self.assertGreater(part.stat().st_size, 0)
            partial_size = part.stat().st_size
            self.assertEqual(urlopen.call_count, 3)

            def finish_response(request, timeout):
                offset = int(request.get_header("Range")[6:-1])
                response_data = BytesIO(FITS_DATA[offset:])
                response_data.status = 206
                response_data.headers = {
                    "Content-Length": str(len(FITS_DATA) - offset),
                    "Content-Range": f"bytes {offset}-{len(FITS_DATA) - 1}/{len(FITS_DATA)}",
                }
                return response_data

            with patch("core.mast.remote_product_size", return_value=len(FITS_DATA)), patch(
                "core.mast.urllib.request.urlopen",
                side_effect=finish_response,
            ) as urlopen:
                result, path = download_product(selected, Path(folder))

            self.assertEqual(result, "Téléchargé")
            self.assertEqual(path.read_bytes(), FITS_DATA)
            self.assertEqual(
                urlopen.call_args.args[0].get_header("Range"),
                f"bytes={partial_size}-",
            )

    def test_cancel_closes_active_response_and_unblocks_download(self):
        reading = threading.Event()
        closed = threading.Event()

        class BlockingResponse(BytesIO):
            headers = {"Content-Length": str(len(FITS_DATA))}

            def read1(self, size):
                reading.set()
                if not closed.wait(5):
                    raise TimeoutError("test timed out")
                return super().read1(size)

            def close(self):
                closed.set()
                super().close()

        with tempfile.TemporaryDirectory() as folder:
            job = DownloadJob([product("blocked.fits")], folder, "M16")
            with patch("core.mast.urllib.request.urlopen", return_value=BlockingResponse(FITS_DATA)):
                worker = threading.Thread(target=job.run)
                worker.start()
                try:
                    self.assertTrue(reading.wait(5))
                    job.cancel()
                finally:
                    worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(job.snapshot()["status"], "cancelled")
            self.assertEqual(job.snapshot()["errors"], [])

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
            headers = {"Content-Length": str(len(FITS_DATA) - split),
                       "Content-Range": f"bytes {split}-{len(FITS_DATA) - 1}/{len(FITS_DATA)}"}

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
            with patch.object(resumed, "_record_bytes", wraps=resumed._record_bytes) as record:
                with patch(
                    "core.mast.urllib.request.urlopen",
                    return_value=RangeResponse(FITS_DATA[split:]),
                ) as urlopen, patch("core.mast.remote_product_size", return_value=len(FITS_DATA)):
                    resumed.run()
            self.assertEqual(urlopen.call_args.args[0].get_header("Range"), f"bytes={split}-")
            self.assertEqual(sum(call.args[0] for call in record.call_args_list), len(FITS_DATA) - split)
            self.assertEqual(resumed.snapshot()["status"], "completed")
            self.assertEqual((part.parent / "a.fits").read_bytes(), FITS_DATA)
            self.assertFalse(part.exists())
            self.assertIsNone(load_pending_download(state_file))

    def test_failure_is_reported_and_next_product_is_downloaded(self):
        broken = product("broken.fits")

        def fake_download(item, destination, **kwargs):
            if item["productFilename"] == "broken.fits":
                raise RuntimeError("network interrupted")
            return "Téléchargé", destination / item["productFilename"]

        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "pending.json"
            job = DownloadJob(
                [broken, product("valid.fits")],
                folder,
                "M16",
                state_file=state_file,
            )
            with patch("core.downloads.download_product", side_effect=fake_download):
                job.run()
            state = job.snapshot()
            self.assertEqual(state["status"], "error")
            self.assertEqual(state["downloaded"], 1)
            self.assertEqual(len(state["errors"]), 1)
            self.assertIn("network interrupted", state["errors"][0])
            self.assertEqual(job.failed_products, [broken])
            pending = load_pending_download(state_file)
            self.assertEqual(pending["products"], [broken])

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
            page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
            next(c for c in app.checkbox if "Téléchargement parallèle" in c.label).check().run()
            with patch(
                "core.mast.urllib.request.urlopen",
                return_value=BlockingResponse(FITS_DATA),
            ):
                try:
                    next(b for b in app.button if "Télécharger la sélection" in b.label).click().run()
                    self.assertTrue(reading.wait(5))
                    app.run()
                    self.assertTrue(any("Débit réseau" in c.value for c in app.caption))
                    terminal = next(m.value for m in app.markdown if "mosaic-terminal" in m.value)
                    self.assertIn("image_i2d.fits", terminal)
                    self.assertFalse(app.exception)
                    self.assertEqual(len(app.get("vega_lite_chart")), 1)
                    next(b for b in app.button if "Arrêter le téléchargement" in b.label).click().run()
                    job = app.session_state["download_job"]
                    self.assertTrue(job.parallel)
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
