import json
import tempfile
import threading
import time
import unittest
import urllib.parse
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.mast import (
    MastRequestCancellation,
    MastRequestCancelled,
    is_science_image_observation,
    mission_matches,
    search_observations,
)


def response(payload):
    result = BytesIO(json.dumps(payload).encode("utf-8"))
    result.headers = {"Content-Type": "application/json"}
    return result


def wait_for_search(job):
    deadline = time.monotonic() + 5
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)


class MastSearchTests(unittest.TestCase):
    def test_target_cache_is_not_replaced_by_coordinate_cache(self):
        observations = [{
            "obsid": "1", "obs_collection": "JWST", "instrument_name": "NIRCAM",
            "dataproduct_type": "image", "calib_level": 3,
        }]
        cached = {"ra": 10.0, "dec": 20.0, "canonical": "M16",
                  "observations": observations}
        release = threading.Event()

        def target_cache(**kwargs):
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            return cached

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        with tempfile.TemporaryDirectory() as folder, \
             patch("core.siril.get_data_directory", return_value=folder), \
             patch("core.database.get_cached_search_by_target", side_effect=target_cache), \
             patch("core.database.get_cached_search_observations", return_value=[]) as coordinates, \
             patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False)):
            app = AppTest.from_file(str(page)).run()
            job = None
            try:
                app.button(key="FormSubmitter:search_form-🔍 Rechercher dans MAST").click().run()
                job = app.session_state["mast_search_job"]
            finally:
                release.set()
                if job:
                    wait_for_search(job)
            self.assertEqual(job["status"], "completed")
            self.assertEqual(job["result"]["observations"], observations)
            coordinates.assert_not_called()
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["observations"], observations)

    def test_waits_for_completion_and_collects_all_intersecting_observations(self):
        observations = [
            {
                "obsid": "1", "obs_collection": "HST", "dataproduct_type": "image",
                "calib_level": 2, "s_ra": 11.2,
                "s_region": "POLYGON ICRS 10.05 0 11.3 0 11.3 0.1 10.05 0.1",
            },
            {
                "obsid": "2", "obs_collection": "JWST", "dataproduct_type": "image",
                "calib_level": 3,
            },
        ]
        replies = [
            {"status": "EXECUTING", "data": []},
            {"status": "COMPLETE", "data": observations[:1],
             "paging": {"page": 1, "pagesFiltered": 2, "rowsFiltered": 2}},
            {"status": "EXECUTING", "data": []},
            {"status": "COMPLETE", "data": observations[1:],
             "paging": {"page": 2, "pagesFiltered": 2, "rowsFiltered": 2}},
        ]
        requests = []
        pages = []

        def urlopen(request, timeout):
            requests.append(json.loads(urllib.parse.parse_qs(request.data.decode())["request"][0]))
            return response(replies.pop(0))

        with patch("core.mast.urllib.request.urlopen", side_effect=urlopen), \
             patch("core.mast.time.sleep") as sleep:
            found = search_observations(10, 0, 0.1, page_callback=pages.append)

        self.assertEqual(found, observations)
        self.assertEqual(pages, [observations[:1], observations[1:]])
        self.assertEqual([request["page"] for request in requests], [1, 1, 2, 2])
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(requests[2], requests[3])
        self.assertTrue(all(request["service"] == "Mast.Caom.Cone" for request in requests))
        self.assertTrue(all(request["params"] == {"ra": 10, "dec": 0, "radius": 0.1}
                            for request in requests))
        self.assertEqual(sleep.call_count, 2)
        self.assertTrue(all(mission_matches(item, "Toutes") and
                            is_science_image_observation(item) for item in found))

    def test_cancellation_interrupts_polling(self):
        cancellation = MastRequestCancellation()
        received = threading.Event()
        result = []
        wait = cancellation.wait

        def urlopen(request, timeout):
            return response({"status": "EXECUTING"})

        def wait_for_cancel(seconds):
            received.set()
            wait(seconds)

        def run():
            try:
                search_observations(10, 0, 0.1, cancellation=cancellation)
            except MastRequestCancelled:
                result.append("cancelled")

        with patch("core.mast.urllib.request.urlopen", side_effect=urlopen), \
             patch.object(cancellation, "wait", side_effect=wait_for_cancel):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(received.wait(2))
                cancellation.cancel()
                thread.join(2)
                self.assertFalse(thread.is_alive())
                self.assertEqual(result, ["cancelled"])
            finally:
                cancellation.cancel()
                thread.join(2)

    def test_incomplete_or_failed_later_page_is_not_reported_as_success(self):
        first = {"status": "COMPLETE", "data": [{"obsid": "1"}],
                 "paging": {"page": 1, "pagesFiltered": 2, "rowsFiltered": 2}}
        bad_pages = (
            {"status": "ERROR", "msg": "service indisponible"},
            {"status": "COMPLETE", "data": [],
             "paging": {"page": 2, "pagesFiltered": 2, "rowsFiltered": 2}},
            {"status": "COMPLETE", "data": []},
        )
        for bad in bad_pages:
            with self.subTest(bad=bad), \
                 patch("core.mast.urllib.request.urlopen", side_effect=[
                     response(first), response(bad)
                 ]):
                pages = []
                with self.assertRaises(RuntimeError):
                    search_observations(10, 0, 0.1, page_callback=pages.append)
                self.assertEqual(pages, [[{"obsid": "1"}]])

    def test_counts_are_updated_per_page_using_the_final_filters(self):
        def image(collection, level=2):
            return {"obs_collection": collection, "dataproduct_type": "image",
                    "calib_level": level}

        pages = [
            [image("HST"), image("Hubble"), image("TESS"), image("JWST", 1)],
            [image("JWST", 3), image("HST")],
        ]
        second_page_requested = threading.Event()
        continue_search = threading.Event()

        def request_page(payload, timeout, cancellation):
            page = payload["page"]
            if page == 2:
                second_page_requested.set()
                if not continue_search.wait(5):
                    raise RuntimeError("Délai du test dépassé")
            return {
                "status": "COMPLETE",
                "data": pages[page - 1],
                "paging": {"page": page, "pagesFiltered": 2, "rowsFiltered": 6},
            }

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page)).run()
        app.text_input[0].set_value("10, 0")
        job = None
        with patch("core.mast._mast_request_page", side_effect=request_page):
            try:
                app.button(key="FormSubmitter:search_form-🔍 Rechercher dans MAST").click().run()
                self.assertTrue(second_page_requested.wait(5))
                job = app.session_state["mast_search_job"]
                self.assertEqual(job["status"], "running")
                self.assertEqual(job["counts"], {"HST": 2})
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(
                    app.dataframe[0].value.to_dict("records"),
                    [{"Télescope": "HST", "Observations trouvées": 2}],
                )
            finally:
                continue_search.set()
                if job:
                    wait_for_search(job)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["counts"], {"HST": 3, "JWST": 1})
        self.assertEqual(len(job["result"]["observations"]), 4)

    def test_counts_respect_selected_mission(self):
        observations = [
            {"obs_collection": telescope, "dataproduct_type": "image", "calib_level": 2}
            for telescope in ("HST", "JWST")
        ]
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page)).run()
        app.text_input[0].set_value("10, 0")
        app.selectbox[0].select("HST (Hubble Space Telescope)")
        release = threading.Event()

        def request_page(payload, timeout, cancellation):
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            return {"status": "COMPLETE", "data": observations}

        job = None
        with patch("core.mast._mast_request_page", side_effect=request_page):
            try:
                app.button(key="FormSubmitter:search_form-🔍 Rechercher dans MAST").click().run()
                job = app.session_state["mast_search_job"]
            finally:
                release.set()
                if job:
                    wait_for_search(job)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["counts"], {"HST": 1})
        self.assertEqual(job["result"]["observations"], observations[:1])

    def test_progress_table_displays_live_counts(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        job = {
            "cancellation": MastRequestCancellation(),
            "counts": {},
            "status": "running",
        }
        app.session_state["mast_search_job"] = job
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(app.dataframe[0].value.empty)
        job["counts"] = {"HST": 2, "JWST": 1}
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(
            app.dataframe[0].value.to_dict("records"),
            [{"Télescope": "HST", "Observations trouvées": 2},
             {"Télescope": "JWST", "Observations trouvées": 1}],
        )

    def test_completed_empty_search_is_empty(self):
        payload = {"status": "COMPLETE", "data": [],
                   "paging": {"page": 1, "pagesFiltered": 0, "rowsFiltered": 0}}
        with patch("core.mast.urllib.request.urlopen", return_value=response(payload)):
            self.assertEqual(search_observations(10, 0, 0.1), [])

    def test_executing_request_that_times_out_is_not_reported_as_empty(self):
        with patch("core.mast._mast_request_page", return_value={"status": "EXECUTING"}), \
             patch("core.mast.time.monotonic", side_effect=[0, 0, 601]):
            with self.assertRaisesRegex(RuntimeError, "délai"):
                search_observations(10, 0, 0.1)


if __name__ == "__main__":
    unittest.main()
