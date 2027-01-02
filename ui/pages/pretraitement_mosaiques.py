import html
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from core.siril import get_data_directory


SCRIPT_DIR = Path(__file__).resolve().parents[2] / "scripts_pretraitement"
REPAIR_SCRIPTS = {
    "Réparation des pixels noirs monochromes JWST": SCRIPT_DIR / "Reparation_pixels_noirs_mono_JWST.py",
    "Réparation des pixels noirs RVB JWST": SCRIPT_DIR / "Reparation_pixels_noirs_RVB_JWST.py",
}


def find_fits_files(folder):
    def report_error(error):
        raise error

    files = []
    for root, directories, names in os.walk(folder, onerror=report_error):
        directories[:] = [
            name for name in directories if not name.startswith(".mast_siril_rvb_")
        ]
        for name in names:
            path = Path(root) / name
            if (
                path.suffix.lower() in (".fits", ".fit", ".fts")
                and not path.stem.upper().endswith(("_REPAIRED", "_REPAIR_MASK", "_FOOTPRINT"))
                and path.is_file()
            ):
                files.append(path)
    return sorted(files)


def render():
    st.title("🔧 Prétraitement mosaïques")
    st.markdown(
        "Sélectionnez les fichiers FITS monochromes ou couleur à traiter. "
        "La réparation des pixels noirs est prévue pour les images JWST."
    )
    st.caption(
        "Les originaux sont conservés. Une image _REPAIRED et une carte "
        "_REPAIR_MASK sont créées à côté de chaque fichier ; les sorties "
        "existantes ne sont pas écrasées."
    )
    st.warning(
        "Le script reconstruit tous les pixels non finis, y compris hors couverture. "
        "Vérifiez la carte de correction et les résultats avant utilisation scientifique."
    )
    try:
        default_directory = get_data_directory()
    except RuntimeError as exc:
        st.error(f"Configuration du dossier de données invalide : {exc}")
        return

    folder_text = st.text_input(
        "Dossier des fichiers à traiter",
        value=st.session_state.get(
            "mosaic_output_dir", st.session_state.get("download_root", default_directory)
        ),
        key="preprocessing_folder",
        help="Les fichiers FITS sont recherchés aussi dans les sous-dossiers.",
        width=600,
    )
    if not folder_text.strip():
        st.warning("Indiquez un dossier contenant les fichiers à traiter.")
        return
    folder = Path(folder_text).expanduser()
    if not folder.is_dir():
        st.warning(f"Le dossier n'existe pas : {folder}")
        return
    try:
        files = find_fits_files(folder)
    except OSError as exc:
        st.error(f"Impossible de rechercher les fichiers FITS : {exc}")
        return
    if not files:
        st.info("Aucun fichier FITS à traiter dans ce dossier.")
        return

    signature = (str(folder.resolve()), tuple(str(path) for path in files))
    if st.session_state.get("preprocessing_files_signature") != signature:
        st.session_state["preprocessing_files_signature"] = signature
        st.session_state["preprocessing_table_generation"] = (
            st.session_state.get("preprocessing_table_generation", 0) + 1
        )
    table = pd.DataFrame([
        {"Sélectionner": False, "Fichier": str(path.relative_to(folder))}
        for path in files
    ])
    edited = st.data_editor(
        table,
        key=f"preprocessing_table_{st.session_state['preprocessing_table_generation']}",
        hide_index=True,
        width="stretch",
        num_rows="fixed",
        disabled=["Fichier"],
        column_config={"Sélectionner": st.column_config.CheckboxColumn("Sélectionner")},
    )
    selected = [path for path, checked in zip(files, edited["Sélectionner"]) if checked]
    preprocessing = st.selectbox(
        "Prétraitement",
        list(REPAIR_SCRIPTS),
        help="Le traitement RVB attend un FITS couleur avec trois plans R, V et B.",
        width=500,
    )
    if preprocessing == "Réparation des pixels noirs RVB JWST":
        st.caption(
            "L'image est séparée en trois fichiers temporaires R, V et B, corrigés "
            "par le script monochrome puis recomposés. La carte de correction "
            "contient trois plans dans le même ordre."
        )
    if st.button("Lancer le prétraitement", type="primary"):
        if not selected:
            st.warning("Sélectionnez au moins un fichier à traiter.")
            return
        errors = 0
        progress = st.progress(0)
        terminal = st.empty()
        lines = []

        def display_line(line):
            lines.append(line)
            terminal_text = "\n".join(lines)
            terminal.markdown(
                '<div class="mosaic-terminal"><pre>'
                f"{html.escape(terminal_text)}"
                "</pre></div>",
                unsafe_allow_html=True,
            )

        for index, path in enumerate(selected, 1):
            display_line(f"--- Traitement : {path.name} ---")
            with st.spinner(f"Traitement de {path.name}…"):
                try:
                    with subprocess.Popen(
                        [sys.executable, "-u", str(REPAIR_SCRIPTS[preprocessing]), str(path.resolve())],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                    ) as process:
                        if process.stdout is None:
                            raise RuntimeError("Impossible de lire la sortie du prétraitement.")
                        for line in process.stdout:
                            display_line(line.rstrip("\r\n"))
                        returncode = process.wait()
                except (OSError, RuntimeError) as exc:
                    errors += 1
                    st.error(f"Impossible de traiter {path.name} : {exc}")
                else:
                    if returncode:
                        errors += 1
                        st.error(f"Échec du traitement de {path.name} (code {returncode}).")
                    else:
                        st.success(f"Traitement terminé : {path.name}")
            progress.progress(index / len(selected))
        if errors:
            st.error(f"Prétraitement terminé avec {errors} échec(s) sur {len(selected)} fichier(s).")
        else:
            st.success(f"Prétraitement terminé : {len(selected)} fichier(s).")


render()
