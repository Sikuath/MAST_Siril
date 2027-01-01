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

from core.gpu_monitor import GPUUtilizationError, NvidiaGPUMonitor
from core.diagnostics import WorkflowLog
from core.siril import get_data_directory, get_mosaic_temp_directory
from ui.download_resume import load_pending_download, pending_download_matches_source
from ui.workflow_log import show_workflow_log, start_workflow_log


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
    on_cpu_usage=None, on_cpu_error=None, roman_reduction=2, roman_compress=False,
    on_gpu_usage=None, on_gpu_error=None, on_tick=None, on_raw_line=None,
):
    command = [sys.executable, "-u", str(MOSAIC_SCRIPTS[telescope]), str(source)]
    if output_folder:
        command.extend(["--output", str(Path(output_folder).expanduser().resolve())])
    command.extend(["--temp-dir", get_mosaic_temp_directory()])
    if telescope == "ROMAN":
        command.extend(["--reduction", str(roman_reduction)])
        if roman_compress:
            command.append("--gzip2")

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
        gpu_monitor = None

        def gpu_error(exc):
            if on_gpu_error:
                on_gpu_error(f"Mesure GPU indisponible : {exc}")

        def close_gpu():
            nonlocal gpu_monitor
            if gpu_monitor is not None:
                try:
                    gpu_monitor.close()
                except GPUUtilizationError as exc:
                    gpu_error(exc)
                gpu_monitor = None

        def sample_gpu():
            if gpu_monitor is not None:
                try:
                    on_gpu_usage(gpu_monitor.utilization(), gpu_monitor.name)
                except GPUUtilizationError as exc:
                    gpu_error(exc)
                    close_gpu()

        def display_output(output_line):
            nonlocal gpu_monitor
            line = output_line.rstrip("\r\n")
            if on_raw_line:
                on_raw_line(line)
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
            elif line.startswith("MOSAIC_GPU_DEVICE:"):
                device = line.removeprefix("MOSAIC_GPU_DEVICE:")
                if on_gpu_usage is not None:
                    try:
                        if device != "CPU" and not device.startswith("GPU:"):
                            raise GPUUtilizationError("identifiant du GPU invalide")
                        gpu_monitor = NvidiaGPUMonitor(
                            None if device == "CPU" else device.removeprefix("GPU:")
                        )
                    except GPUUtilizationError as exc:
                        gpu_error(exc)
                    else:
                        sample_gpu()
            elif on_line:
                on_line(line)

        if on_cpu_usage is None and on_gpu_usage is None and on_tick is None:
            for output_line in process.stdout:
                display_output(output_line)
            return process.wait()

        monitored_process = None
        if on_cpu_usage is not None:
            try:
                monitored_process = psutil.Process(process.pid)
                monitored_process.cpu_percent(interval=None)
            except psutil.Error as exc:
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
        try:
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
                    sample_gpu()
                    if on_tick:
                        on_tick()
                    next_sample = time.monotonic() + 1
            reader.join()
            return process.wait()
        finally:
            close_gpu()


def configure_roman_mosaic():
    st.subheader("Optimisation Roman")
    roman_reduction = st.selectbox(
        "Réduction de résolution",
        (1, 1.5, 2, 3),
        index=2,
        key="mosaic_roman_reduction",
        format_func=lambda value: {
            1: "Native (100 %)", 1.5: "Haute qualité (1,5×, 66,7 %)",
            2: "Équilibré (2×, 50 %)", 3: "Léger (3×, 33,3 %)",
        }[value],
    )
    st.checkbox(
        "Compression FITS GZIP2 sans perte", value=False, key="mosaic_roman_compress"
    )
    st.caption(
        "Détecteurs regroupés par filtre, interpolation pondérée et WCS propre à chaque groupe. "
        "La compression réduit le disque, pas nécessairement la RAM. "
        f"Pixels et taille non compressée estimés : {100 / roman_reduction**2:.1f} % "
        "de la grille native ; dimensions et empreintes peuvent modifier cette estimation."
    )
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

    if not st.session_state.get("workflow_log"):
        try:
            log_directory = Path(default_directory).expanduser() / "logs"
            logs = sorted(log_directory.glob("recherche_*.log"), reverse=True)
        except OSError as exc:
            st.error(f"Impossible de consulter les journaux : {exc}")
            return
        if logs:
            selected_log = st.selectbox(
                "Journal d'une recherche précédente (facultatif)",
                logs,
                index=None,
                format_func=lambda path: path.name,
                help="Choisissez le journal correspondant aux images pour y ajouter la mosaïque.",
            )
            if selected_log:
                st.session_state["workflow_log"] = WorkflowLog(selected_log)
    show_workflow_log()

    source_folder = st.text_input(
        "Dossier contenant les images",
        value=st.session_state.get("download_root", default_directory),
        help=(
            "Recherche récursive des fichiers JWST *_i2d.fits, HST "
            "*_drc/_drz/_flc/_flt.fits (éventuellement compressés en .gz) "
            "et Roman *_cal.fits/*_coadd.fits convertis par MAST_Siril."
        ),
    )
    pending_download = load_pending_download()
    active_download = st.session_state.get("download_job")
    if active_download:
        active_state = active_download.snapshot()["status"]
        if active_state in ("running", "paused", "error"):
            pending_download = {
                "root": active_download.root,
                "target": active_download.target,
            }
    incomplete_download = pending_download_matches_source(
        source_folder, pending_download
    )
    allow_incomplete = False
    if incomplete_download:
        st.warning(
            "Des téléchargements pour ce dossier sont en cours ou en échec. "
            "Reprenez-les depuis Recherche MAST avant de créer la mosaïque."
        )
        allow_incomplete = st.checkbox(
            "Créer quand même une mosaïque avec les images disponibles",
            key="allow_mosaic_with_incomplete_download",
        )
    else:
        st.session_state.pop("allow_mosaic_with_incomplete_download", None)
    output_folder = st.text_input(
        "Dossier de sortie (facultatif)",
        help=(
            "Par défaut, les mosaïques sont enregistrées dans MOSAICS_JWST (JWST) "
            "MOSAICS_HST (HST) et MOSAICS_ROMAN (Roman). Sinon, elles sont enregistrées directement "
            "dans le dossier choisi."
        ),
    )
    pending_source = st.session_state.get("mosaic_detection_source")
    if pending_source is not None and pending_source != source_folder:
        st.session_state.pop("mosaic_detection_source")
        st.session_state.pop("mosaic_single_roman", None)
        pending_source = None

    telescope = None
    if st.button(
        "🧩 Créer les mosaïques",
        type="primary",
        disabled=incomplete_download and not allow_incomplete,
    ):
        log = st.session_state.get("workflow_log")
        if log is None:
            try:
                log = start_workflow_log(default_directory)
            except OSError as exc:
                st.error(f"Impossible de créer le journal de diagnostic : {exc}")
                return
            show_workflow_log()
        log.write("MOSAÏQUE", f"Demande : source={source_folder}, sortie={output_folder or 'par défaut'}")
        st.session_state.pop("mosaic_detection_source", None)
        st.session_state.pop("mosaic_single_roman", None)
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
            log.write("MOSAÏQUE", f"Démarrage impossible : {exc}", "ERROR")
            st.error(f"Impossible de lancer la création des mosaïques : {exc}")
            return
        if len(telescopes) == 1 and telescopes[0] != "ROMAN":
            telescope = telescopes[0]
        else:
            pending_source = source_folder
            st.session_state["mosaic_detection_source"] = source_folder
            st.session_state["mosaic_single_roman"] = len(telescopes) == 1

    if pending_source is not None:
        if st.session_state.get("mosaic_single_roman"):
            st.write("Télescope détecté : Roman")
            choice = "ROMAN"
        else:
            choice = st.radio(
                "Plusieurs télescopes détectés : lequel traiter ?",
                list(MOSAIC_SCRIPTS),
                index=None,
                key="mosaic_telescope_choice",
            )
        if choice == "ROMAN":
            configure_roman_mosaic()
        if st.button(
            "Lancer le traitement sélectionné",
            disabled=incomplete_download and not allow_incomplete,
        ):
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
                st.session_state["workflow_log"].write(
                    "MOSAÏQUE", f"Démarrage impossible : {exc}", "ERROR"
                )
                st.error(f"Impossible de lancer la création des mosaïques : {exc}")
                return
            telescope = choice
            st.session_state.pop("mosaic_detection_source", None)
            st.session_state.pop("mosaic_single_roman", None)

    if telescope is not None:
        log = st.session_state["workflow_log"]
        log.write(
            "MOSAÏQUE",
            f"Traitement : télescope={telescope}, source={source_folder}, "
            f"sortie={output_folder or 'par défaut'}, "
            f"réduction Roman={st.session_state.get('mosaic_roman_reduction', 2)}, "
            f"compression Roman={st.session_state.get('mosaic_roman_compress', False)}",
        )
        progress_bar = st.progress(0, text="Préparation du traitement…")
        monitor_gpu = telescope in ("JWST", "HST", "ROMAN")
        if monitor_gpu:
            timer = st.empty()
            cpu_column, gpu_column = st.columns(2)
            cpu_chart = cpu_column.empty()
            gpu_chart = gpu_column.empty()
        else:
            cpu_chart = st.empty()
        terminal = st.empty()
        terminal_lines = []
        log_error_reported = False
        cpu_samples = deque(maxlen=30)
        gpu_samples = deque(maxlen=30)
        gpu_name = None
        gpu_unavailable = False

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

        def display_gpu(usage=None, name=None, finished=False):
            nonlocal gpu_name
            if usage is not None:
                gpu_samples.append(usage)
                gpu_name = name
            status = "Indisponible" if gpu_unavailable else ("Terminé" if finished else "En cours")
            if gpu_samples:
                bars = "".join(
                    f'<span style="height:{max(2, value):.1f}%"></span>'
                    for value in gpu_samples
                )
                value = f"{gpu_samples[-1]:.1f} %"
            else:
                bars = ""
                value = "Aucune mesure disponible" if finished or gpu_unavailable else "En attente de mesure"
            name_text = html.escape(gpu_name) if gpu_name else "GPU NVIDIA"
            gpu_chart.markdown(
                '<div class="mosaic-cpu-monitor mosaic-gpu-monitor">'
                '<div class="mosaic-cpu-heading">'
                f'<strong>Activité GPU — {telescope}</strong><span>{status}</span></div>'
                f'<div class="mosaic-cpu-value">{value}</div>'
                f'<div class="mosaic-cpu-chart mosaic-gpu-chart" aria-hidden="true">{bars}</div>'
                '<div class="mosaic-cpu-caption">'
                f"{name_text} · utilisation globale, tous processus · mesure chaque seconde"
                "</div></div>",
                unsafe_allow_html=True,
            )

        def display_gpu_error(message):
            nonlocal gpu_unavailable
            gpu_unavailable = True
            log.write("MOSAÏQUE", message, "WARNING")
            st.warning(message)
            display_gpu()

        def display_cpu_error(message):
            log.write("MOSAÏQUE", message, "WARNING")
            st.warning(message)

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

        def record_output(line):
            nonlocal log_error_reported
            log.write("MOSAÏQUE", line)
            if log.error and not log_error_reported:
                st.error(f"Impossible d'écrire le journal de diagnostic : {log.error}")
                log_error_reported = True

        try:
            output = Path(output_folder).expanduser().resolve() if output_folder else None
        except (OSError, ValueError, RuntimeError) as exc:
            log.write("MOSAÏQUE", f"Sortie invalide : {exc}", "ERROR")
            st.error(f"Impossible de lancer la création des mosaïques : {exc}")
            return

        display_line(f"\n--- Traitement {telescope} ---")
        progress_bar.progress(0, text=f"Préparation du traitement {telescope}…")
        display_cpu()
        started = time.monotonic()
        if monitor_gpu:
            display_gpu()

            def display_timer(finished=False):
                centiseconds = round((time.monotonic() - started) * 100)
                hours, remainder = divmod(centiseconds, 360000)
                minutes, remainder = divmod(remainder, 6000)
                seconds, fraction = divmod(remainder, 100)
                label = "Temps total" if finished else "Temps écoulé"
                timer.markdown(
                    f"⏱️ {label} : **{hours:02d}:{minutes:02d}:{seconds:02d}.{fraction:02d}**"
                )

            display_timer()

        def update_progress(phase, completed, total):
            log.write("MOSAÏQUE", f"Progression {phase} : {completed}/{total}")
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
                on_cpu_error=display_cpu_error,
                on_gpu_usage=display_gpu if monitor_gpu else None,
                on_gpu_error=display_gpu_error if monitor_gpu else None,
                on_tick=display_timer if monitor_gpu else None,
                on_raw_line=record_output,
                roman_reduction=st.session_state.get("mosaic_roman_reduction", 2),
                roman_compress=st.session_state.get("mosaic_roman_compress", False),
            )
        except (OSError, ValueError, RuntimeError) as exc:
            log.write("MOSAÏQUE", f"Traitement impossible : {exc}", "ERROR")
            display_cpu(finished=True)
            if monitor_gpu:
                display_gpu(finished=True)
            if log.error:
                st.error(f"Impossible d'écrire le journal de diagnostic : {log.error}")
            st.error(f"Impossible de lancer le traitement {telescope} : {exc}")
            return
        finally:
            if monitor_gpu:
                display_timer(finished=True)
        display_cpu(finished=True)
        if monitor_gpu:
            display_gpu(finished=True)
        log.write("MOSAÏQUE", f"Fin du traitement : code de sortie {return_code}")
        if log.error:
            st.error(f"Impossible d'écrire le journal de diagnostic : {log.error}")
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
