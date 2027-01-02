import html
import json
import os
import stat
from datetime import datetime
from pathlib import Path

import pandas as pd
import psutil
import streamlit as st

from core.downloads import load_pending_download
from core.hardware import check_hardware
from core.palettes import delete_palette, load_palettes, rename_palette
from core.siril import (
    CONFIG_PATH,
    get_data_directory,
    get_mosaic_compute_mode,
    get_mosaic_temp_directory,
    load_siril_settings,
    save_siril_settings,
)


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
    st.title("⚙️ Configuration")
    st.caption(f"Les réglages sont enregistrés dans {CONFIG_PATH} sur le serveur.")
    try:
        config = load_siril_settings()
        data_directory = get_data_directory()
        mosaic_temp_directory = get_mosaic_temp_directory()
        mosaic_compute_mode = get_mosaic_compute_mode()
    except RuntimeError as exc:
        st.error(str(exc))
        return

    st.session_state.setdefault("siril_settings_executable", config["siril_path"])
    st.session_state.setdefault("settings_data_directory", data_directory)
    st.session_state.setdefault("settings_mosaic_temp_directory", mosaic_temp_directory)
    st.session_state.setdefault("settings_mosaic_compute_mode", mosaic_compute_mode)
    st.session_state.setdefault(
        "siril_settings_arguments",
        json.dumps(config.get("siril_args", []), ensure_ascii=False),
    )
    with st.form("siril_settings"):
        st.subheader("Dossier des données")
        directory = st.text_input(
            "Dossier de téléchargement et de traitement",
            key="settings_data_directory",
            width=600,
            help="Dossier utilisé par défaut pour les téléchargements et les mosaïques.",
        )
        st.subheader("Ouverture de Siril")
        executable = st.text_input(
            "Exécutable", key="siril_settings_executable", width=600,
            help="Chemin de Siril ou de Flatpak, ou nom accessible dans le PATH.",
        )
        arguments = st.text_area(
            "Arguments (liste JSON)",
            key="siril_settings_arguments",
            width=600,
            help='Liste JSON, par exemple ["run", "--command=siril", "org.siril.Siril"].',
        )
        st.subheader("Fichiers temporaires des mosaïques")
        temp_directory = st.text_input(
            "Dossier temporaire des mosaïques",
            key="settings_mosaic_temp_directory",
            width=600,
            help="Créé si nécessaire ; prévoyez suffisamment d'espace sur disque.",
        )
        st.subheader("Mode de calcul des mosaïques et de la recomposition")
        compute_mode = st.radio(
            "Mode de calcul souhaité",
            ("cpu", "gpu"),
            format_func=lambda value: {
                "cpu": "Processeur uniquement (CPU)",
                "gpu": "Carte graphique (GPU OpenCL)",
            }[value],
            key="settings_mosaic_compute_mode",
        )
        st.caption(
            "Ce choix s'applique aux mosaïques JWST, HST et Roman et à la recomposition. "
            "Le mode GPU nécessite OpenCL en double précision."
        )
        save = st.form_submit_button("Enregistrer la configuration", type="primary")
    if save:
        try:
            args = json.loads(arguments)
        except json.JSONDecodeError as exc:
            st.error(f"Liste d'arguments JSON invalide : {exc}")
            return
        can_save = True
        if compute_mode == "gpu":
            try:
                report = check_hardware()
            except (OSError, RuntimeError, psutil.Error) as exc:
                st.session_state.pop("hardware_report", None)
                st.error(f"Impossible de vérifier le matériel : {exc}")
                can_save = False
            else:
                st.session_state["hardware_report"] = report
                if not report.gpu_available:
                    st.error(
                        "Impossible d'enregistrer le mode GPU : aucun GPU OpenCL "
                        "n'a réussi le test de calcul."
                    )
                    can_save = False
        if can_save:
            try:
                save_siril_settings(
                    executable, args, directory, temp_directory, compute_mode
                )
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(f"Impossible d'enregistrer la configuration : {exc}")
            else:
                st.success("Configuration enregistrée.")

    st.subheader("Vérification du matériel")
    st.caption(
        "Le test vérifie le matériel du serveur et exécute un petit calcul CPU "
        "et, si possible, un calcul OpenCL sur chaque GPU détecté. "
        "Un pilote OpenCL est nécessaire pour détecter les GPU."
    )
    if st.button("Tester le matériel"):
        try:
            st.session_state["hardware_report"] = check_hardware()
        except (OSError, RuntimeError, psutil.Error) as exc:
            st.session_state.pop("hardware_report", None)
            st.error(f"Impossible de vérifier le matériel : {exc}")
    report = st.session_state.get("hardware_report")
    if report is not None:
        memory_gib = report.memory / 1024**3
        st.write(
            f"Processeur : {report.cpu} · cœurs logiques : "
            f"{report.logical_cpus or 'inconnus'} · RAM : {memory_gib:.1f} Gio"
        )
        if report.cpu_error:
            st.error(f"Test CPU échoué : {report.cpu_error}")
        else:
            st.success("Test de calcul CPU réussi.")
        for gpu in report.gpus:
            memory = f" ({gpu.memory / 1024**3:.1f} Gio)" if gpu.memory is not None else ""
            if gpu.error is not None:
                st.warning(f"GPU {gpu.name}{memory} : test OpenCL échoué : {gpu.error}")
            else:
                st.success(f"GPU {gpu.name}{memory} : test de calcul OpenCL réussi.")
        for error in report.opencl_errors:
            st.warning(error)
        if not report.gpus and not report.opencl_errors:
            st.info("Aucun GPU OpenCL détecté ; vérifiez les pilotes du serveur.")

    try:
        render_workflow_logs(get_data_directory())
    except RuntimeError as exc:
        st.error(f"Impossible de consulter les journaux : {exc}")

    st.subheader("Palettes personnelles")
    message = st.session_state.pop("palette_management_message", None)
    if message:
        st.success(message)
    try:
        palettes = load_palettes()
    except (OSError, RuntimeError, ValueError) as exc:
        st.error(f"Impossible de charger les palettes personnelles : {exc}")
        return
    if not palettes:
        st.info("Aucune palette personnelle enregistrée.")
        return

    selected = st.selectbox("Palette personnelle", sorted(palettes), width=360)
    with st.form("rename_personal_palette"):
        new_name = st.text_input("Nouveau nom", value=selected, width=360)
        rename = st.form_submit_button("Renommer la palette")
    if rename:
        try:
            rename_palette(selected, new_name)
        except (OSError, RuntimeError, ValueError) as exc:
            st.error(f"Impossible de renommer la palette : {exc}")
        else:
            st.session_state["palette_management_message"] = (
                f"Palette « {selected} » renommée en « {new_name.strip()} »."
            )
            st.rerun()

    confirmed = st.checkbox(
        f"Confirmer la suppression de « {selected} »",
        key=f"confirm_delete_palette_{selected}",
    )
    if st.button("Supprimer la palette", disabled=not confirmed):
        try:
            delete_palette(selected)
        except (OSError, RuntimeError, ValueError) as exc:
            st.error(f"Impossible de supprimer la palette : {exc}")
        else:
            st.session_state["palette_management_message"] = f"Palette « {selected} » supprimée."
            st.rerun()


render()
