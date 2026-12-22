import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core.product_selection import select_jwst_products
from telescope.JWST.download_JWST import exposure_identifiers
from tests.test_coverage import observation


def product(obsid, filename="jw02739001001_02105_00001_nrcalong_i2d.fits", **changes):
    result = {
        "_obsid": str(obsid),
        "parent_obsid": str(obsid),
        "obsID": f"exposure-{obsid}",
        "productType": "SCIENCE",
        "productFilename": filename,
        "dataURI": f"mast:JWST/product/{filename}",
        "dataRights": "PUBLIC",
        "calib_level": 2,
        "size": 1_000_000_000,
    }
    result.update(changes)
    return result


class ProductSelectionTests(unittest.TestCase):
    def setUp(self):
        self.observations = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("3", "F444W", "POLYGON 10 0 11 0 11 1 10 1"),
            observation("4", "F444W", ""),
        ]

    def test_selects_individual_public_overlapping_products_only_once(self):
        products = [
            product("1"),
            product("1"),
            product("2", "jw02739001001_02105_00002_nrcalong_i2d.fits", filters="F200W"),
            product("1", "jw02739-o001_t001_nircam_clear-f090w_i2d.fits", calib_level=3),
            product("1", "jw_image_cal.fits"),
            product("1", parent_obsid="99"),
            product("1", filters="F200W"),
            product("1", instrument_name="MIRI/IMAGE"),
            product("1", dataRights="PROPRIETARY"),
            product("1", dataURI=None),
            product("1", dataURI="mast:HST/product/jw_bad_i2d.fits"),
            product("1", calib_level=3),
            product("1", calib_level=None),
            product("1", parent_obsid=None, obsID="99"),
            product("3"),
            product("4"),
        ]
        selected, notices = select_jwst_products(products, self.observations, "1")
        self.assertEqual(selected, {0, 2})
        self.assertTrue(any("Observation 3" in notice and "hors" in notice for notice in notices))
        self.assertTrue(any("Observation 4" in notice and "empreinte" in notice for notice in notices))

    def test_invalid_reference_and_other_mission(self):
        for reference in (None, "4", "missing"):
            with self.subTest(reference=reference):
                selected, notices = select_jwst_products([product("1")], self.observations, reference)
                self.assertFalse(selected)
                self.assertTrue(notices)
        hst = {**self.observations[0], "obs_collection": "HST"}
        self.assertEqual(select_jwst_products([product("1")], [hst], "1"), (set(), []))

    def test_selects_all_exposures_across_association_visits(self):
        products = [
            product(
                "1",
                f"jw02739001{visit:03d}_02105_{exposure:05d}_{detector}_i2d.fits",
            )
            for visit in range(1, 5)
            for exposure in range(1, 6)
            for detector in ("nrcalong", "nrcblong")
        ]
        products.append(product(
            "1", "jw02739-o001_t001_nircam_clear-f090w_i2d.fits", calib_level=3
        ))
        selected, notices = select_jwst_products(products, self.observations[:1], "1")
        self.assertEqual(selected, set(range(40)))
        self.assertFalse(notices)
        identifiers = exposure_identifiers(products[0]["productFilename"])
        self.assertEqual(identifiers, {
            "programme": "02739", "observation": "001",
            "visite": "001", "groupe": "02105",
        })

    def test_selects_candidate_exposures_that_extend_selected_coverage(self):
        selected_observations = [
            observation("1", "F090W", "POLYGON 0 0 1 0 1 1 0 1"),
            observation("2", "F090W", "POLYGON 0.5 0 2 0 2 1 0.5 1"),
            observation("5", "F090W", "POLYGON 1.5 0 2.5 0 2.5 1 1.5 1"),
        ]
        products = [
            product("1", "jw02739001001_02105_00001_nrcalong_i2d.fits"),
            product("2", "jw02739001001_02105_00002_nrcalong_i2d.fits"),
            product("5", "jw02739001001_02105_00005_nrcalong_i2d.fits"),
        ]

        selected, notices = select_jwst_products(
            products,
            selected_observations,
            "1",
            extension_ids={"5"},
        )

        self.assertEqual(selected, {0, 1, 2})
        self.assertFalse(notices)

    def test_does_not_select_candidate_that_does_not_extend_selected_coverage(self):
        selected_observations = [
            observation("1", "F090W", "POLYGON 0 0 0.5 0 0.5 1 0 1"),
            observation("2", "F090W", "POLYGON 0.25 0 2 0 2 1 0.25 1"),
            observation("5", "F090W", "POLYGON 1.1 0.1 1.4 0.1 1.4 0.9 1.1 0.9"),
        ]

        selected, _ = select_jwst_products(
            [product("5")],
            selected_observations,
            "1",
            extension_ids={"5"},
        )

        self.assertFalse(selected)

    def test_page_counts_selected_products_by_filter_and_unknown(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["products"] = [
            product("1", _filters="F444W", _auto_selected=True),
            product("2", _filters="F444W", _auto_selected=True),
            product("3", _filters="", _auto_selected=True),
            product("4", _filters="F335M", _auto_selected=False),
        ]
        app.run()
        self.assertFalse(app.exception)
        summary = next(text.value for text in app.markdown if "par filtre ou combinaison" in text.value)
        self.assertIn("F444W : 2", summary)
        self.assertIn("Non renseignés : 1", summary)
        self.assertNotIn("F335M", summary)

    def test_page_loads_roman_asdf_and_explains_processing_limit(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        roman = observation("1", "F158", "POLYGON 0 0 2 0 2 1 0 1")
        filename = "r01090_p_v03038001001001_014m38x54y49_f158_coadd.asdf"
        roman.update(
            obs_collection="ROMAN", instrument_name="WFI", target_name="NGC 300",
            intentType="science",
            dataURL=f"mast:ROMAN/product/{filename}",
        )
        app.session_state["observations"] = [roman]
        app.session_state["selected_observation_ids"] = ["1"]
        app.run()
        with patch("core.mast.get_products") as get_products, patch(
            "core.mast.remote_product_size", return_value=3_000_000_000
        ) as size_lookup:
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
        get_products.assert_not_called()
        size_lookup.assert_called_once_with(f"mast:ROMAN/product/{filename}")
        self.assertFalse(app.exception)
        table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(table["Nom"].tolist(), [filename])
        self.assertEqual(table["Taille (Mo)"].tolist(), [3000.0])
        editor_key = (
            f"product_editor_{app.session_state['products_key']}_"
            f"{app.session_state['products_revision']}"
        )
        app.session_state[editor_key] = {
            "edited_rows": {0: {"Télécharger": True}},
            "added_rows": [],
            "deleted_rows": [],
        }
        app.run()
        self.assertTrue(any("3.00 Go connus" in text.value for text in app.markdown))
        self.assertTrue(any("ASDF" in warning.value for warning in app.warning))

    def test_roman_size_lookup_failure_keeps_product_selectable(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        roman = observation("1", "F158", "POLYGON 0 0 2 0 2 1 0 1")
        filename = "r01089_p_v03038001001001_014m38x54y49_f158_coadd.asdf"
        roman.update(
            obs_collection="ROMAN", instrument_name="WFI", target_name="NGC 300",
            intentType="science",
            dataURL=f"mast:ROMAN/product/{filename}",
        )
        app.session_state["observations"] = [roman]
        app.session_state["selected_observation_ids"] = ["1"]
        app.run()
        with patch("core.mast.remote_product_size", side_effect=RuntimeError("MAST indisponible")):
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
        self.assertFalse(app.exception)
        table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(table["Nom"].tolist(), [filename])
        self.assertEqual(table["Taille (Mo)"].tolist(), [0.0])
        editor_key = (
            f"product_editor_{app.session_state['products_key']}_"
            f"{app.session_state['products_revision']}"
        )
        app.session_state[editor_key] = {
            "edited_rows": {0: {"Télécharger": True}},
            "added_rows": [],
            "deleted_rows": [],
        }
        app.run()
        self.assertTrue(any("Taille indisponible" in warning.value for warning in app.warning))
        self.assertTrue(any("1 taille(s) inconnue(s)" in text.value for text in app.markdown))

    def test_page_preselects_without_downloading_and_invalidates_on_reference_change(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["observations"] = self.observations[:2]
        app.session_state["selected_observation_ids"] = ["1", "2"]
        app.run()
        self.assertFalse(app.exception)
        with patch("core.mast.get_products", side_effect=lambda obsid: [
            product(obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits"),
            product(obsid, f"jw_{obsid}_cal.fits"),
        ]), patch("core.mast.download_product") as download:
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
            self.assertFalse(app.exception)
            download.assert_not_called()
        table = next(frame.value for frame in app.dataframe if "Nom" in frame.value.columns)
        self.assertEqual(table["Télécharger"].tolist(), [True, True, False, False])
        self.assertTrue(any("2.00 Go" in text.value for text in app.markdown))
        self.assertTrue(any(
            "F090W : 1" in text.value and "F200W : 1" in text.value
            for text in app.markdown
        ))
        key = f"product_editor_{app.session_state['products_key']}_{app.session_state['products_revision']}"
        app.session_state[key] = {"edited_rows": {0: {"Télécharger": False}}, "added_rows": [], "deleted_rows": []}
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any("1.00 Go" in text.value for text in app.markdown))
        summary = next(text.value for text in app.markdown if "par filtre ou combinaison" in text.value)
        self.assertNotIn("F090W", summary)
        self.assertIn("F200W : 1", summary)
        app.session_state[key] = {"edited_rows": {
            0: {"Télécharger": False}, 1: {"Télécharger": False},
        }, "added_rows": [], "deleted_rows": []}
        app.run()
        self.assertFalse(app.exception)
        summary = next(text.value for text in app.markdown if "par filtre ou combinaison" in text.value)
        self.assertIn("aucun", summary)
        next(item for item in app.selectbox if item.label == "Zone de référence").select("2").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["products"], [])
        self.assertTrue(any("Rechargez" in warning.value for warning in app.warning))
        with patch("core.mast.get_products", side_effect=lambda obsid: [
            product(obsid, f"jw02739001001_02105_0000{obsid}_nrcalong_i2d.fits")
        ]):
            next(button for button in app.button if "Charger les produits FITS" in button.label).click().run()
        self.assertTrue(app.session_state["products"])
        app.session_state["selected_observation_ids"] = ["2"]
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["products"], [])
        self.assertTrue(any("Rechargez" in warning.value for warning in app.warning))


if __name__ == "__main__":
    unittest.main()
