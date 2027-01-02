import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.wcs import Sip, WCS
from streamlit.testing.v1 import AppTest

from core.lrvb import align_mosaics
from core.opencl_palette import OpenCLPalette
from core.opencl_reproject import OpenCLReprojector
from core.siril import save_siril_settings
from core.palettes import (
    CHANNELS,
    PRESETS,
    compose_palette,
    delete_palette,
    load_palettes,
    rename_palette,
    save_palette,
    save_palette_rgb,
)
from tests.test_lrvb import make_header


def make_object_header(object_name="M16", telescope="HST"):
    header = make_header()
    header["OBJECT"] = object_name
    header["TELESCOP"] = telescope
    return header


class PaletteTests(unittest.TestCase):
    def test_page_warns_when_footprints_reveal_missing_band_coverage(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            paths = [root / f"{index}_mosaic.fits" for index in range(3)]
            for index, path in enumerate(paths):
                header = make_object_header()
                fits.writeto(path, np.ones((5, 5), np.float32), header)
                weights = np.ones((5, 5), np.float32)
                if index == 1:
                    weights[2, 2] = 0
                fits.writeto(path.with_name(f"{path.stem}_footprint.fits"), weights, header)
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                for selectbox, path in zip(app.selectbox, paths):
                    selectbox.select(path)
                app.button[0].click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("96.00 %" in item.value for item in app.warning))
                self.assertFalse(any("Masque de couverture absent" in item.value for item in app.warning))
                aligned = app.session_state["palette_aligned"]
                self.assertEqual(aligned["common_pixels"], 24)
                self.assertEqual(aligned["available_pixels"], 25)
                self.assertTrue(np.isnan(aligned["layers"][1][2, 2]))

    def gpu_helpers(self):
        try:
            reprojector = OpenCLReprojector()
        except RuntimeError as exc:
            self.skipTest(f"GPU OpenCL double précision indisponible : {exc}")
        return reprojector, OpenCLPalette(reprojector)

    def test_gpu_palette_matches_cpu_with_masks_and_bounded_blocks(self):
        _, gpu = self.gpu_helpers()
        gpu.block_pixels = 31
        rng = np.random.default_rng(42)
        layers = [rng.uniform(-20, 20, (20, 26)).astype(np.float32)[:, ::2] for _ in range(3)]
        layers[0][1, 2] = np.nan
        layers[1][3, 4] = np.inf
        layers[2][5, 6] = -np.inf
        for coefficients in (PRESETS["Équilibrée"], (0, 0, 1, 0, 1), (1, 1, 1, 1, 0)):
            with self.subTest(coefficients=coefficients), np.errstate(invalid="ignore"):
                expected = compose_palette(layers, coefficients)
                actual = compose_palette(layers, coefficients, gpu=gpu)
                np.testing.assert_array_equal(np.isnan(actual), np.isnan(expected))
                np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-6, equal_nan=True)

    def test_gpu_alignment_and_palette_match_cpu_for_tan_and_distorted_wcs(self):
        reprojector, gpu = self.gpu_helpers()
        rng = np.random.default_rng(13)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            paths = [root / f"{index}_mosaic.fits" for index in range(3)]
            reference = make_object_header()
            reference["CRPIX1"] = reference["CRPIX2"] = 32
            shifted = WCS(reference)
            shifted.wcs.crpix += [1.37, -2.13]
            distorted = shifted.deepcopy()
            distorted.wcs.ctype = ["RA---TAN-SIP", "DEC--TAN-SIP"]
            coeff = np.zeros((3, 3))
            coeff[2, 0] = 1e-5
            distorted.sip = Sip(coeff, -coeff.T, None, None, distorted.wcs.crpix)
            for path, header in zip(paths, (reference, shifted.to_header(), distorted.to_header(relax=True))):
                data = rng.uniform(-5, 5, (64, 64)).astype(np.float32)
                data[20:23, 30:33] = np.nan
                fits.writeto(path, data, header)
            cpu_layers, cpu_header, cpu_units, cpu_reference = align_mosaics(paths, CHANNELS)
            gpu_layers, gpu_header, gpu_units, gpu_reference = align_mosaics(
                paths, CHANNELS, reprojector=reprojector
            )
            self.assertEqual((gpu_header, gpu_units, gpu_reference), (cpu_header, cpu_units, cpu_reference))
            self.assertTrue(reprojector._reported_fallback)
            for cpu, actual in zip(cpu_layers, gpu_layers):
                np.testing.assert_array_equal(np.isnan(actual), np.isnan(cpu))
                np.testing.assert_allclose(actual, cpu, rtol=1e-6, atol=1e-6, equal_nan=True)
            cpu_rgb = compose_palette(cpu_layers, PRESETS["Équilibrée"])
            gpu_rgb = compose_palette(gpu_layers, PRESETS["Équilibrée"], gpu=gpu)
            np.testing.assert_allclose(gpu_rgb, cpu_rgb, rtol=1e-5, atol=2e-6, equal_nan=True)

    def test_page_reports_unavailable_gpu_without_falling_back(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({
                "data_directory": folder, "mosaic_compute_mode": "gpu",
            }), encoding="utf-8")
            source = root / "source_mosaic.fits"
            fits.writeto(source, np.ones((5, 5), dtype=np.float32), make_object_header())
            with patch("core.siril.CONFIG_PATH", config), patch(
                "core.opencl_reproject.OpenCLReprojector", side_effect=RuntimeError("GPU indisponible")
            ):
                app = AppTest.from_file(str(page)).run()
                for selectbox in app.selectbox:
                    selectbox.select(source)
                app.button[0].click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any("GPU indisponible" in item.value for item in app.error))
                self.assertFalse(app.slider)
                self.assertFalse(any("Temps de préparation" in item.value for item in app.caption))

    def test_gpu_page_preview_export_and_configuration_change(self):
        self.gpu_helpers()
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({
                "data_directory": folder, "mosaic_compute_mode": "gpu",
            }), encoding="utf-8")
            sources = [root / f"{index}_mosaic.fits" for index in range(3)]
            for index, source in enumerate(sources):
                fits.writeto(source, np.full((5, 5), index + 1, dtype=np.float32), make_object_header())
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                # Les listes sont affichées dans l'ordre R, V, B.
                for selectbox, source in zip(app.selectbox, reversed(sources)):
                    selectbox.select(source)
                app.button[0].click().run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                self.assertEqual(len(app.slider), 5)
                self.assertTrue(any("GPU" in item.value for item in app.caption))
                app.slider[0].set_value(0.5).run()
                app.button[2].click().run()
                self.assertFalse(app.error)
                expected = compose_palette(
                    [np.full((5, 5), index + 1, dtype=np.float32) for index in range(3)],
                    (0.5, 0.3, 0.6, 0.4, 1.0),
                )
                for channel, values in zip("RVB", expected):
                    with fits.open(root / f"HST_M16_{channel}.fit") as hdul:
                        np.testing.assert_allclose(hdul[0].data, values, rtol=1e-6)
                config.write_text(json.dumps({
                    "data_directory": folder, "mosaic_compute_mode": "cpu",
                }), encoding="utf-8")
                app.run()
                self.assertFalse(app.slider)
                self.assertTrue(any("mode de calcul a changé" in item.value for item in app.info))
                app.button[0].click().run()
                self.assertFalse(app.error)
                self.assertEqual(len(app.slider), 5)
                self.assertTrue(any("CPU" in item.value for item in app.caption))

    def test_page_times_initial_preview_and_keeps_time_when_adjusting_controls(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            source = root / "source_mosaic.fits"
            fits.writeto(source, np.ones((5, 5), dtype=np.float32), make_object_header())

            def slow_alignment(*args, **kwargs):
                time.sleep(0.1)
                return align_mosaics(*args, **kwargs)

            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                for selectbox in app.selectbox:
                    selectbox.select(source)
                with patch("core.lrvb.align_mosaics", side_effect=slow_alignment):
                    app.button[0].click().run()
                self.assertFalse(app.exception)
                captions = [item.value for item in app.caption]
                timer = next(value for value in captions if "Temps de préparation" in value)
                self.assertGreaterEqual(
                    float(re.search(r": ([\d.]+) s", timer).group(1)), 0.1
                )
                self.assertIn("hors affichage dans le navigateur", timer)
                self.assertEqual(len(app.slider), 5)

                app.slider[0].set_value(0.42).run()
                self.assertIn(timer, [item.value for item in app.caption])

                with patch("core.lrvb.align_mosaics", side_effect=ValueError("échec")):
                    app.button[0].click().run()
                self.assertTrue(any("échec" in item.value for item in app.error))
                self.assertFalse(any("Temps de préparation" in item.value for item in app.caption))

    def test_page_lists_detected_filters_and_unreadable_headers(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            for name, metadata in (
                ("hst_mosaic.fits", {
                    "TELESCOP": "HST", "INSTRUME": "WFC3",
                    "DETECTOR": "UVIS", "FILTER": "F656N",
                }),
                ("jwst_mosaic.fits", {
                    "TELESCOP": "JWST", "INSTRUME": "NIRCAM",
                    "FILTER": "F150W2", "PUPIL": "F164N",
                }),
                ("unknown_mosaic.fits", {"FILTER": "F502N"}),
                ("missing_mosaic.fits", {}),
            ):
                header = make_header()
                for key, value in metadata.items():
                    header[key] = value
                fits.writeto(root / name, np.ones((5, 5), dtype=np.float32), header)
            roman_header = make_header()
            roman_header.update({"TELESCOP": "ROMAN", "INSTRUME": "WFI", "FILTER": "F062"})
            fits.HDUList([
                fits.PrimaryHDU(),
                fits.CompImageHDU(
                    np.ones((5, 5), dtype=np.float32), header=roman_header,
                    compression_type="GZIP_2", quantize_level=0,
                ),
            ]).writeto(root / "roman_mosaic.fits")
            (root / "broken_mosaic.fits").write_bytes(b"not fits")
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.selectbox), 3)
            rows = app.dataframe[0].value.to_dict("records")
            self.assertTrue(any(row["Filtre"] == "HST / WFC3 / F656N"
                                and row["Cibles indicatives"] == "H I : H-alpha" for row in rows))
            self.assertTrue(any(row["Filtre"] == "JWST / NIRCAM / F164N"
                                and row["Cibles indicatives"] == "[Fe II]" for row in rows))
            self.assertTrue(any(row["Filtre"] == "JWST / NIRCAM / F150W2"
                                and row["Cibles indicatives"] == "Aucune cible renseignée" for row in rows))
            self.assertTrue(any(row["Filtre"] == "F502N"
                                and row["Cibles indicatives"] == "Filtre ou instrument non identifié" for row in rows))
            self.assertTrue(any("F062" in row["Filtre"] for row in rows))
            self.assertTrue(any(row["Filtre"] == "Non renseigné" for row in rows))
            self.assertTrue(any(row["Filtre"] == "En-tête illisible" for row in rows))
            self.assertTrue(app.warning)

    def test_detected_filter_updates_when_fits_header_changes(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            source = root / "source_mosaic.fits"
            header = make_header()
            header["TELESCOP"] = "HST"
            header["INSTRUME"] = "WFC3"
            header["DETECTOR"] = "UVIS"
            header["FILTER"] = "F656N"
            fits.writeto(source, np.ones((5, 5), dtype=np.float32), header)
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                self.assertIn("F656N", app.dataframe[0].value.iloc[0]["Filtre"])
                fits.setval(source, "FILTER", value="F658N")
                app.run()
                self.assertIn("F658N", app.dataframe[0].value.iloc[0]["Filtre"])
                self.assertEqual(app.dataframe[0].value.iloc[0]["Cibles indicatives"], "[N II]")
                self.assertFalse(app.exception)

    def test_page_shows_file_sizes_in_each_mosaic_selector(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            nested = root / "nested"
            nested.mkdir()
            sizes = {
                root / "small_mosaic.fits": 500,
                root / "medium_mosaic.fits": 12_500,
                nested / "large_mosaic.fits": 2_500_000,
            }
            for path, size in sizes.items():
                with path.open("wb") as file:
                    file.truncate(size)
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                for selectbox in app.selectbox:
                    self.assertEqual(set(selectbox.options), {
                        "small_mosaic.fits (500 o)",
                        "medium_mosaic.fits (12.50 Ko)",
                        "nested/large_mosaic.fits (2.50 Mo)",
                    })
                for selectbox, path in zip(app.selectbox, sizes):
                    selectbox.select(path)
                app.run()
                self.assertEqual([selectbox.value for selectbox in app.selectbox], list(sizes))
                self.assertFalse(app.exception)

    def test_presets_have_distinct_coefficients(self):
        seen = set()
        for coefficients in PRESETS.values():
            self.assertNotIn(coefficients, seen)
            seen.add(coefficients)

    def test_composition_mixes_without_normalization_and_masks_invalid_pixels(self):
        short = np.array([[10, 4, np.nan]], dtype=np.float32)
        middle = np.array([[4, -10, 2]], dtype=np.float32)
        long = np.array([[2, 1, 3]], dtype=np.float32)
        rgb = compose_palette([short, middle, long], PRESETS["B renforcé"])
        np.testing.assert_allclose(rgb[:, 0, 0], [0.6, 8.2, 10])
        np.testing.assert_allclose(rgb[:, 0, 1], [0, 0, 4])
        self.assertTrue(np.isnan(rgb[:, 0, 2]).all())
        with self.assertRaises(ValueError):
            compose_palette([short, middle, long], (0, 1, 2, 0, 1))

    def test_hubble_sho_preset_uses_astro_studio_coefficients(self):
        short = np.array([[1]], dtype=np.float32)
        middle = np.array([[2]], dtype=np.float32)
        long = np.array([[3]], dtype=np.float32)

        rgb = compose_palette([short, middle, long], PRESETS["Hubble (SHO)"])

        self.assertEqual(PRESETS["Hubble (SHO)"], (0.8, 0.2, 0.7, 0.3, 1.0))
        np.testing.assert_allclose(rgb[:, 0, 0], [2.8, 1.7, 1.0])

    def test_foraxx_pro_preset_uses_astro_studio_coefficients(self):
        layers = [np.array([[value]], dtype=np.float32) for value in (1, 2, 3)]

        rgb = compose_palette(layers, PRESETS["Foraxx Pro"])

        np.testing.assert_allclose(rgb[:, 0, 0], [2.6, 1.4, 1.0])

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
                with self.assertRaisesRegex(ValueError, "existe déjà"):
                    save_palette("Copie", PRESETS["Or et bleu"])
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
                fits.writeto(
                    path,
                    np.full((5, 5), index + 1, dtype=np.float32),
                    make_object_header(),
                )
            layers, header, _, reference = align_mosaics(paths, CHANNELS)
            self.assertEqual(reference, "B")
            rgb = compose_palette(layers, PRESETS["Équilibrée"])
            outputs = save_palette_rgb(
                folder, rgb, header, paths, PRESETS["Équilibrée"], "Équilibrée"
            )
            self.assertEqual([path.name for path in outputs], [
                "HST_M16_R.fit", "HST_M16_V.fit", "HST_M16_B.fit"
            ])
            for index, (channel, output) in enumerate(zip("RVB", outputs)):
                with fits.open(output) as hdul:
                    self.assertEqual(hdul[0].data.ndim, 2)
                    np.testing.assert_allclose(hdul[0].data, rgb[index])
                    self.assertEqual(WCS(hdul[0].header).pixel_n_dim, 2)
                    self.assertEqual(hdul[0].header["TELESCOP"], "HST")
                    self.assertIn(f"Channel {channel}", str(hdul[0].header["HISTORY"]))
                    self.assertIn("0_mosaic.fits", str(hdul[0].header["HISTORY"]))
                    self.assertIn("0.7 0.3 0.6 0.4 1", str(hdul[0].header["HISTORY"]))
            with self.assertRaises(OSError):
                save_palette_rgb(folder, rgb, header, paths, PRESETS["Équilibrée"], "test")

    def test_palette_export_requires_object_name(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(f"source_{channel}.fits") for channel in CHANNELS]
            rgb = np.ones((3, 2, 2), dtype=np.float32)

            with self.assertRaisesRegex(ValueError, "Nom d’objet absent"):
                save_palette_rgb(
                    folder,
                    rgb,
                    make_header(),
                    paths,
                    PRESETS["Équilibrée"],
                    "Équilibrée",
                )

    def test_export_uses_telescope_and_target_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(f"source_{channel}.fits") for channel in CHANNELS]
            rgb = np.ones((3, 2, 2), dtype=np.float32)
            header = make_header()
            header["TELESCOP"] = "JWST"
            header["TARGNAME"] = "NGC 123/4"
            source = Path(folder) / "reference_mosaic.fits"
            fits.writeto(source, np.ones((5, 5), dtype=np.float32), header)
            _, header, _, _ = align_mosaics([source] * 3, CHANNELS)
            outputs = save_palette_rgb(
                folder, rgb, header, paths, PRESETS["Équilibrée"], "test"
            )
            self.assertEqual(outputs[0].name, "JWST_NGC_123_4_R.fit")
            with fits.open(outputs[0]) as hdul:
                self.assertEqual(hdul[0].header["OBJECT"], "NGC 123/4")
                self.assertEqual(hdul[0].header["TELESCOP"], "JWST")

            del header["TELESCOP"]
            with self.assertRaisesRegex(ValueError, "télescope absent"):
                save_palette_rgb(
                    folder, rgb, header, paths, PRESETS["Équilibrée"], "test"
                )

    def test_page_reports_missing_telescope_on_export(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            config = Path(folder) / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            source = Path(folder) / "source_mosaic.fits"
            header = make_object_header()
            del header["TELESCOP"]
            fits.writeto(source, np.ones((5, 5), dtype=np.float32), header)
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                for selectbox in app.selectbox:
                    selectbox.select(source)
                app.button[0].click().run()
                app.button[2].click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("télescope absent" in item.value for item in app.error))
            self.assertFalse(list(Path(folder).glob("*.fit")))

    def test_page_lrvb_module_saves_a_single_color_fits(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            sources = [root / f"{name}_mosaic.fits" for name in "lrvb"]
            for source, value in zip(sources, (6, 1, 2, 3)):
                fits.writeto(
                    source, np.full((5, 5), value, dtype=np.float32), make_object_header()
                )
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                app.radio[0].set_value("LRVB : image couleur").run()
                for selectbox, source in zip(app.selectbox, sources):
                    selectbox.select(source)
                app.button(key="lrvb_align").click().run()
                app.button(key="lrvb_save").click().run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                output = root / "HST_M16_LRVB.fit"
                with fits.open(output) as hdul:
                    self.assertEqual(hdul[0].data.shape, (3, 5, 5))
                    # Teinte 1:2:3 conservée, moyenne des canaux égale à L = 6.
                    np.testing.assert_allclose(hdul[0].data[:, 2, 2], [3, 6, 9])
                self.assertEqual(len(list(root.glob("*.fit"))), 1)
                app.button(key="lrvb_save").click().run()
                self.assertTrue(app.error)

    def test_page_four_filter_module_mixes_colors_into_one_fits(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            root = Path(folder)
            config = root / "config.json"
            config.write_text(json.dumps({"data_directory": folder}), encoding="utf-8")
            sources = [root / f"{number}_mosaic.fits" for number in range(4)]
            for number, source in enumerate(sources):
                # Niveaux très différents ; chaque filtre a son propre pixel brillant.
                data = np.zeros((20, 20), dtype=np.float32)
                data[number, :] = 10.0 ** number
                fits.writeto(source, data, make_object_header())
            with patch("core.siril.CONFIG_PATH", config):
                app = AppTest.from_file(str(page)).run()
                app.radio[0].set_value("4 filtres : image couleur").run()
                for selectbox, source in zip(app.selectbox, sources):
                    selectbox.select(source)
                app.button(key="four_align").click().run()
                app.button(key="four_save").click().run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                with fits.open(root / "HST_M16_4F.fit") as hdul:
                    rgb = hdul[0].data
                    self.assertEqual(rgb.shape, (3, 20, 20))
                    # Bleu, cyan, orange, rouge ; somme maximale des canaux = 2.
                    np.testing.assert_allclose(rgb[:, 0, 0], [0, 0, 0.5], atol=1e-6)
                    np.testing.assert_allclose(rgb[:, 1, 0], [0, 0.5, 0.5], atol=1e-6)
                    np.testing.assert_allclose(rgb[:, 2, 0], [0.5, 128 / 255 / 2, 0], atol=1e-6)
                    np.testing.assert_allclose(rgb[:, 3, 0], [0.5, 0, 0], atol=1e-6)

                app.color_picker(key="four_color_1").set_value("#00FF00").run()
                app.slider(key="four_intensity_1").set_value(2.0).run()
                (root / "HST_M16_4F.fit").unlink()
                app.button(key="four_save").click().run()
                self.assertFalse(app.error)
                with fits.open(root / "HST_M16_4F.fit") as hdul:
                    # Vert : somme maximale 2,502 (cyan + orange + vert).
                    np.testing.assert_allclose(
                        hdul[0].data[:, 0, 0], [0, 2 / (2 + 128 / 255), 0],
                        rtol=1e-6, atol=1e-6,
                    )

    def test_page_saves_and_reuses_personal_palette_and_exports(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/palettes_jwst.py"
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"HOME": folder}):
            config = Path(folder) / "config.json"
            config.write_text(json.dumps({"siril_path": "siril", "data_directory": folder}))
            self.enterContext(patch("core.siril.CONFIG_PATH", config))
            source = Path(folder) / "source_mosaic.fits"
            fits.writeto(
                source,
                np.ones((5, 5), dtype=np.float32),
                make_object_header("HH901"),
            )
            app = AppTest.from_file(str(page)).run()
            app.text_input[0].set_value(folder).run()
            for selectbox in app.selectbox:
                selectbox.select(source)
            app.button[0].click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.slider), 5)
            app.selectbox[3].select("Hubble (SHO)").run()
            self.assertEqual(
                [slider.value for slider in app.slider],
                list(PRESETS["Hubble (SHO)"]),
            )
            app.selectbox[3].select("Foraxx Pro").run()
            self.assertEqual(
                [slider.value for slider in app.slider], [0.6, 0.4, 0.4, 0.6, 1.0]
            )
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
            self.assertFalse((Path(folder) / "HST_HH901_L.fit").exists())
            for channel, value in zip("RVB", [0.42, 1, 1]):
                with fits.open(Path(folder) / f"HST_HH901_{channel}.fit") as hdul:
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
