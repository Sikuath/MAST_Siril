import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest


class SidebarTests(unittest.TestCase):
    def test_telescope_documentation_is_displayed_before_mast_portal(self):
        def app():
            from ui.sidebar import render_sidebar

            render_sidebar()

        result = AppTest.from_function(app).run()
        self.assertFalse(result.exception)
        self.assertEqual(
            [expander.label for expander in result.sidebar.expander],
            ["JWST", "HST", "ROMAN"],
        )
        documentation_dir = Path(__file__).resolve().parent.parent / "documentation"
        for telescope, expander in zip(
            ("JWST", "HST", "ROMAN"), result.sidebar.expander
        ):
            self.assertEqual(
                expander.markdown[0].value,
                (documentation_dir / f"{telescope}.md").read_text(encoding="utf-8").strip(),
            )
        sidebar_elements = list(result.sidebar)
        self.assertLess(
            sidebar_elements.index(result.sidebar.expander[-1]),
            sidebar_elements.index(
                next(item for item in result.sidebar.markdown if "Portail MAST" in item.value)
            ),
        )

    def test_footer_is_last_in_sidebar(self):
        def app():
            from ui.sidebar import render_sidebar

            render_sidebar()

        result = AppTest.from_function(app).run()
        self.assertFalse(result.exception)
        footer = result.sidebar.caption[-1]
        self.assertIn("© 2026 **Sikuath** — Astro Suite", footer.value)
        self.assertIn("Logiciel distribué sous licence MIT.", footer.value)
        self.assertIn("**CC BY-NC-ND 4.0**", footer.value)
        self.assertIn("sauf mention contraire.", footer.value)
        self.assertEqual(list(result.sidebar)[-1], footer)


if __name__ == "__main__":
    unittest.main()
