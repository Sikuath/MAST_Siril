import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.mast import resolve_target_or_coordinates


class RechercheAladinTests(unittest.TestCase):
    def test_aladin_creates_a_workflow_log_and_records_the_selected_view(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder, patch(
            "core.siril.get_data_directory", return_value=folder
        ), patch("core.database.get_cached_search_observations", return_value=[]):
            app = AppTest.from_file(str(root / "app.py")).run()
            app.text_input[0].set_value("123.5, -12")
            app.button[0].click().run()
            log = app.session_state["workflow_log"]
            app.session_state["aladin_view_1"] = {
                "ra": 123.6, "dec": -11.9, "radius": 0.0912344
            }
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["workflow_log"].path, log.path)
            app.button(key="FormSubmitter:search_form-🔍 Rechercher dans MAST").click().run()
            job = app.session_state["mast_search_job"]
            deadline = time.monotonic() + 5
            while job["status"] == "running" and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(job["status"], "completed")
            self.assertEqual(app.session_state["workflow_log"].path, log.path)
            text = log.path.read_text(encoding="utf-8")
            self.assertIn("Recherche de la cible : 123.5, -12", text)
            self.assertIn("Zone transmise à MAST", text)
            self.assertIn("[MAST] [INFO] Démarrage de la recherche", text)
            self.assertEqual(log.path.parent, Path(folder) / "logs")

    def test_target_resolution_accepts_coordinates_and_rejects_invalid_values(self):
        self.assertEqual(
            resolve_target_or_coordinates(" 359.9, -80 "), (359.9, -80.0, "359.9, -80")
        )
        for value in ("", "360, 0", "0, -91", "1, 2, 3", "nan, 0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_target_or_coordinates(value)
        with patch("core.mast.resolve_target", return_value=(1, 2, "M16")) as resolve:
            self.assertEqual(resolve_target_or_coordinates(" M16 "), (1, 2, "M16"))
            resolve.assert_called_once_with("M16", cancellation=None)

    def test_map_center_and_radius_are_transferred_to_mast(self):
        root = Path(__file__).resolve().parents[1]
        app = AppTest.from_file(str(root / "app.py")).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.main.title[0].value, "Recherche Aladin")
        footer = (
            "Sky visualization powered by [Aladin Lite](https://aladin.cds.unistra.fr/), "
            "developed by CDS Strasbourg Observatory · Licensed under LGPL-3.0-or-later."
        )
        self.assertEqual(app.main.caption[-1].value, footer)
        app.text_input[0].set_value("123.5, -12")
        self.assertFalse(app.main.number_input)
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.main.caption[-1].value, footer)
        component = app.get("component_instance")[0]
        args = json.loads(component.proto.json_args)
        self.assertEqual((args["ra"], args["dec"], args["radius"]), (123.5, -12, 0.15))
        app.session_state["aladin_view_1"] = {
            "ra": 123.6, "dec": -11.9, "radius": 0.0912344
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.main.title[0].value, "Recherche MAST")
        self.assertEqual(
            next(field for field in app.text_input if field.label == "Cible astronomique").value,
            "123.60000000, -11.90000000",
        )
        self.assertEqual(
            next(field for field in app.number_input if field.label.startswith("Rayon")).value,
            0.091234,
        )

    def test_invalid_component_values_do_not_navigate(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_aladin.py"
        for value in (
            {"ra": 360, "dec": 0, "radius": 0.1},
            {"ra": 0, "dec": 91, "radius": 0.1},
            {"ra": 0, "dec": 0, "radius": 10.1},
            {"ra": 0, "dec": 0, "radius": 0.0001},
            {"ra": 0, "dec": 0, "radius": float("nan")},
            {"ra": True, "dec": 0, "radius": 0.1},
        ):
            with self.subTest(value=value):
                app = AppTest.from_file(str(page)).run()
                app.text_input[0].set_value("0, 0")
                app.button[0].click().run()
                app.session_state["aladin_view_1"] = value
                app.run()
                self.assertFalse(app.exception)
                self.assertTrue(any("invalide" in error.value for error in app.error))
                self.assertEqual(app.title[0].value, "Recherche Aladin")

    def test_rounding_right_ascension_at_wrap_remains_valid(self):
        root = Path(__file__).resolve().parents[1]
        app = AppTest.from_file(str(root / "app.py")).run()
        app.text_input[0].set_value("0, 0")
        app.button[0].click().run()
        app.session_state["aladin_view_1"] = {
            "ra": 359.999999999, "dec": 0.0, "radius": 0.001
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.main.title[0].value, "Recherche MAST")
        self.assertEqual(app.text_input[0].value, "0.00000000, 0.00000000")
        self.assertEqual(app.number_input[0].value, 0.001)

    def test_target_resolution_errors_are_reported(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_aladin.py"
        app = AppTest.from_file(str(page)).run()
        with patch("core.mast.resolve_target", side_effect=ValueError("cible inconnue")):
            app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("cible inconnue" in error.value for error in app.error))
        self.assertFalse(app.get("component_instance"))


if __name__ == "__main__":
    unittest.main()
