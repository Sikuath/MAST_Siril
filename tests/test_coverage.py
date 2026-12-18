import json
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from core.coverage import calculate_coverage, coverage_group, parse_region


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
