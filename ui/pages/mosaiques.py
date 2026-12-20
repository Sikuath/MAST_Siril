import html
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import psutil
import streamlit as st
from astropy.io import fits

from core.siril import get_data_directory, get_mosaic_temp_directory


TELESCOPE_DIR = Path(__file__).resolve().parents[2] / "telescope"
MOSAIC_SCRIPTS = {
    "JWST": TELESCOPE_DIR / "JWST" / "JWST_Mosaic.py",
    "HST": TELESCOPE_DIR / "HST" / "HST_Mosaic.py",
    "ROMAN": TELESCOPE_DIR / "ROMAN" / "ROMAN_Mosaic.py",
}
OUTPUT_DIRS = {
    "JWST": "MOSAICS_JWST",
    "HST": "MOSAICS_HST",
    "ROMAN": "MOSAICS_ROMAN",
}
HST_SUFFIXES = ("_drc.fits", "_drz.fits", "_flc.fits", "_flt.fits")
ROMAN_SUFFIXES = ("_cal.fits", "_coadd.fits")


def is_roman_image(path):
    if not path.name.lower().endswith(ROMAN_SUFFIXES):
        return False
    try:
        header = fits.getheader(path)
    except (OSError, ValueError):
        return False
    return (
        header.get("ROMCONV") is True
        and str(header.get("TELESCOP") or "").strip().upper() == "ROMAN"
    )


def detect_telescopes(source):
    def report_error(error):
        raise error

    detected = set()
    for folder, _, files in os.walk(source, onerror=report_error):
        for name in files:
            path = Path(folder) / name
            if not path.is_file():
                continue
            name = name.lower()
            if name.endswith("_i2d.fits"):
                detected.add("JWST")
            elif name.endswith(HST_SUFFIXES) or name.endswith(
                tuple(f"{suffix}.gz" for suffix in HST_SUFFIXES)
            ):
                detected.add("HST")
            elif name.endswith(ROMAN_SUFFIXES) and is_roman_image(path):
                detected.add("ROMAN")
    return [telescope for telescope in MOSAIC_SCRIPTS if telescope in detected]


def run_mosaic(
    source, telescope, output_folder=None, on_line=None, on_progress=None,
    on_cpu_usage=None, on_cpu_error=None,
):
    command = [sys.executable, "-u", str(MOSAIC_SCRIPTS[telescope]), str(source)]
    if output_folder:
        command.extend(["--output", str(Path(output_folder).expanduser().resolve())])
    command.extend(["--temp-dir", get_mosaic_temp_directory()])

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

        def display_output(output_line):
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

        if on_cpu_usage is None:
            for output_line in process.stdout:
                display_output(output_line)
            return process.wait()

        try:
            monitored_process = psutil.Process(process.pid)
            monitored_process.cpu_percent(interval=None)
        except psutil.Error as exc:
            monitored_process = None
            if on_cpu_error:
                on_cpu_error(f"Mesure CPU indisponible : {exc}")

        lines = queue.Queue()

        def read_output():
            try:
                for output_line in process.stdout:
                    lines.put(("line", output_line))
            except (OSError, UnicodeError) as exc:
                lines.put(("error", exc))
            finally:
                lines.put(("end", None))

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        next_sample = time.monotonic() + 1
        while True:
            timeout = max(0, next_sample - time.monotonic())
            try:
                kind, value = lines.get(timeout=timeout)
            except queue.Empty:
                kind, value = None, None
            if kind == "end":
                break
            if kind == "error":
                raise value
            if kind == "line":
                display_output(value)
            if time.monotonic() >= next_sample:
                if monitored_process is not None:
                    try:
                        on_cpu_usage(monitored_process.cpu_percent(interval=None))
                    except psutil.Error as exc:
                        monitored_process = None
                        if on_cpu_error:
                            on_cpu_error(f"Mesure CPU indisponible : {exc}")
                next_sample = time.monotonic() + 1
        reader.join()
        return process.wait()


def render():
    st.title("🧩 Mosaïques")
    st.markdown(
        "Assemblez les images JWST, HST et Roman téléchargées depuis MAST. "
        "Le traitement adapté est choisi selon les fichiers détectés. "
        "Si plusieurs télescopes sont présents, choisissez celui à traiter."
    )
    try:
        default_directory = get_data_directory()
    except RuntimeError as exc:
        st.error(f"Configuration du dossier de données invalide : {exc}")
        return

    source_folder = st.text_input(
        "Dossier contenant les images",
        value=st.session_state.get("download_root", default_directory),
        help=(
            "Recherche récursive des fichiers JWST *_i2d.fits, HST "
            "*_drc/_drz/_flc/_flt.fits (éventuellement compressés en .gz) "
            "et Roman *_cal.fits/*_coadd.fits convertis par MAST_Siril."
        ),
    )
    output_folder = st.text_input(
        "Dossier de sortie (facultatif)",
        help=(
            "Par défaut, les mosaïques sont enregistrées dans MOSAICS_JWST (JWST) "
            "et MOSAICS_HST (HST). Sinon, elles sont enregistrées directement "
            "dans le dossier choisi."
        ),
    )

    pending_source = st.session_state.get("mosaic_detection_source")
    if pending_source is not None and pending_source != source_folder:
        st.session_state.pop("mosaic_detection_source")
        pending_source = None

    telescope = None
    if st.button("🧩 Créer les mosaïques", type="primary"):
        st.session_state.pop("mosaic_detection_source", None)
        st.session_state.pop("mosaic_telescope_choice", None)
        pending_source = None
        try:
            source = Path(source_folder).expanduser().resolve()
            if not source.is_dir():
                raise ValueError(f"Le dossier source n’existe pas : {source}")
            telescopes = detect_telescopes(source)
            if not telescopes:
                raise ValueError(
                    "Aucune image JWST, HST ou Roman compatible trouvée dans ce dossier."
                )
        except (OSError, ValueError, RuntimeError) as exc:
            st.error(f"Impossible de lancer la création des mosaïques : {exc}")
            return
        if len(telescopes) == 1:
            telescope = telescopes[0]
        else:
            pending_source = source_folder
            st.session_state["mosaic_detection_source"] = source_folder

    if pending_source is not None:
        choice = st.radio(
            "Plusieurs télescopes détectés : lequel traiter ?",
            list(MOSAIC_SCRIPTS),
            index=None,
            key="mosaic_telescope_choice",
        )
        if st.button("Lancer le traitement sélectionné"):
            if choice is None:
                st.warning("Choisissez un télescope à traiter.")
                return
            try:
                source = Path(source_folder).expanduser().resolve()
                if not source.is_dir():
                    raise ValueError(f"Le dossier source n’existe pas : {source}")
                if choice not in detect_telescopes(source):
                    raise ValueError(
                        f"Aucune image {choice} compatible trouvée dans ce dossier."
                    )
            except (OSError, ValueError, RuntimeError) as exc:
                st.error(f"Impossible de lancer la création des mosaïques : {exc}")
                return
            telescope = choice
            st.session_state.pop("mosaic_detection_source", None)

    if telescope is not None:
        progress_bar = st.progress(0, text="Préparation du traitement…")
        cpu_chart = st.empty()
        terminal = st.empty()
        terminal_lines = []
        cpu_samples = deque(maxlen=30)

        def display_cpu(usage=None, finished=False):
            if usage is not None:
                cpu_samples.append(usage)
            status = "Terminé" if finished else "En cours"
            if cpu_samples:
                scale = max(100.0, max(cpu_samples))
                bars = "".join(
                    f'<span style="height:{max(2, value / scale * 100):.1f}%"></span>'
                    for value in cpu_samples
                )
                value = f"{cpu_samples[-1]:.1f} %"
            else:
                bars = ""
                value = "Aucune mesure disponible" if finished else "En attente de mesure"
            cpu_chart.markdown(
                '<div class="mosaic-cpu-monitor">'
                '<div class="mosaic-cpu-heading">'
                f'<strong>Activité CPU — {telescope}</strong><span>{status}</span></div>'
                f'<div class="mosaic-cpu-value">{value}</div>'
                f'<div class="mosaic-cpu-chart" aria-hidden="true">{bars}</div>'
                '<div class="mosaic-cpu-caption">'
                f"Processus {telescope} · 100 % = un cœur logique · mesure chaque seconde"
                "</div></div>",
                unsafe_allow_html=True,
            )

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

        try:
            output = Path(output_folder).expanduser().resolve() if output_folder else None
        except (OSError, ValueError, RuntimeError) as exc:
            st.error(f"Impossible de lancer la création des mosaïques : {exc}")
            return

        display_line(f"\n--- Traitement {telescope} ---")
        progress_bar.progress(0, text=f"Préparation du traitement {telescope}…")
        display_cpu()

        def update_progress(phase, completed, total):
            if total <= 0 or not 0 <= completed <= total:
                display_line(f"Progression {telescope} invalide : {completed}/{total}.")
                return
            if phase == "SCAN":
                percent = int(60 * completed / total)
                label = f"Analyse des fichiers FITS {telescope} : {completed}/{total}"
            else:
                percent = 60 + int(35 * completed / total)
                label = f"Création des mosaïques {telescope} : {completed}/{total}"
            progress_bar.progress(percent, text=label)

        try:
            return_code = run_mosaic(
                source,
                telescope,
                output,
                on_line=display_line,
                on_progress=update_progress,
                on_cpu_usage=display_cpu,
                on_cpu_error=st.warning,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            display_cpu(finished=True)
            st.error(f"Impossible de lancer le traitement {telescope} : {exc}")
            return
        display_cpu(finished=True)
        if return_code:
            st.error(
                f"Le traitement des mosaïques {telescope} a échoué "
                f"(code de sortie {return_code}). Consultez le terminal ci-dessus."
            )

        mosaic_output = output or source / OUTPUT_DIRS[telescope]
        if mosaic_output.is_dir():
            st.session_state["mosaic_output_dir"] = str(mosaic_output)
        if not return_code:
            progress_bar.progress(100, text="Traitement terminé")
            st.success("Traitement des mosaïques terminé.")


render()
