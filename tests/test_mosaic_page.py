import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import psutil
from streamlit.testing.v1 import AppTest

from core.gpu_monitor import GPUUtilizationError
from core.diagnostics import WorkflowLog
from ui.download_resume import pending_download_matches_source


class MosaicPageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temp_directory = str(Path(temporary.name) / "mosaic-work")
        mock = patch("core.siril.get_mosaic_temp_directory", return_value=self.temp_directory)
        mock.start()
        self.addCleanup(mock.stop)
        data_directory = patch("core.siril.get_data_directory", return_value=temporary.name)
        data_directory.start()
        self.addCleanup(data_directory.stop)

    def test_pending_download_blocks_mosaics_for_related_source_folders(self):
        pending = {"root": self.temp_directory, "target": "NGC_1433"}
        self.assertTrue(
            pending_download_matches_source(
                Path(self.temp_directory) / "NGC_1433", pending
            )
        )
        self.assertTrue(pending_download_matches_source(self.temp_directory, pending))
        self.assertTrue(
            pending_download_matches_source(
                Path(self.temp_directory) / "NGC_1433" / "ROMAN", pending
            )
        )
        self.assertFalse(
            pending_download_matches_source(
                Path(self.temp_directory) / "M16", pending
            )
        )

    def test_selects_existing_workflow_log_after_restart(self):
        data_directory = str(Path(self.temp_directory).parent)
        log = WorkflowLog.create(data_directory)
        log.write("MAST", "Recherche précédente")
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        next(widget for widget in app.selectbox if widget.label.startswith("Journal")).select(
            log.path.name
        ).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["workflow_log"].path, log.path)
        self.assertTrue(any(str(log.path) in item.value for item in app.caption))

    def test_journal_write_failure_is_visible(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        log = WorkflowLog(Path(self.temp_directory).parent)
        log.write("MAST", "échec")
        app = AppTest.from_file(str(page))
        app.session_state["workflow_log"] = log
        app.run()
        self.assertTrue(any("Impossible d'écrire le journal" in item.value for item in app.error))
        self.assertFalse(app.exception)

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
                [sys.executable, str(script), str(source), "--temp-dir", self.temp_directory],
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
            self.assertFalse((source / "MOSAICS_JWST" / "rapport.txt").exists())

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
            log = WorkflowLog.create(source)
            log.write("ALADIN", "Recherche M16")
            app.session_state["workflow_log"] = log
            nested = Path(source) / "nested"
            nested.mkdir()
            (nested / "image_I2D.FITS").touch()
            app.text_input[0].set_value(source)
            app.text_input[1].set_value(output)
            process = type(
                "Process",
                (),
                {
                    "pid": os.getpid(),
                    "stdout": StringIO(
                        "Recherche des images JWST...\n"
                        "AVERTISSEMENT : image.fits sans carte WHT\n"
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
            self.assertEqual(
                command[4:], ["--output", str(Path(output).resolve()), "--temp-dir", self.temp_directory]
            )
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
            journal = log.path.read_text(encoding="utf-8")
            self.assertIn("[ALADIN] [INFO] Recherche M16", journal)
            self.assertIn("AVERTISSEMENT : image.fits sans carte WHT", journal)
            self.assertIn("Progression SCAN : 1/1", journal)
            self.assertIn("Mosaïque créée : test.fits", journal)
            self.assertIn("code de sortie 0", journal)

    def test_detects_and_launches_roman_mosaic_script(self):
        from astropy.io import fits

        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            roman_header = fits.Header({"ROMCONV": True, "TELESCOP": "ROMAN"})
            fits.PrimaryHDU(header=roman_header).writeto(
                Path(source) / "image_cal.fits"
            )
            # A similarly named FITS from another mission is not Roman input.
            fits.PrimaryHDU().writeto(Path(source) / "other_coadd.fits")
            app.text_input[0].set_value(source)
            app.text_input[1].set_value(output)
            process = type("Process", (), {
                "pid": os.getpid(),
                "stdout": StringIO("MOSAIC_GPU_DEVICE:GPU:Test GPU\nMOSAIC_PROGRESS:SCAN:1:1\n"),
                "wait": lambda self: 0,
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: None,
            })()
            gpu = Mock(name="gpu")
            gpu.name = "Test GPU"
            gpu.utilization.return_value = 47
            with patch("subprocess.Popen", return_value=process) as run, \
                 patch("core.gpu_monitor.NvidiaGPUMonitor", return_value=gpu) as monitor:
                self.assertFalse(app.selectbox)
                app.button[0].click().run()
                run.assert_not_called()
                app.selectbox[0].select("Haute qualité (1,5×, 66,7 %)")
                app.checkbox[0].check()
                app.button[-1].click().run()

            command = run.call_args.args[0]
            script = (
                Path(__file__).resolve().parents[1]
                / "telescope"
                / "ROMAN"
                / "ROMAN_Mosaic.py"
            )
            self.assertEqual(command[1:3], ["-u", str(script)])
            self.assertEqual(command[3], str(Path(source).resolve()))
            self.assertEqual(
                command[4:], ["--output", str(Path(output).resolve()), "--temp-dir", self.temp_directory,
                              "--reduction", "1.5", "--gzip2"]
            )
            self.assertTrue(any("Activité CPU — ROMAN" in item.value for item in app.markdown))
            self.assertTrue(any("Activité GPU — ROMAN" in item.value and "47.0 %" in item.value
                                for item in app.markdown))
            monitor.assert_called_once_with("Test GPU")
            self.assertTrue(app.success)
            self.assertFalse(app.exception)

    def test_mixed_folder_prompts_for_roman_options_only_after_selection(self):
        from astropy.io import fits

        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        with tempfile.TemporaryDirectory() as source:
            (Path(source) / "image_i2d.fits").touch()
            roman = Path(source) / "image_cal.fits"
            fits.PrimaryHDU(header=fits.Header({
                "ROMCONV": True, "TELESCOP": "ROMAN"
            })).writeto(roman)
            app = AppTest.from_file(str(page)).run()
            app.text_input[0].set_value(source)
            process = type("Process", (), {
                "pid": os.getpid(),
                "stdout": StringIO("Traitement terminé\n"),
                "wait": lambda self: 0,
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: None,
            })()
            with patch("subprocess.Popen", return_value=process) as run:
                app.button[0].click().run()
                self.assertFalse(app.selectbox)
                app.radio[0].set_value("JWST").run()
                self.assertFalse(app.selectbox)
                app.radio[0].set_value("ROMAN").run()
                run.assert_not_called()
                self.assertTrue(app.selectbox)
                elements = list(app.main)
                radio_index = next(i for i, element in enumerate(elements) if element.type == "radio")
                options_index = next(i for i, element in enumerate(elements) if element.type == "selectbox")
                launch_index = next(
                    i for i, element in enumerate(elements)
                    if element.type == "button" and element.label == "Lancer le traitement sélectionné"
                )
                self.assertLess(radio_index, options_index)
                self.assertLess(options_index, launch_index)
                app.radio[0].set_value("JWST").run()
                self.assertFalse(app.selectbox)
                app.radio[0].set_value("ROMAN").run()
                app.button[1].click().run()
                run.assert_called_once()
                command = run.call_args.args[0]
                self.assertEqual(Path(command[2]).name, "ROMAN_Mosaic.py")
                self.assertEqual(command[-2:], ["--reduction", "2"])
                self.assertTrue(app.success)

                run.reset_mock()
                app.button[0].click().run()
                app.radio[0].set_value("ROMAN").run()
                roman.unlink()
                app.button[1].click().run()
                run.assert_not_called()
            self.assertTrue(any("Aucune image ROMAN" in e.value for e in app.error))
            self.assertFalse(app.exception)

    def test_empty_folder_reports_no_supported_images(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        with tempfile.TemporaryDirectory() as source:
            (Path(source) / "image_cal.fits").touch()
            app.text_input[0].set_value(source)
            with patch("subprocess.Popen") as run:
                app.button[0].click().run()
            run.assert_not_called()
            self.assertTrue(any("Aucune image JWST, HST ou Roman" in e.value for e in app.error))
            self.assertFalse(app.exception)

    def test_mixed_folder_requires_choice_and_runs_only_selected_script(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            (Path(source) / "image_i2d.fits").touch()
            (Path(source) / "image_drc.fits").touch()
            for telescope in ("JWST", "HST"):
                with self.subTest(telescope=telescope):
                    app = AppTest.from_file(str(page)).run()
                    app.text_input[0].set_value(source)
                    app.text_input[1].set_value(output)
                    process = type("Process", (), {
                        "pid": os.getpid(),
                        "stdout": StringIO("MOSAIC_PROGRESS:SCAN:1:1\n"),
                        "wait": lambda self: 0,
                        "__enter__": lambda self: self,
                        "__exit__": lambda self, *args: None,
                    })()
                    with patch("subprocess.Popen", return_value=process) as run:
                        app.button[0].click().run()
                        run.assert_not_called()
                        self.assertEqual(app.radio[0].options, ["JWST", "HST", "ROMAN"])
                        self.assertIsNone(app.radio[0].value)
                        app.button[1].click().run()
                        run.assert_not_called()
                        self.assertTrue(app.warning)
                        app.radio[0].set_value(telescope).run()
                        app.button[1].click().run()
                    run.assert_called_once()
                    command = run.call_args.args[0]
                    self.assertEqual(Path(command[2]).name, f"{telescope}_Mosaic.py")
                    self.assertEqual(
                        command[4:], ["--output", str(Path(output)), "--temp-dir", self.temp_directory]
                    )
                    self.assertTrue(app.success)
                    self.assertFalse(app.exception)

    def test_mixed_real_fits_create_only_selected_mosaic(self):
        import numpy as np
        from astropy.io import fits
        from astropy.wcs import WCS
        from tests.test_hst_mosaic import write_hst_image

        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        with tempfile.TemporaryDirectory() as source:
            folder = Path(source)
            write_hst_image(folder / "image_flt.fits")
            wcs = WCS(naxis=2)
            wcs.wcs.crpix = [2, 2]
            wcs.wcs.crval = [10, 20]
            wcs.wcs.cdelt = [-0.0001, 0.0001]
            wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
            primary = fits.PrimaryHDU(header=fits.Header({
                "TARGNAME": "NGC 1234", "INSTRUME": "NIRCAM",
                "FILTER": "F200W", "EXP_TYPE": "NRC_IMAGE",
                "TELESCOP": "JWST", "BUNIT": "MJy/sr",
            }))
            science = fits.ImageHDU(
                np.ones((4, 4), dtype=np.float32), header=wcs.to_header(), name="SCI"
            )
            fits.HDUList([primary, science]).writeto(folder / "image_i2d.fits")
            app.text_input[0].set_value(source)
            app.button[0].click().run()
            app.radio[0].set_value("HST").run()
            app.button[1].click().run(timeout=60)
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertTrue(app.success)
            self.assertEqual(app.session_state["mosaic_output_dir"], str(folder / "MOSAICS_HST"))
            self.assertFalse((folder / "MOSAICS_JWST").exists())

            app.button[0].click().run(timeout=60)
            app.radio[0].set_value("JWST").run()
            app.button[1].click().run(timeout=60)
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertTrue(app.success)
            self.assertEqual(app.session_state["mosaic_output_dir"], str(folder / "MOSAICS_JWST"))
            for telescope, directory in (("JWST", "MOSAICS_JWST"), ("HST", "MOSAICS_HST")):
                mosaics = list((folder / directory).glob("*_mosaic.fits"))
                self.assertEqual(len(mosaics), 1)
                with fits.open(mosaics[0]) as hdul:
                    self.assertEqual(hdul[0].header["TELESCOP"], telescope)

    def test_choice_is_invalidated_when_source_or_files_change(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        app = AppTest.from_file(str(page)).run()
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as other:
            jwst = Path(source) / "image_i2d.fits"
            jwst.touch()
            (Path(source) / "image_drc.fits").touch()
            app.text_input[0].set_value(source)
            app.button[0].click().run()
            app.radio[0].set_value("JWST").run()
            jwst.unlink()
            with patch("subprocess.Popen") as run:
                app.button[1].click().run()
                run.assert_not_called()
            self.assertTrue(any("Aucune image JWST" in e.value for e in app.error))

            app.text_input[0].set_value(other).run()
            self.assertFalse(app.radio)
            with patch("subprocess.Popen") as run:
                app.button[0].click().run()
                run.assert_not_called()
            self.assertTrue(any("Aucune image JWST, HST ou Roman" in e.value for e in app.error))

    def test_cpu_chart_updates_while_script_is_silent(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        for telescope, filename in (("JWST", "image_i2d.fits"), ("HST", "image_drc.fits")):
            with self.subTest(telescope=telescope), tempfile.TemporaryDirectory() as source:
                app = AppTest.from_file(str(page)).run()
                (Path(source) / filename).touch()
                app.text_input[0].set_value(source)

                def slow_output():
                    time.sleep(1.2)
                    yield "Traitement terminé\n"

                process = type("Process", (), {
                    "pid": 12345,
                    "stdout": slow_output(),
                    "wait": lambda self: 0,
                    "__enter__": lambda self: self,
                    "__exit__": lambda self, *args: None,
                })()
                monitor = Mock()
                monitor.cpu_percent.side_effect = [0.0, 137.5]
                with patch("subprocess.Popen", return_value=process), patch(
                    "psutil.Process", return_value=monitor
                ) as get_process:
                    app.button[0].click().run(timeout=10)
                get_process.assert_called_once_with(12345)
                self.assertGreaterEqual(monitor.cpu_percent.call_count, 2)
                chart = next(item.value for item in app.markdown if "mosaic-cpu-monitor" in item.value)
                self.assertIn(f"Activité CPU — {telescope}", chart)
                self.assertIn(f"Processus {telescope}", chart)
                self.assertIn("137.5 %", chart)
                self.assertIn("100 % = un cœur logique", chart)
                self.assertIn("mosaic-cpu-chart", chart)
                self.assertIn("Terminé", chart)
                self.assertFalse(app.exception)
                self.assertTrue(app.success)

    def test_cpu_monitor_failure_does_not_stop_processing(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        for telescope, filename in (("JWST", "image_i2d.fits"), ("HST", "image_drc.fits")):
            with self.subTest(telescope=telescope), tempfile.TemporaryDirectory() as source:
                app = AppTest.from_file(str(page)).run()
                (Path(source) / filename).touch()
                app.text_input[0].set_value(source)
                process = type("Process", (), {
                    "pid": 12345,
                    "stdout": StringIO("Traitement terminé\n"),
                    "wait": lambda self: 0,
                    "__enter__": lambda self: self,
                    "__exit__": lambda self, *args: None,
                })()
                with patch("subprocess.Popen", return_value=process), patch(
                    "psutil.Process", side_effect=psutil.AccessDenied(pid=12345)
                ):
                    app.button[0].click().run()
                self.assertTrue(any("Mesure CPU indisponible" in item.value for item in app.warning))
                self.assertTrue(app.success)
                self.assertFalse(app.exception)

    def test_jwst_timer_and_gpu_chart_update_next_to_cpu(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        for marker, expected_device in (("CPU", None), ("GPU:Test GPU", "Test GPU")):
            with self.subTest(mode=marker), tempfile.TemporaryDirectory() as source:
                app = AppTest.from_file(str(page)).run()
                (Path(source) / "image_i2d.fits").touch()
                app.text_input[0].set_value(source)

                def slow_output():
                    yield f"MOSAIC_GPU_DEVICE:{marker}\n"
                    time.sleep(1.2)
                    yield "Traitement terminé\n"

                process = type("Process", (), {
                    "pid": 12345,
                    "stdout": slow_output(),
                    "wait": lambda self: 0,
                    "__enter__": lambda self: self,
                    "__exit__": lambda self, *args: None,
                })()
                cpu = Mock()
                cpu.cpu_percent.side_effect = [0.0, 137.5]
                gpu = Mock()
                gpu.name = "Test GPU"
                gpu.utilization.side_effect = [11, 42]
                with patch("subprocess.Popen", return_value=process), patch(
                    "psutil.Process", return_value=cpu
                ), patch("core.gpu_monitor.NvidiaGPUMonitor", return_value=gpu) as monitor:
                    app.button[0].click().run(timeout=10)

                monitor.assert_called_once_with(expected_device)
                gpu.close.assert_called_once()
                columns = app.get("column")
                self.assertEqual(len(columns), 2)
                self.assertTrue(any("Activité CPU" in item.value for item in columns[0].get("markdown")))
                gpu_chart = next(item.value for item in columns[1].get("markdown") if "Activité GPU" in item.value)
                self.assertIn("42.0 %", gpu_chart)
                self.assertIn("utilisation globale, tous processus", gpu_chart)
                self.assertIn("Test GPU", gpu_chart)
                timer = next(item.value for item in app.markdown if "Temps total" in item.value)
                match = re.search(r"(\d+):(\d+):(\d+\.\d+)", timer)
                self.assertIsNotNone(match)
                self.assertGreaterEqual(float(match.group(3)), 1.1)
                self.assertFalse(any("MOSAIC_GPU_DEVICE:" in item.value for item in app.markdown))
                self.assertFalse(app.exception)
                self.assertTrue(app.success)

    def test_gpu_measurement_failure_does_not_stop_jwst(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        with tempfile.TemporaryDirectory() as source:
            app = AppTest.from_file(str(page)).run()
            (Path(source) / "image_i2d.fits").touch()
            app.text_input[0].set_value(source)
            process = type("Process", (), {
                "pid": os.getpid(),
                "stdout": StringIO("MOSAIC_GPU_DEVICE:GPU:Test GPU\nTraitement terminé\n"),
                "wait": lambda self: 0,
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: None,
            })()
            with patch("subprocess.Popen", return_value=process), patch(
                "core.gpu_monitor.NvidiaGPUMonitor",
                side_effect=GPUUtilizationError("NVML absent"),
            ):
                app.button[0].click().run()
            self.assertTrue(any("NVML absent" in item.value for item in app.warning))
            self.assertTrue(any("Indisponible" in item.value for item in app.markdown))
            self.assertTrue(any("Temps total" in item.value for item in app.markdown))
            self.assertTrue(app.success)
            self.assertFalse(app.exception)

    def test_hst_has_timer_and_gpu_chart(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        with tempfile.TemporaryDirectory() as source:
            app = AppTest.from_file(str(page)).run()
            (Path(source) / "image_drc.fits").touch()
            app.text_input[0].set_value(source)
            process = type("Process", (), {
                "pid": os.getpid(),
                "stdout": StringIO("MOSAIC_GPU_DEVICE:GPU:Test GPU\nTraitement terminé\n"),
                "wait": lambda self: 0,
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: None,
            })()
            gpu = Mock()
            gpu.name = "Test GPU"
            gpu.utilization.return_value = 47
            with patch("subprocess.Popen", return_value=process), patch(
                "core.gpu_monitor.NvidiaGPUMonitor", return_value=gpu
            ) as monitor:
                app.button[0].click().run()
            monitor.assert_called_once_with("Test GPU")
            columns = app.get("column")
            self.assertEqual(len(columns), 2)
            self.assertTrue(any("Activité CPU — HST" in item.value for item in columns[0].get("markdown")))
            self.assertTrue(any("Activité GPU — HST" in item.value and "47.0 %" in item.value
                                for item in columns[1].get("markdown")))
            self.assertTrue(any("Temps total" in item.value for item in app.markdown))
            self.assertTrue(app.success)
            self.assertFalse(app.exception)

    def test_jwst_failure_still_displays_final_elapsed_time(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/mosaiques.py"
        with tempfile.TemporaryDirectory() as source:
            app = AppTest.from_file(str(page)).run()
            (Path(source) / "image_i2d.fits").touch()
            app.text_input[0].set_value(source)
            process = type("Process", (), {
                "pid": os.getpid(),
                "stdout": StringIO("Échec du traitement\n"),
                "wait": lambda self: 1,
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: None,
            })()
            with patch("subprocess.Popen", return_value=process):
                app.button[0].click().run()
            self.assertTrue(any("Temps total" in item.value for item in app.markdown))
            self.assertTrue(any("a échoué" in item.value for item in app.error))
            self.assertFalse(app.success)
            self.assertFalse(app.exception)
            journal = app.session_state["workflow_log"].path.read_text(encoding="utf-8")
            self.assertIn("Échec du traitement", journal)
            self.assertIn("code de sortie 1", journal)


if __name__ == "__main__":
    unittest.main()
