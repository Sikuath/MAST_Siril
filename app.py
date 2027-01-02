import base64
from pathlib import Path

import streamlit as st

from core.database import init_database
from ui.download_resume import render_pending_download
from ui.sidebar import WORKFLOW_NAVIGATION_LABEL, render_sidebar


logo_path = Path(__file__).resolve().parent / "assets" / "Icone.png"
siril_icon_path = Path(__file__).resolve().parent / "assets" / "Siril.png"
logo_data_uri = f"data:image/png;base64,{base64.b64encode(logo_path.read_bytes()).decode('ascii')}"
siril_icon_data_uri = (
    f"data:image/png;base64,{base64.b64encode(siril_icon_path.read_bytes()).decode('ascii')}"
)

st.set_page_config(
    page_title="MAST Siril",
    page_icon=str(logo_path),
    layout="wide"
)
# Initialisation de la base locale MAST
init_database()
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
journalisation_page = st.Page(
    "ui/pages/journalisation.py", title="Journalisation", icon="📋", visibility="hidden"
)
base_sqlite_page = st.Page(
    "ui/pages/base_sqlite.py", title="Base SQLite", icon="🗄️", visibility="hidden"
)
pages = {
    WORKFLOW_NAVIGATION_LABEL: [
        st.Page(
            "ui/pages/recherche_aladin.py",
            title="Recherche Aladin",
            icon="🌌",
            default=True,
        ),
        st.Page(
            "ui/pages/recherche_mast.py",
            title=f"![MAST Siril]({logo_data_uri}) Recherche MAST",
            icon="",
        ),
        st.Page("ui/pages/mosaiques.py", title="Mosaïques", icon="🧩"),
        st.Page(
            "ui/pages/palettes_jwst.py",
            title="Recomposition et palettes",
            icon="🎨",
        ),
        st.Page(
            "ui/pages/pretraitement_mosaiques.py",
            title="Prétraitement mosaïques",
            icon="🔧",
        ),
        st.Page(
            "ui/pages/traitement_siril.py",
            title=f"![Siril]({siril_icon_data_uri}) Traitement Siril/Gimp",
            icon="",
        ),
        configuration_page,
        journalisation_page,
        base_sqlite_page,
    ],
}
page = st.navigation(pages, position="sidebar")
if page.url_path != "traitement_siril":
    st.session_state.pop("siril_gui_launch_result", None)
render_sidebar(configuration_page, journalisation_page, base_sqlite_page)
render_pending_download()
page.run()