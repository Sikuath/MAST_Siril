import shutil
import subprocess
import threading
import uuid
from pathlib import Path

import streamlit as st

from core.mast import DEFAULT_DOWNLOAD_DIR
from core.siril import (
    MAX_SCRIPT_SIZE,
    _JOBS_LOCK,
    check_siril,
    load_siril_config,
    render_siril_job,
    run_siril_job,
)


def render():
    st.title("🔭 MAST Siril Explorer")
    st.caption("Version 0.3 — exploration MAST et traitement Siril")
    st.markdown(
        "Recherchez des observations spatiales, choisissez les produits FITS, "
        "téléchargez-les et lancez vos scripts Siril 1.4.5 en mode console."
    )

    st.subheader("Lancer un script Siril en arrière-plan")
    st.markdown(
        "Importez un script `.ssf` Siril adapté à vos données. Le script s’exécute "
        "avec `siril-cli` (sans ouvrir l’interface graphique) et sa sortie apparaît ci-dessous. "
        "Les données MAST sont souvent déjà calibrées : vérifiez le contenu du script avant "
        "d’appliquer un prétraitement."
    )
    try:
        version = check_siril()
        st.success(f"Siril disponible : {version}")
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        st.error(f"Siril n’est pas prêt : {exc}")

    script_file = st.file_uploader(
        "Script Siril (.ssf)",
        type=["ssf"],
        max_upload_size=1,
        help="Taille maximale : 1 Mo.",
    )
    workdir_default = str(
        Path(st.session_state.get("download_root", DEFAULT_DOWNLOAD_DIR)).expanduser()
    )
    workdir = Path(st.text_input("Dossier de travail Siril", value=workdir_default)).expanduser()
    run_button = st.button("▶️ Exécuter le script Siril", type="primary")
    if run_button:
        if not script_file:
            st.warning("Sélectionnez un fichier `.ssf`.")
        elif script_file.size > MAX_SCRIPT_SIZE:
            st.error("Le script dépasse la taille maximale autorisée (1 Mo).")
        elif not workdir.is_dir():
            st.error(f"Le dossier de travail n’existe pas : {workdir}")
        else:
            try:
                command = load_siril_config()
                if not Path(command[0]).is_file() and shutil.which(command[0]) is None:
                    raise RuntimeError(f"Exécutable introuvable : {command[0]}")
                script_dir = workdir / ".siril_scripts"
                script_dir.mkdir(parents=True, exist_ok=True)
                script_path = script_dir / f"mast_siril_{uuid.uuid4().hex[:8]}.ssf"
                script_path.write_bytes(script_file.getvalue())
                job_id = uuid.uuid4().hex
                run_command = [*command, "-d", str(workdir), "-s", str(script_path)]
                with _JOBS_LOCK:
                    _JOBS[job_id] = {
                        "status": "en cours",
                        "lines": [f"Commande : {' '.join(run_command)}"],
                        "return_code": None,
                    }
                threading.Thread(
                    target=run_siril_job,
                    args=(job_id, run_command),
                    daemon=True,
                ).start()
                st.session_state["active_siril_job"] = job_id
            except (OSError, RuntimeError) as exc:
                st.error(f"Impossible de lancer Siril : {exc}")

    job_id = st.session_state.get("active_siril_job")
    if job_id:
        render_siril_job(job_id)


render()
