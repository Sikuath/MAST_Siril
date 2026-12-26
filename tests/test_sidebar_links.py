import unittest

from streamlit.testing.v1 import AppTest


class SidebarLinksTests(unittest.TestCase):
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
