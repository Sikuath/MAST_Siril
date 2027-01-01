import threading
from pathlib import Path

import streamlit as st

from core.downloads import (
    PENDING_DOWNLOAD_FILE,
    DownloadJob,
    discard_pending_download,
    load_pending_download,
)
from core.diagnostics import WorkflowLog
from core.siril import get_data_directory
from ui.workflow_log import start_workflow_log


def pending_download_matches_source(source_folder, pending):
    if not pending:
        return False
    source = Path(source_folder).expanduser().resolve()
    download = (
        Path(pending["root"]).expanduser() / pending["target"]
    ).resolve()
    return (
        source == download
        or source in download.parents
        or download in source.parents
    )


def start_download(products, root, target, parallel=False, workflow_log_path=None):
    log = st.session_state.get("workflow_log")
    if workflow_log_path:
        path = Path(workflow_log_path)
        if not path.is_file():
            raise OSError(f"Journal de reprise introuvable : {path}")
        if log is None or log.path != path:
            log = WorkflowLog(path)
            st.session_state["workflow_log"] = log
    elif log is None:
        log = start_workflow_log(get_data_directory())
    job = DownloadJob(
        products, root, target, state_file=PENDING_DOWNLOAD_FILE, parallel=parallel,
        workflow_log=log,
    )
    st.session_state["download_job"] = job
    threading.Thread(target=job.run, daemon=True).start()
    return job


def render_pending_download():
    current_job = st.session_state.get("download_job")
    if current_job and current_job.snapshot()["status"] == "running":
        return

    pending = load_pending_download()
    if not pending:
        return

    label = "mis en pause" if pending.get("status") == "paused" else "interrompu"
    st.info(
        f"Un téléchargement de {len(pending['products'])} produit(s) pour "
        f"{pending['target']} a été {label}. Les fichiers déjà terminés seront "
        "conservés et les fichiers partiels repris."
    )
    resume_col, discard_col = st.columns(2)
    if resume_col.button("▶️ Reprendre le téléchargement", key="resume_pending"):
        try:
            start_download(
                pending["products"],
                pending["root"],
                pending["target"],
                parallel=pending.get("parallel") is True,
                workflow_log_path=pending.get("workflow_log"),
            )
        except (OSError, RuntimeError) as exc:
            st.error(f"Impossible de reprendre le téléchargement : {exc}")
            return
        st.switch_page("ui/pages/recherche_mast.py")
    if discard_col.button("🗑 Abandonner", key="discard_pending"):
        discard_pending_download(pending)
        st.rerun()
