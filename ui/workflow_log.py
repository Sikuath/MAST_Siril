import streamlit as st

from core.diagnostics import WorkflowLog


def start_workflow_log(data_directory):
    log = WorkflowLog.create(data_directory)
    st.session_state["workflow_log"] = log
    return log


def show_workflow_log():
    log = st.session_state.get("workflow_log")
    if log:
        st.caption(f"Journal de diagnostic : {log.path}")
        if log.error:
            st.error(f"Impossible d'écrire le journal de diagnostic : {log.error}")
