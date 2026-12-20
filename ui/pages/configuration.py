import json

import streamlit as st

from core.palettes import delete_palette, load_palettes, rename_palette
from core.siril import (
    CONFIG_PATH,
    get_data_directory,
    get_mosaic_temp_directory,
    load_siril_settings,
    save_siril_settings,
)


def render():
    st.title("⚙️ Configuration")
    st.caption(f"Les réglages sont enregistrés dans {CONFIG_PATH} sur le serveur.")
    try:
        config = load_siril_settings()
        data_directory = get_data_directory()
        mosaic_temp_directory = get_mosaic_temp_directory()
    except RuntimeError as exc:
        st.error(str(exc))
        return

    st.session_state.setdefault("siril_settings_executable", config["siril_path"])
    st.session_state.setdefault("settings_data_directory", data_directory)
    st.session_state.setdefault("settings_mosaic_temp_directory", mosaic_temp_directory)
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
        save = st.form_submit_button("Enregistrer la configuration", type="primary")
    if save:
        try:
            args = json.loads(arguments)
        except json.JSONDecodeError as exc:
            st.error(f"Liste d'arguments JSON invalide : {exc}")
            return
        try:
            save_siril_settings(executable, args, directory, temp_directory)
        except (OSError, RuntimeError, ValueError) as exc:
            st.error(f"Impossible d'enregistrer la configuration : {exc}")
        else:
            st.success("Configuration enregistrée.")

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
