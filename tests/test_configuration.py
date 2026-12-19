import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.mast import DEFAULT_DOWNLOAD_DIR
from core.siril import get_data_directory, load_siril_gui_config, save_siril_settings


class ConfigurationTests(unittest.TestCase):
    def test_saving_preserves_other_settings_and_updates_siril_command(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({
                "siril_path": "siril", "siril_args": [], "other": {"value": 7}
            }), encoding="utf-8")
            path.chmod(0o640)
            with patch("core.siril.CONFIG_PATH", path):
                self.assertEqual(get_data_directory(), DEFAULT_DOWNLOAD_DIR)
                save_siril_settings("/usr/bin/flatpak", ["run", "org.siril.Siril"])
                self.assertEqual(
                    load_siril_gui_config(), ["/usr/bin/flatpak", "run", "org.siril.Siril"]
                )
                self.assertEqual(json.loads(path.read_text())["other"], {"value": 7})
                self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                previous = path.read_text()
                for executable, args in [("", []), ("siril", [3]), ("siril", "args")]:
                    with self.assertRaises(ValueError):
                        save_siril_settings(executable, args)
                self.assertEqual(path.read_text(), previous)

    def test_page_saves_valid_settings_and_rejects_invalid_arguments(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            original = {"siril_path": "siril", "siril_args": [], "other": True}
            path.write_text(json.dumps(original), encoding="utf-8")
            directory = Path(folder) / "images"
            directory.mkdir()
            with patch("core.siril.CONFIG_PATH", path):
                app = AppTest.from_file(str(root / "app.py")).run()
                app.switch_page("ui/pages/configuration.py").run()
                self.assertFalse(app.exception)
                self.assertEqual(app.text_input[1].value, "siril")
                app.text_input[0].set_value(str(directory))
                app.text_input[1].set_value("/usr/bin/flatpak")
                app.text_area[0].set_value('["run", "org.siril.Siril"]')
                app.button[0].click().run()
                self.assertFalse(app.exception)
                self.assertTrue(app.success)
                saved = json.loads(path.read_text())
                self.assertEqual(saved, {
                    "siril_path": "/usr/bin/flatpak",
                    "siril_args": ["run", "org.siril.Siril"],
                    "data_directory": str(directory),
                    "other": True,
                })
                for invalid in ("[", '[1]'):
                    app.text_area[0].set_value(invalid)
                    app.button[0].click().run()
                    self.assertTrue(app.error)
                    self.assertEqual(json.loads(path.read_text()), saved)
                app.text_area[0].set_value('["run"]')
                app.text_input[0].set_value(" ")
                app.button[0].click().run()
                self.assertTrue(app.error)
                self.assertEqual(json.loads(path.read_text()), saved)

                for page, label in [
                    ("ui/pages/recherche.py", "Dossier de téléchargement"),
                    ("ui/pages/mosaiques.py", "Dossier contenant les images JWST"),
                    ("ui/pages/mosaiques_hst.py", "Dossier contenant les images HST"),
                    ("ui/pages/palettes_jwst.py", "Dossier des mosaïques"),
                ]:
                    app.switch_page(page).run()
                    self.assertFalse(app.exception)
                    field = next(item for item in app.text_input if item.label == label)
                    self.assertEqual(field.value, str(directory))
                app.session_state["download_root"] = folder
                app.session_state["mosaic_output_dir"] = str(directory)
                app.switch_page("ui/pages/mosaiques.py").run()
                self.assertEqual(app.text_input[0].value, folder)
                app.switch_page("ui/pages/palettes_jwst.py").run()
                self.assertEqual(app.text_input[0].value, str(directory))

    def test_invalid_data_directory_is_reported(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({
                "siril_path": "siril", "siril_args": [], "data_directory": ""
            }), encoding="utf-8")
            with patch("core.siril.CONFIG_PATH", path):
                for page in (
                    "recherche.py",
                    "mosaiques.py",
                    "mosaiques_hst.py",
                    "palettes_jwst.py",
                ):
                    app = AppTest.from_file(str(root / "ui/pages" / page)).run()
                    self.assertFalse(app.exception)
                    self.assertTrue(any("dossier de données" in error.value for error in app.error))

    def test_page_renames_and_deletes_personal_palettes_with_confirmation(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/configuration.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            path = Path(folder) / "config.json"
            original = {
                "siril_path": "siril",
                "siril_args": [],
                "data_directory": folder,
                "personal_palettes": {
                    "Première": [0.8, 0.2, 0.7, 0.3, 1],
                    "Deuxième": [1, 0, 0.5, 0.5, 1],
                },
            }
            path.write_text(json.dumps(original), encoding="utf-8")
            with patch("core.siril.CONFIG_PATH", path):
                app = AppTest.from_file(str(page)).run()
                app.selectbox[0].select("Première").run()
                self.assertTrue(app.button[2].disabled)
                app.text_input[2].set_value("Deuxième")
                app.button[1].click().run()
                self.assertTrue(app.error)
                self.assertEqual(json.loads(path.read_text()), original)
                app.text_input[2].set_value("Nouvelle")
                app.button[1].click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("renommée" in item.value for item in app.success))
                config = json.loads(path.read_text())
                self.assertEqual(config["personal_palettes"]["Nouvelle"], original["personal_palettes"]["Première"])
                self.assertNotIn("Première", config["personal_palettes"])
                app.selectbox[0].select("Nouvelle").run()
                app.checkbox[0].check().run()
                self.assertFalse(app.button[2].disabled)
                app.selectbox[0].select("Deuxième").run()
                self.assertFalse(app.checkbox[0].value)
                self.assertTrue(app.button[2].disabled)
                app.selectbox[0].select("Nouvelle").run()
                app.checkbox[0].check().run()
                app.button[2].click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("supprimée" in item.value for item in app.success))
                config = json.loads(path.read_text())
                self.assertEqual(set(config["personal_palettes"]), {"Deuxième"})
                self.assertEqual(config["siril_path"], "siril")
                self.assertEqual(config["data_directory"], folder)


if __name__ == "__main__":
    unittest.main()
