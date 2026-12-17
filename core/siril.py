import json
import shutil
import subprocess
import threading
from pathlib import Path

import streamlit as st

APP_VERSION = "0.3"
MAX_SCRIPT_SIZE = 1024 * 1024
CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"
_JOBS = {}
_JOBS_LOCK = threading.Lock()


def _configured_command():
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Configuration Siril illisible ({CONFIG_PATH}) : {exc}") from exc

    executable = config.get("siril_path")
    args = config.get("siril_args", [])
    if not executable or not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        raise RuntimeError("config.json doit définir siril_path et une liste siril_args.")

    return [str(executable), *args]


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
