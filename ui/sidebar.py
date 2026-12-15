from pathlib import Path

import streamlit as st


def render_sidebar():
    with st.sidebar:
        st.title("🔭 MAST Siril")
        st.caption("Explorer les observations et lancer Siril")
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
        st.divider()
        st.caption(
            "© 2026 **Sikuath** — Astro Suite  \n"
            "Logiciel distribué sous licence MIT.  \n"
            "Images, captures d'écran et contenus graphiques  \n"
            "sous licence **CC BY-NC-ND 4.0**,  \n"
            "sauf mention contraire."
        )
