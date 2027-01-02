from pathlib import Path

import streamlit as st


WORKFLOW_TITLE = "WORKFLOW"
WORKFLOW_CAPTION = "Naviguer dans les différentes étapes de l'application."
WORKFLOW_NAVIGATION_LABEL = f"{WORKFLOW_TITLE}\n\n{WORKFLOW_CAPTION}"


def render_sidebar(configuration_page=None, journalisation_page=None, base_sqlite_page=None):
    with st.sidebar:
        st.title("MAST Siril")
        st.caption("Configurer l'application MAST Siril.")
        if configuration_page is not None:
            st.page_link(configuration_page, label="Configuration", icon="⚙️")
        if journalisation_page is not None:
            st.page_link(journalisation_page, label="Journalisation", icon="📋")
        if base_sqlite_page is not None:
            st.page_link(base_sqlite_page, label="Base SQLite", icon="🗄️")
        
        st.divider()
        st.subheader("Documentation workflow")
        st.caption("Documentation des workflows de l'application.")

        documentation_dir = Path(__file__).resolve().parent.parent / "documentation"

        workflows = {
            "Recherche Aladin": "recherche_aladin.md",
            "Recherche MAST": "recherche_mast.md",
            "Mosaïques": "mosaique.md",
            "Recomposition et palettes": "recomposition_palettes.md",
        }

        for title, filename in workflows.items():
            with st.expander(title):
                documentation_file = documentation_dir / filename

                if documentation_file.exists():
                    st.markdown(
                        documentation_file.read_text(encoding="utf-8"),
                        unsafe_allow_html=True,
                    )
                else:
                    st.warning(f"Fichier introuvable : {filename}")
                st.divider()
        st.divider()
        st.subheader("Documentation télescopes")
        st.caption("Documentation des télescopes utilisés dans l'application.")
        documentation_dir = Path(__file__).resolve().parent.parent / "documentation"
        for telescope in ("JWST", "HST", "ROMAN"):
            with st.expander(telescope):
                st.markdown(
                    (documentation_dir / f"{telescope}.md").read_text(encoding="utf-8")
                )
        st.divider()
        st.subheader("Liens utiles")
        st.caption("Accéder aux ressources en ligne.")
        st.markdown(
            "[Portail MAST](https://mast.stsci.edu/portal/Mashup/Clients/Mast/Portal.html)"
        )
        st.markdown(
            "[Documentation Siril](https://siril.readthedocs.io/fr/stable/)"
        )
        st.markdown(
            "[Astrophotographie SIkuath](https://sikuath.github.io/Astrophotographie/)"
        )
        st.divider()
        st.caption(
            "© 2026-2027 **Sikuath** — MAST_Siril  \n"
            "Logiciel distribué sous licence MIT.  \n"
            "Images, captures d'écran et contenus graphiques  \n"
            "sous licence **CC BY-NC-ND 4.0**,  \n"
            "sauf mention contraire."
        )
