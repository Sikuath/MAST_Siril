import json
import os
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.hardware import GPUResult, HardwareReport
from core.diagnostics import WorkflowLog
from core.mast import DEFAULT_DOWNLOAD_DIR
from core.siril import (
    DEFAULT_MOSAIC_TEMP_DIRECTORY, get_data_directory, get_mosaic_compute_mode,
    get_mosaic_temp_directory,
    load_siril_gui_config, save_siril_settings,
)


class ConfigurationTests(unittest.TestCase):
    def test_journal_table_view_delete_and_active_protection(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/journalisation.py"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({
                "siril_path": "siril", "siril_args": [], "data_directory": folder,
            }), encoding="utf-8")
            directory = root / "logs"
            directory.mkdir()
            old = directory / "recherche_20270101.log"
            older = directory / "recherche_20261231.log"
            active = directory / "recherche_20270102.log"
            pending = directory / "recherche_20270103.log"
            unrelated = directory / "autre.log"
            old.write_text("Ancien journal\n<script>alert('test')</script>", encoding="utf-8")
            older.write_text("Journal plus ancien", encoding="utf-8")
            active.write_text("Journal actif", encoding="utf-8")
            pending.write_text("Journal en attente", encoding="utf-8")
            unrelated.write_text("À conserver", encoding="utf-8")
            (directory / "recherche_lien.log").symlink_to(unrelated)
            with patch("core.siril.CONFIG_PATH", config), \
                 patch("core.downloads.load_pending_download",
                       return_value={"workflow_log": str(pending)}):
                app = AppTest.from_file(str(page))
                app.session_state["workflow_log"] = WorkflowLog(active)
                app.run()
                self.assertFalse(app.exception)
                rows = app.dataframe[0].value.to_dict("records")
                self.assertEqual(
                    [row["Journal"] for row in rows],
                    [pending.name, active.name, old.name, older.name],
                )
                self.assertEqual([row["État"] for row in rows], ["Protégé", "Protégé", "", ""])
                app.selectbox[0].select(old).run()
                terminal = next(
                    item.value for item in app.markdown if 'class="mosaic-terminal"' in item.value
                )
                self.assertIn("Ancien journal\n", terminal)
                self.assertIn("&lt;script&gt;alert(&#x27;test&#x27;)&lt;/script&gt;", terminal)
                self.assertNotIn("<script>", terminal)

                table_key = f"workflow_logs_table_{app.session_state['workflow_logs_generation']}"
                app.session_state[table_key] = {
                    "edited_rows": {1: {"Sélectionner": True}},
                    "added_rows": [], "deleted_rows": [],
                }
                app.run()
                self.assertTrue(any("journaux protégés" in w.value for w in app.warning))
                self.assertFalse(any(b.label == "Supprimer les journaux sélectionnés" for b in app.button))

                app.session_state[table_key] = {
                    "edited_rows": {2: {"Sélectionner": True}, 3: {"Sélectionner": True}},
                    "added_rows": [], "deleted_rows": [],
                }
                app.run()
                next(c for c in app.checkbox if c.label.startswith("Confirmer la suppression")).check().run()
                next(b for b in app.button if b.label == "Supprimer les journaux sélectionnés").click().run()
                self.assertFalse(app.exception)
                self.assertFalse(old.exists())
                self.assertFalse(older.exists())
                self.assertTrue(active.exists())
                self.assertTrue(pending.exists())
                self.assertTrue(unrelated.exists())
                self.assertTrue(any("supprimé" in message.value for message in app.success))

    def test_saving_preserves_other_settings_and_updates_siril_command(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({
                "siril_path": "siril", "siril_args": [], "other": {"value": 7}
            }), encoding="utf-8")
            path.chmod(0o640)
            with patch("core.siril.CONFIG_PATH", path):
                self.assertEqual(get_data_directory(), DEFAULT_DOWNLOAD_DIR)
                self.assertEqual(get_mosaic_compute_mode(), "cpu")
                self.assertEqual(
                    get_mosaic_temp_directory(),
                    str(Path(DEFAULT_MOSAIC_TEMP_DIRECTORY).expanduser().resolve()),
                )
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
            temporary = Path(folder) / "temporary"
            with patch("core.siril.CONFIG_PATH", path):
                app = AppTest.from_file(str(root / "app.py")).run()
                app.switch_page("ui/pages/configuration.py").run()
                self.assertFalse(app.exception)
                self.assertEqual(app.text_input[1].value, "siril")
                app.text_input[0].set_value(str(directory))
                app.text_input[1].set_value("/usr/bin/flatpak")
                app.text_input[2].set_value(str(temporary))
                app.text_area[0].set_value('["run", "org.siril.Siril"]')
                app.button[0].click().run()
                self.assertFalse(app.exception)
                self.assertTrue(app.success)
                saved = json.loads(path.read_text())
                self.assertEqual(saved, {
                    "siril_path": "/usr/bin/flatpak",
                    "siril_args": ["run", "org.siril.Siril"],
                    "data_directory": str(directory),
                    "mosaic_temp_directory": str(temporary),
                    "mosaic_compute_mode": "cpu",
                    "other": True,
                })
                for invalid in ("[", '[1]'):
                    app.text_area[0].set_value(invalid)
                    app.button[0].click().run()
                    self.assertTrue(app.error)
                    self.assertEqual(json.loads(path.read_text()), saved)
                app.text_area[0].set_value('["run"]')
                for invalid in (" ", str(path)):
                    app.text_input[2].set_value(invalid)
                    app.button[0].click().run()
                    self.assertTrue(app.error)
                    self.assertEqual(json.loads(path.read_text()), saved)
                app.text_input[2].set_value(str(temporary))
                app.text_input[0].set_value(" ")
                app.button[0].click().run()
                self.assertTrue(app.error)
                self.assertEqual(json.loads(path.read_text()), saved)

                for page, label in [
                    ("ui/pages/recherche_mast.py", "Dossier de téléchargement"),
                    ("ui/pages/mosaiques.py", "Dossier contenant les images"),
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
                    "recherche_mast.py",
                    "mosaiques.py",
                    "palettes_jwst.py",
                ):
                    app = AppTest.from_file(str(root / "ui/pages" / page)).run()
                    self.assertFalse(app.exception)
                    self.assertTrue(any("dossier de données" in error.value for error in app.error))

    def test_hardware_test_and_gpu_mode_are_validated_and_persisted(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/configuration.py"
        failed = HardwareReport(
            "CPU test", 4, 8 * 1024**3, None,
            (GPUResult("GPU test", 4 * 1024**3, "pilote indisponible"),), (),
        )
        available = HardwareReport(
            "CPU test", 4, 8 * 1024**3, None,
            (GPUResult("GPU test", 4 * 1024**3, None),), (),
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            original = {"siril_path": "siril", "siril_args": [], "other": True}
            path.write_text(json.dumps(original), encoding="utf-8")
            with patch("core.siril.CONFIG_PATH", path), patch(
                "core.hardware.check_hardware", return_value=failed
            ) as check:
                app = AppTest.from_file(str(page)).run()
                next(b for b in app.button if b.label == "Tester le matériel").click().run()
                self.assertTrue(any("CPU test" in item.value for item in app.markdown))
                self.assertTrue(any("pilote indisponible" in item.value for item in app.warning))
                app.radio[0].set_value("gpu")
                app.button[0].click().run()
                self.assertEqual(json.loads(path.read_text()), original)
                self.assertTrue(any("aucun GPU OpenCL" in item.value for item in app.error))
                self.assertEqual(check.call_count, 2)

                check.return_value = available
                app.button[0].click().run()
                self.assertFalse(app.exception)
                self.assertEqual(json.loads(path.read_text())["mosaic_compute_mode"], "gpu")
                self.assertTrue(any("test de calcul OpenCL réussi" in item.value for item in app.success))

                reloaded = AppTest.from_file(str(page)).run()
                self.assertEqual(reloaded.radio[0].value, "gpu")
                reloaded.radio[0].set_value("cpu")
                reloaded.button[0].click().run()
                self.assertEqual(json.loads(path.read_text())["mosaic_compute_mode"], "cpu")
                self.assertEqual(check.call_count, 3)

    def test_invalid_compute_mode_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({"siril_path": "siril", "mosaic_compute_mode": "other"}))
            with patch("core.siril.CONFIG_PATH", path):
                with self.assertRaises(RuntimeError):
                    get_mosaic_compute_mode()
                before = path.read_text()
                with self.assertRaises(ValueError):
                    save_siril_settings("siril", [], mosaic_compute_mode="other")
                self.assertEqual(path.read_text(), before)

    def test_mosaic_launch_uses_saved_temporary_directory(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({"siril_path": "siril", "siril_args": []}))
            (Path(folder) / "image_i2d.fits").touch()
            temporary = Path(folder) / "configured-temp"
            process = type("Process", (), {
                "pid": os.getpid(),
                "stdout": StringIO("MOSAIC_PROGRESS:SCAN:1:1\n"),
                "wait": lambda self: 0,
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: None,
            })()
            with patch("core.siril.CONFIG_PATH", path):
                save_siril_settings("siril", [], folder, str(temporary))
                app = AppTest.from_file(str(page)).run()
                with patch("subprocess.Popen", return_value=process) as run:
                    app.button[0].click().run()
                self.assertEqual(run.call_args.args[0][-2:], ["--temp-dir", str(temporary)])
                self.assertTrue(app.success)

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
                self.assertTrue(next(b for b in app.button if b.label == "Supprimer la palette").disabled)
                app.text_input[3].set_value("Deuxième")
                next(b for b in app.button if b.label == "Renommer la palette").click().run()
                self.assertTrue(app.error)
                self.assertEqual(json.loads(path.read_text()), original)
                app.text_input[3].set_value("Nouvelle")
                next(b for b in app.button if b.label == "Renommer la palette").click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("renommée" in item.value for item in app.success))
                config = json.loads(path.read_text())
                self.assertEqual(config["personal_palettes"]["Nouvelle"], original["personal_palettes"]["Première"])
                self.assertNotIn("Première", config["personal_palettes"])
                app.selectbox[0].select("Nouvelle").run()
                app.checkbox[0].check().run()
                self.assertFalse(next(b for b in app.button if b.label == "Supprimer la palette").disabled)
                app.selectbox[0].select("Deuxième").run()
                self.assertFalse(app.checkbox[0].value)
                self.assertTrue(next(b for b in app.button if b.label == "Supprimer la palette").disabled)
                app.selectbox[0].select("Nouvelle").run()
                app.checkbox[0].check().run()
                next(b for b in app.button if b.label == "Supprimer la palette").click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("supprimée" in item.value for item in app.success))
                config = json.loads(path.read_text())
                self.assertEqual(set(config["personal_palettes"]), {"Deuxième"})
                self.assertEqual(config["siril_path"], "siril")
                self.assertEqual(config["data_directory"], folder)


if __name__ == "__main__":
    unittest.main()
