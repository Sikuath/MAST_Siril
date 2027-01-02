import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


class SidebarLinksTests(unittest.TestCase):
    def test_journalisation_link_follows_configuration_and_opens_page(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "config.json"
            config.write_text(json.dumps({
                "siril_path": "siril", "siril_args": [], "data_directory": folder,
            }), encoding="utf-8")
            db_path = Path(folder) / "mast_siril.db"
            with closing(sqlite3.connect(db_path)) as connection, connection:
                connection.execute("CREATE TABLE example (name TEXT)")
            with patch("core.siril.CONFIG_PATH", config), \
                 patch("core.database.DB_PATH", db_path), \
                 patch("core.database.init_database"), \
                 patch("ui.download_resume.load_pending_download", return_value=None):
                app = AppTest.from_file(str(root / "app.py")).run()
                links = [item.proto.label for item in app.sidebar.get("page_link")]
                self.assertEqual(links[:3], ["Configuration", "Journalisation", "Base SQLite"])
                app.switch_page("ui/pages/journalisation.py").run()
                self.assertFalse(app.exception)
                self.assertTrue(any(title.value == "📋 Journalisation" for title in app.title))
                self.assertTrue(any(info.value == "Aucun journal enregistré." for info in app.info))
                app.switch_page("ui/pages/base_sqlite.py").run()
                self.assertFalse(app.exception)
                self.assertTrue(any(title.value == "🗄️ Base SQLite" for title in app.title))
                self.assertEqual(app.selectbox[0].value, "example")
                app.switch_page("ui/pages/configuration.py").run()
                self.assertFalse(app.exception)
                self.assertTrue(any(title.value == "⚙️ Configuration" for title in app.title))

    def test_links_section_has_heading_and_caption_before_links(self):
        def app():
            from ui.sidebar import render_sidebar

            render_sidebar()

        result = AppTest.from_function(app).run()
        self.assertFalse(result.exception)
        elements = list(result.sidebar)
        heading = next(
            item for item in result.sidebar.subheader if item.value == "Liens utiles"
        )
        caption = next(
            item
            for item in result.sidebar.caption
            if item.value == "Accéder aux ressources en ligne."
        )
        portal = next(
            item for item in result.sidebar.markdown if "Portail MAST" in item.value
        )
        self.assertLess(elements.index(heading), elements.index(caption))
        self.assertLess(elements.index(caption), elements.index(portal))


if __name__ == "__main__":
    unittest.main()
