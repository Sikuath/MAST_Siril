import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


class MosaicPageTests(unittest.TestCase):
    def test_script_prints_final_report_without_creating_report_file(self):
        script = (
            Path(__file__).resolve().parents[1]
            / "telescope"
            / "JWST"
            / "JWST_Mosaic.py"
        )
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            invalid_file = source / "invalid_i2d.fits"
            invalid_file.write_bytes(b"not a FITS file")
            result = subprocess.run(
                [sys.executable, str(script), str(source)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )

            final_report = result.stdout.split("TRAITEMENT TERMINÉ", 1)[1]
            self.assertIn(f"Dossier source   : {source.resolve()}", final_report)
            self.assertIn("Groupes traités  : 0", final_report)
            self.assertIn("Mosaïques créées : 0", final_report)
            self.assertIn("Échecs           : 0", final_report)
            self.assertIn("Images ignorées  : 1", final_report)
            self.assertIn(str(invalid_file), final_report)
            self.assertIn("Raison :", final_report)
            self.assertFalse((source / "MOSAICS" / "rapport.txt").exists())

    def test_invalid_source_is_reported_without_starting_script(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        with tempfile.TemporaryDirectory() as folder:
            app.text_input[0].set_value(str(Path(folder) / "missing"))
            with patch("subprocess.Popen") as run:
                app.button[0].click().run()

            run.assert_not_called()
            self.assertTrue(
                any(
                    "Le dossier source n’existe pas" in error.value
                    for error in app.error
                )
            )
            self.assertFalse(app.exception)

    def test_valid_paths_launch_script_with_custom_output(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            app.text_input[0].set_value(source)
            app.text_input[1].set_value(output)
            process = type(
                "Process",
                (),
                {
                    "stdout": StringIO(
                        "Recherche des images JWST...\n"
                        + "".join(f"Ligne {index}\n" for index in range(65))
                        + "MOSAIC_PROGRESS:SCAN:1:1\n"
                        "MOSAIC_PROGRESS:CREATE:1:1\n"
                        "Mosaïque créée : test.fits\n"
                    ),
                    "wait": lambda self: 0,
                    "__enter__": lambda self: self,
                    "__exit__": lambda self, *args: None,
                },
            )()
            with patch("subprocess.Popen", return_value=process) as run:
                app.button[0].click().run()

            command = run.call_args.args[0]
            expected_script = (
                Path(__file__).resolve().parents[1]
                / "telescope"
                / "JWST"
                / "JWST_Mosaic.py"
            )
            self.assertEqual(command[1:3], ["-u", str(expected_script)])
            self.assertEqual(command[3], str(Path(source).resolve()))
            self.assertEqual(command[4:], ["--output", str(Path(output).resolve())])
            self.assertEqual(run.call_args.kwargs["stdout"], subprocess.PIPE)
            self.assertEqual(run.call_args.kwargs["stderr"], subprocess.STDOUT)
            self.assertTrue(
                any(
                    "Traitement des mosaïques terminé" in item.value
                    for item in app.success
                )
            )
            self.assertTrue(
                any(
                    "Mosaïque créée : test.fits" in item.value
                    for item in app.markdown
                )
            )
            terminal = next(
                item.value for item in app.markdown if "mosaic-terminal" in item.value
            )
            self.assertIn("Ligne 0", terminal)
            self.assertIn("Ligne 64", terminal)
            self.assertEqual(app.progress[0].value, 100)
            self.assertFalse(app.exception)


if __name__ == "__main__":
    unittest.main()
