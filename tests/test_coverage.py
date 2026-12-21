import json
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
from PIL import Image
from streamlit.testing.v1 import AppTest

from core.coverage import (
    calculate_coverage,
    coverage_group,
    matching_candidate_ids,
    parse_region,
    suggest_mosaic_observations,
)


def observation(obsid, filters, region):
    return {
        "obsid": obsid,
        "filters": filters,
        "s_region": region,
        "obs_collection": "JWST",
        "instrument_name": "NIRCAM",
        "target_name": "M-16",
        "dataproduct_type": "IMAGE",
        "calib_level": 3,
    }


def observation_callback_test_app():
    from unittest.mock import patch

    import streamlit as st

    from ui.pages.recherche import save_observation_selections

    state = {
        "observations": [{"obsid": "1"}, {"obsid": "2"}],
        "observation_table_0": {"selected_ids": ["1"], "preview_index": 0},
    }
    with patch.object(st, "session_state", state):
        save_observation_selections(0)
        state["observation_table_0"] = {"selected_ids": ["1", "2"], "preview_index": 1}
        save_observation_selections(0)
        state["observation_table_0"] = {"selected_ids": ["2"], "preview_index": 1}
        save_observation_selections(0)
        save_observation_selections(1)
        state["observation_table_0"] = {"selected_ids": ["1"], "preview_index": 5}
        save_observation_selections(0)
    st.session_state["callback_test_result"] = state


class CoverageTests(unittest.TestCase):
    def setUp(self):
        background = patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False))
        background.start()
        self.addCleanup(background.stop)

    def test_search_page_loads_through_app_navigation(self):
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        app = AppTest.from_file(str(app_path))
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            {**observation("2", "F200W", ""), "obs_collection": "HST"},
        ]
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Aperçu MAST" in heading.value for heading in app.subheader))
        components = app.get("component_instance")
        self.assertEqual(len(components), 1)
        rows = json.loads(components[0].proto.json_args)["rows"]
        self.assertEqual([row["Télescope"] for row in rows], ["JWST", "HST"])
        self.assertTrue(all("Cible" not in row and "Mission" not in row for row in rows))

    def test_loading_products_keeps_only_the_observation_preview(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            {
                **observation(obsid, filters, "POLYGON 0 0 1 0 1 1 0 1"),
                "jpegURL": f"https://archive.stsci.edu/{obsid}.jpg",
            }
            for obsid, filters in (("1", "F090W"), ("2", "F200W"))
        ]
        app.session_state["selected_observation_ids"] = ["1", "2"]
        image = BytesIO()
        Image.new("RGB", (4, 4), "blue").save(image, format="PNG")

        def products(obsid):
            return [
                {
                    "productType": "PREVIEW",
                    "productFilename": f"preview{obsid}.jpg",
                    "dataURI": f"mast:JWST/product/preview{obsid}.jpg",
                },
                {
                    "parent_obsid": obsid,
                    "productType": "SCIENCE",
                    "productFilename": f"jw02739001001_02105_{int(obsid):05d}_nrcalong_i2d.fits",
                    "dataURI": f"mast:JWST/product/science{obsid}_i2d.fits",
                    "dataRights": "PUBLIC",
                    "calib_level": 2,
                    "size": 1,
                },
            ]

        with patch("core.mast.fetch_preview_image", return_value=image.getvalue()) as fetch:
            with patch("core.mast.get_products", side_effect=products):
                app.run()
                self.assertEqual(len(app.image), 1)
                next(
                    button for button in app.button if "Charger les produits FITS" in button.label
                ).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.image), 1)
        self.assertEqual(app.image[0].captions, ["Aperçu de l’observation 1"])
        self.assertTrue(any("Aperçu MAST" in heading.value for heading in app.subheader))
        self.assertFalse(any("Galerie des previews" in heading.value for heading in app.subheader))
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(len(app.session_state["products"]), 2)

    def test_observation_callback_handles_repeated_and_missing_widget_state(self):
        app = AppTest.from_function(observation_callback_test_app).run()
        self.assertFalse(app.exception)
        state = app.session_state["callback_test_result"]
        self.assertEqual(state["selected_observation_ids"], ["2"])
        self.assertEqual(state["preview_observation_index"], 1)
        self.assertIn("réessayer", state["observation_editor_error"])

    def test_grouped_tiles_cover_reference_and_common_area(self):
        observations = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F200W", "POLYGON ICRS 0 0 1 0 1 1 0 1"),
            observation("3", "F200W", "POLYGON 1 0 2 0 2 1 1 1"),
            observation("4", "F444W", "POLYGON 0 0 1 0 1 1 0 1"),
        ]
        reference, filters, common, errors = calculate_coverage(observations, "1")
        self.assertFalse(errors)
        self.assertAlmostEqual(
            filters[coverage_group(observations[1])]["percentage"], 100, places=2
        )
        self.assertAlmostEqual(
            filters[coverage_group(observations[3])]["percentage"], 50, delta=0.1
        )
        self.assertAlmostEqual(common.area / reference.area * 100, 50, delta=0.1)

    def test_missing_footprints_are_unknown_not_complete(self):
        observations = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("3", "F200W", ""),
            observation("4", "F444W", "POSITION 1 2"),
        ]
        _, filters, common, errors = calculate_coverage(observations, "1")
        self.assertAlmostEqual(
            filters[coverage_group(observations[1])]["percentage"], 50, delta=0.1
        )
        self.assertEqual(filters[coverage_group(observations[1])]["unknown"], ["3"])
        self.assertIsNone(filters[coverage_group(observations[3])]["percentage"])
        self.assertIsNone(common)
        self.assertEqual(set(errors), {"3", "4"})
        with self.assertRaisesRegex(ValueError, "référence indisponible"):
            calculate_coverage(observations, "3")

    def test_same_filter_from_different_instruments_is_not_merged(self):
        first = observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1")
        second = observation("2", "F090W", "POLYGON 0 0 1 0 1 1 0 1")
        second["instrument_name"] = "NIRISS"
        _, filters, _, _ = calculate_coverage([first, second], "1")
        self.assertEqual(len(filters), 2)
        self.assertAlmostEqual(filters[coverage_group(second)]["percentage"], 50, delta=0.1)

    def test_longitude_wrap_and_circle(self):
        observations = [
            observation("1", "F090W", "POLYGON 359.9 -0.1 0.1 -0.1 0.1 0.1 359.9 0.1"),
            observation("2", "F200W", "CIRCLE ICRS 0 0 0.05"),
        ]
        _, filters, common, errors = calculate_coverage(observations, "1")
        self.assertFalse(errors)
        self.assertAlmostEqual(
            filters[coverage_group(observations[1])]["percentage"], 19.63, delta=0.1
        )
        self.assertIsNotNone(common)
        with self.assertRaises(ValueError):
            parse_region("POLYGON 0 0 1 1 NaN 2")

    def test_suggests_gaps_and_overlapping_extensions_in_existing_groups(self):
        selected = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
        ]
        candidates = [
            *selected,
            observation("3", "F200W", "POLYGON 1 0 2 0 2 1 1 1"),
            observation("4", "F200W", "POLYGON 0 0 3 0 3 1 0 1"),
            observation("5", "F200W", "POLYGON 3 0 4 0 4 1 3 1"),
            observation("6", "F200W", ""),
            observation("7", "F444W", "POLYGON 0 0 3 0 3 1 0 1"),
            observation("8", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
        ]
        suggestions, errors = suggest_mosaic_observations(selected, candidates, "1")
        self.assertEqual(
            [item["observation"]["obsid"] for item in suggestions], ["4", "3"]
        )
        self.assertAlmostEqual(suggestions[0]["missing_percent"], 50, delta=0.1)
        self.assertAlmostEqual(suggestions[0]["extension_percent"], 50, delta=0.1)
        self.assertGreater(suggestions[0]["overlap_percent"], 30)
        self.assertAlmostEqual(suggestions[1]["extension_percent"], 0, delta=0.1)
        self.assertEqual(set(errors), {"6"})

    def test_suggestions_require_overlap_to_extend_and_exclude_other_instruments(self):
        selected = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
        ]
        different_instrument = observation("4", "F090W", "POLYGON 1 0 3 0 3 1 1 1")
        different_instrument["instrument_name"] = "NIRISS"
        candidates = [
            observation("2", "F090W", "POLYGON 1 0 3 0 3 1 1 1"),
            observation("3", "F090W", "POLYGON 2 0 3 0 3 1 2 1"),
            different_instrument,
        ]
        suggestions, errors = suggest_mosaic_observations(selected, candidates, "1")
        self.assertEqual([item["observation"]["obsid"] for item in suggestions], ["2"])
        self.assertAlmostEqual(suggestions[0]["missing_percent"], 0, delta=0.1)
        self.assertAlmostEqual(suggestions[0]["extension_percent"], 50, delta=0.1)
        self.assertFalse(errors)

    def test_suggestions_handle_longitude_wrap(self):
        selected = [
            observation("1", "F090W", "POLYGON 359.9 -0.1 0.1 -0.1 0.1 0.1 359.9 0.1"),
        ]
        candidates = [
            observation("2", "F090W", "POLYGON 0 -0.1 0.2 -0.1 0.2 0.1 0 0.1"),
        ]
        suggestions, errors = suggest_mosaic_observations(selected, candidates, "1")
        self.assertEqual([item["observation"]["obsid"] for item in suggestions], ["2"])
        self.assertAlmostEqual(suggestions[0]["extension_percent"], 50, delta=0.1)
        self.assertFalse(errors)

    def test_candidate_matching_requires_selected_other_filters_and_same_sky_region(self):
        reference = observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1")
        selected = [
            reference,
            observation("10", "F200W", reference["s_region"]),
            {**observation("11", "F444W", reference["s_region"]), "instrument_name": "MIRI"},
        ]
        base = observation("2", "F090W", "POLYGON 0.5 0 1.5 0 1.5 1 0.5 1")
        candidates = [
            base,
            observation("3", "F200W", "POLYGON 0.53 0 1.53 0 1.53 1 0.53 1"),
            {
                **observation("4", "F444W", "POLYGON 0.47 0 1.47 0 1.47 1 0.47 1"),
                "instrument_name": "MIRI",
            },
            observation("5", "F090W", base["s_region"]),
            observation("6", "F200W", "POLYGON 0.5 0 2.5 0 2.5 1 0.5 1"),
            observation("7", "F200W", ""),
            {**observation("8", "F200W", base["s_region"]), "instrument_name": "NIRISS"},
            observation("9", "F356W", base["s_region"]),
            observation("12", "F200W", base["s_region"]),
            {**observation("13", "F444W", base["s_region"]), "instrument_name": "MIRI"},
        ]
        self.assertEqual(
            matching_candidate_ids(base, candidates, "1", selected), {"2", "12", "13"}
        )
        self.assertEqual(
            matching_candidate_ids(base, candidates[:4], "1", selected), {"2", "3", "4"}
        )
        self.assertEqual(
            matching_candidate_ids(base, [base, candidates[1], candidates[-2]], "1", selected),
            {"2"},
        )

    def test_candidate_matching_rejects_shared_filter_tokens_and_low_overlap(self):
        region = "POLYGON 0 0 1 0 1 1 0 1"
        selected = [
            observation("1", "F090W", region),
            observation("2", "CLEAR;F200W", region),
            observation("3", "F200W;F356W", region),
            observation("4", "F444W", region),
        ]
        base = observation("5", "F090W", region)
        clear = observation("6", "CLEAR;F200W", "POLYGON 0.09 0 1.09 0 1.09 1 0.09 1")
        shared = observation("7", "F200W;F356W", region)
        other = observation("8", "F444W", region)
        too_far = observation("9", "CLEAR;F200W", "POLYGON 0.11 0 1.11 0 1.11 1 0.11 1")
        self.assertEqual(matching_candidate_ids(base, [clear, shared], "1", selected), {"5"})
        self.assertEqual(matching_candidate_ids(base, [clear, other], "1", selected), {"5", "6", "8"})
        self.assertEqual(matching_candidate_ids(base, [too_far, other], "1", selected), {"5"})

    def test_candidate_checkbox_groups_matching_footprints_and_preserves_existing(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
            {**observation("3", "F444W", "POLYGON 0 0 1 0 1 1 0 1"), "instrument_name": "MIRI"},
            observation("4", "F090W", "POLYGON 0.55 0 1.55 0 1.55 1 0.55 1"),
            observation("5", "F200W", "POLYGON 0.51 0 1.51 0 1.51 1 0.51 1"),
            {**observation("6", "F444W", "POLYGON 0.59 0 1.59 0 1.59 1 0.59 1"), "instrument_name": "MIRI"},
            observation("7", "F090W", "POLYGON 0.55 0 1.55 0 1.55 1 0.55 1"),
            observation("8", "F200W", "POLYGON 0.8 0 1.8 0 1.8 1 0.8 1"),
            observation("9", "F356W", "POLYGON 0.55 0 1.55 0 1.55 1 0.55 1"),
            observation("10", "F200W", "POLYGON 0.55 0 1.55 0 1.55 1 0.55 1"),
            {**observation("11", "F444W", "POLYGON 0.46 0 1.46 0 1.46 1 0.46 1"), "instrument_name": "MIRI"},
        ]
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        app.session_state["mosaic_candidates"] = True
        app.run()
        proposals = next(item.value for item in app.dataframe if "Extension (%)" in item.value)
        row = int(proposals.index[proposals["Observation"] == "4"][0])
        app.session_state["mosaic_suggestions_1_1_2_3"] = {
            "edited_rows": {row: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(
            app.session_state["selected_observation_ids"], ["1", "2", "3", "4", "6", "10"]
        )
        self.assertEqual(set(app.session_state["mosaic_extension_ids"]), {"4", "6", "10"})
        self.assertEqual(set(app.session_state["mosaic_last_selected_candidate_ids"]), {"4", "6", "10"})
        frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
        styles = frame.proto.arrow_data.styler.styles
        self.assertIn("background-color: #555555", styles)
        for obsid in ("4", "6", "10"):
            row = int(frame.value.index[frame.value["Observation"] == obsid][0])
            self.assertIn(f"row{row}_col1", styles)
        other_row = int(frame.value.index[frame.value["Observation"] == "5"][0])
        self.assertNotIn(f"row{other_row}_col1", styles)

        def products(obsid):
            filename = f"jw02739001001_02105_{int(obsid):05d}_nrcalong_i2d.fits"
            return [{
                "parent_obsid": obsid,
                "obsID": f"exposure-{obsid}",
                "productType": "SCIENCE",
                "productFilename": filename,
                "dataURI": f"mast:JWST/product/{filename}",
                "dataRights": "PUBLIC",
                "calib_level": 2,
                "filters": next(obs["filters"] for obs in observations if obs["obsid"] == obsid),
                "instrument_name": next(
                    obs["instrument_name"] for obs in observations if obs["obsid"] == obsid
                ),
                "size": 1,
            }]

        with patch("core.mast.get_products", side_effect=products):
            next(
                button for button in app.button if "Charger les produits FITS" in button.label
            ).click().run()
        table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(set(table["Observation"]), {"1", "2", "3", "4", "6", "10"})
        self.assertTrue(table["Télécharger"].all())

        proposals = next(item.value for item in app.dataframe if "Extension (%)" in item.value)
        row = int(proposals.index[proposals["Observation"] == "10"][0])
        app.session_state["mosaic_suggestions_1_1_10_2_3_4_6"] = {
            "edited_rows": {row: {"Télécharger": False}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        self.assertEqual(app.session_state["mosaic_extension_ids"], [])
        self.assertEqual(set(app.session_state["mosaic_rejected_candidate_ids"]), {"4", "6", "10"})
        self.assertEqual(app.session_state["mosaic_last_selected_candidate_ids"], [])
        frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
        displayed = pa.ipc.open_stream(frame.proto.arrow_data.styler.display_values).read_all().to_pandas()
        for obsid, filters in (("4", "F090W"), ("6", "F444W"), ("10", "F200W")):
            row = int(frame.value.index[frame.value["Observation"] == obsid][0])
            self.assertEqual(displayed.loc[row, "Observation"], "".join(f"{c}\u0336" for c in obsid))
            self.assertEqual(displayed.loc[row, "Filtres"], "".join(f"{c}\u0336" for c in filters))
            self.assertFalse(frame.value.loc[row, "Télécharger"])
            self.assertEqual(frame.value.loc[row, "Filtres"], filters)
        other_row = int(frame.value.index[frame.value["Observation"] == "5"][0])
        self.assertEqual(displayed.loc[other_row, "Filtres"], "F200W")

        def without_rejected(*args):
            suggestions, errors = suggest_mosaic_observations(*args)
            return [
                item for item in suggestions if item["observation"]["obsid"] != "10"
            ], errors

        with patch("ui.coverage.suggest_mosaic_observations", side_effect=without_rejected):
            app.run()
            frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
            self.assertIn("10", frame.value["Observation"].tolist())
            row = int(frame.value.index[frame.value["Observation"] == "10"][0])
            app.session_state["mosaic_suggestions_1_1_2_3"] = {
                "edited_rows": {row: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
            }
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(set(app.session_state["selected_observation_ids"]), {"1", "2", "3", "4", "6", "10"})
        self.assertEqual(app.session_state["mosaic_rejected_candidate_ids"], [])
        frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
        displayed = pa.ipc.open_stream(frame.proto.arrow_data.styler.display_values).read_all().to_pandas()
        self.assertEqual(displayed["Observation"].tolist(), frame.value["Observation"].tolist())
        self.assertEqual(set(app.session_state["mosaic_last_selected_candidate_ids"]), {"4", "6", "10"})

    def test_only_latest_candidate_group_is_highlighted(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            observation(str(index + offset), filters, region)
            for offset, region in (
                (0, "POLYGON 0 0 1 0 1 1 0 1"),
                (3, "POLYGON 0.4 0 1.4 0 1.4 1 0.4 1"),
                (6, "POLYGON 0.8 0 1.8 0 1.8 1 0.8 1"),
            )
            for index, filters in enumerate(("F090W", "F200W", "F444W"), 1)
        ]
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        app.session_state["mosaic_candidates"] = True
        app.run()
        for obsid in ("4", "7"):
            frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
            row = int(frame.value.index[frame.value["Observation"] == obsid][0])
            key = next(item.key for item in app.dataframe if "Extension (%)" in item.value)
            app.session_state[key] = {
                "edited_rows": {row: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
            }
            app.run()
            self.assertFalse(app.exception)

        self.assertEqual(set(app.session_state["mosaic_last_selected_candidate_ids"]), {"7", "8", "9"})
        frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
        styles = frame.proto.arrow_data.styler.styles
        for obsid in ("7", "8", "9"):
            row = int(frame.value.index[frame.value["Observation"] == obsid][0])
            self.assertIn(f"row{row}_col1", styles)
        for obsid in ("4", "5", "6"):
            row = int(frame.value.index[frame.value["Observation"] == obsid][0])
            self.assertNotIn(f"row{row}_col1", styles)

        row = int(frame.value.index[frame.value["Observation"] == "4"][0])
        app.session_state[frame.key] = {
            "edited_rows": {row: {"Télécharger": False}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
        displayed = pa.ipc.open_stream(frame.proto.arrow_data.styler.display_values).read_all().to_pandas()
        rejected_row = int(frame.value.index[frame.value["Observation"] == "4"][0])
        latest_row = int(frame.value.index[frame.value["Observation"] == "7"][0])
        self.assertEqual(displayed.loc[rejected_row, "Observation"], "4\u0336")
        self.assertIn(f"row{latest_row}_col1", frame.proto.arrow_data.styler.styles)

        def without_previous_candidates(*args):
            suggestions, errors = suggest_mosaic_observations(*args)
            return [
                item for item in suggestions
                if item["observation"]["obsid"] not in {"4", "7"}
            ], errors

        app.session_state["products"] = [{"productFilename": "old.fits"}]
        app.session_state["products_selection_context"] = (
            tuple(app.session_state["selected_observation_ids"]), "1"
        )
        with patch("ui.coverage.suggest_mosaic_observations", side_effect=without_previous_candidates):
            next(button for button in app.button if button.label == "Réinitialiser les candidates").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        component = app.get("component_instance")[0]
        self.assertEqual(json.loads(component.proto.json_args)["selected_ids"], ["1", "2", "3"])
        self.assertEqual(app.session_state["mosaic_rejected_candidate_ids"], [])
        self.assertEqual(app.session_state["mosaic_last_selected_candidate_ids"], [])
        self.assertEqual(app.session_state["mosaic_linked_candidate_groups"], [])
        self.assertEqual(app.session_state["mosaic_extension_ids"], [])
        self.assertEqual(app.session_state["products"], [])
        frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
        self.assertTrue({"4", "5", "6", "7", "8", "9"}.issubset(frame.value["Observation"]))
        self.assertFalse(frame.value["Télécharger"].any())
        self.assertFalse(frame.proto.arrow_data.styler.display_values)
        self.assertFalse(frame.proto.arrow_data.styler.styles)

        row = int(frame.value.index[frame.value["Observation"] == "4"][0])
        app.session_state[frame.key] = {
            "edited_rows": {row: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertEqual(set(app.session_state["selected_observation_ids"]), {"1", "2", "3", "4", "5", "6"})
        next(item for item in app.selectbox if item.label == "Zone de référence").select("4").run()
        next(button for button in app.button if button.label == "Réinitialiser les candidates").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        self.assertEqual(app.session_state["coverage_reference"], "1")

    def test_group_uncheck_preserves_observations_selected_outside_candidate_panel(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("3", "F200W", "POLYGON 0.5 0 1.5 0 1.5 1 0.5 1"),
            observation("4", "F090W", "POLYGON 0.51 0 1.51 0 1.51 1 0.51 1"),
            observation("5", "F444W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("6", "F444W", "POLYGON 0.52 0 1.52 0 1.52 1 0.52 1"),
        ]
        app.session_state["selected_observation_ids"] = ["1", "2", "5"]
        app.session_state["mosaic_candidates"] = True
        app.run()
        app.session_state["selected_observation_ids"] = ["1", "2", "3", "5"]
        app.run()
        proposals = next(item.value for item in app.dataframe if "Extension (%)" in item.value)
        row = int(proposals.index[proposals["Observation"] == "4"][0])
        app.session_state["mosaic_suggestions_1_1_2_3_5"] = {
            "edited_rows": {row: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3", "4", "5", "6"])
        self.assertEqual(set(app.session_state["mosaic_last_selected_candidate_ids"]), {"3", "4", "6"})
        proposals = next(item.value for item in app.dataframe if "Extension (%)" in item.value)
        row = int(proposals.index[proposals["Observation"] == "4"][0])
        app.session_state["mosaic_suggestions_1_1_2_3_4_5_6"] = {
            "edited_rows": {row: {"Télécharger": False}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3", "5"])
        self.assertEqual(set(app.session_state["mosaic_rejected_candidate_ids"]), {"4", "6"})

        app.session_state["selected_observation_ids"] = ["1", "2", "3", "4", "5"]
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["mosaic_rejected_candidate_ids"], ["6"])

    def test_candidate_panel_lists_search_results_without_selecting_them(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F090W", "POLYGON 1 0 3 0 3 1 1 1"),
        ]
        app.session_state["selected_observation_ids"] = ["1"]
        app.session_state["mosaic_candidates"] = True
        app.run()
        self.assertFalse(app.exception)
        table = next(
            frame.value for frame in app.dataframe if "Extension (%)" in frame.value.columns
        )
        self.assertEqual(table["Observation"].tolist(), ["2"])
        self.assertEqual(app.session_state["selected_observation_ids"], ["1"])
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Aucune observation candidate" in item.value for item in app.info))

    def test_candidate_checkbox_rejects_selection_without_two_other_filters(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F090W", "POLYGON 0.5 0 2 0 2 1 0.5 1"),
            observation("3", "F090W", "POLYGON 1.5 0 2.5 0 2.5 1 1.5 1"),
            observation("4", "F090W", "POLYGON 1.5 0 3 0 3 1 1.5 1"),
        ]
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.session_state["mosaic_candidates"] = True
        app.run()
        self.assertFalse(app.exception)

        suggestions = next(
            item for item in app.dataframe
            if "Extension (%)" in item.value.columns
        ).value
        self.assertIn("Télécharger", suggestions.columns)
        self.assertEqual(suggestions["Observation"].tolist(), ["4", "3"])
        selected_candidate_row = int(
            suggestions.index[suggestions["Observation"] == "3"][0]
        )
        app.session_state["mosaic_suggestions_1_1_2"] = {
            "edited_rows": {selected_candidate_row: {"Télécharger": True}},
            "added_rows": [],
            "deleted_rows": [],
        }
        app.run()

        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2"])
        self.assertEqual(app.session_state["mosaic_extension_ids"], [])
        self.assertTrue(any("deux candidates de filtres différents" in item.value for item in app.warning))
        component = app.get("component_instance")[0]
        self.assertEqual(
            json.loads(component.proto.json_args)["selected_ids"], ["1", "2"]
        )
        proposals = next(
            item for item in app.dataframe
            if "Extension (%)" in item.value.columns
        ).value
        self.assertEqual(set(proposals["Observation"]), {"3", "4"})
        self.assertEqual(proposals["Télécharger"].tolist(), [False, False])

    def test_select_all_candidates_and_reset_preserve_other_observations(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F090W", "POLYGON 0.5 0 2 0 2 1 0.5 1"),
            observation("3", "F090W", "POLYGON 1.5 0 2.5 0 2.5 1 1.5 1"),
            observation("4", "F090W", "POLYGON 1.5 0 3 0 3 1 1.5 1"),
            observation("5", "F090W", ""),
        ]
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.session_state["mosaic_candidates"] = True
        app.session_state["products"] = [{"productFilename": "old.fits"}]
        app.session_state["products_selection_context"] = (("1", "2"), "1")
        app.run()

        next(
            button for button in app.button
            if button.label == "Sélectionner toutes les candidates"
        ).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3", "4"])
        self.assertEqual(set(app.session_state["mosaic_extension_ids"]), {"3", "4"})
        self.assertEqual(app.session_state["products"], [])
        component = app.get("component_instance")[0]
        self.assertEqual(json.loads(component.proto.json_args)["selected_ids"], ["1", "2", "3", "4"])
        frame = next(item for item in app.dataframe if "Extension (%)" in item.value)
        self.assertTrue(frame.value["Télécharger"].all())

        row = int(frame.value.index[frame.value["Observation"] == "3"][0])
        app.session_state[frame.key] = {
            "edited_rows": {row: {"Télécharger": False}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "4"])
        self.assertEqual(app.session_state["mosaic_rejected_candidate_ids"], ["3"])
        next(
            button for button in app.button
            if button.label == "Sélectionner toutes les candidates"
        ).click().run()
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3", "4"])
        self.assertEqual(app.session_state["mosaic_rejected_candidate_ids"], [])
        next(button for button in app.button if button.label == "Réinitialiser les candidates").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2"])
        self.assertEqual(app.session_state["mosaic_extension_ids"], [])

    def test_candidate_checkbox_rejects_two_candidates_with_the_same_other_filter(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        reference = "POLYGON 0 0 1 0 1 1 0 1"
        extension = "POLYGON 0.5 0 1.5 0 1.5 1 0.5 1"
        app.session_state["observations"] = [
            observation("1", "F090W", reference),
            observation("2", "F200W", reference),
            observation("3", "F444W", reference),
            observation("4", "F090W", extension),
            observation("5", "F200W", extension),
            observation("6", "F200W", extension),
            observation("7", "F444W", "POLYGON 0.9 0 1.9 0 1.9 1 0.9 1"),
        ]
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        app.session_state["mosaic_candidates"] = True
        app.run()
        proposals = next(item.value for item in app.dataframe if "Extension (%)" in item.value)
        row = int(proposals.index[proposals["Observation"] == "4"][0])
        other_row = int(proposals.index[proposals["Observation"] == "5"][0])
        app.session_state["mosaic_suggestions_1_1_2_3"] = {
            "edited_rows": {row: {"Télécharger": True}, other_row: {"Télécharger": True}},
            "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        self.assertTrue(any("une seule candidate" in item.value for item in app.warning))
        app.session_state["mosaic_suggestions_1_1_2_3_r1"] = {
            "edited_rows": {row: {"Télécharger": True}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        self.assertTrue(any("deux candidates de filtres différents" in item.value for item in app.warning))
        proposals = next(item.value for item in app.dataframe if "Extension (%)" in item.value)
        self.assertFalse(proposals["Télécharger"].any())

    def test_unevaluable_candidates_can_be_added_and_their_products_loaded(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            observation("0", "F090W", ""),
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F090W", "POSITION 1 2"),
        ]
        app.session_state["selected_observation_ids"] = ["1"]
        app.session_state["products_selection_context"] = (("1",), "1")
        app.session_state["mosaic_candidates"] = True
        app.run()
        self.assertFalse(app.exception)
        table = next(frame.value for frame in app.dataframe if "Motif" in frame.value.columns)
        self.assertEqual(table["Observation"].tolist(), ["0", "2"])
        self.assertIn("absente", table["Motif"].iloc[0])
        self.assertIn("non pris en charge", table["Motif"].iloc[1])

        app.multiselect[0].select("0").select("2").run()
        next(button for button in app.button if button.label == "Ajouter à la sélection").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["0", "1", "2"])
        self.assertEqual(app.session_state["coverage_reference"], "1")
        self.assertTrue(any("Rechargez" in warning.value for warning in app.warning))
        component = app.get("component_instance")[0]
        self.assertEqual(
            json.loads(component.proto.json_args)["selected_ids"], ["0", "1", "2"]
        )

        def products(obsid):
            filename = f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits"
            return [{
                "parent_obsid": obsid,
                "obsID": f"exposure-{obsid}",
                "productType": "SCIENCE",
                "productFilename": filename,
                "dataURI": f"mast:JWST/product/{filename}",
                "dataRights": "PUBLIC",
                "calib_level": 2,
                "size": 1,
            }]

        with patch("core.mast.get_products", side_effect=products):
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
        self.assertFalse(app.exception)
        products_table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(set(products_table["Observation"]), {"0", "1", "2"})
        self.assertFalse(products_table.loc[products_table["Observation"] == "0", "Télécharger"].iloc[0])
        self.assertTrue(any("Observation 0" in warning.value for warning in app.warning))

    def test_search_page_displays_incomplete_coverage_before_loading_products(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
        ]
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(
            any("ne couvre pas entièrement" in warning.value for warning in app.warning)
        )
        reference = next(item for item in app.selectbox if item.label == "Zone de référence")
        reference.select("2").run()
        self.assertFalse(app.exception)
        self.assertTrue(
            any("Zone commune connue" in caption.value for caption in app.caption)
        )


if __name__ == "__main__":
    unittest.main()
