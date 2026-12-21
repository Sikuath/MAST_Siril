import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
from pathlib import Path

import streamlit as st

from core.mast import DEFAULT_DOWNLOAD_DIR

APP_VERSION = "0.3"
MAX_SCRIPT_SIZE = 1024 * 1024
CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"
DEFAULT_MOSAIC_TEMP_DIRECTORY = "~/.cache/MAST_Siril/mosaics"
_JOBS = {}
_JOBS_LOCK = threading.Lock()
_CONFIG_LOCK = threading.RLock()


def _read_config():
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Configuration illisible ({CONFIG_PATH}) : {exc}") from exc

    if not isinstance(config, dict):
        raise RuntimeError("config.json doit contenir un objet JSON.")
    return config


def load_siril_settings():
    config = _read_config()
    executable = config.get("siril_path")
    args = config.get("siril_args", [])
    if (
        not isinstance(executable, str) or not executable.strip()
        or not isinstance(args, list) or not all(isinstance(arg, str) for arg in args)
    ):
        raise RuntimeError("config.json doit définir siril_path et une liste siril_args.")
    return config


def get_data_directory():
    config = _read_config()
    directory = config.get("data_directory", DEFAULT_DOWNLOAD_DIR)
    if not isinstance(directory, str) or not directory.strip():
        raise RuntimeError("config.json doit définir un dossier de données non vide.")
    return str(Path(directory.strip()).expanduser())


def get_mosaic_temp_directory():
    config = _read_config()
    directory = config.get("mosaic_temp_directory", DEFAULT_MOSAIC_TEMP_DIRECTORY)
    if not isinstance(directory, str) or not directory.strip():
        raise RuntimeError("config.json doit définir un dossier temporaire de mosaïques non vide.")
    return str(Path(directory.strip()).expanduser().resolve())


def get_mosaic_compute_mode():
    mode = _read_config().get("mosaic_compute_mode", "cpu")
    if mode not in ("cpu", "gpu"):
        raise RuntimeError("config.json doit définir un mode de calcul « cpu » ou « gpu ».")
    return mode


def _write_config(config):
    temporary_path = None
    try:
        mode = stat.S_IMODE(CONFIG_PATH.stat().st_mode)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=CONFIG_PATH.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            os.chmod(temporary_path, mode)
            json.dump(config, file, ensure_ascii=False, indent=4, allow_nan=False)
            file.write("\n")
        os.replace(temporary_path, CONFIG_PATH)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def save_siril_settings(
    executable, args, data_directory=None, mosaic_temp_directory=None, mosaic_compute_mode=None,
):
    if (
        not isinstance(executable, str) or not executable.strip()
        or not isinstance(args, list) or not all(isinstance(arg, str) for arg in args)
    ):
        raise ValueError("Indiquez un exécutable et une liste d'arguments textuels.")
    if data_directory is not None and (
        not isinstance(data_directory, str) or not data_directory.strip()
    ):
        raise ValueError("Indiquez un dossier de données non vide.")
    if mosaic_temp_directory is not None:
        if not isinstance(mosaic_temp_directory, str) or not mosaic_temp_directory.strip():
            raise ValueError("Indiquez un dossier temporaire de mosaïques non vide.")
        path = Path(mosaic_temp_directory.strip()).expanduser()
        if path.exists() and not path.is_dir():
            raise ValueError(f"Le dossier temporaire de mosaïques n'est pas un dossier : {path}")
    if mosaic_compute_mode is not None and mosaic_compute_mode not in ("cpu", "gpu"):
        raise ValueError("Le mode de calcul doit être « cpu » ou « gpu ».")
    with _CONFIG_LOCK:
        config = load_siril_settings()
        config["siril_path"] = executable.strip()
        config["siril_args"] = args
        if data_directory is not None:
            config["data_directory"] = data_directory.strip()
        if mosaic_temp_directory is not None:
            config["mosaic_temp_directory"] = mosaic_temp_directory.strip()
        if mosaic_compute_mode is not None:
            config["mosaic_compute_mode"] = mosaic_compute_mode
        _write_config(config)


def _configured_command():
    config = load_siril_settings()
    return [config["siril_path"], *config.get("siril_args", [])]


def load_siril_config():
    command = _configured_command()
    if Path(command[0]).name == "flatpak":
        command = [
            command[0],
            *[
                "--command=siril-cli" if arg == "--command=siril" else arg
                for arg in command[1:]
            ],
        ]
        if not any(arg.startswith("--command=") for arg in command[1:]):
            command[1:1] = ["--command=siril-cli"]
    return command


def load_siril_gui_config():
    command = _configured_command()
    executable = Path(command[0])
    if executable.name == "flatpak":
        command[1:] = [
            "--command=siril" if arg == "--command=siril-cli" else arg
            for arg in command[1:]
        ]
    elif executable.name in ("siril-cli", "siril-cli.exe"):
        command[0] = str(executable.with_name(executable.name.replace("siril-cli", "siril")))
    return command


def launch_siril_gui():
    command = load_siril_gui_config()
    if not Path(command[0]).is_file() and shutil.which(command[0]) is None:
        raise RuntimeError(f"Exécutable introuvable : {command[0]}")
    try:
        process = subprocess.Popen(command, start_new_session=True)
        try:
            return_code = process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            return
    except OSError as exc:
        raise RuntimeError(f"Impossible de démarrer Siril : {exc}") from exc
    if return_code:
        raise RuntimeError(
            f"Siril s'est arrêté avec le code {return_code}. Consultez la sortie de l'application."
        )


def check_siril():
    command = load_siril_config()
    executable = command[0]
    if not Path(executable).is_file() and shutil.which(executable) is None:
        raise RuntimeError(f"Exécutable introuvable : {executable}")
    try:
        result = subprocess.run(
            [*command, "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Impossible de vérifier Siril : {exc}") from exc
    output = (result.stdout + result.stderr).strip()
    if result.returncode:
        raise RuntimeError(output or f"Siril a retourné le code {result.returncode}.")
    return output or "Siril CLI détecté"


def run_siril_job(job_id, command):
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        with _JOBS_LOCK:
            _JOBS[job_id]["pid"] = process.pid
        for line in process.stdout:
            with _JOBS_LOCK:
                _JOBS[job_id]["lines"].append(line.rstrip())
                _JOBS[job_id]["lines"] = _JOBS[job_id]["lines"][-1000:]
        return_code = process.wait()
        with _JOBS_LOCK:
            _JOBS[job_id]["return_code"] = return_code
            _JOBS[job_id]["status"] = "terminé" if return_code == 0 else "échec"
    except Exception as exc:
        with _JOBS_LOCK:
            _JOBS[job_id]["status"] = "échec"
            _JOBS[job_id]["lines"].append(f"Erreur de lancement : {exc}")


@st.fragment(run_every="2s")
def render_siril_job(job_id):
    with _JOBS_LOCK:
        job = dict(_JOBS.get(job_id, {}))
        lines = list(job.get("lines", []))
    if not job:
        return
    if job["status"] == "en cours":
        st.info(f"Siril travaille en arrière-plan (PID {job.get('pid', 'démarrage')}).")
    elif job["status"] == "terminé":
        st.success("Script Siril terminé avec succès.")
    else:
        st.error(f"Le script Siril a échoué (code {job.get('return_code', 'inconnu')}).")
    st.code("\n".join(lines[-80:]) or "En attente de la sortie de Siril…", language="text")
