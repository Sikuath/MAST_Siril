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
from core.palettes import (
    CHANNELS,
    PRESETS,
    compose_palette,
    load_palettes,
    luminance_from_band,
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
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config" / "palettes.json"
            save_palette(path, "Ma palette", PRESETS["Or et bleu"])
            self.assertEqual(load_palettes(path)["Ma palette"], PRESETS["Or et bleu"])
            for name in ("Ma palette", "Équilibrée", "  "):
                with self.assertRaises(ValueError):
                    save_palette(path, name, PRESETS["Équilibrée"])
            path.write_text(json.dumps({"Cassée": [0, 0, 0, 0, 2]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_palettes(path)
            with self.assertRaises(ValueError):
                save_palette(path, "Autre", PRESETS["Équilibrée"])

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
                load_palettes(Path(folder) / ".config/MAST_Siril/palettes.json")["Ma palette"][0],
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


if __name__ == "__main__":
    unittest.main()
