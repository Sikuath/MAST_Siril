import importlib.util
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from scipy import ndimage
from streamlit.delta_generator import DeltaGenerator
from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "ui/pages/pretraitement_mosaiques.py"
SCRIPT = ROOT / "scripts_pretraitement/Reparation_pixels_noirs_mono_JWST.py"
RGB_SCRIPT = ROOT / "scripts_pretraitement/Reparation_pixels_noirs_RVB_JWST.py"


class PreprocessingTests(unittest.TestCase):
    def test_file_mode_repairs_copy_and_preserves_extensions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_mosaic.fits"
            original = np.ones((5, 5), dtype=np.float32)
            original[2, 2] = np.nan
            fits.HDUList([
                fits.PrimaryHDU(original, header=fits.Header({"OBJECT": "M16"})),
                fits.ImageHDU(np.ones((5, 5)), name="EXTRA"),
            ]).writeto(path)
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with fits.open(path) as hdul:
                self.assertTrue(np.isnan(hdul[0].data[2, 2]))
            with fits.open(Path(folder) / "image_mosaic_REPAIRED.fits") as hdul:
                self.assertEqual(hdul[0].data[2, 2], 1)
                self.assertEqual(hdul[0].header["OBJECT"], "M16")
                self.assertEqual(hdul["EXTRA"].data[0, 0], 1)
            mask = fits.getdata(Path(folder) / "image_mosaic_REPAIR_MASK.fits")
            self.assertEqual(mask.sum(), 1)
            self.assertEqual(mask[2, 2], 1)

            repeated = subprocess.run(
                [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True,
            )
            self.assertNotEqual(repeated.returncode, 0)
            self.assertIn("existe déjà", repeated.stderr)
            self.assertEqual(fits.getdata(Path(folder) / "image_mosaic_REPAIRED.fits")[2, 2], 1)

    def test_invalid_image_does_not_create_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cube.fits"
            fits.writeto(path, np.ones((2, 5, 5)))
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("monochrome 2D", result.stderr)
            self.assertFalse((Path(folder) / "cube_REPAIRED.fits").exists())

    def test_repairs_a_small_black_hole_surrounded_by_bright_pixels(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image.fits"
            original = np.ones((31, 31), dtype=np.float32)
            original[12:19, 12:19] = 10
            original[15, 15] = 0
            fits.writeto(path, original)
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            corrected = fits.getdata(Path(folder) / "image_REPAIRED.fits")
            mask = fits.getdata(Path(folder) / "image_REPAIR_MASK.fits")
            self.assertGreater(corrected[15, 15], 0)
            self.assertEqual(mask.sum(), 1)
            np.testing.assert_array_equal(corrected[mask == 0], original[mask == 0])

    def test_rgb_script_repairs_each_channel_and_preserves_original_and_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "couleur.fit"
            original = np.ones((3, 31, 31), dtype=np.float32)
            for index in range(3):
                original[index] *= index + 1
                original[index, 12:19, 12:19] = 10 * (index + 1)
                original[index, 14 + index, 15] = 0
                original[index, 2, 2 + index] = np.nan
            fits.HDUList([
                fits.PrimaryHDU(original, header=fits.Header({"OBJECT": "M16"})),
                fits.ImageHDU(np.ones((5, 5)), name="EXTRA"),
            ]).writeto(path)
            result = subprocess.run(
                [sys.executable, str(RGB_SCRIPT), str(path)], capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            np.testing.assert_array_equal(fits.getdata(path), original)
            with fits.open(Path(folder) / "couleur_REPAIRED.fit") as hdul:
                corrected = hdul[0].data.copy()
                self.assertEqual(hdul[0].header["OBJECT"], "M16")
                self.assertEqual(hdul["EXTRA"].data[0, 0], 1)
            mask = fits.getdata(Path(folder) / "couleur_REPAIR_MASK.fits")
            self.assertEqual(mask.shape, original.shape)
            for index in range(3):
                self.assertEqual(mask[index].sum(), 2)
                self.assertEqual(mask[index, 14 + index, 15], 1)
                self.assertEqual(mask[index, 2, 2 + index], 1)
                self.assertTrue(np.isfinite(corrected[index]).all())
                self.assertGreater(corrected[index, 14 + index, 15], 0)
                np.testing.assert_array_equal(
                    corrected[index][mask[index] == 0], original[index][mask[index] == 0],
                )
            self.assertIn("Couche R", result.stdout)
            self.assertIn("Couche V", result.stdout)
            self.assertIn("Couche B", result.stdout)

            repeated = subprocess.run(
                [sys.executable, str(RGB_SCRIPT), str(path)], capture_output=True, text=True,
            )
            self.assertNotEqual(repeated.returncode, 0)
            self.assertIn("existe déjà", repeated.stderr)
            np.testing.assert_array_equal(
                fits.getdata(Path(folder) / "couleur_REPAIRED.fit"), corrected,
            )

    def test_rgb_script_rejects_non_rgb_and_unrepairable_layers(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cases = {
                "mono": np.ones((5, 5), np.float32),
                "four": np.ones((4, 5, 5), np.float32),
                "last_axis": np.ones((5, 5, 3), np.float32),
                "invalid_layer": np.stack([
                    np.ones((5, 5)), np.full((5, 5), np.nan), np.ones((5, 5)),
                ]),
            }
            for name, data in cases.items():
                with self.subTest(name=name):
                    path = root / f"{name}.fits"
                    fits.writeto(path, data)
                    result = subprocess.run(
                        [sys.executable, str(RGB_SCRIPT), str(path)],
                        capture_output=True, text=True,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(
                        "Aucun pixel valide" if name == "invalid_layer" else "trois plans",
                        result.stderr,
                    )
                    self.assertFalse((root / f"{name}_REPAIRED.fits").exists())
                    self.assertFalse((root / f"{name}_REPAIR_MASK.fits").exists())

    def test_rgb_runs_mono_script_on_temporary_fits_and_recomposes_its_outputs(self):
        spec = importlib.util.spec_from_file_location("repair_rgb", RGB_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rgb.fits"
            original = np.stack([
                np.full((5, 5), index + 1, np.float32) for index in range(3)
            ])
            for index in range(3):
                original[index, 1 + index, 2] = np.nan
            fits.writeto(path, original)
            calls = []
            outputs = []
            run = subprocess.run

            def run_mono(command, **kwargs):
                source = Path(command[-1])
                index = len(calls)
                self.assertTrue(all((source.parent / f"{channel}.fits").exists() for channel in "RVB"))
                self.assertEqual(command[2], str(SCRIPT))
                np.testing.assert_array_equal(fits.getdata(source), original[index])
                calls.append(source)
                result = run(command, **kwargs)
                outputs.append((
                    fits.getdata(source.with_name(source.stem + "_REPAIRED.fits")),
                    fits.getdata(source.with_name(source.stem + "_REPAIR_MASK.fits")),
                ))
                return result

            with patch.object(module.subprocess, "run", side_effect=run_mono):
                module.process_file(path)

            self.assertEqual([path.stem for path in calls], list("RVB"))
            self.assertTrue(all(not path.exists() for path in calls))
            corrected = fits.getdata(Path(folder) / "rgb_REPAIRED.fits")
            masks = fits.getdata(Path(folder) / "rgb_REPAIR_MASK.fits")
            for index, (channel, mask) in enumerate(outputs):
                np.testing.assert_array_equal(corrected[index], channel)
                np.testing.assert_array_equal(masks[index], mask)

    def test_rgb_cleans_temporary_files_when_mono_script_fails(self):
        spec = importlib.util.spec_from_file_location("repair_rgb", RGB_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rgb.fits"
            fits.writeto(path, np.ones((3, 5, 5), np.float32))
            calls = []

            def fail_mono(command, **kwargs):
                calls.append(Path(command[-1]))
                raise subprocess.CalledProcessError(1, command)

            with patch.object(module.subprocess, "run", side_effect=fail_mono):
                with self.assertRaisesRegex(RuntimeError, "couche R"):
                    module.process_file(path)
            self.assertEqual(len(calls), 1)
            self.assertFalse(calls[0].exists())
            self.assertFalse((Path(folder) / "rgb_REPAIRED.fits").exists())
            self.assertFalse((Path(folder) / "rgb_REPAIR_MASK.fits").exists())

    def test_local_defect_detection_matches_full_image_algorithm(self):
        spec = importlib.util.spec_from_file_location("repair_mono", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        rng = np.random.default_rng(42)
        data = rng.uniform(0.1, 10, (70, 80)).astype(np.float32)
        data[rng.random(data.shape) < 0.08] = 0
        data[20:27, 35:42] = 0
        data[0:3, 0:4] = 0
        data[19, 34] = np.nan
        data[69, 79] = np.inf
        nan_mask = ~np.isfinite(data)
        zero_mask = data == 0
        labels, count = ndimage.label(zero_mask)
        sizes = np.bincount(labels.ravel())
        threshold = np.percentile(data[np.isfinite(data) & (data > 0)], 90)
        expected = nan_mask.copy()
        for label in range(1, count + 1):
            if sizes[label] > module.MAX_HOLE_SIZE:
                continue
            component = labels == label
            ring = ndimage.binary_dilation(component, iterations=3) & ~component & ~zero_mask & ~nan_mask
            surrounding = data[ring]
            if surrounding.size and np.median(surrounding) > threshold:
                expected |= component
        with contextlib.redirect_stdout(io.StringIO()):
            actual = module.detect_defects(data)
        np.testing.assert_array_equal(actual, expected)

    def test_page_runs_rgb_script_for_selected_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rgb.fits"
            data = np.ones((3, 5, 5), np.float32)
            data[1, 2, 2] = np.nan
            fits.writeto(path, data)
            with patch("core.siril.get_data_directory", return_value=folder):
                app = AppTest.from_file(str(PAGE)).run()
                key = f"preprocessing_table_{app.session_state['preprocessing_table_generation']}"
                app.session_state[key] = {
                    "edited_rows": {0: {"Sélectionner": True}},
                    "added_rows": [], "deleted_rows": [],
                }
                app.selectbox[0].select("Réparation des pixels noirs RVB JWST").run()
                app.button[0].click().run(timeout=30)
                self.assertFalse(app.exception)
                self.assertTrue(any("1 fichier(s)" in item.value for item in app.success))
                mask = fits.getdata(Path(folder) / "rgb_REPAIR_MASK.fits")
                self.assertEqual(mask[:, 2, 2].tolist(), [0, 1, 0])
                self.assertTrue(any(
                    "mosaic-terminal" in item.value and "Couche V" in item.value
                    for item in app.markdown
                ))

    def test_page_displays_output_before_process_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            fits.writeto(Path(folder) / "rgb.fits", np.ones((3, 5, 5), np.float32))
            seen = []
            original_markdown = DeltaGenerator.markdown
            test = self

            def record_markdown(widget, text, *args, **kwargs):
                if "mosaic-terminal" in text:
                    seen.append(text)
                return original_markdown(widget, text, *args, **kwargs)

            class Process:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                @property
                def stdout(self):
                    def output():
                        yield "Couche R séparée\n"
                        test.assertTrue(any("Couche R séparée" in text for text in seen))
                        yield "Couche V <séparée>\n"
                    return output()

                def wait(self):
                    test.assertTrue(any("Couche V &lt;séparée&gt;" in text for text in seen))
                    return 0

            with patch("core.siril.get_data_directory", return_value=folder):
                app = AppTest.from_file(str(PAGE)).run()
                key = f"preprocessing_table_{app.session_state['preprocessing_table_generation']}"
                app.session_state[key] = {
                    "edited_rows": {0: {"Sélectionner": True}},
                    "added_rows": [], "deleted_rows": [],
                }
                app.selectbox[0].select("Réparation des pixels noirs RVB JWST").run()
                with patch("subprocess.Popen", return_value=Process()), patch.object(
                    DeltaGenerator, "markdown", record_markdown,
                ):
                    app.button[0].click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("1 fichier(s)" in item.value for item in app.success))
                self.assertIn("Couche R séparée", seen[-1])
                self.assertIn("Couche V &lt;séparée&gt;", seen[-1])
                self.assertNotIn("Couche V <séparée>", seen[-1])

    def test_page_processes_only_selected_files_and_reports_failures(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "nested"
            nested.mkdir()
            first = root / "a_mosaic.fits"
            second = nested / "b_mosaic.fits"
            fits.writeto(first, np.ones((5, 5)))
            fits.writeto(second, np.ones((5, 5)))
            fits.writeto(root / "a_mosaic_footprint.fits", np.ones((5, 5)))
            with patch("core.siril.get_data_directory", return_value=folder):
                app = AppTest.from_file(str(PAGE)).run()
                self.assertEqual(app.text_input[0].value, folder)
                key = f"preprocessing_table_{app.session_state['preprocessing_table_generation']}"
                self.assertEqual(list(app.dataframe[0].value["Fichier"]), [
                    "a_mosaic.fits", "nested/b_mosaic.fits",
                ])
                app.session_state[key] = {
                    "edited_rows": {1: {"Sélectionner": True}},
                    "added_rows": [], "deleted_rows": [],
                }
                app.button[0].click().run(timeout=30)
                self.assertFalse(app.exception)
                self.assertTrue(any("1 fichier(s)" in item.value for item in app.success))
                self.assertTrue((nested / "b_mosaic_REPAIRED.fits").exists())
                self.assertFalse((root / "a_mosaic_REPAIRED.fits").exists())

                app.button[0].click().run(timeout=30)
                self.assertTrue(any("1 échec" in item.value for item in app.error))
                self.assertTrue(any(
                    "mosaic-terminal" in item.value and "existe déjà" in item.value
                    for item in app.markdown
                ))

    def test_terminal_keeps_output_from_each_selected_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("premier.fits", "second<script>.fits"):
                fits.writeto(root / name, np.ones((5, 5), np.float32))
            with patch("core.siril.get_data_directory", return_value=folder):
                app = AppTest.from_file(str(PAGE)).run()
                key = f"preprocessing_table_{app.session_state['preprocessing_table_generation']}"
                app.session_state[key] = {
                    "edited_rows": {0: {"Sélectionner": True}, 1: {"Sélectionner": True}},
                    "added_rows": [], "deleted_rows": [],
                }
                app.button[0].click().run(timeout=30)
                self.assertFalse(app.exception)
                terminals = [item.value for item in app.markdown if "mosaic-terminal" in item.value]
                self.assertEqual(len(terminals), 1)
                self.assertIn("premier.fits", terminals[0])
                self.assertIn("second&lt;script&gt;.fits", terminals[0])
                self.assertNotIn("<script>", terminals[0])
                self.assertEqual(terminals[0].count("Pixels reconstruits"), 2)

    def test_page_uses_mosaic_output_and_resets_selection_on_folder_change(self):
        with tempfile.TemporaryDirectory() as default, tempfile.TemporaryDirectory() as custom:
            fits.writeto(Path(default) / "first.fits", np.ones((2, 2)))
            fits.writeto(Path(custom) / "second.fits", np.ones((2, 2)))
            with patch("core.siril.get_data_directory", return_value=default):
                app = AppTest.from_file(str(PAGE))
                app.session_state["mosaic_output_dir"] = custom
                app.run()
                self.assertEqual(app.text_input[0].value, custom)
                generation = app.session_state["preprocessing_table_generation"]
                key = f"preprocessing_table_{generation}"
                app.session_state[key] = {
                    "edited_rows": {0: {"Sélectionner": True}},
                    "added_rows": [], "deleted_rows": [],
                }
                app.text_input[0].set_value(default).run()
                self.assertGreater(app.session_state["preprocessing_table_generation"], generation)
                app.button[0].click().run()
                self.assertTrue(any("Sélectionnez" in item.value for item in app.warning))
                self.assertFalse((Path(default) / "first_REPAIRED.fits").exists())

    def test_repaired_mosaic_is_available_in_composition(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image_mosaic_REPAIRED.fits"
            fits.writeto(path, np.ones((5, 5)))
            with patch("core.siril.get_data_directory", return_value=folder):
                app = AppTest.from_file(str(ROOT / "ui/pages/palettes_jwst.py")).run()
                self.assertFalse(app.exception)
                self.assertTrue(any(
                    "image_mosaic_REPAIRED.fits" in option
                    for option in app.selectbox[0].options
                ))


if __name__ == "__main__":
    unittest.main()
