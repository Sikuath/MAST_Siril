from collections import Counter
from datetime import datetime, timedelta
import html
from pathlib import Path
import shutil
import subprocess
import threading

import altair as alt
import pandas as pd
import streamlit as st

from ui.coverage import render_observation_coverage
from core.downloads import (
    MAX_PARALLEL_DOWNLOADS,
    PENDING_DOWNLOAD_FILE,
    DownloadJob,
    discard_pending_download,
    load_pending_download,
)
from core.mast import (
    MISSIONS,
    MastRequestCancellation,
    MastRequestCancelled,
    fetch_preview_image,
    get_obsid,
    get_products,
    is_preview_product,
    is_science_image_observation,
    mission_matches,
    observation_instrument_score,
    observation_preview_url,
    prepare_science_image_product,
    product_quality_score,
    product_size,
    product_preference_score,
    preview_product_priority,
    product_preview_url,
    resolve_target,
    resize_preview_image,
    search_observations,
)
from core.product_selection import select_jwst_products
from core.siril import get_data_directory
from telescope.JWST.download_JWST import exposure_identifiers


@st.cache_data(ttl=3600, show_spinner=False)
def cached_preview_image(preview_url):
    return resize_preview_image(fetch_preview_image(preview_url))


def save_observation_selections(generation):
    if generation != st.session_state.get("observation_editor_generation", 0):
        return
    editor_key = f"observation_editor_{generation}"
    editor_state = st.session_state.get(editor_key)
    if editor_state is None:
        st.session_state["observation_editor_error"] = (
            "La sélection n'a pas pu être enregistrée. Veuillez réessayer."
        )
        return
    edited_rows = editor_state.get("edited_rows", {})
    selected_ids = set(st.session_state.get("selected_observation_ids", []))
    preview_index = st.session_state.get("preview_observation_index", 0)
    observations = st.session_state["observations"]

    for row_index, changes in edited_rows.items():
        index = int(row_index)
        observation_id = str(get_obsid(observations[index]))
        download_value = changes.get(
            "Télécharger",
            changes.get("0", changes.get(0)),
        )
        preview_value = changes.get(
            "Prévisualiser",
            changes.get("1", changes.get(1)),
        )
        if download_value is not None:
            if download_value:
                selected_ids.add(observation_id)
            else:
                selected_ids.discard(observation_id)
        if preview_value:
            preview_index = index

    st.session_state["selected_observation_ids"] = [
        str(get_obsid(obs))
        for obs in observations
        if str(get_obsid(obs)) in selected_ids
    ]
    st.session_state["preview_observation_index"] = preview_index
    st.session_state["observation_editor_generation"] = generation + 1


def run_mast_search(job):
    cancellation = job["cancellation"]
    try:
        target_value = job["target"].strip()
        if not target_value:
            raise ValueError("Saisissez un nom de cible ou des coordonnées.")
        if "," in target_value:
            parts = target_value.split(",")
            if len(parts) != 2:
                raise ValueError("Coordonnées attendues sous la forme RA, DEC.")
            ra, dec = (float(part.strip()) for part in parts)
            if not 0 <= ra < 360 or not -90 <= dec <= 90:
                raise ValueError("RA doit être entre 0 et 360° et DEC entre -90 et 90°.")
            canonical = target_value
        else:
            ra, dec, canonical = resolve_target(
                target_value,
                cancellation=cancellation,
            )
        observations = search_observations(
            ra,
            dec,
            job["radius"],
            cancellation=cancellation,
        )
        cancellation.check()
        observations = [
            obs for obs in observations
            if mission_matches(obs, job["mission"])
            and is_science_image_observation(obs)
        ]
        observations.sort(key=observation_instrument_score, reverse=True)
        cancellation.check()
        job["result"] = {
            "canonical": canonical,
            "observations": observations,
        }
        job["status"] = "completed"
    except MastRequestCancelled:
        job["status"] = "cancelled"
    except (ValueError, RuntimeError) as exc:
        job["error"] = str(exc)
        job["status"] = "error"


@st.fragment(run_every="1s")
def render_mast_search_status():
    job = st.session_state.get("mast_search_job")
    if not job:
        return

    if job["status"] == "running":
        if job["cancellation"].cancelled:
            st.info("Annulation de la recherche MAST en cours…")
        else:
            st.info("Recherche de la cible et des observations MAST…")
            if st.button("⏹ Arrêter la recherche MAST", key="cancel_mast_search"):
                job["cancellation"].cancel()
                st.info("Annulation demandée à MAST…")
        return

    st.session_state.pop("mast_search_job", None)
    if job["status"] == "completed" and not job["cancellation"].cancelled:
        observations = job["result"]["observations"]
        st.session_state["observations"] = observations
        st.session_state["canonical"] = job["result"]["canonical"]
        st.session_state["target"] = job["target"]
        st.session_state["download_root"] = job["download_root"]
        st.session_state["products"] = []
        st.session_state["previews"] = []
        st.session_state["selected_observation_ids"] = []
        st.session_state["preview_observation_index"] = 0
    elif job["status"] == "cancelled" or job["cancellation"].cancelled:
        st.session_state["mast_search_notice"] = "Recherche MAST annulée."
    else:
        st.session_state["mast_search_error"] = job["error"]
    st.rerun()


def start_download(products, root, target, parallel=False):
    job = DownloadJob(
        products, root, target, state_file=PENDING_DOWNLOAD_FILE, parallel=parallel
    )
    st.session_state["download_job"] = job
    threading.Thread(target=job.run, daemon=True).start()
    return job


def render_pending_download():
    pending = load_pending_download()
    if not pending:
        return False
    label = "mis en pause" if pending.get("status") == "paused" else "interrompu"
    st.info(
        f"Un téléchargement de {len(pending['products'])} produit(s) pour "
        f"{pending['target']} a été {label}. Les fichiers déjà terminés seront "
        "conservés et les fichiers partiels repris."
    )
    resume_col, discard_col = st.columns(2)
    if resume_col.button("▶️ Reprendre le téléchargement", key="resume_pending"):
        start_download(
            pending["products"], pending["root"], pending["target"],
            parallel=pending.get("parallel") is True,
        )
        st.rerun(scope="fragment")
    if discard_col.button("🗑 Abandonner", key="discard_pending"):
        discard_pending_download(pending)
        st.rerun(scope="fragment")
    return True


@st.fragment(run_every="1s")
def render_download_controls(products, selected_indices, root, target):
    job = st.session_state.get("download_job")
    state = job.snapshot() if job else None
    running = bool(state and state["status"] == "running")

    if not running and render_pending_download():
        return

    parallel = False
    if products:
        parallel = st.checkbox(
            f"Téléchargement parallèle ({MAX_PARALLEL_DOWNLOADS} fichiers maximum)",
            key="parallel_download",
            disabled=running,
            help=f"Télécharge jusqu'à {MAX_PARALLEL_DOWNLOADS} fichiers simultanément ; le débit dépend de MAST et de votre connexion.",
        )
    if products and st.button(
        "⬇️ Télécharger la sélection", type="primary", disabled=running
    ):
        if not selected_indices:
            st.warning("Cochez au moins un produit.")
        else:
            job = start_download(
                [products[index] for index in selected_indices], root, target, parallel=parallel
            )
            state = job.snapshot()
            running = state["status"] == "running"

    if not job:
        return

    st.progress(state["progress"])
    if running:
        history = pd.DataFrame(
            [
                {"secondes": seconds, "debit": speed / 1_000_000}
                for seconds, speed in state["speed_history"]
            ]
        )
        st.caption(f"Débit réseau : {history['debit'].iloc[-1]:.2f} Mo/s")
        chart = (
            alt.Chart(history)
            .mark_area(
                line={"color": "#66c0f4", "strokeWidth": 2},
                color=alt.Gradient(
                    gradient="linear",
                    stops=[
                        alt.GradientStop(color="#66c0f4", offset=0),
                        alt.GradientStop(color="#17304a", offset=1),
                    ],
                    x1=1, x2=1, y1=1, y2=0,
                ),
                opacity=0.8,
            )
            .encode(
                x=alt.X(
                    "secondes:Q", title="Secondes", scale=alt.Scale(domain=[-60, 0])
                ),
                y=alt.Y("debit:Q", title="Mo/s", scale=alt.Scale(zero=True)),
            )
            .properties(height=130)
        )
        st.altair_chart(chart, width="stretch")
        if job.parallel:
            finished = state["downloaded"] + state["skipped"] + len(state["errors"])
            st.write(
                f"**Téléchargement parallèle :** {finished}/{state['total']} traité(s), "
                f"{len(state['active_files'])} en cours."
            )
        else:
            st.write(
                f"**Téléchargement {state['count']}/{state['total']} :** "
                f"{state['filename']}"
            )
        if state["active_files"]:
            terminal_text = "\n".join(state["active_files"])
            st.markdown(
                '<div class="mosaic-terminal"><pre>'
                f"{html.escape(terminal_text)}"
                "</pre></div>",
                unsafe_allow_html=True,
            )
        if job.cancellation.cancelled:
            st.info("Arrêt du téléchargement en cours…")
        else:
            pause_col, stop_col = st.columns(2)
            if pause_col.button("⏸ Mettre en pause", key="pause_download"):
                job.pause()
                st.info("Pause demandée ; la reprise restera possible après fermeture.")
            if stop_col.button("⏹ Arrêter le téléchargement", key="cancel_download"):
                job.cancel()
                st.info("Arrêt demandé ; les fichiers incomplets seront supprimés.")
        return

    if state["status"] == "paused":
        st.info(
            "Téléchargement en pause. Il pourra être repris ici, même après "
            "avoir fermé et rouvert l'application."
        )
        if st.button("▶️ Reprendre le téléchargement", key="resume_download"):
            start_download(job.products, job.root, job.target, parallel=job.parallel)
            st.rerun(scope="fragment")
        return

    if state["status"] == "cancelled":
        st.warning("Téléchargement arrêté. Les fichiers déjà terminés sont conservés.")
    elif state["status"] == "error" or state["errors"]:
        st.error("Téléchargements terminés avec des erreurs.")
    else:
        st.success("Tous les fichiers sélectionnés sont vérifiés.")
    st.write(f"{state['downloaded']} téléchargé(s), {state['skipped']} déjà présent(s).")
    st.code(str(job.root))
    for error in state["errors"]:
        st.error(error)


def render():
    st.title("🔭 MAST Siril Explorer")
    st.caption("Exploration MAST et traitement Siril")
    st.markdown(
        "Recherchez des observations spatiales, choisissez les produits FITS, "
        "téléchargez-les pour en faire des mosaïques et lancer Siril 1.4.5 pour les traiter."
    )
    try:
        default_directory = get_data_directory()
    except RuntimeError as exc:
        st.error(f"Configuration du dossier de données invalide : {exc}")
        return

    with st.form("search_form"):
        col1, col2 = st.columns([3, 1])
        target_input = col1.text_input(
            "Cible astronomique",
            value="M16",
            help="Nom MAST ou coordonnées en degrés sous la forme RA, DEC (ex. 274.7, -13.8).",
            width=360,
        )
        mission = col2.selectbox(
            "Mission",
            MISSIONS,
            help=(
                "La mission choisie filtre les observations. "
                "Ses types de produits prioritaires sont ensuite mis en avant."
            ),
        )
        col3, col4 = st.columns(2)
        radius = col3.number_input(
            "Rayon de recherche (degrés)",
            min_value=0.001,
            max_value=10.0,
            value=0.15,
            step=0.05,
            width=260,
        )
        download_root = col4.text_input(
            "Dossier de téléchargement",
            value=default_directory,
        )
        search_button = st.form_submit_button("🔍 Rechercher dans MAST", type="primary")

    if search_button:
        previous_job = st.session_state.get("mast_search_job")
        if previous_job:
            previous_job["cancellation"].cancel()
        st.session_state["observations"] = []
        st.session_state["products"] = []
        st.session_state["previews"] = []
        st.session_state.pop("products_selection_context", None)
        st.session_state.pop("product_selection_notices", None)
        st.session_state["observation_editor_generation"] = (
            st.session_state.get("observation_editor_generation", 0) + 1
        )
        st.session_state.pop("observation_editor_error", None)
        st.session_state.pop("observation_table", None)
        st.session_state.pop("preview_observation_index", None)
        st.session_state.pop("target", None)
        st.session_state.pop("mast_search_error", None)
        st.session_state.pop("mast_search_notice", None)
        job = {
            "cancellation": MastRequestCancellation(),
            "download_root": download_root,
            "mission": mission,
            "radius": radius,
            "status": "running",
            "target": target_input,
        }
        st.session_state["mast_search_job"] = job
        threading.Thread(target=run_mast_search, args=(job,), daemon=True).start()

    if st.session_state.get("mast_search_job"):
        render_mast_search_status()
    search_error = st.session_state.pop("mast_search_error", None)
    if search_error:
        st.error(f"Erreur de recherche : {search_error}")
    search_notice = st.session_state.pop("mast_search_notice", None)
    if search_notice:
        st.warning(search_notice)

    observations = st.session_state.get("observations", [])
    if st.session_state.get("target"):
        canonical = st.session_state.get("canonical", st.session_state["target"])
        if observations:
            st.success(f"{len(observations)} observation(s) trouvée(s) pour {canonical}.")
        else:
            st.info(f"Aucune observation trouvée pour {canonical} avec ce filtre.")

    if observations:
        editor_error = st.session_state.pop("observation_editor_error", None)
        if editor_error:
            st.warning(editor_error)
        rows = []
        preview_index = st.session_state.get("preview_observation_index", 0)
        if not 0 <= preview_index < len(observations):
            preview_index = 0
            st.session_state["preview_observation_index"] = preview_index
        for index, obs in enumerate(observations):
            mjd = obs.get("t_min")
            try:
                date = (datetime(1858, 11, 17) + timedelta(days=float(mjd))).date().isoformat()
            except (TypeError, ValueError, OverflowError):
                date = ""
            rows.append({
                "Télécharger": str(get_obsid(obs))
                in st.session_state.get("selected_observation_ids", []),
                "Prévisualiser": index == preview_index,
                "obsid": str(get_obsid(obs)),
                "Cible": obs.get("target_name", ""),
                "Filtres": obs.get("filters", ""),
                "Instrument": obs.get("instrument_name", ""),
                "Mission": obs.get("obs_collection", ""),
                "Score caméra": observation_instrument_score(obs),
                "Date": date,                
                "Type": obs.get("dataproduct_type", ""),
                "Couverture": obs.get("s_region", ""),
            })
        id_to_obs = {str(get_obsid(obs)): obs for obs in observations}
        st.caption(
            "Cochez une ou plusieurs observations pour charger leurs produits FITS. "
            "La colonne « Prévisualiser » n’autorise qu’une seule observation."
        )
        observation_col, preview_col = st.columns([3, 2], gap="large")
        editor_generation = st.session_state.get("observation_editor_generation", 0)
        with observation_col:
            st.data_editor(
                pd.DataFrame(rows),
                key=f"observation_editor_{editor_generation}",
                width="stretch",
                hide_index=True,
                num_rows="fixed",
                disabled=[
                    "obsid", "Cible", "Mission", "Instrument", "Date",
                    "Score caméra", "Filtres", "Type", "Couverture",
                ],
                column_config={
                    "Télécharger": st.column_config.CheckboxColumn(
                        "Télécharger",
                        help=(
                            "Inclure les produits de cette observation parmi "
                            "ceux à sélectionner pour le téléchargement."
                        ),
                    ),
                    "Prévisualiser": st.column_config.CheckboxColumn(
                        "Prévisualiser",
                        help="Une seule observation peut être prévisualisée à la fois.",
                    ),
                },
                on_change=save_observation_selections,
                args=(editor_generation,),
            )
        selected_ids = st.session_state.get("selected_observation_ids", [])
        preview_index = st.session_state.get("preview_observation_index", 0)
        selected_id = str(get_obsid(observations[preview_index]))
        with preview_col:
            st.subheader("👁️ Aperçu MAST")
            preview_observation = id_to_obs[selected_id]
            preview_url = observation_preview_url(preview_observation)
            st.caption(
                f"{preview_observation.get('target_name', 'Cible inconnue')} · "
                f"{preview_observation.get('obs_collection', 'Mission inconnue')} · "
                f"Filtres : {preview_observation.get('filters') or 'Non renseignés'}"
            )
            if preview_url:
                try:
                    preview_image = cached_preview_image(preview_url)
                    st.image(
                        preview_image,
                        caption=f"Aperçu de l’observation {selected_id}",
                        width="stretch",
                    )
                except (RuntimeError, ValueError) as exc:
                    st.error(f"Impossible d’afficher l’aperçu : {exc}")
            else:
                st.info("Aucun aperçu JPEG MAST n’est disponible pour cette observation.")
        selected_observations = [
            id_to_obs[obsid] for obsid in selected_ids if obsid in id_to_obs
        ]
        coverage_reference = render_observation_coverage(selected_observations)
        products_context = (tuple(selected_ids), coverage_reference)
        previous_context = st.session_state.get("products_selection_context")
        if previous_context is not None and previous_context != products_context:
            st.session_state["products"] = []
            st.session_state["previews"] = []
            st.session_state.pop("products_selection_context", None)
            st.session_state.pop("product_selection_notices", None)
            st.warning(
                "Les observations ou la zone de référence ont changé. "
                "Rechargez leurs produits avant le téléchargement."
            )
        if st.button("📦 Charger les produits FITS des observations cochées"):
            if not selected_ids:
                st.warning("Cochez au moins une observation.")
            else:
                loaded = []
                previews = []
                try:
                    with st.spinner("Récupération des produits MAST…"):
                        for obsid in selected_ids:
                            obs = id_to_obs[obsid]
                            products_for_observation = get_products(obsid)
                            observation_previews = [
                                product for product in products_for_observation
                                if is_preview_product(product)
                                and product_preview_url(product)
                            ]
                            observation_previews.sort(key=preview_product_priority)
                            preview_url = (
                                product_preview_url(observation_previews[0])
                                if observation_previews else observation_preview_url(obs)
                            )
                            if preview_url:
                                previews.append({
                                    "_preview_url": preview_url,
                                    "_obsid": obsid,
                                    "_target": obs.get("target_name", "Cible inconnue"),
                                    "_mission": obs.get("obs_collection", "Mission inconnue"),
                                    "_filters": obs.get("filters", ""),
                                })
                            for product in products_for_observation:
                                image_product = prepare_science_image_product(
                                    product,
                                    obs,
                                )
                                if image_product is not None:
                                    loaded.append({
                                        **image_product,
                                        "_obsid": obsid,
                                        "_mission": obs.get("obs_collection", "MAST"),
                                        "_filters": obs.get("filters", ""),
                                    })
                    loaded.sort(
                        key=lambda product: (
                            product_quality_score(product),
                            product_preference_score(product),
                        ),
                        reverse=True,
                    )
                    automatic, notices = select_jwst_products(
                        loaded, selected_observations, coverage_reference
                    )
                    for index, product in enumerate(loaded):
                        product["_auto_selected"] = index in automatic
                    st.session_state["products"] = loaded
                    st.session_state["previews"] = previews
                    st.session_state["products_key"] = ",".join(selected_ids)
                    st.session_state["products_selection_context"] = products_context
                    st.session_state["product_selection_notices"] = notices
                    st.session_state["products_revision"] = (
                        st.session_state.get("products_revision", 0) + 1
                    )
                except RuntimeError as exc:
                    st.error(f"Erreur de récupération des produits : {exc}")

    previews = st.session_state.get("previews", [])
    if previews:
        st.subheader("Galerie des previews")
        st.caption(
            "Les previews sont des aperçus légers associés aux observations ; "
            "ils sont séparés des fichiers FITS scientifiques."
        )
        preview_columns = st.columns(3)
        for index, preview in enumerate(previews):
            with preview_columns[index % len(preview_columns)]:
                st.caption(
                    f"{preview['_target']} · {preview['_mission']} · "
                    f"Observation {preview['_obsid']} · "
                    f"Filtres : {preview['_filters'] or 'Non renseignés'}"
                )
                try:
                    st.image(
                        cached_preview_image(preview["_preview_url"]),
                        width="stretch",
                    )
                except (RuntimeError, ValueError) as exc:
                    st.error(f"Impossible d’afficher l’aperçu : {exc}")

    for notice in st.session_state.get("product_selection_notices", []):
        st.warning(notice)

    products = st.session_state.get("products", [])
    selected_indices = []
    if products:
        st.subheader("Images scientifiques FITS disponibles")
        st.caption(
            "Seuls les produits SCIENCE FITS adaptés à l’imagerie astronomique "
            "sont affichés. Le score qualité les classe pour la photo et les "
            "mosaïques ; la préférence fichier indique les types privilégiés "
            "par mission. Les expositions individuelles JWST _i2d.fits publiques "
            "associées par MAST aux observations cochées et recoupant la référence "
            "sont présélectionnées, pas les images combinées. "
            "Vérifiez et ajustez la sélection avant téléchargement ; les empreintes "
            "MAST ne garantissent pas la couverture réelle des FITS."
        )
        product_rows = [{
            "Télécharger": bool(product.get("_auto_selected")),
            "Produit": product.get("productSubGroupDescription", ""),
            "Observation": product.get("_obsid", ""),
            "Programme / obs. / visite / groupe": " / ".join(
                (exposure_identifiers(product.get("productFilename")) or {}).values()
            ),
            "Préférence fichier": product_preference_score(product),
            "Nom": product.get("productFilename", ""),
            "Mission": product.get("_mission", ""),
            "Filtres utilisés": product.get("_filters") or "Non renseignés",            
            "Type": product.get("productType", ""),
            "Score qualité": product_quality_score(product),            
            "Taille (Mo)": round(product_size(product) / 1_000_000, 2),
            
        } for product in products]
        editor_key = f"product_editor_{st.session_state.get('products_key', 'default')}"
        revision = st.session_state.get("products_revision", 0)
        if revision:
            editor_key = f"{editor_key}_{revision}"
        edited = st.data_editor(
            pd.DataFrame(product_rows),
            key=editor_key,
            width="stretch",
            hide_index=True,
            num_rows="fixed",
            disabled=[
                "Observation", "Mission", "Filtres utilisés", "Nom",
                "Type", "Score qualité", "Préférence fichier", "Taille (Mo)",
                "Produit", "Programme / obs. / visite / groupe",
            ],
            column_config={
                "Télécharger": st.column_config.CheckboxColumn(
                    "Télécharger", help="Cocher les fichiers à télécharger."
                ),
                "Nom": st.column_config.TextColumn("Nom du produit", width="large"),
                "Score qualité": st.column_config.NumberColumn(
                    "Score qualité",
                    help="Classement photo/mosaïque selon les règles de la mission.",
                ),
                "Préférence fichier": st.column_config.NumberColumn(
                    "Préférence fichier",
                    help="Score de préférence défini pour chaque mission.",
                ),
            },
        )
        selected_indices = [
            index for index, value in enumerate(edited["Télécharger"].tolist()) if value
        ]
        total_size = sum(product_size(products[index]) for index in selected_indices)
        unknown_size = sum(
            product_size(products[index]) <= 0 for index in selected_indices
        )
        size_note = f" ; {unknown_size} taille(s) inconnue(s)" if unknown_size else ""
        st.write(
            f"{len(selected_indices)} produit(s) sélectionné(s) — "
            f"{total_size / 1_000_000_000:.2f} Go connus{size_note}."
        )
        filter_counts = Counter(
            str(products[index].get("_filters") or "").strip() or "Non renseignés"
            for index in selected_indices
        )
        filter_summary = " · ".join(
            f"{name} : {count}" for name, count in sorted(filter_counts.items())
        )
        st.write(
            f"**Fichiers sélectionnés par filtre ou combinaison :** "
            f"{filter_summary or 'aucun'}"
        )

    render_download_controls(
        products,
        selected_indices,
        st.session_state.get("download_root", default_directory),
        st.session_state.get("canonical", "cible"),
    )

    data_root = Path(
        st.session_state.get("download_root", default_directory)
    ).expanduser()
    if data_root.is_dir() and st.button("📂 Ouvrir le dossier des données"):
        opener = shutil.which("xdg-open")
        if not opener:
            st.error("La commande xdg-open est introuvable sur ce système.")
        else:
            try:
                subprocess.Popen(
                    [opener, str(data_root)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                st.error(f"Impossible d’ouvrir le dossier : {exc}")


render()