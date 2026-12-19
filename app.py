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

configuration_page = st.Page(
    "ui/pages/configuration.py", title="Configuration", icon="⚙️", visibility="hidden"
)
pages = [
    st.Page("ui/pages/recherche.py", title="Recherche MAST", icon="🔭", default=True),
    st.Page("ui/pages/mosaiques.py", title="Mosaïques JWST", icon="🧩"),
    st.Page("ui/pages/mosaiques_hst.py", title="Mosaïques HST", icon="🧩"),
    st.Page("ui/pages/palettes_jwst.py", title="Recomposition et palettes", icon="🎨"),
    st.Page("ui/pages/traitement_siril.py", title="Ouverture de Siril", icon="🌌"),
    configuration_page,
]
page = st.navigation(pages, position="sidebar")
if page.url_path != "traitement_siril":
    st.session_state.pop("siril_gui_launch_result", None)
render_sidebar(configuration_page)
page.run()
