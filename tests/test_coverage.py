import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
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


def grouped_ids(groups):
    return {obsid for group in groups for obsid in group}


def observation_callback_test_app():
    from unittest.mock import patch

    import streamlit as st

    from ui.pages.recherche_mast import save_observation_selections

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
        types = patch("core.database.get_observation_file_types", return_value="CAL")
        types.start()
        self.addCleanup(types.stop)

    def test_search_page_loads_through_app_navigation(self):
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db_path = patch("core.database.DB_PATH", Path(directory.name) / "test.db")
        db_path.start()
        self.addCleanup(db_path.stop)
        app = AppTest.from_file(str(app_path))
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            {**observation("2", "F200W", ""), "obs_collection": "HST"},
        ]
        app.run()
        app.switch_page("ui/pages/recherche_mast.py").run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Aperçu MAST" in heading.value for heading in app.subheader))
        components = app.get("component_instance")
        self.assertEqual(len(components), 1)
        rows = json.loads(components[0].proto.json_args)["rows"]
        self.assertEqual([row["Télescope"] for row in rows], ["JWST", "HST"])
        self.assertTrue(all("Cible" not in row and "Mission" not in row for row in rows))

    def test_loading_products_keeps_only_the_observation_preview(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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

    def test_reference_can_be_complete_while_mosaic_is_incomplete(self):
        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("3", "F090W", "POLYGON 0.5 0 2 0 2 1 0.5 1"),
        ]
        _, filters, _, _ = calculate_coverage(observations, "1")
        group = filters[coverage_group(observations[1])]
        self.assertAlmostEqual(group["percentage"], 100, places=2)
        self.assertAlmostEqual(group["mosaic_percentage"], 50, delta=0.1)
        self.assertFalse(group["mosaic_unknown"])

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        app.run()
        self.assertFalse(app.exception)
        table = next(frame.value for frame in app.dataframe if "État mosaïque" in frame.value.columns)
        row = table[table["Groupe"] == coverage_group(observations[1])].iloc[0]
        self.assertEqual(row["État"], "Référence complète (estimée)")
        self.assertEqual(row["État mosaïque"], "Incomplète")
        self.assertTrue(any("mosaïque est incomplète" in item.value for item in app.warning))

    def test_coverage_chart_checkboxes_only_change_visible_groups(self):
        from ui.coverage import coverage_chart

        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("3", "F444W", "POLYGON 0 0 3 0 3 1 0 1"),
        ]
        names = [coverage_group(item) for item in observations]
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        charts = []

        def capture_chart(*args, **kwargs):
            chart = coverage_chart(*args, **kwargs)
            charts.append(chart)
            return chart

        def assert_visible(expected):
            base = charts[-1].layer[2]
            self.assertEqual({record["filtre"] for record in base.data.values}, set(expected))
            encoding = base.encoding.to_dict()
            self.assertEqual(encoding["color"]["scale"]["domain"], names)
            self.assertEqual(encoding["color"]["legend"]["values"], expected)
            self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
            self.assertFalse(app.exception)

        with patch("ui.coverage.coverage_chart", side_effect=capture_chart):
            app.run()
            assert_visible(names)
            bounds = charts[-1].layer[2].encoding.to_dict()["x"]["scale"]["domain"]
            table = next(frame.value for frame in app.dataframe if "État mosaïque" in frame.value.columns)
            for index in (2, 1, 0):
                next(box for box in app.checkbox if box.label == names[index]).uncheck().run()
                assert_visible(names[:index])
                self.assertEqual(
                    charts[-1].layer[2].encoding.to_dict()["x"]["scale"]["domain"], bounds
                )
                current = next(frame.value for frame in app.dataframe if "État mosaïque" in frame.value.columns)
                self.assertTrue(table.equals(current))
            next(box for box in app.checkbox if box.label == names[1]).check().run()
            assert_visible([names[1]])

    def test_missing_footprints_make_full_mosaic_coverage_indeterminate(self):
        observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("3", "F200W", ""),
        ]
        _, filters, _, _ = calculate_coverage(observations, "1")
        self.assertTrue(filters[coverage_group(observations[0])]["mosaic_unknown"])
        self.assertTrue(filters[coverage_group(observations[1])]["mosaic_unknown"])

    def test_mosaic_extent_is_separate_for_different_instruments(self):
        first = observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1")
        second = observation("2", "F200W", "POLYGON 0 0 2 0 2 1 0 1")
        second["instrument_name"] = "NIRISS"
        _, filters, _, _ = calculate_coverage([first, second], "1")
        self.assertAlmostEqual(filters[coverage_group(first)]["mosaic_percentage"], 100)
        self.assertAlmostEqual(filters[coverage_group(second)]["mosaic_percentage"], 100)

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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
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

    def test_clicking_candidate_adds_three_filters_and_invalidates_products(self):
        import streamlit as st

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        reference = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        extension = "POLYGON 0.01 0 0.03 0 0.03 0.02 0.01 0.02"
        filters = ("F090W", "F200W", "F444W")
        app.session_state["observations"] = [
            observation(str(i + 1), filters[i % 3], reference if i < 3 else extension)
            for i in range(6)
        ]
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        app.session_state["products_selection_context"] = (("1", "2", "3"), "1")
        app.session_state["products"] = [{"productFilename": "old.fits"}]
        original_chart = st.altair_chart
        clicks = []

        def chart_with_click(*args, **kwargs):
            chart = original_chart(*args, **kwargs)
            if kwargs.get("on_select") == "rerun" and not clicks:
                clicks.append(True)
                return SimpleNamespace(selection={"cell_click": [{"cell": 49}]})
            return chart

        with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click):
            app.run()
        self.assertFalse(app.exception)
        self.assertTrue(app.session_state["mosaic_candidates"])
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3", "4", "5", "6"])
        self.assertEqual(app.session_state["mosaic_linked_candidate_groups"], [["4", "5", "6"]])
        self.assertEqual(app.session_state["products"], [])
        self.assertTrue(any("Rechargez" in item.value for item in app.warning))
        app.session_state["mosaic_candidates"] = True
        app.run()
        proposals = next(item.value for item in app.dataframe if "Extension (%)" in item.value)
        row = int(proposals.index[proposals["Observation"] == "4"][0])
        app.session_state["mosaic_suggestions_1_1_2_3_4_5_6"] = {
            "edited_rows": {row: {"Télécharger": False}}, "added_rows": [], "deleted_rows": [],
        }
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])

    def test_clicking_incomplete_group_leaves_selection_unchanged(self):
        import streamlit as st

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        reference = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        extension = "POLYGON 0.01 0 0.03 0 0.03 0.02 0.01 0.02"
        filters = ("F090W", "F200W", "F444W")
        app.session_state["observations"] = [
            observation(str(i + 1), filters[i % 3], reference if i < 3 else extension)
            for i in range(5)
        ]
        app.session_state["observations"][2]["s_region"] = (
            "POLYGON 0 0 0.005 0 0.005 0.02 0 0.02"
        )
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        original_chart = st.altair_chart
        clicks = []

        def chart_with_click(*args, **kwargs):
            chart = original_chart(*args, **kwargs)
            if kwargs.get("on_select") == "rerun" and not clicks:
                clicks.append(True)
                return SimpleNamespace(selection={"cell_click": [{"cell": 49}]})
            return chart

        with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click):
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], ["1", "2", "3"])
        self.assertTrue(any("Aucun groupe" in item.value for item in app.warning))

    def test_grid_click_adds_four_filter_group(self):
        import streamlit as st

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        reference = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        extension = "POLYGON 0.01 0 0.03 0 0.03 0.02 0.01 0.02"
        filters = ("F090W", "F200W", "F356W", "F444W")
        app.session_state["observations"] = [
            observation(str(i + 1), filters[i % 4], reference if i < 4 else extension)
            for i in range(8)
        ]
        app.session_state["selected_observation_ids"] = list("1234")
        app.session_state["coverage_grid_filter_count"] = 4
        app.session_state["products_selection_context"] = (tuple("1234"), "1")
        app.session_state["products"] = [{"productFilename": "old.fits"}]
        original_chart = st.altair_chart
        clicks = []

        def chart_with_click(*args, **kwargs):
            chart = original_chart(*args, **kwargs)
            if kwargs.get("on_select") == "rerun" and not clicks:
                clicks.append(True)
                return SimpleNamespace(selection={"cell_click": [{"cell": 49}]})
            return chart

        with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click):
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], list("12345678"))
        self.assertEqual(grouped_ids(app.session_state["coverage_grid_groups"]), set("5678"))
        self.assertEqual(app.session_state["mosaic_linked_candidate_groups"], [list("5678")])
        self.assertEqual(app.session_state["products"], [])
        self.assertTrue(any("4 filtres" in item.value for item in app.caption))

    def test_switching_grid_mode_preserves_selected_observations(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        region = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        filters = ("F090W", "F200W", "F356W", "F444W")
        app.session_state["observations"] = [
            observation(str(index + 1), name, region)
            for index, name in enumerate(filters)
        ]
        app.session_state["selected_observation_ids"] = list("1234")
        app.session_state["coverage_grid_groups"] = [tuple("123")]
        app.session_state["coverage_clicked_point"] = {
            "reference_id": "1", "ids": list("123"), "point": {"x": 0, "y": 0},
        }
        app.run()
        radio = next(item for item in app.radio if item.label == "Nombre de filtres pour la grille")
        self.assertEqual(radio.value, 3)
        radio.set_value(4).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], list("1234"))
        self.assertEqual(app.session_state["coverage_grid_groups"], [])
        self.assertNotIn("coverage_clicked_point", app.session_state)
        self.assertEqual(app.session_state["coverage_grid_filter_count"], 4)
        app.session_state["coverage_grid_groups"] = [("1", "2", "3", "4")]
        app.session_state["coverage_clicked_point"] = {"x": 1, "y": 2}
        app.radio(key="coverage_grid_filter_count").set_value(3).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], list("1234"))
        self.assertEqual(app.session_state["coverage_grid_groups"], [])
        self.assertNotIn("coverage_clicked_point", app.session_state)
        self.assertEqual(app.session_state["coverage_grid_filter_count"], 3)

    def test_grid_click_four_filters_with_only_three_leaves_selection_unchanged(self):
        import streamlit as st

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        region = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        filters = ("F090W", "F200W", "F444W")
        app.session_state["observations"] = [
            observation(str(i + 1), filters[i], region) for i in range(3)
        ]
        app.session_state["selected_observation_ids"] = list("123")
        app.session_state["coverage_grid_filter_count"] = 4
        original_chart = st.altair_chart
        clicks = []

        def chart_with_click(*args, **kwargs):
            chart = original_chart(*args, **kwargs)
            if kwargs.get("on_select") == "rerun" and not clicks:
                clicks.append(True)
                return SimpleNamespace(selection={"cell_click": [{"cell": 44}]})
            return chart

        with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click):
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], list("123"))
        self.assertTrue(any("Aucun groupe de 4 filtres" in item.value for item in app.warning))

    def test_clicking_grid_reuses_existing_group_and_keeps_selection(self):
        import streamlit as st

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        region = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        filters = ("F090W", "F200W", "F444W")
        app.session_state["observations"] = [
            observation(str(i + 1), filters[i % 3], region)
            for i in range(6)
        ]
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        original_chart = st.altair_chart
        clicks = []

        def chart_with_click(*args, **kwargs):
            chart = original_chart(*args, **kwargs)
            if kwargs.get("on_select") == "rerun" and not clicks:
                clicks.append(True)
                return SimpleNamespace(selection={"cell_click": [{"cell": 44}]})
            return chart

        with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click):
            app.run()
            self.assertEqual(len(app.session_state["coverage_grid_groups"]), 1)
            self.assertEqual(grouped_ids(app.session_state["coverage_grid_groups"]), set("123"))
            clicks.clear()
            app.run()
            self.assertEqual(app.session_state["selected_observation_ids"], list("123"))
            self.assertEqual(len(app.session_state["coverage_grid_groups"]), 1)
            self.assertFalse(any("Aucun groupe" in item.value for item in app.warning))
            app.session_state["selected_observation_ids"] = list("23")
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["selected_observation_ids"], list("23"))
        self.assertEqual(app.session_state["coverage_grid_groups"], [])

    def test_grid_selection_loads_only_necessary_roman_observations(self):
        import time
        import streamlit as st

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        region = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        filters = ("F106", "F158", "F213")
        observations = []
        for i in range(6):
            name = f"r_image{i}_{'cal' if i < 3 else 'coadd'}.asdf"
            observations.append({
                **observation(str(i + 1), filters[i % 3], region),
                "obs_collection": "ROMAN", "instrument_name": "WFI",
                "intentType": "science", "dataURL": f"mast:ROMAN/product/{name}",
            })
        app.session_state["observations"] = observations
        app.session_state["selected_observation_ids"] = ["1", "2", "3"]
        original_chart = st.altair_chart
        clicks = []

        def chart_with_click(*args, **kwargs):
            chart = original_chart(*args, **kwargs)
            if kwargs.get("on_select") == "rerun" and not clicks:
                clicks.append(True)
                return SimpleNamespace(selection={"cell_click": [{"cell": 44}]})
            return chart

        with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click), \
             patch("core.database.get_observation_products", return_value=None), \
             patch("core.database.save_observation_products"), \
             patch("core.mast.remote_product_size", return_value=100):
            app.run()
            self.assertEqual(app.session_state["selected_observation_ids"], list("123"))
            next(button for button in app.button if "Charger les produits des observations" in button.label).click().run()
            deadline = time.monotonic() + 10
            while not app.session_state.get("products", []) and time.monotonic() < deadline:
                time.sleep(0.05)
                app.run()

        self.assertFalse(app.exception)
        filenames = {item["productFilename"] for item in app.session_state["products"]}
        self.assertEqual(filenames, {f"r_image{i}_cal.asdf" for i in range(3)})

    def test_roman_coadd_grid_can_extend_into_adjacent_tile(self):
        import streamlit as st

        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        filters = ("F087", "F158", "F213", "F184")
        reference = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        neighbor = "POLYGON 0.0192 0 0.0392 0 0.0392 0.02 0.0192 0.02"
        for kind, count in (("coadd", 3), ("coadd", 4), ("cal", 3)):
            with self.subTest(kind=kind, count=count):
                app = AppTest.from_file(str(page))
                app.session_state["observations"] = [
                    {
                        **observation(str(i + 1), filters[i % count],
                                      reference if i < count else neighbor),
                        "obs_collection": "ROMAN", "instrument_name": "WFI",
                        "dataURL": f"mast:ROMAN/product/r_image{i}_{kind}.asdf",
                    }
                    for i in range(count * 2)
                ]
                app.session_state["selected_observation_ids"] = [
                    str(i + 1) for i in range(count)
                ]
                app.session_state["coverage_grid_filter_count"] = count
                original_chart = st.altair_chart
                clicks = []

                def chart_with_click(*args, **kwargs):
                    chart = original_chart(*args, **kwargs)
                    if kwargs.get("on_select") == "rerun" and not clicks:
                        clicks.append(True)
                        return SimpleNamespace(selection={"cell_click": [{"cell": 49}]})
                    return chart

                with patch("ui.coverage.st.altair_chart", side_effect=chart_with_click):
                    app.run()
                self.assertFalse(app.exception)
                expected_count = count * 2 if kind == "coadd" else count
                self.assertEqual(
                    set(app.session_state["selected_observation_ids"]),
                    {str(i + 1) for i in range(expected_count)},
                )
                if kind == "coadd":
                    self.assertEqual(
                        grouped_ids(app.session_state["coverage_grid_groups"]),
                        {str(i + 1) for i in range(count, count * 2)},
                    )

    def test_cell_selects_only_one_matching_group(self):
        from core.coverage import project_observations
        from ui.coverage import cell_candidate_groups

        reference_region = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        first = "POLYGON 0.01 0 0.03 0 0.03 0.02 0.01 0.02"
        closest = "POLYGON 0.011 0 0.031 0 0.031 0.02 0.011 0.02"
        filters = ("F090W", "F200W", "F444W")
        selected = [observation(str(i + 1), filters[i], reference_region) for i in range(3)]
        candidates = [
            observation(str(i + 4), filters[i], first) for i in range(3)
        ] + [observation(str(i + 7), filters[i], closest) for i in range(3)] + [
            {**observation("10", filters[0], closest), "instrument_name": "OTHER"},
        ]
        _, projected, _ = project_observations([*selected, *candidates], "1")
        center = projected["7"].centroid
        cell = {"x": center.x - 0.01, "x2": center.x + 0.01,
                "y": center.y - 0.01, "y2": center.y + 0.01}
        groups, errors = cell_candidate_groups(selected, candidates, "1", cell)
        matches = grouped_ids(groups)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(matches), 3)
        self.assertTrue({"8", "9"} <= matches)
        self.assertEqual(len(matches & {"7", "10"}), 1)
        self.assertFalse(errors)
        outside = {"x": 100, "x2": 101, "y": 100, "y2": 101}
        self.assertFalse(cell_candidate_groups(selected, candidates, "1", outside)[0])

    def test_cell_requires_three_filters_and_compatible_overlap(self):
        from ui.coverage import cell_candidate_groups

        reference = "POLYGON 0 0 0.02 0 0.02 0.02 0 0.02"
        regions = (
            "POLYGON 0.01 0 0.03 0 0.03 0.02 0.01 0.02",
            "POLYGON 0.011 0 0.031 0 0.031 0.02 0.011 0.02",
        )
        filters = ("F090W", "F200W", "F444W")
        selected = [observation(str(i + 1), filters[i], reference) for i in range(3)]
        candidates = [
            observation("4", filters[0], regions[0]),
            observation("5", filters[1], regions[0]),
            observation("6", filters[2], regions[0]),
        ]
        edge = {"x": -0.5, "x2": -0.4, "y": -0.02, "y2": 0.02}
        middle = {"x": 0.8, "x2": 0.9, "y": -0.02, "y2": 0.02}
        self.assertEqual(grouped_ids(cell_candidate_groups(selected, candidates, "1", edge)[0]), {"1", "2", "3"})
        self.assertEqual(grouped_ids(cell_candidate_groups(selected, candidates, "1", middle)[0]), {"4", "5", "6"})
        candidates[2]["s_region"] = regions[1]
        self.assertFalse(cell_candidate_groups(selected, candidates, "1", middle)[0])
        candidates[2]["s_region"] = ""
        groups, errors = cell_candidate_groups(selected, candidates, "1", middle)
        self.assertFalse(groups)
        self.assertIn("6", errors)

    def test_cell_selects_one_group_covering_cell_with_99_percent_overlap(self):
        from shapely.geometry import box
        from ui.coverage import cell_candidate_groups

        filters = ("F090W", "F200W", "F444W")
        selected = [observation(str(i + 1), filters[i], "") for i in range(3)]
        candidates = [
            observation(str(i), filters[(i - 4) % 3], "")
            for i in range(4, 17)
        ]
        projected = {str(i): box(20, 20, 30, 30) for i in range(1, 4)}
        projected.update({str(i): box(0, 0, 10, 10) for i in range(4, 7)})
        projected.update({
            "7": box(0.1, 0, 10.1, 10),
            "8": box(0, 0, 10.102, 10),
            "9": box(0.101, 0, 10.101, 10),
            "10": box(0, 0, 20, 20),
            "11": box(0, 0, 20, 20),
            "12": box(0, 0, 20, 20),
            "13": box(0, 0, 10.00000001, 10),
            "14": box(5, 4.9, 5.1, 5.1),
            "15": box(5, 4.9, 5.1, 5.1),
            "16": box(5, 4.9, 5.1, 5.1),
        })
        cell = {"x": 4.9, "x2": 5.1, "y": 4.9, "y2": 5.1}
        with patch("ui.coverage.project_observations", return_value=(None, projected, {})):
            groups, errors = cell_candidate_groups(selected, candidates, "1", cell)
        matches = grouped_ids(groups)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(matches), 3)
        self.assertTrue({"5", "6"} <= matches)
        self.assertEqual(len(matches & {"4", "7", "13"}), 1)
        self.assertFalse(errors)

    def test_cell_requires_99_percent_overlap_between_every_filter_pair(self):
        from shapely.geometry import box
        from ui.coverage import cell_candidate_groups

        filters = ("F090W", "F200W", "F444W")
        selected = [observation(str(i + 1), filters[i], "") for i in range(3)]
        candidates = [observation(str(i + 4), filters[i], "") for i in range(3)]
        projected = {str(i): box(20, 20, 30, 30) for i in range(1, 4)}
        projected.update({
            "4": box(-0.09, 0, 9.91, 10),
            "5": box(0, 0, 10, 10),
            "6": box(0.09, 0, 10.09, 10),
        })
        cell = {"x": 4.9, "x2": 5.1, "y": 4.9, "y2": 5.1}
        with patch("ui.coverage.project_observations", return_value=(None, projected, {})):
            groups, errors = cell_candidate_groups(selected, candidates, "1", cell)
        self.assertFalse(groups)
        self.assertFalse(errors)

    def test_four_filter_group_requires_distinct_filters_and_pairwise_overlap(self):
        from shapely.geometry import box
        from ui.coverage import cell_candidate_groups

        filters = ("F090W", "F200W", "F356W", "F444W")
        selected = [observation(str(i + 1), filters[i], "") for i in range(4)]
        candidates = [observation(str(i + 5), filters[i], "") for i in range(4)]
        projected = {str(i): box(20, 20, 30, 30) for i in range(1, 5)}
        projected.update({str(i): box(0, 0, 10, 10) for i in range(5, 9)})
        cell = {"x": 4.9, "x2": 5.1, "y": 4.9, "y2": 5.1}
        with patch("ui.coverage.project_observations", return_value=(None, projected, {})):
            groups, errors = cell_candidate_groups(selected, candidates, "1", cell, group_size=4)
            self.assertEqual(grouped_ids(groups), set("5678"))
            self.assertFalse(errors)
            projected["7"] = box(-0.09, 0, 9.91, 10)
            projected["8"] = box(0.09, 0, 10.09, 10)
            self.assertFalse(cell_candidate_groups(
                selected, candidates, "1", cell, group_size=4,
            )[0])
            projected["7"] = projected["8"] = box(0, 0, 10, 10)
            projected["8"] = box(0.01, 0, 10.01, 10)
            edge = {"x": 0, "x2": 0.1, "y": 4.9, "y2": 5.1}
            self.assertFalse(cell_candidate_groups(
                selected, candidates, "1", edge, group_size=4,
            )[0])
            projected["8"] = box(0, 0, 10, 10)
            candidates[3]["filters"] = filters[2]
            self.assertFalse(cell_candidate_groups(
                selected, candidates, "1", cell, group_size=4,
            )[0])

    def test_four_filter_group_prefers_selected_and_reuses_existing_group(self):
        from shapely.geometry import box
        from ui.coverage import cell_candidate_groups

        filters = ("F090W", "F200W", "F356W", "F444W")
        selected = [observation(str(i + 1), filters[i], "") for i in range(4)]
        candidates = [observation(str(i + 5), filters[i], "") for i in range(4)]
        candidates.append(observation("9", filters[3], ""))
        projected = {str(i): box(0, 0, 10, 10) for i in range(1, 10)}
        projected["4"] = box(20, 20, 30, 30)
        cell = {"x": 4.9, "x2": 5.1, "y": 4.9, "y2": 5.1}
        with patch("ui.coverage.project_observations", return_value=(None, projected, {})):
            groups, _ = cell_candidate_groups(selected, candidates, "1", cell, group_size=4)
            self.assertEqual(grouped_ids(groups), {"1", "2", "3", "8"})
            selected.append(candidates[3])
            groups, _ = cell_candidate_groups(
                selected, candidates, "1", cell,
                existing_groups=[("1", "2", "3", "8")], group_size=4,
            )
            self.assertEqual(grouped_ids(groups), {"1", "2", "3", "8"})
            projected["8"] = box(20, 20, 30, 30)
            groups, _ = cell_candidate_groups(
                selected, candidates, "1", cell,
                existing_groups=[("1", "2", "3", "8")], group_size=4,
            )
            self.assertEqual(grouped_ids(groups), {"5", "6", "7", "9"})

    def test_cell_prefers_selected_observations_and_reuses_existing_groups(self):
        from shapely.geometry import box
        from ui.coverage import cell_candidate_groups

        filters = ("F090W", "F200W", "F444W")
        selected = [observation(str(i + 1), filters[i], "") for i in range(3)]
        candidates = [
            observation("4", filters[2], ""),
            observation("5", filters[0], ""),
            observation("6", filters[1], ""),
            observation("7", filters[2], ""),
        ]
        projected = {str(i): box(0, 0, 10, 10) for i in range(1, 8)}
        projected["3"] = box(20, 20, 30, 30)
        cell = {"x": 4.9, "x2": 5.1, "y": 4.9, "y2": 5.1}
        with patch("ui.coverage.project_observations", return_value=(None, projected, {})):
            groups, _ = cell_candidate_groups(selected, candidates, "1", cell)
            self.assertEqual(grouped_ids(groups), {"1", "2", "4"})
            selected.append(candidates[0])
            groups, _ = cell_candidate_groups(
                selected, candidates, "1", cell, existing_groups=[("1", "2", "4")]
            )
            self.assertEqual(grouped_ids(groups), {"1", "2", "4"})
            projected["4"] = box(20, 20, 30, 30)
            groups, _ = cell_candidate_groups(
                selected, candidates, "1", cell, existing_groups=[("1", "2", "4")]
            )
        self.assertEqual(grouped_ids(groups), {"5", "6", "7"})

    def test_cell_groups_require_one_scientific_filter_per_observation(self):
        from shapely.geometry import box
        from ui.coverage import cell_candidate_groups

        region = "POLYGON 0 0 1 0 1 1 0 1"
        selected = [
            observation("1", "F090W", region),
            observation("2", "CLEAR;F200W", region),
            observation("3", "F444W;F356W", region),
        ]
        projected = {str(i): box(0, 0, 10, 10) for i in range(1, 4)}
        cell = {"x": 4, "x2": 6, "y": 4, "y2": 6}
        with patch("ui.coverage.project_observations", return_value=(None, projected, {})):
            self.assertFalse(cell_candidate_groups(selected, selected, "1", cell)[0])
            selected[2]["filters"] = "F444W"
            groups, _ = cell_candidate_groups(selected, selected, "1", cell)
        self.assertEqual(grouped_ids(groups), {"1", "2", "3"})

    def test_clickable_grid_keeps_background_and_lines_visible(self):
        from shapely.geometry import box
        from ui.coverage import coverage_chart

        geometry = box(-1, -1, 1, 1)
        spec = coverage_chart(
            geometry, {"test": {"geometry": geometry}}, geometry, "data:image/png;base64,abc", True
        ).to_dict()
        self.assertEqual(spec["layer"][0]["mark"]["opacity"], 1)
        self.assertEqual([layer["mark"]["type"] for layer in spec["layer"][1:3]], ["rule", "rule"])
        cells = spec["layer"][-1]
        self.assertEqual(cells["mark"]["type"], "rect")
        self.assertEqual(cells["mark"]["fillOpacity"], 0)
        self.assertEqual(len(spec["datasets"][cells["data"]["name"]]), 100)


if __name__ == "__main__":
    unittest.main()
