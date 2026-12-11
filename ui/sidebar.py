import streamlit as st


def render_sidebar():
    with st.sidebar:
        st.title("🔭 MAST Siril")
        st.caption("Explorer les observations et lancer Siril")
        st.divider()
        st.markdown(
            "[Portail MAST](https://mast.stsci.edu/portal/Mashup/Clients/Mast/Portal.html)"
        )
        st.markdown(
            "[Documentation des scripts Siril](https://siril.readthedocs.io/en/latest/Scripts.html)"
        )
