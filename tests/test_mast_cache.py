import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core import mast_cache
from tests.test_coverage import observation
from tests.test_product_selection import product


class MastCacheLocationTests(unittest.TestCase):
    def test_default_cache_location_is_project_cache_directory(self):
        context = {"target": "M16", "radius": 0.15, "mission": "Toutes"}
        self.assertEqual(
            mast_cache._cache_path(context).parent,
            Path(__file__).resolve().parents[1] / ".cache",
        )


class MastCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        cache_dir = patch.object(mast_cache, "CACHE_DIR", Path(self.directory.name))
        cache_dir.start()
        self.addCleanup(cache_dir.stop)
        self.context = {"target": "M16", "radius": 0.15, "mission": "Toutes"}

    def test_roundtrip_empty_results_expiration_and_context(self):
        cache = mast_cache.load_products_cache(self.context)
        mast_cache.store_observation_products(self.context, cache, "1", [product("1")])
        mast_cache.store_observation_products(self.context, cache, "2", [])

        restored = mast_cache.load_products_cache(self.context)
        self.assertEqual(mast_cache.get_cached_products(restored, "1"), [product("1")])
        self.assertEqual(mast_cache.get_cached_products(restored, "2"), [])
        self.assertIsNone(mast_cache.get_cached_products(restored, "3"))
        self.assertEqual(mast_cache.cache_statistics(restored, ["1", "2", "3"])["cached"], 2)
        self.assertIsNone(mast_cache.get_cached_products(
            mast_cache.load_products_cache({**self.context, "radius": 0.2}), "1"
        ))

        restored["updated_at"] = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
        mast_cache._cache_path(self.context).write_text(json.dumps(restored), encoding="utf-8")
        self.assertIsNone(mast_cache.get_cached_products(
            mast_cache.load_products_cache(self.context), "1"
        ))

    def test_invalid_cache_is_reported_without_overwriting(self):
        path = mast_cache._cache_path(self.context)
        path.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "JSON invalide"):
            mast_cache.load_products_cache(self.context)
        self.assertEqual(path.read_text(encoding="utf-8"), "{")

    def test_failed_write_does_not_mark_observation_as_cached(self):
        cache = mast_cache.load_products_cache(self.context)
        with patch.object(mast_cache, "save_products_cache", side_effect=OSError("disque plein")):
            with self.assertRaisesRegex(OSError, "disque plein"):
                mast_cache.store_observation_products(self.context, cache, "1", [product("1")])
        self.assertIsNone(mast_cache.get_cached_products(cache, "1"))

    def test_interleaved_sessions_preserve_each_others_observations(self):
        first = mast_cache.load_products_cache(self.context)
        second = mast_cache.load_products_cache(self.context)
        mast_cache.store_observation_products(self.context, first, "1", [product("1")])
        mast_cache.store_observation_products(self.context, second, "2", [product("2")])
        restored = mast_cache.load_products_cache(self.context)
        self.assertEqual(mast_cache.cache_statistics(restored, ["1", "2"])["cached"], 2)

    def make_app(self, selected):
        page = Path(__file__).resolve().parents[1] / "ui/pages/recherche_mast.py"
        app = AppTest.from_file(str(page))
        app.session_state["observation_types_auto_started"] = True
        app.session_state["observations"] = [
            observation("1", "F090W", "POLYGON 0 0 2 0 2 1 0 1"),
            {**observation("2", "F200W", "POLYGON 0 0 1 0 1 1 0 1"),
             "obs_collection": "HST"},
        ]
        app.session_state["selected_observation_ids"] = selected
        app.session_state["canonical"] = "M16"
        app.session_state["mast_search_radius"] = 0.15
        app.session_state["mast_search_mission"] = "Toutes"
        return app

    def test_page_reuses_completed_observations_after_failure_and_selection_change(self):
        app = self.make_app(["1", "2"])
        def fetch(obsid):
            if obsid == "2":
                raise RuntimeError("MAST indisponible")
            return [product(obsid)]

        with patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False)):
            app.run()
            with patch("core.mast.get_products", side_effect=fetch) as fetch_products:
                next(b for b in app.button if "Charger les produits FITS" in b.label).click().run()
            self.assertFalse(app.exception)
            self.assertEqual(fetch_products.call_count, 2)
            self.assertEqual(len(app.session_state["products"]), 1)
            self.assertTrue(any("1 observation(s)" in item.value for item in app.warning))

            app = self.make_app(["1"])
            app.run()
            with patch("core.mast.get_products") as fetch_products:
                next(b for b in app.button if "Charger les produits FITS" in b.label).click().run()
            self.assertFalse(app.exception)
            fetch_products.assert_not_called()
            self.assertEqual(len(app.session_state["products"]), 1)

            app.session_state["selected_observation_ids"] = ["1", "2"]
            app.run()
            hst_product = product(
                "2", "hst_observation_drc.fits",
                dataURI="mast:HST/product/hst_observation_drc.fits",
            )
            with patch("core.mast.get_products", return_value=[hst_product]) as fetch_products:
                next(b for b in app.button if "Charger les produits FITS" in b.label).click().run()
            self.assertFalse(app.exception)
            fetch_products.assert_called_once_with("2")
            self.assertEqual(len(app.session_state["products"]), 2)

    def test_page_keeps_products_when_cache_write_fails(self):
        app = self.make_app(["1"])
        with patch("ui.coverage.cached_dss_background", return_value=(None, "DSS", False)), \
             patch("core.mast.get_products", return_value=[product("1")]), \
             patch.object(mast_cache, "save_products_cache", side_effect=OSError("disque plein")):
            app.run()
            next(b for b in app.button if "Charger les produits FITS" in b.label).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.session_state["products"]), 1)
        self.assertTrue(any("disque plein" in warning.value for warning in app.warning))


if __name__ == "__main__":
    unittest.main()
