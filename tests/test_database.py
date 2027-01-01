import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import database


class ProductDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        db_path = patch.object(database, "DB_PATH", Path(self.directory.name) / "test.db")
        db_path.start()
        self.addCleanup(db_path.stop)
        database.init_database()
        search_id = database.save_search("target", 0.1, "JWST")
        database.save_observations(search_id, [{"obsid": "1"}, {"obsid": "2"}])

    def test_file_types_persist_with_matching_metadata_and_expire(self):
        observation = {"obsid": "1", "filters": "F090W"}
        database.save_observation_file_types("1", observation, "CAL, COADD")
        database.init_database()
        self.assertEqual(database.get_observation_file_types("1", observation), "CAL, COADD")
        self.assertIsNone(database.get_observation_file_types(
            "1", {**observation, "filters": "F200W"}
        ))
        self.assertIsNone(database.get_observation_file_types("1", observation, -1))

    def test_file_type_table_is_added_without_losing_existing_observations(self):
        with database.database_connection() as connection:
            connection.execute("DROP TABLE observation_file_types")
        database.init_database()
        database.save_observation_file_types("1", {"obsid": "1"}, "CAL")
        self.assertEqual(database.get_observation_file_types("1", {"obsid": "1"}), "CAL")
        with database.database_connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 2)

    def test_shared_product_remains_associated_with_each_observation(self):
        first = {"dataURI": "mast:JWST/product/shared.fits", "_obsid": "1"}
        second = {**first, "_obsid": "2"}
        database.save_observation_products("1", [first])
        database.save_observation_products("2", [second])
        self.assertEqual(database.get_observation_products("1"), [first])
        self.assertEqual(database.get_observation_products("2"), [second])
        database.save_observation_products("1", [])
        self.assertEqual(database.get_observation_products("1"), [])
        self.assertEqual(database.get_observation_products("2"), [second])

    def test_cache_requires_matching_observation_and_supports_empty_results(self):
        observation = {"obsid": "1", "filters": "F090W"}
        database.save_observation_products("1", [], observation=observation)
        self.assertEqual(database.get_observation_products("1", observation=observation), [])
        self.assertIsNone(database.get_observation_products(
            "1", observation={**observation, "filters": "F200W"}
        ))
        self.assertIsNone(database.get_observation_products("1", -1, observation=observation))
        database.save_observation_products("1", [])
        self.assertIsNone(database.get_observation_products("1", observation=observation))

    def test_duplicate_product_does_not_replace_complete_cache(self):
        observation = {"obsid": "1"}
        product = {"dataURI": "mast:JWST/product/a.fits", "_obsid": "1"}
        database.save_observation_products("1", [product], observation=observation)
        with self.assertRaisesRegex(ValueError, "dupliqué"):
            database.save_observation_products("1", [product, product], observation=observation)
        self.assertEqual(database.get_observation_products("1", observation=observation), [product])

    def test_update_size_preserves_metadata_and_updates_all_associations(self):
        first = {"dataURI": "mast:JWST/product/shared.fits", "_obsid": "1", "size": 20}
        second = {**first, "_obsid": "2"}
        other = {"dataURI": "mast:JWST/product/other.fits", "_obsid": "2", "size": 9}
        database.save_observation_products("1", [first])
        database.save_observation_products("2", [second, other])

        self.assertEqual(database.update_product_size(first["dataURI"], 10), 2)
        self.assertEqual(database.get_observation_products("1"), [{**first, "size": 10}])
        self.assertCountEqual(
            database.get_observation_products("2"), [{**second, "size": 10}, other]
        )
        with database.database_connection() as connection:
            sizes = connection.execute(
                "SELECT size_bytes FROM products WHERE data_uri = ?", (first["dataURI"],)
            ).fetchall()
        self.assertEqual([row["size_bytes"] for row in sizes], [10, 10])

    def test_migration_preserves_products_and_invalidates_old_cache(self):
        product = {"dataURI": "mast:JWST/product/shared.fits", "_obsid": "1"}
        with database.database_connection() as connection:
            connection.execute("DROP TABLE products")
            connection.execute("DROP TABLE product_queries")
            connection.execute("""
                CREATE TABLE product_queries (
                    obsid TEXT PRIMARY KEY, checked_at TEXT,
                    last_attempt_at TEXT, last_error TEXT,
                    FOREIGN KEY (obsid) REFERENCES observations(obsid) ON DELETE CASCADE
                )
            """)
            connection.execute("""
                CREATE TABLE products (
                    product_id TEXT PRIMARY KEY, obsid TEXT NOT NULL,
                    product_filename TEXT, product_type TEXT, data_uri TEXT,
                    size_bytes INTEGER, metadata_json TEXT NOT NULL,
                    first_seen TEXT NOT NULL, last_checked TEXT NOT NULL,
                    FOREIGN KEY (obsid) REFERENCES observations(obsid) ON DELETE CASCADE
                )
            """)
            connection.execute(
                "INSERT INTO products VALUES (?, ?, NULL, NULL, ?, NULL, ?, ?, ?)",
                (product["dataURI"], "1", product["dataURI"], json.dumps(product),
                 "2026-01-01", "2026-01-01"),
            )
            connection.execute(
                "INSERT INTO product_queries (obsid, checked_at) VALUES (?, ?)",
                ("1", "2026-01-01T00:00:00+00:00"),
            )

        database.init_database()
        self.assertIsNone(database.get_observation_products("1"))
        with database.database_connection() as connection:
            saved = connection.execute("SELECT metadata_json FROM products").fetchone()
        self.assertEqual(json.loads(saved["metadata_json"]), product)

        database.save_observation_products("1", [product])
        database.init_database()
        self.assertEqual(database.get_observation_products("1"), [product])


if __name__ == "__main__":
    unittest.main()
