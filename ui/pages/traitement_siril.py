from pathlib import Path

import streamlit as st

from core.siril import launch_siril_gui


def render():
    if not st.session_state.get("siril_gui_started", False):
        try:
            launch_siril_gui()
        except RuntimeError as exc:
            st.error(f"Impossible d'ouvrir Siril : {exc}")
        else:
            st.session_state["siril_gui_started"] = True

    root = Path(__file__).resolve().parents[2]
    workflow_dir = root / "documentation" / "workflow"
    workflow_html = (workflow_dir / "workflow.html").read_text(encoding="utf-8")
    workflow_css = (workflow_dir / "workflow.css").read_text(encoding="utf-8")
    theme_css = (root / "ui" / "style.css").read_text(encoding="utf-8")
    stylesheet_link = '<link rel="stylesheet" href="./workflow.css">'
    theme_import = '@import url("../../ui/style.css");'
    if stylesheet_link not in workflow_html or theme_import not in workflow_css:
        raise RuntimeError("Impossible de charger les styles du workflow.")
    workflow_css = workflow_css.replace(theme_import, theme_css, 1)
    workflow_html = workflow_html.replace(
        stylesheet_link, f"<style>{workflow_css}</style>", 1
    )
    st.iframe(workflow_html, alt="Workflow de traitement astrophotographique")


render()