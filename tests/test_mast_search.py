import json
import tempfile
import threading
import time
import unittest
import urllib.parse
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from core import database
from core.database import get_observation_file_types, save_observation_file_types
from core.mast import (
    MastRequestCancellation,
    MastRequestCancelled,
    get_products,
    is_science_image_observation,
    mission_matches,
    search_observations,
)
from ui.pages.recherche_mast import filter_observations_by_file_type, run_mast_search


def response(payload):
    result = BytesIO(json.dumps(payload).encode("utf-8"))
    result.headers = {"Content-Type": "application/json"}
    return result


def wait_for_search(job):
    deadline = time.monotonic() + 5
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)


class FileTypeFilterTests(unittest.TestCase):
    def test_old_search_cache_without_primary_file_is_refreshed(self):
        old = {"obsid": "1", "obs_collection": "ROMAN", "dataproduct_type": "image",
               "calib_level": 2, "instrument_name": "WFI"}
        fresh = {**old, "dataURL": "mast:ROMAN/product/r_cal.asdf"}
        cached = {"ra": 10.0, "dec": 20.0, "canonical": "M16", "observations": [old]}
        job = {
            "target": "M16", "radius": 0.1, "mission": "NGRST (Nancy Grace Roman Space Telescope)",
            "file_type": "CAL", "diagnostic_log": Mock(),
            "cancellation": MastRequestCancellation(), "counts": {},
        }
        with patch("ui.pages.recherche_mast.get_cached_search_by_target", return_value=cached), \
             patch("ui.pages.recherche_mast.resolve_target_or_coordinates",
                   return_value=(10.0, 20.0, "M16")), \
             patch("ui.pages.recherche_mast.get_cached_search_observations", return_value=[old]), \
             patch("ui.pages.recherche_mast.search_observations", return_value=[fresh]) as search, \
             patch("ui.pages.recherche_mast.save_search", return_value=1), \
             patch("ui.pages.recherche_mast.save_observations"):
            run_mast_search(job)
        search.assert_called_once()
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["result"]["observations"], [fresh])

    def test_primary_file_filters_each_supported_mission_without_product_queries(self):
        examples = (
            ("ROMAN", "WFI", "CAL", "r_cal.asdf", "r_coadd.asdf"),
            ("JWST", "NIRCAM", "I2D", "jw_i2d.fits", "jw_cal.fits"),
            ("HST", "ACS/WFC", "DRC", "hst_drc.fits", "hst_drz.fits"),
        )
        for mission, instrument, file_type, selected, excluded in examples:
            with self.subTest(mission=mission):
                observations = [
                    {"obsid": str(index), "obs_collection": mission,
                     "instrument_name": instrument, "filters": "F200W",
                     "dataproduct_type": "image", "calib_level": 2,
                     "dataURL": f"mast:{mission}/product/{filename}"}
                    for index, filename in enumerate((selected, excluded), 1)
                ]
                with patch("ui.pages.recherche_mast.get_products") as get_products:
                    found, labels = filter_observations_by_file_type(
                        observations, file_type, MastRequestCancellation(), Mock()
                    )
                self.assertEqual(found, observations[:1])
                self.assertEqual(labels, {"1": f"{file_type} (fichier principal)"})
                get_products.assert_not_called()

    def test_missing_primary_checks_products_and_reports_failures(self):
        observation = {
            "obsid": "1", "obs_collection": "JWST", "instrument_name": "NIRCAM",
            "dataproduct_type": "image", "calib_level": 2, "dataURL": None,
        }
        product = {"productType": "SCIENCE", "productFilename": "jw_cal.fits"}
        with patch("ui.pages.recherche_mast.get_observation_file_types", return_value=None), \
             patch("ui.pages.recherche_mast.get_observation_products", return_value=None), \
             patch("ui.pages.recherche_mast.save_observation_file_types"), \
             patch("ui.pages.recherche_mast.get_products", return_value=[product]) as fetch:
            found, labels = filter_observations_by_file_type(
                [observation], "CAL", MastRequestCancellation(), Mock()
            )
        self.assertEqual(found, [observation])
        self.assertEqual(labels, {"1": "CAL"})
        fetch.assert_called_once()

        with patch("ui.pages.recherche_mast.get_observation_file_types", return_value=None), \
             patch("ui.pages.recherche_mast.get_observation_products", return_value=None), \
             patch("ui.pages.recherche_mast.get_products", side_effect=RuntimeError("MAST indisponible")):
            with self.assertRaisesRegex(RuntimeError, "MAST indisponible"):
                filter_observations_by_file_type(
                    [observation], "CAL", MastRequestCancellation(), Mock()
                )

    def test_selected_type_is_used_in_the_search_and_first_table(self):
        observations = [
            {"obsid": str(index), "obs_collection": "ROMAN", "instrument_name": "WFI",
             "filters": "F158", "dataproduct_type": "image", "calib_level": 2,
             "dataURL": f"mast:ROMAN/product/r_{kind}.asdf"}
            for index, kind in enumerate(("cal", "coadd"), 1)
        ]
        release = threading.Event()

        def search(*args, **kwargs):
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            return observations

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        with tempfile.TemporaryDirectory() as folder, \
             patch("core.siril.get_data_directory", return_value=folder), \
             patch("core.database.get_cached_search_observations", return_value=None), \
             patch("core.database.save_search", return_value=1), \
             patch("core.database.save_observations") as save, \
             patch("core.mast.search_observations", side_effect=search), \
             patch("core.mast.get_products") as get_products:
            app = AppTest.from_file(str(page)).run()
            app.selectbox[0].select("NGRST (Nancy Grace Roman Space Telescope)").run()
            app.selectbox[1].select("CAL").run()
            app.text_input[0].set_value("55.5, -47.2")
            job = None
            try:
                app.button(key="FormSubmitter:search_form-🔍 Rechercher dans MAST").click().run()
                job = app.session_state["mast_search_job"]
            finally:
                release.set()
                if job:
                    wait_for_search(job)
            self.assertEqual(job["status"], "completed")
            self.assertEqual(job["file_type"], "CAL")
            save.assert_called_once_with(1, observations)
            app.run()
            self.assertFalse(app.exception)
            rows = json.loads(app.get("component_instance")[0].proto.json_args)["rows"]
            self.assertEqual([row["obsid"] for row in rows], ["1"])
            self.assertEqual(rows[0]["Types de fichiers"], "CAL (fichier principal)")
            get_products.assert_not_called()


class MastSearchTests(unittest.TestCase):
    def setUp(self):
        types_cache = patch("core.database.get_observation_file_types", return_value=None)
        types_save = patch("core.database.save_observation_file_types")
        self.types_cache = types_cache.start()
        self.types_save = types_save.start()
        self.addCleanup(types_cache.stop)
        self.addCleanup(types_save.stop)

    def test_get_products_forwards_cancellation_to_mast(self):
        cancellation = MastRequestCancellation()
        with patch("core.mast.mast_request", return_value=[]) as request:
            self.assertEqual(get_products("1", cancellation=cancellation), [])
        request.assert_called_once_with(
            "Mast.Caom.Products", {"obsid": "1"}, cancellation=cancellation,
            request_timeout=30, total_timeout=120,
        )

    def test_loads_scientific_file_types_automatically(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observations = [
            {"obsid": "1", "obs_collection": "JWST", "instrument_name": "NIRCAM",
             "filters": "F200W", "dataproduct_type": "image", "calib_level": 2},
            {"obsid": "2", "obs_collection": "HST", "instrument_name": "ACS/WFC",
             "filters": "F606W", "dataproduct_type": "image", "calib_level": 2},
            {"obsid": "3", "obs_collection": "ROMAN", "instrument_name": "WFI",
             "filters": "F158", "dataproduct_type": "image", "calib_level": 3,
             "intentType": "science", "dataURL": "mast:ROMAN/product/r_f158_coadd.asdf"},
        ]
        replies = {
            "1": [
                {"productType": "SCIENCE", "productFilename": "jw_image_i2d.fits"},
                {"productType": "SCIENCE", "productFilename": "jw_image_cal.fits"},
                {"productType": "PREVIEW", "productFilename": "preview.jpg"},
            ],
            "2": [
                {"productType": "SCIENCE", "productFilename": "hst_image_drz.fits.gz"},
                {"productType": "SCIENCE", "productFilename": "hst_image_flc.fits"},
                {"productType": "AUXILIARY", "productFilename": "hst_image_flt.fits"},
            ],
            "3": [
                {"productType": "SCIENCE", "productFilename": "r_f158_cal.asdf"},
                {"productType": "AUXILIARY", "productFilename": "r_f158_coadd.asdf"},
            ],
        }
        release = threading.Event()
        started = threading.Event()

        def fetch(obsid, cancellation=None):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            return replies[obsid]

        def cache(obsid, observation=None):
            if obsid == "2":
                return [{**product, "_obsid": "2"} for product in replies["2"]]
            return None

        with patch("core.database.get_observation_products", side_effect=cache), \
             patch("core.mast.get_products", side_effect=fetch) as get_products, \
             patch("core.mast.remote_product_size") as get_size:
            app = AppTest.from_file(str(page))
            app.session_state["observations"] = observations
            try:
                app.run()
                job = app.session_state["observation_type_job"]
                self.assertTrue(started.wait(2))
                self.assertFalse(any(
                    button.key == "load_observation_types" for button in app.button
                ))
            finally:
                release.set()
            wait_for_search(job)
            app.run()

        self.assertFalse(app.exception)
        rows = json.loads(app.get("component_instance")[0].proto.json_args)["rows"]
        self.assertEqual(
            [row["Types de fichiers"] for row in rows],
            ["CAL, I2D", "DRZ, FLC", "CAL, COADD"],
        )
        self.assertEqual({call.args[0] for call in get_products.call_args_list}, {"1", "3"})
        self.assertEqual(self.types_save.call_count, 3)
        get_size.assert_not_called()

    def test_roman_type_loading_reports_partial_primary_on_mast_error(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observation = {
            "obsid": "1", "obs_collection": "ROMAN", "instrument_name": "WFI",
            "filters": "F158", "dataproduct_type": "image", "calib_level": 3,
            "intentType": "science", "dataURL": "mast:ROMAN/product/r_f158_coadd.asdf",
        }
        release = threading.Event()
        started = threading.Event()

        def fetch(obsid, cancellation=None):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            raise RuntimeError("MAST indisponible")

        with patch("core.mast.get_products", side_effect=fetch):
            app = AppTest.from_file(str(page))
            app.session_state["observations"] = [observation]
            try:
                app.run()
                job = app.session_state["observation_type_job"]
                self.assertTrue(started.wait(2))
            finally:
                release.set()
            wait_for_search(job)
            app.run()

        self.assertFalse(app.exception)
        rows = json.loads(app.get("component_instance")[0].proto.json_args)["rows"]
        self.assertEqual(rows[0]["Types de fichiers"], "COADD (image principale)")
        self.assertTrue(any("1 observation(s) en échec" in item.value for item in app.warning))
        self.assertTrue(any("Seule l'image principale" in item.value for item in app.text))
        self.types_save.assert_not_called()

    def test_file_type_loading_reports_missing_products_and_cache_errors(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observations = [
            {"obsid": str(i), "obs_collection": "JWST", "instrument_name": "NIRCAM",
             "filters": "F200W", "dataproduct_type": "image", "calib_level": 2}
            for i in (1, 2)
        ]
        release = threading.Event()
        started = threading.Event()

        def cache(obsid, observation=None):
            if obsid == "1":
                raise OSError("cache indisponible")
            return []

        def fetch(obsid, cancellation=None):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            raise RuntimeError("MAST indisponible")

        with patch("core.database.get_observation_products", side_effect=cache), \
             patch("core.mast.get_products", side_effect=fetch):
            app = AppTest.from_file(str(page))
            app.session_state["observations"] = observations
            try:
                app.run()
                job = app.session_state["observation_type_job"]
                self.assertTrue(started.wait(2))
            finally:
                release.set()
            wait_for_search(job)
            app.run()

        self.assertFalse(app.exception)
        rows = json.loads(app.get("component_instance")[0].proto.json_args)["rows"]
        self.assertEqual(
            [row["Types de fichiers"] for row in rows],
            ["Indisponible", "Aucun produit compatible"],
        )
        self.assertTrue(any("1 observation(s) en échec" in item.value for item in app.warning))
        self.assertTrue(any("MAST indisponible" in item.value for item in app.text))
        self.assertTrue(any("cache indisponible" in item.value for item in app.text))

    def test_file_type_loading_can_be_cancelled(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observation = {
            "obsid": "1", "obs_collection": "JWST", "instrument_name": "NIRCAM",
            "filters": "F200W", "dataproduct_type": "image", "calib_level": 2,
        }
        started = threading.Event()

        def fetch(obsid, cancellation=None):
            started.set()
            while not cancellation.cancelled:
                time.sleep(0.01)
            cancellation.check()

        with patch("core.database.get_observation_products", return_value=None), \
             patch("core.mast.get_products", side_effect=fetch):
            app = AppTest.from_file(str(page))
            app.session_state["observations"] = [observation]
            job = None
            try:
                app.run()
                job = app.session_state["observation_type_job"]
                self.assertTrue(started.wait(2))
                app.button(key="cancel_observation_types").click().run()
                wait_for_search(job)
                app.run()
            finally:
                if job:
                    job["cancellation"].cancel()
                    wait_for_search(job)

        self.assertFalse(app.exception)
        self.assertEqual(job["status"], "cancelled")
        self.assertTrue(any("chargement des types arrêté" in item.value.lower() for item in app.info))
        rows = json.loads(app.get("component_instance")[0].proto.json_args)["rows"]
        self.assertEqual(rows[0]["Types de fichiers"], "Non chargé")

    def test_file_type_results_are_discarded_if_observations_change(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observation = {
            "obsid": "1", "obs_collection": "JWST", "instrument_name": "NIRCAM",
            "filters": "F200W", "dataproduct_type": "image", "calib_level": 2,
        }
        release = threading.Event()
        started = threading.Event()

        def fetch(obsid, cancellation=None):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            return [{"productType": "SCIENCE", "productFilename": "jw_image_i2d.fits"}]

        with patch("core.database.get_observation_products", return_value=None), \
             patch("core.mast.get_products", side_effect=fetch):
            app = AppTest.from_file(str(page))
            app.session_state["observations"] = [observation]
            try:
                app.run()
                job = app.session_state["observation_type_job"]
                self.assertTrue(started.wait(2))
                app.session_state["observations"] = [{**observation, "obsid": "2"}]
            finally:
                release.set()
            wait_for_search(job)
            app.run()

        self.assertFalse(app.exception)
        rows = json.loads(app.get("component_instance")[0].proto.json_args)["rows"]
        self.assertEqual(rows[0]["Types de fichiers"], "Non chargé")
        self.assertTrue(any("observations ont changé" in item.value for item in app.info))

    def test_automatic_types_are_persisted_and_reused_in_a_new_session(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observation = {
            "obsid": "1", "obs_collection": "ROMAN", "instrument_name": "WFI",
            "filters": "F158", "dataproduct_type": "image", "calib_level": 3,
            "intentType": "science", "dataURL": "mast:ROMAN/product/r_f158_coadd.asdf",
        }
        release = threading.Event()
        started = threading.Event()

        def fetch(obsid, cancellation=None):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            return [{"productType": "SCIENCE", "productFilename": "r_f158_cal.asdf"}]

        with tempfile.TemporaryDirectory() as folder, \
             patch.object(database, "DB_PATH", Path(folder) / "test.db"), \
             patch("core.database.get_observation_file_types", get_observation_file_types), \
             patch("core.database.save_observation_file_types", save_observation_file_types), \
             patch("core.mast.get_products", side_effect=fetch) as get_products:
            database.init_database()
            search_id = database.save_search("target", 0.1, "Roman")
            database.save_observations(search_id, [observation])
            app = AppTest.from_file(str(page))
            app.session_state["observations"] = [observation]
            try:
                app.run()
                job = app.session_state["observation_type_job"]
                self.assertTrue(started.wait(2))
            finally:
                release.set()
            wait_for_search(job)
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(
                get_observation_file_types("1", observation), "CAL, COADD"
            )
            get_products.reset_mock()
            second = AppTest.from_file(str(page))
            second.session_state["observations"] = [observation]
            second.run()
            if "observation_type_job" in second.session_state:
                wait_for_search(second.session_state["observation_type_job"])
                second.run()
            self.assertFalse(second.exception)
            rows = json.loads(second.get("component_instance")[0].proto.json_args)["rows"]
            self.assertEqual(rows[0]["Types de fichiers"], "CAL, COADD")
            get_products.assert_not_called()

    def test_existing_session_loads_automatically_and_reports_save_error(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observation = {
            "obsid": "1", "obs_collection": "JWST", "instrument_name": "NIRCAM",
            "filters": "F200W", "dataproduct_type": "image", "calib_level": 2,
        }
        release = threading.Event()
        started = threading.Event()

        def fetch(obsid, cancellation=None):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Délai du test dépassé")
            return [{"productType": "SCIENCE", "productFilename": "jw_image_i2d.fits"}]

        self.types_save.side_effect = OSError("écriture impossible")
        with patch("core.database.get_observation_products", return_value=None), \
             patch("core.mast.get_products", side_effect=fetch):
            app = AppTest.from_file(str(page))
            app.session_state["observations"] = [observation]
            app.session_state["observation_type_values"] = {"1": "ancien"}
            app.session_state["observation_type_report"] = {
                "status": "completed", "notice": "ancien", "errors": [], "cache_warnings": [],
            }
            try:
                app.run()
                job = app.session_state["observation_type_job"]
                self.assertTrue(started.wait(2))
            finally:
                release.set()
            wait_for_search(job)
            app.run()
        self.assertFalse(app.exception)
        rows = json.loads(app.get("component_instance")[0].proto.json_args)["rows"]
        self.assertEqual(rows[0]["Types de fichiers"], "I2D")
        self.assertTrue(any("opération(s) SQLite en échec" in item.value for item in app.warning))
        self.assertTrue(any("écriture impossible" in item.value for item in app.text))

    def test_file_type_job_failure_is_displayed_as_an_error(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        observation = {
            "obsid": "1", "obs_collection": "JWST", "instrument_name": "NIRCAM",
            "filters": "F200W", "dataproduct_type": "image", "calib_level": 2,
        }
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [observation]
        app.session_state["observation_types_auto_started"] = True
        app.session_state["observation_type_job"] = {
            "status": "error", "observations": [observation], "error": "échec du travail",
            "results": {}, "errors": {}, "cache_warnings": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("échec du travail" in item.value for item in app.error))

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
             patch("core.database.get_observation_file_types", return_value="CAL"), \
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
