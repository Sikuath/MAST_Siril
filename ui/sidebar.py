from pathlib import Path

import streamlit as st


def render_sidebar(configuration_page=None):
    with st.sidebar:
        logo_column, title_column = st.columns([1, 4], vertical_alignment="center")
        logo_column.image(
            Path(__file__).resolve().parents[1] / "assets" / "Icone.png",
            width=20,
        )
        title_column.title("MAST Siril")
        st.caption("Explorer les observations des télescopes spaciaux, récupérer les fichiers pour les traiter")
        if configuration_page is not None:
            st.page_link(configuration_page, label="Configuration", icon="⚙️")
        st.divider()
        st.subheader("Documentation")
        documentation_dir = Path(__file__).resolve().parent.parent / "documentation"
        for telescope in ("JWST", "HST", "ROMAN"):
            with st.expander(telescope):
                st.markdown(
                    (documentation_dir / f"{telescope}.md").read_text(encoding="utf-8")
                )
        st.divider()
        st.markdown(
            "[Portail MAST](https://mast.stsci.edu/portal/Mashup/Clients/Mast/Portal.html)"
        )
        st.markdown(
            "[Documentation des scripts Siril](https://siril.readthedocs.io/en/latest/Scripts.html)"
        )
        st.markdown(
            "[Astrophotographie SIkuath](https://sikuath.github.io/Astrophotographie/)"
        )
        st.divider()
        st.caption(
            "© 2026 **Sikuath** — MAST_Siril  \n"
            "Logiciel distribué sous licence MIT.  \n"
            "Images, captures d'écran et contenus graphiques  \n"
            "sous licence **CC BY-NC-ND 4.0**,  \n"
            "sauf mention contraire."
        )
