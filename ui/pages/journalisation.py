import html
import os
import stat
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from core.downloads import load_pending_download
from core.siril import get_data_directory


def render_workflow_logs(data_directory):
    st.subheader("Journaux de diagnostic")
    st.caption(
        "Consultez ou supprimez les journaux du dossier de données configuré. "
        "Le journal de la session et celui d'un téléchargement à reprendre sont protégés. "
        "Les journaux utilisés par une autre session ne sont pas détectés."
    )
    message = st.session_state.pop("workflow_logs_message", None)
    if message:
        st.success(message)

    directory = Path(data_directory).expanduser() / "logs"
    try:
        with os.scandir(directory) as entries:
            logs = []
            for entry in entries:
                if (
                    entry.name.startswith("recherche_")
                    and entry.name.endswith(".log")
                    and entry.is_file(follow_symlinks=False)
                ):
                    info = entry.stat(follow_symlinks=False)
                    logs.append((entry.name, Path(entry.path), info))
    except FileNotFoundError:
        st.info("Aucun journal enregistré.")
        return
    except OSError as exc:
        st.error(f"Impossible de consulter les journaux : {exc}")
        return
    if not logs:
        st.info("Aucun journal enregistré.")
        return

    logs.sort(key=lambda item: item[0], reverse=True)
    protected = set()
    current_log = st.session_state.get("workflow_log")
    download_job = st.session_state.get("download_job")
    for log in (current_log, getattr(download_job, "workflow_log", None)):
        if log:
            protected.add(Path(log.path).expanduser().resolve())
    pending = load_pending_download()
    if pending and pending.get("workflow_log"):
        protected.add(Path(pending["workflow_log"]).expanduser().resolve())

    signature = tuple(
        (name, info.st_dev, info.st_ino, path.resolve() in protected)
        for name, path, info in logs
    )
    if st.session_state.get("workflow_logs_signature") != signature:
        st.session_state["workflow_logs_signature"] = signature
        st.session_state["workflow_logs_generation"] = (
            st.session_state.get("workflow_logs_generation", 0) + 1
        )
        st.session_state.pop("workflow_logs_selection", None)
        st.session_state.pop("confirm_delete_workflow_logs", None)

    table = pd.DataFrame([
        {
            "Sélectionner": False,
            "Journal": name,
            "Dernière modification": datetime.fromtimestamp(info.st_mtime).astimezone(),
            "Taille (Kio)": round(info.st_size / 1024, 1),
            "État": "Protégé" if path.resolve() in protected else "",
        }
        for name, path, info in logs
    ])
    edited = st.data_editor(
        table,
        key=f"workflow_logs_table_{st.session_state['workflow_logs_generation']}",
        hide_index=True,
        width="stretch",
        num_rows="fixed",
        disabled=["Journal", "Dernière modification", "Taille (Kio)", "État"],
        column_config={
            "Sélectionner": st.column_config.CheckboxColumn(
                "Sélectionner", help="Cocher les journaux à supprimer."
            ),
        },
    )
    selected = [
        path for (_, path, _), checked in zip(logs, edited["Sélectionner"])
        if checked
    ]
    selected_names = tuple(path.name for path in selected)
    if st.session_state.get("workflow_logs_selection") != selected_names:
        st.session_state["workflow_logs_selection"] = selected_names
        st.session_state.pop("confirm_delete_workflow_logs", None)

    selected_log = st.selectbox(
        "Consulter un journal",
        [path for _, path, _ in logs],
        index=None,
        format_func=lambda path: path.name,
        placeholder="Choisir un journal",
        width=600,
    )
    if selected_log is not None:
        try:
            descriptor = os.open(selected_log, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, encoding="utf-8") as file:
                info = os.fstat(file.fileno())
                original = next(info for _, path, info in logs if path == selected_log)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or (info.st_dev, info.st_ino) != (original.st_dev, original.st_ino)
                ):
                    raise OSError("Le journal a été remplacé ou n'est pas un fichier ordinaire.")
                content = file.read(1_000_001)
        except (OSError, UnicodeError) as exc:
            st.error(f"Impossible de lire le journal : {exc}")
        else:
            if len(content) > 1_000_000:
                st.warning("Journal volumineux : seul le début est affiché.")
            st.markdown(
                '<div class="mosaic-terminal"><pre>'
                f"{html.escape(content[:1_000_000])}"
                "</pre></div>",
                unsafe_allow_html=True,
            )

    if selected:
        if any(path.resolve() in protected for path in selected):
            st.warning("Désélectionnez les journaux protégés avant la suppression.")
        else:
            confirmed = st.checkbox(
                f"Confirmer la suppression de {len(selected)} journal(aux)",
                key="confirm_delete_workflow_logs",
            )
            if st.button("Supprimer les journaux sélectionnés", disabled=not confirmed):
                try:
                    identities = {path: (info.st_dev, info.st_ino) for _, path, info in logs}
                    for path in selected:
                        info = path.lstat()
                        if (
                            not stat.S_ISREG(info.st_mode)
                            or (info.st_dev, info.st_ino) != identities[path]
                        ):
                            raise OSError(f"Journal modifié ou introuvable : {path.name}")
                        path.unlink()
                except OSError as exc:
                    st.error(f"Suppression des journaux interrompue : {exc}")
                else:
                    st.session_state["workflow_logs_message"] = (
                        f"{len(selected)} journal(aux) supprimé(s)."
                    )
                    st.rerun()


def render():
    st.title("📋 Journalisation")
    try:
        data_directory = get_data_directory()
    except RuntimeError as exc:
        st.error(f"Impossible de consulter les journaux : {exc}")
        return
    render_workflow_logs(data_directory)


render()
