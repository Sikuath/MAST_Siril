import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.diagnostics import DiagnosticLog, WorkflowLog
from core.product_selection import deduplicate_hst_downloads, select_jwst_products
from telescope.JWST.download_JWST import exposure_identifiers
from tests.test_coverage import observation


def product(obsid, filename="jw02739001001_02105_00001_nrcalong_i2d.fits", **changes):
    result = {
        "_obsid": str(obsid),
        "parent_obsid": str(obsid),
        "obsID": f"exposure-{obsid}",
        "productType": "SCIENCE",
        "productFilename": filename,
        "dataURI": f"mast:JWST/product/{filename}",
        "dataRights": "PUBLIC",
        "calib_level": 2,
        "size": 1_000_000_000,
    }
    result.update(changes)
    return result


def product_job_test_app():
    from threading import Event
    from unittest.mock import patch

    import streamlit as st

    from core.diagnostics import DiagnosticLog
    from tests.test_coverage import observation
    from tests.test_product_selection import product
    from ui.pages.recherche_mast import run_products_job

    observations = [
        observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
        observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
        observation("3", "F444W", "POLYGON 0 0 1 0 1 1 0 1"),
    ]
    job = {
        "status": "running", "diagnostic_log": DiagnosticLog(),
        "cancel_event": Event(), "selected_ids": ["1", "2", "3"],
        "id_to_obs": {obs["obsid"]: obs for obs in observations},
    }

    def fetch(obsid):
        if obsid == "3":
            return []
        return [product(
            obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits"
        )]

    with patch("ui.pages.recherche_mast.get_observation_products", return_value=None), \
         patch("ui.pages.recherche_mast.get_products", side_effect=fetch), \
         patch("ui.pages.recherche_mast.save_observation_products") as save:
        run_products_job(job)
    st.session_state["job_test_status"] = job["status"]
    st.session_state["job_test_result"] = job["result"]
    st.session_state["job_test_saves"] = save.call_count


def product_job_retry_test_app():
    import sqlite3
    from threading import Event
    from unittest.mock import patch

    import streamlit as st

    from core.diagnostics import DiagnosticLog
    from tests.test_coverage import observation
    from tests.test_product_selection import product
    from ui.pages.recherche_mast import run_products_job

    observations = {
        obsid: observation(obsid, "F090W", "POLYGON 0 0 1 0 1 1 0 1")
        for obsid in ("1", "2", "3", "4")
    }
    job = {
        "status": "running", "diagnostic_log": DiagnosticLog(),
        "cancel_event": Event(), "selected_ids": list(observations),
        "id_to_obs": observations,
    }
    attempts = {"3": 0, "4": 0}

    def cached(obsid, *, observation):
        if obsid == "1":
            return [product("1")]
        if obsid == "2":
            return []
        if obsid == "3":
            raise sqlite3.OperationalError("lecture impossible")
        return None

    def fetch(obsid):
        attempts[obsid] += 1
        if obsid == "4" or attempts[obsid] < 5:
            raise RuntimeError("MAST indisponible")
        return [product("3")]

    with patch("ui.pages.recherche_mast.get_observation_products", side_effect=cached), \
         patch("ui.pages.recherche_mast.get_products", side_effect=fetch), \
         patch("ui.pages.recherche_mast.save_observation_products"), \
         patch("ui.pages.recherche_mast.mark_product_query_error"):
        run_products_job(job)
    job["diagnostic_log"].drain()
    st.session_state["retry_test_result"] = job["result"]
    st.session_state["retry_test_attempts"] = attempts
    st.session_state["retry_test_log"] = job["diagnostic_log"].get_history()


class ProductSelectionTests(unittest.TestCase):
    def test_hst_downloads_deduplicate_only_known_identical_uris(self):
        first = product("1", _mission="HST", dataURI="mast:HST/product/image.fits")
        repeated = product("2", _mission="HST", dataURI="mast:HST/product/image.fits")
        other = product("3", _mission="HST", dataURI="mast:HST/product/other.fits")
        no_uri = product("4", _mission="HST", dataURI=None)
        jwst = product("5", _mission="JWST", dataURI="mast:HST/product/image.fits")
        unique, duplicates = deduplicate_hst_downloads([first, repeated, other, no_uri, jwst])
        self.assertEqual(unique, [first, other, no_uri, jwst])
        self.assertEqual(duplicates, [repeated])

    def test_page_downloads_shared_hst_product_only_once(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        shared_uri = "mast:HST/product/ibdz11020_drz.fits"
        app.session_state["products"] = [
            product("1", "ibdz11020_drz.fits", _mission="HST", dataURI=shared_uri, _auto_selected=True),
            product("2", "ibdz11020_drz.fits", _mission="HST", dataURI=shared_uri, _auto_selected=True),
        ]
        app.session_state["workflow_observation_ids"] = ["1", "2"]
        job = SimpleNamespace(
            workflow_log=None,
            root=Path("/tmp"),
            snapshot=lambda: {
                "status": "completed", "progress": 1.0, "downloaded": 1,
                "skipped": 0, "errors": [],
            },
        )
        with patch("ui.download_resume.start_download", return_value=job) as start:
            app.run()
            self.assertTrue(any("ne sera téléchargé qu'une fois" in item.value for item in app.warning))
            self.assertTrue(any("1.00 Go connus" in item.value for item in app.markdown))
            self.assertTrue(any("sans WHT seront exclus" in item.value for item in app.caption))
            next(button for button in app.button if "Télécharger la sélection" in button.label).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(start.call_args.args[0]), 1)
        self.assertEqual(start.call_args.args[0][0]["dataURI"], shared_uri)

    def setUp(self):
        types = patch("core.database.get_observation_file_types", return_value="CAL")
        types.start()
        self.addCleanup(types.stop)
        self.observations = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("3", "F444W", "POLYGON 10 0 11 0 11 1 10 1"),
            observation("4", "F444W", ""),
        ]

    def test_selects_individual_public_overlapping_products_only_once(self):
        products = [
            product("1"),
            product("1"),
            product("2", "jw02739001001_02105_00002_nrcalong_i2d.fits", filters="F200W"),
            product("1", "jw02739-o001_t001_nircam_clear-f090w_i2d.fits", calib_level=3),
            product("1", "jw_image_cal.fits"),
            product("1", parent_obsid="99"),
            product("1", filters="F200W"),
            product("1", instrument_name="MIRI/IMAGE"),
            product("1", dataRights="PROPRIETARY"),
            product("1", dataURI=None),
            product("1", dataURI="mast:HST/product/jw_bad_i2d.fits"),
            product("1", calib_level=3),
            product("1", calib_level=None),
            product("1", parent_obsid=None, obsID="99"),
            product("3"),
            product("4"),
        ]
        selected, notices = select_jwst_products(products, self.observations, "1")
        self.assertEqual(selected, {0, 2})
        self.assertTrue(any("Observation 3" in notice and "hors" in notice for notice in notices))
        self.assertTrue(any("Observation 4" in notice and "empreinte" in notice for notice in notices))

    def test_invalid_reference_and_other_mission(self):
        for reference in (None, "4", "missing"):
            with self.subTest(reference=reference):
                selected, notices = select_jwst_products([product("1")], self.observations, reference)
                self.assertFalse(selected)
                self.assertTrue(notices)
        hst = {**self.observations[0], "obs_collection": "HST"}
        self.assertEqual(select_jwst_products([product("1")], [hst], "1"), (set(), []))

    def test_selects_all_exposures_across_association_visits(self):
        products = [
            product(
                "1",
                f"jw02739001{visit:03d}_02105_{exposure:05d}_{detector}_i2d.fits",
            )
            for visit in range(1, 5)
            for exposure in range(1, 6)
            for detector in ("nrcalong", "nrcblong")
        ]
        products.append(product(
            "1", "jw02739-o001_t001_nircam_clear-f090w_i2d.fits", calib_level=3
        ))
        selected, notices = select_jwst_products(products, self.observations[:1], "1")
        self.assertEqual(selected, set(range(40)))
        self.assertFalse(notices)
        identifiers = exposure_identifiers(products[0]["productFilename"])
        self.assertEqual(identifiers, {
            "programme": "02739", "observation": "001",
            "visite": "001", "groupe": "02105",
        })

    def test_selects_candidate_exposures_that_extend_selected_coverage(self):
        selected_observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F090W", "POLYGON 0.5 0 2 0 2 1 0.5 1"),
            observation("5", "F090W", "POLYGON 1.5 0 2.5 0 2.5 1 1.5 1"),
        ]
        products = [
            product("1", "jw02739001001_02105_00001_nrcalong_i2d.fits"),
            product("2", "jw02739001001_02105_00002_nrcalong_i2d.fits"),
            product("5", "jw02739001001_02105_00005_nrcalong_i2d.fits"),
        ]

        selected, notices = select_jwst_products(
            products,
            selected_observations,
            "1",
            extension_ids={"5"},
        )

        self.assertEqual(selected, {0, 1, 2})
        self.assertFalse(notices)

    def test_selects_chain_of_candidate_extensions(self):
        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F090W", "POLYGON 0.5 0 2 0 2 1 0.5 1"),
            observation("5", "F090W", "POLYGON 1.5 0 2.5 0 2.5 1 1.5 1"),
        ]
        products = [
            product(obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits")
            for obsid in ("1", "2", "5")
        ]

        selected, notices = select_jwst_products(
            products, observations, "1", extension_ids={"2", "5"}
        )

        self.assertEqual(selected, {0, 1, 2})
        self.assertFalse(notices)

    def test_extension_can_be_used_as_reference(self):
        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F090W", "POLYGON 0.5 0 2 0 2 1 0.5 1"),
        ]
        products = [
            product(obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits")
            for obsid in ("1", "2")
        ]
        selected, notices = select_jwst_products(
            products, observations, "2", extension_ids={"2"}
        )
        self.assertEqual(selected, {0, 1})
        self.assertFalse(notices)

    def test_product_job_keeps_observation_associations_and_reports_empty_results(self):
        app = AppTest.from_function(product_job_test_app).run()
        self.assertFalse(app.exception)
        result = app.session_state["job_test_result"]
        self.assertEqual(app.session_state["job_test_status"], "completed")
        self.assertEqual(
            {item["_obsid"] for item in result["loaded"]}, {"1", "2"}
        )
        self.assertEqual(result["fetched_count"], 3)
        self.assertEqual(app.session_state["job_test_saves"], 3)
        self.assertTrue(any("Observation 3" in notice for notice in result["size_notices"]))

    def test_summary_distinguishes_cached_results_and_five_pass_failure(self):
        app = AppTest.from_function(product_job_retry_test_app).run()
        self.assertFalse(app.exception)
        result = app.session_state["retry_test_result"]
        self.assertEqual(app.session_state["retry_test_attempts"], {"3": 5, "4": 5})
        self.assertEqual((result["cached_count"], result["fetched_count"]), (2, 1))
        self.assertEqual(len(result["loaded"]), 2)
        self.assertEqual(len(result["errors"]), 1)
        messages = [item["message"] for item in app.session_state["retry_test_log"]]
        self.assertTrue(any("Observation 1 : 1 produit(s)" in text and "SQLite" in text for text in messages))
        self.assertTrue(any("Observation 2 : 0 produit(s)" in text and "SQLite" in text for text in messages))
        self.assertTrue(any("Observation 3 : 1 produit(s)" in text and "MAST" in text for text in messages))
        self.assertTrue(any("Observation 4 : échec MAST" in text for text in messages))
        self.assertTrue(any("SQLite : lecture impossible pour 3" in text for text in messages))
        self.assertTrue(any(
            "4 observation(s) demandée(s), 3 traitée(s)" in text
            and "2 produit(s) scientifique(s)" in text for text in messages
        ))
        self.assertEqual(sum("Bilan final :" in text for text in messages), 1)
        self.assertGreater(
            next(index for index, text in enumerate(messages) if "Bilan final :" in text),
            next(index for index, text in enumerate(messages) if "Passage 5/5 terminé" in text),
        )

    def test_page_displays_product_selection_notices(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["products"] = [product("1")]
        app.session_state["product_selection_notices"] = [
            "Observation 2 : aucune exposition individuelle compatible."
        ]
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Observation 2" in item.value for item in app.warning))

    def test_completed_job_does_not_restore_outdated_products(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
        ]
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["2"]
        app.session_state["mast_products_job"] = {
            "status": "completed",
            "diagnostic_log": DiagnosticLog(),
            "cancel_event": Event(),
            "selected_ids": ["1"],
            "selected_observations": observations[:1],
            "coverage_reference": "1",
            "extension_ids": [],
            "products_context": (("1",), "1"),
            "result": {
                "loaded": [product("1")], "errors": [], "size_notices": [],
                "cached_count": 0, "fetched_count": 1,
            },
            "finalized": False,
        }
        with patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False)):
            app.run()
        self.assertFalse(app.exception)
        self.assertFalse(app.session_state.get("products", []))
        self.assertTrue(any("sélection" in item.value for item in app.warning))

    def test_grid_selection_loads_products_for_all_six_observations(self):
        import streamlit as st

        from core import database

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        reference = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        extension = "POLYGON 0.01 0 0.03 0 0.03 0.02 0.01 0.02"
        filters = ("F090W", "F200W", "F444W")
        observations = [
            observation(str(i + 1), filters[i % 3], reference if i < 3 else extension)
            for i in range(6)
        ]
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        original_chart = st.altair_chart
        clicks = []

        def chart_with_click(*args, **kwargs):
            chart = original_chart(*args, **kwargs)
            if kwargs.get("on_select") == "rerun" and not clicks:
                clicks.append(True)
                return SimpleNamespace(selection={"cell_click": [{"cell": 47}]})
            return chart

        def fetch(obsid):
            return [product(
                obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits"
            )]

        with TemporaryDirectory() as directory, \
             patch.object(database, "DB_PATH", Path(directory) / "test.db"), \
             patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False)), \
             patch("core.mast.get_products", side_effect=fetch) as fetch_products:
            log = WorkflowLog.create(directory)
            app.session_state["workflow_log"] = log
            database.init_database()
            search_id = database.save_search("target", 0.1, "JWST")
            database.save_observations(search_id, observations)
            with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click):
                app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["selected_observation_ids"], list("123456"))
            next(button for button in app.button if "Charger les produits des observations" in button.label).click().run()
            job = app.session_state["mast_products_job"]
            deadline = monotonic() + 10
            while job["status"] == "running" and monotonic() < deadline:
                sleep(0.01)
            self.assertEqual(job["status"], "completed")
            journal = log.path.read_text(encoding="utf-8")
            self.assertIn("Observation 6", journal)
            self.assertIn("empreinte=POLYGON", journal)
            self.assertIn("[COUVERTURE]", journal)
            self.assertIn("[PRODUITS]", journal)
            app.run()
            self.assertFalse(app.exception)
            table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
            self.assertEqual(set(table["Observation"]), set("123456"))
            self.assertEqual(int(table["Télécharger"].sum()), 6)
            self.assertEqual(fetch_products.call_count, 6)
            for obsid in "123456":
                obs = next(item for item in observations if item["obsid"] == obsid)
                saved = database.get_observation_products(obsid, observation=obs)
                self.assertEqual(len(saved), 1)
                self.assertEqual(saved[0]["_obsid"], obsid)
            fetch_products.reset_mock()
            next(button for button in app.button if "Charger les produits des observations" in button.label).click().run()
            job = app.session_state["mast_products_job"]
            deadline = monotonic() + 10
            while job["status"] == "running" and monotonic() < deadline:
                sleep(0.01)
            self.assertEqual(job["status"], "completed")
            self.assertEqual((job["result"]["cached_count"], job["result"]["fetched_count"]), (6, 0))
            self.assertEqual(len(job["result"]["loaded"]), 6)
            fetch_products.assert_not_called()
            job["diagnostic_log"].drain()
            self.assertTrue(any(
                "Bilan final : 6 observation(s) demandée(s), 6 traitée(s)" in item["message"]
                for item in job["diagnostic_log"].get_history()
            ))
            app.run()
            self.assertFalse(app.exception)
            table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
            self.assertEqual(set(table["Observation"]), set("123456"))
            self.assertEqual(int(table["Télécharger"].sum()), 6)

    def test_does_not_select_candidate_that_does_not_extend_selected_coverage(self):
        selected_observations = [
            observation("1", "F090W", "POLYGON 0 0 0.5 0 0.5 1 0 1"),
            observation("2", "F090W", "POLYGON 0.25 0 2 0 2 1 0.25 1"),
            observation("5", "F090W", "POLYGON 1.1 0.1 1.4 0.1 1.4 0.9 1.1 0.9"),
        ]

        selected, _ = select_jwst_products(
            [product("5")],
            selected_observations,
            "1",
            extension_ids={"5"},
        )

        self.assertFalse(selected)

    def test_page_counts_selected_products_by_filter_and_unknown(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["products"] = [
            product("1", _filters="F444W", _auto_selected=True),
            product("2", _filters="F444W", _auto_selected=True),
            product("3", _filters="", _auto_selected=True),
            product("4", _filters="F335M", _auto_selected=False),
        ]
        app.run()
        self.assertFalse(app.exception)
        summary = next(text.value for text in app.markdown if "par filtre ou combinaison" in text.value)
        self.assertIn("F444W : 2", summary)
        self.assertIn("Non renseignés : 1", summary)
        self.assertNotIn("F335M", summary)

    def test_product_coverage_grid_tracks_selected_products(self):
        from ui.coverage import coverage_chart, coverage_group

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 2 0 2 1 0 1"),
        ]
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.session_state["products"] = [
            product("1", "first.fits", _auto_selected=True),
            product("2", "second.fits", _auto_selected=False),
        ]
        with patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False)), \
             patch("ui.coverage.coverage_chart", wraps=coverage_chart) as charts:
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(charts.call_count, 1)

            next(item for item in app.checkbox if item.key == "show_product_coverage").check().run()
            self.assertFalse(app.exception)
            self.assertEqual(set(charts.call_args.args[1]), {coverage_group(observations[0])})

            app.session_state["product_editor_default"] = {
                "edited_rows": {
                    0: {"Télécharger": False}, 1: {"Télécharger": True},
                },
                "added_rows": [], "deleted_rows": [],
            }
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(set(charts.call_args.args[1]), {coverage_group(observations[1])})
            self.assertTrue(any("Référence : observation 2" in item.value for item in app.caption))

            app.session_state["product_editor_default"] = {
                "edited_rows": {0: {"Télécharger": False}},
                "added_rows": [], "deleted_rows": [],
            }
            app.run()
            self.assertFalse(app.exception)
            self.assertTrue(any("Cochez au moins un produit" in item.value for item in app.info))

    def test_product_coverage_reports_invalid_and_shared_observations(self):
        from ui.coverage import coverage_chart, coverage_group

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        observations = [
            observation("1", "F090W", ""),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
        ]
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.session_state["coverage_reference"] = "2"
        app.session_state["products"] = [
            product("1", "shared.fits", _auto_selected=True),
            product("2", "shared.fits", _auto_selected=False),
        ]
        app.session_state["show_product_coverage"] = True
        with patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False)), \
             patch("ui.coverage.coverage_chart", wraps=coverage_chart) as charts:
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(
            set(charts.call_args.args[1]),
            {coverage_group(observations[0]), coverage_group(observations[1])},
        )
        self.assertTrue(any("1 (Empreinte MAST absente.)" in item.value for item in app.warning))

    def test_product_coverage_reports_missing_observations(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["products"] = [
            product("absente", _auto_selected=True),
            product("", "unlinked.fits", _auto_selected=True),
        ]
        app.session_state["show_product_coverage"] = True
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("absente" in item.value for item in app.warning))
        self.assertTrue(any("sans observation associée" in item.value for item in app.warning))
        self.assertTrue(any("Aucune observation associée" in item.value for item in app.warning))

    def test_page_warns_when_selected_observation_has_no_selected_product(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["products"] = [
            product("1", _auto_selected=True),
            product("2", "jw02739001001_02105_00002_nrcalong_i2d.fits", _auto_selected=False),
            product("3", _auto_selected=False),
        ]
        app.session_state["workflow_observation_ids"] = ["1", "2", "3"]
        app.run()
        self.assertFalse(app.exception)
        warning = next(item.value for item in app.warning if "Aucun produit sélectionné" in item.value)
        self.assertIn("2", warning)
        self.assertNotIn("3", warning)
        app.session_state["product_editor_default"] = {
            "edited_rows": {1: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(any("Aucun produit sélectionné" in item.value for item in app.warning))

    def test_missing_observation_product_rows_are_highlighted_until_selected(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["products"] = [
            product("1", _auto_selected=True),
            product("2", "jw_2a_i2d.fits", _auto_selected=False),
            product("2", "jw_2b_i2d.fits", _auto_selected=False),
            product("3", _auto_selected=False),
        ]
        app.session_state["workflow_observation_ids"] = ["1", "2", "3", "4"]
        app.run()

        def styles():
            return next(
                frame.proto.arrow_data.styler.styles
                for frame in app.dataframe if "Nom" in frame.value.columns
            )

        self.assertFalse(app.exception)
        self.assertIn("background-color: #805900", styles())
        self.assertIn("row1_col2", styles())
        self.assertIn("row2_col2", styles())
        self.assertNotIn("row1_col0", styles())
        self.assertNotIn("row0_col2", styles())
        self.assertNotIn("row3_col2", styles())
        warning = next(item.value for item in app.warning if "Aucun produit sélectionné" in item.value)
        self.assertIn("2", warning)
        self.assertIn("4", warning)
        self.assertNotIn("3", warning)

        app.session_state["product_editor_default"] = {
            "edited_rows": {1: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertNotIn("background-color: #805900", styles())
        self.assertTrue(any("4" in item.value for item in app.warning))
        self.assertTrue(any("2 produit(s) sélectionné(s)" in item.value for item in app.markdown))

        app.session_state["product_editor_default"] = {
            "edited_rows": {}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertIn("row1_col2", styles())
        self.assertIn("row2_col2", styles())

    def test_page_loads_roman_asdf_and_explains_processing_limit(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        roman = observation("1", "F158", "POLYGON 0 0 2 0 2 1 0 1")
        filename = "r01090_p_v03038001001001_014m38x54y49_f158_coadd.asdf"
        roman.update(
            obs_collection="ROMAN", instrument_name="WFI", target_name="NGC 300",
            intentType="science",
            dataURL=f"mast:ROMAN/product/{filename}",
        )
        app.session_state["observations"] = [roman]
        app.session_state["selected_observation_ids"] = ["1"]
        app.run()
        with patch("core.mast.get_products") as get_products, patch(
            "core.mast.remote_product_size", return_value=3_000_000_000
        ) as size_lookup:
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
        get_products.assert_not_called()
        size_lookup.assert_called_once_with(f"mast:ROMAN/product/{filename}")
        self.assertFalse(app.exception)
        table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(table["Nom"].tolist(), [filename])
        self.assertEqual(table["Taille (Mo)"].tolist(), [3000.0])
        editor_key = (
            f"product_editor_{app.session_state['products_key']}_"
            f"{app.session_state['products_revision']}"
        )
        app.session_state[editor_key] = {
            "edited_rows": {0: {"Télécharger": True}},
            "added_rows": [],
            "deleted_rows": [],
        }
        app.run()
        self.assertTrue(any("3.00 Go connus" in text.value for text in app.markdown))
        self.assertTrue(any("ASDF" in warning.value for warning in app.warning))

    def test_roman_size_lookup_failure_keeps_product_selectable(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        roman = observation("1", "F158", "POLYGON 0 0 2 0 2 1 0 1")
        filename = "r01089_p_v03038001001001_014m38x54y49_f158_coadd.asdf"
        roman.update(
            obs_collection="ROMAN", instrument_name="WFI", target_name="NGC 300",
            intentType="science",
            dataURL=f"mast:ROMAN/product/{filename}",
        )
        app.session_state["observations"] = [roman]
        app.session_state["selected_observation_ids"] = ["1"]
        app.run()
        with patch("core.mast.remote_product_size", side_effect=RuntimeError("MAST indisponible")):
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
        self.assertFalse(app.exception)
        table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(table["Nom"].tolist(), [filename])
        self.assertEqual(table["Taille (Mo)"].tolist(), [0.0])
        editor_key = (
            f"product_editor_{app.session_state['products_key']}_"
            f"{app.session_state['products_revision']}"
        )
        app.session_state[editor_key] = {
            "edited_rows": {0: {"Télécharger": True}},
            "added_rows": [],
            "deleted_rows": [],
        }
        app.run()
        self.assertTrue(any("Taille indisponible" in warning.value for warning in app.warning))
        self.assertTrue(any("1 taille(s) inconnue(s)" in text.value for text in app.markdown))

    def test_page_preselects_without_downloading_and_invalidates_on_reference_change(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = self.observations[:2]
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.run()
        self.assertFalse(app.exception)
        with patch("core.mast.get_products", side_effect=lambda obsid: [
            product(obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits"),
            product(obsid, f"jw_{obsid}_cal.fits"),
        ]), patch("core.mast.download_product") as download:
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
            self.assertFalse(app.exception)
            download.assert_not_called()
        table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(table["Télécharger"].tolist(), [True, True, False, False])
        self.assertTrue(any("2.00 Go" in text.value for text in app.markdown))
        self.assertTrue(any(
            "F090W : 1" in text.value and "F200W : 1" in text.value
            for text in app.markdown
        ))
        key = f"product_editor_{app.session_state['products_key']}_{app.session_state['products_revision']}"
        app.session_state[key] = {"edited_rows": {0: {"Télécharger": False}}, "added_rows": [], "deleted_rows": []}
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("1.00 Go" in text.value for text in app.markdown))
        summary = next(text.value for text in app.markdown if "par filtre ou combinaison" in text.value)
        self.assertNotIn("F090W", summary)
        self.assertIn("F200W : 1", summary)
        app.session_state[key] = {"edited_rows": {
            0: {"Télécharger": False}, 1: {"Télécharger": False},
        }, "added_rows": [], "deleted_rows": []}
        app.run()
        self.assertFalse(app.exception)
        summary = next(text.value for text in app.markdown if "par filtre ou combinaison" in text.value)
        self.assertIn("aucun", summary)
        next(item for item in app.selectbox if item.label == "Zone de référence").select("2").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["products"], [])
        self.assertTrue(any("Rechargez" in warning.value for warning in app.warning))
        with patch("core.mast.get_products", side_effect=lambda obsid: [
            product(obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits")
        ]):
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
        self.assertTrue(app.session_state["products"])
        app.session_state["selected_observation_ids"] = ["2"]
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["products"], [])
        self.assertTrue(any("Rechargez" in warning.value for warning in app.warning))


if __name__ == "__main__":
    unittest.main()
