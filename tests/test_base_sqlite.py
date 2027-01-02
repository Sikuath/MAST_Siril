import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core import database
from ui.pages.base_sqlite import open_read_only_database


class SQLiteBrowserTests(unittest.TestCase):
    def test_browses_tables_and_pages_without_modifying_database(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/base_sqlite.py"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cache #1.db"
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute('CREATE TABLE "odd""table" (id INTEGER, texte TEXT, binaire BLOB)')
                connection.executemany(
                    'INSERT INTO "odd""table" VALUES (?, ?, ?)',
                    [(index, f"ligne {index}", b"\x00\xff") for index in range(61)],
                )
                connection.execute("CREATE TABLE vide (id INTEGER)")
            with patch.object(database, "DB_PATH", path):
                app = AppTest.from_file(str(page)).run()
                self.assertFalse(app.exception)
                self.assertEqual(app.selectbox[0].value, 'odd"table')
                self.assertEqual(len(app.dataframe[0].value), 50)
                self.assertEqual(app.dataframe[0].value.iloc[0].tolist(), ["0", "ligne 0", "00ff"])
                app.number_input[0].set_value(2).run()
                self.assertEqual(len(app.dataframe[0].value), 11)
                app.selectbox[0].select("vide").run()
                self.assertFalse(app.exception)
                self.assertTrue(app.dataframe[0].value.empty)
                self.assertTrue(any("0 ligne(s)" in item.value for item in app.caption))
                with closing(open_read_only_database()) as connection:
                    with self.assertRaises(sqlite3.OperationalError):
                        connection.execute("DELETE FROM vide")
                with closing(sqlite3.connect(path)) as connection:
                    self.assertEqual(connection.execute('SELECT COUNT(*) FROM "odd""table"').fetchone()[0], 61)

    def test_missing_database_reports_error_without_creating_file(self):
        page = Path(__file__).resolve().parents[1] / "ui/pages/base_sqlite.py"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "missing.db"
            with patch.object(database, "DB_PATH", path):
                app = AppTest.from_file(str(page)).run()
            self.assertFalse(app.exception)
            self.assertTrue(any("Impossible de consulter" in item.value for item in app.error))
            self.assertFalse(path.exists())
