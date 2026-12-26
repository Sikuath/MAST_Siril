import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from core.siril import launch_siril_gui, load_siril_gui_config


class SirilGuiTests(unittest.TestCase):
    def test_graphical_command_uses_siril_instead_of_cli(self):
        cases = [
            (["/usr/bin/flatpak", "run", "--command=siril-cli", "org.siril.Siril"],
             ["/usr/bin/flatpak", "run", "--command=siril", "org.siril.Siril"]),
            (["/usr/bin/flatpak", "run", "org.siril.Siril"],
             ["/usr/bin/flatpak", "run", "org.siril.Siril"]),
            (["/opt/siril/siril-cli", "--option"], ["/opt/siril/siril", "--option"]),
            (["siril", "--option"], ["siril", "--option"]),
        ]
        for configured, expected in cases:
            with self.subTest(configured=configured):
                with patch("core.siril._configured_command", return_value=configured[:]):
                    self.assertEqual(load_siril_gui_config(), expected)

    def test_launch_reports_immediate_failure(self):
        process = Mock()
        with patch("core.siril.load_siril_gui_config", return_value=["siril"]), \
             patch("core.siril.shutil.which", return_value="/usr/bin/siril"), \
             patch("core.siril.subprocess.Popen", return_value=process) as popen:
            process.wait.side_effect = subprocess.TimeoutExpired("siril", 1)
            launch_siril_gui()
            popen.assert_called_once_with(["siril"], start_new_session=True)
            process.wait.side_effect = None
            process.wait.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "code 1"):
                launch_siril_gui()

    def test_navigation_embeds_workflow_and_launches_once_per_session(self):
        root = Path(__file__).resolve().parents[1]
        with patch("core.siril.launch_siril_gui") as launch:
            app = AppTest.from_file(str(root / "app.py")).run()
            self.assertFalse(app.exception)
            app.switch_page("ui/pages/traitement_siril.py").run()
            self.assertFalse(app.exception)
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(app.sidebar.title[0].value, "MAST Siril")
            workflow = app.get("iframe")[0].proto.srcdoc
            self.assertIn("Workflow astrophotographique", workflow)
            self.assertIn("<details>", workflow)
            self.assertIn(".workflow-table", workflow)
            self.assertNotIn('href="./workflow.css"', workflow)
            self.assertNotIn('@import url("../../ui/style.css")', workflow)
            app.run()
            self.assertEqual(launch.call_count, 1)
            app.switch_page("ui/pages/recherche_mast.py").run()
            app.switch_page("ui/pages/traitement_siril.py").run()
            self.assertFalse(app.exception)
            self.assertEqual(launch.call_count, 1)
            self.assertIn("Workflow astrophotographique", app.get("iframe")[0].proto.srcdoc)

    def test_page_shows_launch_errors(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/traitement_siril.py"
        with patch("core.siril.launch_siril_gui", side_effect=RuntimeError("introuvable")):
            app = AppTest.from_file(str(page)).run()
        self.assertFalse(app.exception)
        self.assertIn("introuvable", app.error[0].value)
        self.assertIn("Workflow astrophotographique", app.get("iframe")[0].proto.srcdoc)


if __name__ == "__main__":
    unittest.main()
