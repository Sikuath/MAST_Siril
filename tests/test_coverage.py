import json
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.coverage import (
    calculate_coverage,
    coverage_group,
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

    def test_extension_checkbox_adds_extending_observation_to_selection(self):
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
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        self.assertEqual(app.session_state["mosaic_extension_ids"], ["3"])
        component = app.get("component_instance")[0]
        self.assertEqual(
            json.loads(component.proto.json_args)["selected_ids"], ["1", "2", "3"]
        )
        proposals = next(
            item for item in app.dataframe
            if "Extension (%)" in item.value.columns
        ).value
        selected_candidate_row = int(
            proposals.index[proposals["Observation"] == "3"][0]
        )
        self.assertEqual(set(proposals["Observation"]), {"3", "4"})
        self.assertTrue(proposals.loc[selected_candidate_row, "Télécharger"])

        app.session_state["mosaic_suggestions_1_1_2_3"] = {
            "edited_rows": {selected_candidate_row: {"Télécharger": False}},
            "added_rows": [],
            "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2"])
        self.assertEqual(app.session_state["mosaic_extension_ids"], [])
        component = app.get("component_instance")[0]
        self.assertEqual(
            json.loads(component.proto.json_args)["selected_ids"], ["1", "2"]
        )
        proposals = next(
            item for item in app.dataframe
            if "Extension (%)" in item.value.columns
        ).value
        self.assertEqual(proposals["Observation"].tolist(), ["4", "3"])
        self.assertEqual(proposals["Télécharger"].tolist(), [False, False])
        selected_candidate_row = int(
            proposals.index[proposals["Observation"] == "3"][0]
        )
        app.session_state["mosaic_suggestions_1_1_2"] = {
            "edited_rows": {selected_candidate_row: {"Télécharger": True}},
            "added_rows": [],
            "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        self.assertEqual(app.session_state["mosaic_extension_ids"], ["3"])

        def products(obsid):
            filename = (
                f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits"
            )
            return [{
                "parent_obsid": obsid,
                "obsID": f"exposure-{obsid}",
                "productType": "SCIENCE",
                "productFilename": filename,
                "dataURI": f"mast:JWST/product/{filename}",
                "dataRights": "PUBLIC",
                "calib_level": 2,
                "filters": "F090W",
                "instrument_name": "NIRCAM",
                "size": 1,
            }]

        with patch("core.mast.get_products", side_effect=products):
            next(
                button for button in app.button
                if "Charger les produits FITS" in button.label
            ).click().run()

        self.assertFalse(app.exception)
        products_table = next(
            frame.value for frame in app.dataframe if "Nom" in frame.value.columns
        )
        self.assertEqual(products_table["Télécharger"].tolist(), [True, True, True])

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
