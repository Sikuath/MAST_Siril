import math
from pathlib import Path

import streamlit as st

from core.mast import resolve_target_or_coordinates
from core.siril import get_data_directory
from ui.aladin_viewer import declare_aladin_viewer
from ui.workflow_log import show_workflow_log, start_workflow_log


aladin_viewer = declare_aladin_viewer()


def valid_view(view):
    if not isinstance(view, dict):
        return False
    values = (view.get("ra"), view.get("dec"), view.get("radius"))
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values):
        return False
    ra, dec, radius = values
    return (
        all(math.isfinite(value) for value in values)
        and 0 <= ra < 360
        and -90 <= dec <= 90
        and 0.001 <= radius <= 10
    )


def render():
    logo_column, title_column = st.columns([1, 12], vertical_alignment="center")
    logo_column.image(Path(__file__).resolve().parents[2] / "assets" / "Icone.png", width=50)
    title_column.title("Recherche Aladin")
    st.caption("Explorez le ciel avec Aladin Lite avant votre recherche MAST.")
    show_workflow_log()

    with st.form("aladin_search_form"):
        target = st.text_input(
            "Cible astronomique",
            value="M16",
            help="Nom MAST ou coordonnées en degrés sous la forme RA, DEC.",
            width=360,
        )
        submitted = st.form_submit_button("🔍 Afficher la carte", type="primary")

    if submitted:
        st.session_state.pop("aladin_target", None)
        try:
            log = start_workflow_log(get_data_directory())
        except (OSError, RuntimeError) as exc:
            st.error(f"Impossible de créer le journal de diagnostic : {exc}")
            return
        show_workflow_log()
        log.write("ALADIN", f"Recherche de la cible : {target}")
        try:
            with st.spinner("Recherche de la cible…"):
                ra, dec, canonical = resolve_target_or_coordinates(target)
        except (ValueError, RuntimeError) as exc:
            log.write("ALADIN", f"Résolution impossible : {exc}", "ERROR")
            st.error(f"Impossible de trouver la cible : {exc}")
        else:
            log.write("ALADIN", f"Cible résolue : {canonical}, RA={ra}, DEC={dec}")
            st.session_state["aladin_target"] = {
                "ra": ra, "dec": dec, "canonical": canonical,
            }
            st.session_state["aladin_generation"] = (
                st.session_state.get("aladin_generation", 0) + 1
            )

    selected = st.session_state.get("aladin_target")
    if not selected:
        return

    st.subheader(f"Cible : {selected['canonical']}")
    st.caption(
        "Déplacez ou zoomez la carte : le cercle jaune indique le centre et le rayon "
        "qui seront transmis à MAST."
    )
    view = aladin_viewer(
        ra=selected["ra"],
        dec=selected["dec"],
        radius=0.15,
        key=f"aladin_view_{st.session_state['aladin_generation']}",
        default=None,
    )
    if view is not None:
        if not valid_view(view):
            log = st.session_state.get("workflow_log")
            if log:
                log.write("ALADIN", f"Vue invalide : {view}", "ERROR")
            st.error("La position ou le rayon transmis par Aladin est invalide.")
            return
        ra = round(view["ra"], 8) % 360
        st.session_state["aladin_to_mast"] = {
            "target": f"{ra:.8f}, {view['dec']:.8f}",
            "radius": round(view["radius"], 6),
        }
        log = st.session_state.get("workflow_log")
        if log:
            log.write("ALADIN", f"Zone transmise à MAST : {st.session_state['aladin_to_mast']}")
        st.switch_page("ui/pages/recherche_mast.py")


render()
st.caption(
    "Sky visualization powered by [Aladin Lite](https://aladin.cds.unistra.fr/), "
    "developed by CDS Strasbourg Observatory · Licensed under LGPL-3.0-or-later."
)
