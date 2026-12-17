import streamlit as st

from core.siril import launch_siril_gui


def render():
    st.title("⚙️ Ouverture de Siril")
    st.caption("Siril s'ouvre sur l'ordinateur qui exécute l'application.")

    retry = st.button("Ouvrir Siril à nouveau", type="primary")
    if "siril_gui_launch_result" not in st.session_state or retry:
        try:
            launch_siril_gui()
        except RuntimeError as exc:
            st.session_state["siril_gui_launch_result"] = str(exc)
        else:
            st.session_state["siril_gui_launch_result"] = ""

    error = st.session_state["siril_gui_launch_result"]
    if error:
        st.error(f"Impossible d'ouvrir Siril : {error}")
    else:
        st.success("Lancement de l'interface graphique de Siril demandé.")


render()
