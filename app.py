import base64
from pathlib import Path

import streamlit as st

from ui.sidebar import render_sidebar


st.set_page_config(page_title="MAST Siril Explorer", page_icon="🔭", layout="wide")

css_path = Path(__file__).parent / "ui" / "style.css"
background_path = Path(__file__).parent / "ui" / "pages" / "background.jpg"
background_image = base64.b64encode(background_path.read_bytes()).decode("ascii")
css = css_path.read_text(encoding="utf-8").replace(
    "__BACKGROUND_IMAGE__", background_image
)
if css.strip():
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)

pages = [
    st.Page("ui/pages/recherche.py", title="Recherche MAST", icon="🔭", default=True),
    st.Page("ui/pages/mosaiques.py", title="Mosaïques JWST", icon="🧩"),
    st.Page("ui/pages/recomposition_lrvb.py", title="Recomposition LRVB", icon="🎨"),
    st.Page("ui/pages/traitement_siril.py", title="Traitement Siril", icon="⚙️"),
]
page = st.navigation(pages, position="sidebar")
render_sidebar()
page.run()
