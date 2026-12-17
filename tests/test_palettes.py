import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from streamlit.testing.v1 import AppTest

from core.lrvb import align_mosaics
from core.siril import save_siril_settings
from core.palettes import (
    CHANNELS,
    PRESETS,
    compose_palette,
    delete_palette,
    load_palettes,
    luminance_from_band,
    rename_palette,
    save_palette,
    save_palette_rgb,
)
from tests.test_lrvb import make_header


class PaletteTests(unittest.TestCase):
    def test_composition_mixes_without_normalization_and_masks_invalid_pixels(self):
        short = np.array([[10, 4, np.nan]], dtype=np.float32)
        middle = np.array([[4, -10, 2]], dtype=np.float32)
        long = np.array([[2, 1, 3]], dtype=np.float32)
        rgb = compose_palette([short, middle, long], PRESETS["Courtes renforcées"])
        np.testing.assert_allclose(rgb[:, 0, 0], [0.6, 8.2, 10])
        np.testing.assert_allclose(rgb[:, 0, 1], [0, 0, 4])
        self.assertTrue(np.isnan(rgb[:, 0, 2]).all())
        with self.assertRaises(ValueError):
            compose_palette([short, middle, long], (0, 1, 2, 0, 1))

    def test_personal_palettes_persist_reject_duplicates_and_invalid_files(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({
                "siril_path": "siril", "siril_args": [], "other": "conservé"
            }), encoding="utf-8")
            with patch("core.siril.CONFIG_PATH", path):
                save_palette("Ma palette", PRESETS["Or et bleu"])
                self.assertEqual(load_palettes()["Ma palette"], PRESETS["Or et bleu"])
                save_siril_settings("siril", ["--test"], folder)
                config = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(config["other"], "conservé")
                self.assertEqual(config["personal_palettes"]["Ma palette"], list(PRESETS["Or et bleu"]))
                for name in ("Ma palette", "Équilibrée", "  "):
                    with self.assertRaises(ValueError):
                        save_palette(name, PRESETS["Équilibrée"])
                config["personal_palettes"] = {"Cassée": [0, 0, 0, 0, 2]}
                path.write_text(json.dumps(config), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_palettes()
                with self.assertRaises(ValueError):
                    save_palette("Autre", PRESETS["Équilibrée"])

    def test_imports_old_palettes_once_without_overwriting_conflicts(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            path = Path(folder) / "config.json"
            config = {"siril_path": "siril", "siril_args": [], "personal_palettes": {}}
            path.write_text(json.dumps(config), encoding="utf-8")
            legacy = Path(folder) / ".config/MAST_Siril/palettes.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text(json.dumps({"Ancienne": PRESETS["Or et bleu"]}), encoding="utf-8")
            with patch("core.siril.CONFIG_PATH", path):
                self.assertEqual(load_palettes()["Ancienne"], PRESETS["Or et bleu"])
                migrated = json.loads(path.read_text())
                self.assertEqual(migrated["personal_palettes"]["Ancienne"], list(PRESETS["Or et bleu"]))
                self.assertTrue(migrated["legacy_palettes_imported"])
                self.assertTrue(legacy.exists())
                legacy.write_text("invalid", encoding="utf-8")
                self.assertEqual(load_palettes()["Ancienne"], PRESETS["Or et bleu"])

                config["personal_palettes"]["Ancienne"] = list(PRESETS["Équilibrée"])
                path.write_text(json.dumps(config), encoding="utf-8")
                legacy.write_text(json.dumps({"Ancienne": PRESETS["Or et bleu"]}), encoding="utf-8")
                previous = path.read_text()
                with self.assertRaisesRegex(ValueError, "Conflit"):
                    load_palettes()
                self.assertEqual(path.read_text(), previous)

    def test_rename_and_delete_preserve_settings_and_validate_names(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            path = Path(folder) / "config.json"
            original = {
                "siril_path": "siril",
                "data_directory": folder,
                "personal_palettes": {
                    "Première": list(PRESETS["Or et bleu"]),
                    "Deuxième": list(PRESETS["Équilibrée"]),
                },
            }
            path.write_text(json.dumps(original), encoding="utf-8")
            with patch("core.siril.CONFIG_PATH", path):
                for new_name in ("", "  ", "Deuxième", "Équilibrée", "Première"):
                    with self.assertRaises(ValueError):
                        rename_palette("Première", new_name)
                    self.assertEqual(json.loads(path.read_text()), original)
                with self.assertRaises(ValueError):
                    rename_palette("Absente", "Nouveau")
                with self.assertRaises(ValueError):
                    delete_palette("Équilibrée")
                self.assertEqual(json.loads(path.read_text()), original)
                rename_palette("Première", "  Nouveau  ")
                result = json.loads(path.read_text())
                self.assertEqual(result["personal_palettes"]["Nouveau"], original["personal_palettes"]["Première"])
                self.assertEqual(result["data_directory"], folder)
                delete_palette("Nouveau")
                self.assertEqual(set(load_palettes()), {"Deuxième"})
                with self.assertRaises(ValueError):
                    delete_palette("Nouveau")

    def test_three_layer_alignment_and_fits_export(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder) / f"{index}_mosaic.fits" for index in range(3)]
            for index, path in enumerate(paths):
                fits.writeto(path, np.full((5, 5), index + 1, dtype=np.float32), make_header())
            layers, header, _, reference = align_mosaics(paths, CHANNELS)
            self.assertEqual(reference, "Courte")
            rgb = compose_palette(layers, PRESETS["Équilibrée"])
            prefix = Path(folder) / "result.fits"
            outputs = save_palette_rgb(
                prefix, rgb, header, paths, PRESETS["Équilibrée"], "Équilibrée"
            )
            self.assertEqual([path.name for path in outputs], [
                "result_R.fits", "result_V.fits", "result_B.fits"
            ])
            for index, (channel, output) in enumerate(zip("RVB", outputs)):
                with fits.open(output) as hdul:
                    self.assertEqual(hdul[0].data.ndim, 2)
                    np.testing.assert_allclose(hdul[0].data, rgb[index])
                    self.assertEqual(WCS(hdul[0].header).pixel_n_dim, 2)
                    self.assertIn(f"Channel {channel}", str(hdul[0].header["HISTORY"]))
                    self.assertIn("0_mosaic.fits", str(hdul[0].header["HISTORY"]))
                    self.assertIn("0.8 0.2 0.7 0.3 1", str(hdul[0].header["HISTORY"]))
            with self.assertRaises(OSError):
                save_palette_rgb(prefix, rgb, header, paths, PRESETS["Équilibrée"], "test")

    def test_optional_luminance_export_and_existing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder) / "result"
            paths = [Path(f"source_{channel}.fits") for channel in CHANNELS]
            rgb = np.ones((3, 2, 2), dtype=np.float32)
            layer = np.array([[-2, np.nan], [3, 4]], dtype=np.float32)
            luminance = luminance_from_band(layer, make_header(), paths[1], "MJy/sr")
            outputs = save_palette_rgb(
                prefix, rgb, make_header(), paths, PRESETS["Équilibrée"], "test",
                luminance=luminance,
            )
            self.assertEqual(outputs[-1].name, "result_L.fits")
            with fits.open(outputs[-1]) as hdul:
                np.testing.assert_array_equal(hdul[0].data, layer)
                self.assertEqual(hdul[0].header["BUNIT"], "MJy/sr")
                self.assertEqual(WCS(hdul[0].header).pixel_n_dim, 2)
                self.assertIn("source_Moyenne.fits", str(hdul[0].header["HISTORY"]))

            blocked = Path(folder) / "blocked"
            (Path(folder) / "blocked_L.fits").write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                save_palette_rgb(
                    blocked, rgb, make_header(), paths, PRESETS["Équilibrée"], "test",
                    luminance=luminance,
                )
            self.assertFalse((Path(folder) / "blocked_R.fits").exists())
            self.assertEqual((Path(folder) / "blocked_L.fits").read_bytes(), b"existing")

    def test_page_exports_selected_band_as_luminance(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            config = Path(folder) / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            with patch("core.siril.CONFIG_PATH", config):
                sources = [Path(folder) / f"{index}_mosaic.fits" for index in range(3)]
                values = [2, -1, 4]
                for index, source in enumerate(sources):
                    fits.writeto(
                        source, np.full((5, 5), values[index], dtype=np.float32), make_header()
                    )
                app = AppTest.from_file(str(page)).run()
                app.text_input[0].set_value(folder).run()
                for selectbox, source in zip(app.selectbox, sources):
                    selectbox.select(source)
                app.button[0].click().run()
                for index, channel in enumerate(CHANNELS):
                    app.selectbox[4].select(channel).run()
                    app.text_input[2].set_value(str(Path(folder) / f"result_{index}"))
                    app.button[2].click().run()
                    self.assertFalse(app.exception)
                    self.assertFalse(app.error)
                    with fits.open(Path(folder) / f"result_{index}_L.fits") as hdul:
                        np.testing.assert_allclose(hdul[0].data, values[index])
                        self.assertIn(f"{index}_mosaic.fits", str(hdul[0].header["HISTORY"]))
                    for color, expected in zip("RVB", [3, 0, 2]):
                        with fits.open(Path(folder) / f"result_{index}_{color}.fits") as hdul:
                            np.testing.assert_allclose(hdul[0].data, expected)

    def test_page_saves_and_reuses_personal_palette_and_exports(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            config = Path(folder) / "config.json"
            config.write_text(json.dumps({"siril_path": "siril", "data_directory": folder}))
            self.enterContext(patch("core.siril.CONFIG_PATH", config))
            source = Path(folder) / "source_mosaic.fits"
            fits.writeto(source, np.ones((5, 5), dtype=np.float32), make_header())
            app = AppTest.from_file(str(page)).run()
            app.text_input[0].set_value(folder).run()
            for selectbox in app.selectbox:
                selectbox.select(source)
            app.button[0].click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.slider), 5)
            app.selectbox[3].select("Or et bleu").run()
            self.assertEqual([slider.value for slider in app.slider], list(PRESETS["Or et bleu"]))
            app.slider[0].set_value(0.42).run()
            app.text_input[1].set_value("Ma palette")
            app.button[1].click().run()
            self.assertFalse(app.exception)
            self.assertEqual(
                load_palettes()["Ma palette"][0],
                0.42,
            )
            app.selectbox[3].select("Équilibrée").run()
            app.selectbox[3].select("Ma palette").run()
            self.assertEqual(app.slider[0].value, 0.42)
            existing = Path(folder) / "palette_JWST.fits"
            existing.write_bytes(b"existing")
            app.button[2].click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertEqual(existing.read_bytes(), b"existing")
            self.assertFalse((Path(folder) / "palette_JWST_L.fits").exists())
            for channel, value in zip("RVB", [0.42, 1, 1]):
                with fits.open(Path(folder) / f"palette_JWST_{channel}.fits") as hdul:
                    self.assertEqual(hdul[0].data.ndim, 2)
                    np.testing.assert_allclose(hdul[0].data[2, 2], value)
            restarted = AppTest.from_file(str(page)).run()
            restarted.text_input[0].set_value(folder).run()
            for selectbox in restarted.selectbox:
                selectbox.select(source)
            restarted.button[0].click().run()
            restarted.selectbox[3].select("Ma palette").run()
            self.assertFalse(restarted.exception)
            self.assertEqual(restarted.slider[0].value, 0.42)
            rename_palette("Ma palette", "Nouveau nom")
            restarted.run()
            self.assertFalse(restarted.exception)
            self.assertFalse(restarted.error)
            self.assertEqual(restarted.selectbox[3].value, "Équilibrée")
            self.assertEqual(
                [slider.value for slider in restarted.slider], list(PRESETS["Équilibrée"])
            )


if __name__ == "__main__":
    unittest.main()
