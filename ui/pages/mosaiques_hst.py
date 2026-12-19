import html
import re
import subprocess
import sys
from pathlib import Path

import streamlit as st

from core.siril import get_data_directory


MOSAIC_SCRIPT = (
    Path(__file__).resolve().parents[2] / "telescope" / "HST" / "HST_Mosaic.py"
)


def run_mosaic(source_folder, output_folder=None, on_line=None, on_progress=None):
    source = Path(source_folder).expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"Le dossier source n’existe pas : {source}")

    command = [sys.executable, "-u", str(MOSAIC_SCRIPT), str(source)]
    if output_folder:
        command.extend(["--output", str(Path(output_folder).expanduser().resolve())])

    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    ) as process:
        if process.stdout is None:
            raise RuntimeError("Impossible de lire la sortie du script mosaïque.")

        for output_line in process.stdout:
            line = output_line.rstrip("\r\n")
            progress = re.fullmatch(
                r"MOSAIC_PROGRESS:(SCAN|CREATE):(\d+):(\d+)", line
            )
            if progress:
                if on_progress:
                    on_progress(
                        progress.group(1),
                        int(progress.group(2)),
                        int(progress.group(3)),
                    )
            elif on_line:
                on_line(line)

        return process.wait()


def render():
    st.title("🧩 Mosaïques HST")
    st.markdown(
        "Assemblez les images HST téléchargées depuis MAST. "
        "Les produits `_drc`, `_drz`, `_flc` et `_flt` sont traités dans "
        "des groupes distincts, par cible, instrument, détecteur, filtre et unité."
    )
    try:
        default_directory = get_data_directory()
    except RuntimeError as exc:
        st.error(f"Configuration du dossier de données invalide : {exc}")
        return

    source_folder = st.text_input(
        "Dossier contenant les images HST",
        value=st.session_state.get("download_root", default_directory),
        help="Le dossier est parcouru récursivement à la recherche des fichiers HST *_drc/_drz/_flc/_flt.fits.",
    )
    output_folder = st.text_input(
        "Dossier de sortie (facultatif)",
        help="Par défaut, les mosaïques sont enregistrées dans un sous-dossier MOSAICS_HST.",
    )

    if st.button("🧩 Créer les mosaïques HST", type="primary"):
        progress_bar = st.progress(0, text="Préparation du traitement…")
        terminal = st.empty()
        terminal_lines = []

        def display_line(line):
            if line:
                terminal_lines.append(line)
                terminal_text = "\n".join(terminal_lines)
                terminal.markdown(
                    '<div class="mosaic-terminal"><pre>'
                    f"{html.escape(terminal_text)}"
                    "</pre></div>",
                    unsafe_allow_html=True,
                )

        def update_progress(phase, completed, total):
            if phase == "SCAN":
                percent = int(60 * completed / total)
                label = f"Analyse des fichiers FITS : {completed}/{total}"
            else:
                percent = 60 + int(35 * completed / total)
                label = f"Création des mosaïques : {completed}/{total}"
            progress_bar.progress(percent, text=label)

        try:
            return_code = run_mosaic(
                source_folder,
                output_folder or None,
                on_line=display_line,
                on_progress=update_progress,
            )
        except (OSError, ValueError) as exc:
            st.error(f"Impossible de lancer la création des mosaïques : {exc}")
        else:
            mosaic_output = (
                Path(output_folder).expanduser().resolve()
                if output_folder
                else Path(source_folder).expanduser().resolve() / "MOSAICS_HST"
            )
            if mosaic_output.is_dir():
                st.session_state["mosaic_output_dir"] = str(mosaic_output)
            if return_code:
                st.error(
                    f"Le traitement des mosaïques a échoué "
                    f"(code de sortie {return_code}). Consultez le terminal ci-dessus."
                )
            else:
                progress_bar.progress(100, text="Traitement terminé")
                st.success("Traitement des mosaïques HST terminé.")


render()
