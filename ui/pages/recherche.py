from datetime import datetime, timedelta
from pathlib import Path
import shutil
import subprocess
import threading

import pandas as pd
import streamlit as st

from core.mast import (
    DEFAULT_DOWNLOAD_DIR,
    MISSIONS,
    MastRequestCancellation,
    MastRequestCancelled,
    download_product,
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
    safe_name,
    search_observations,
)


@st.cache_data(ttl=3600, show_spinner=False)
def cached_preview_image(preview_url):
    return resize_preview_image(fetch_preview_image(preview_url))


def save_observation_selections():
    editor_state = st.session_state["observation_editor"]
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
    st.session_state.pop("observation_editor", None)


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


def render():
    st.title("🔭 MAST Siril Explorer")
    st.caption("Version 0.3 — exploration MAST et traitement Siril")
    st.markdown(
        "Recherchez des observations spatiales, choisissez les produits FITS, "
        "téléchargez-les et lancez vos scripts Siril 1.4.5 en mode console."
    )

    with st.form("search_form"):
        col1, col2 = st.columns([3, 1])
        target_input = col1.text_input(
            "Cible astronomique",
            value="M16",
            help="Nom MAST ou coordonnées en degrés sous la forme RA, DEC (ex. 274.7, -13.8).",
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
        )
        download_root = col4.text_input(
            "Dossier de téléchargement",
            value=DEFAULT_DOWNLOAD_DIR,
        )
        search_button = st.form_submit_button("🔍 Rechercher dans MAST", type="primary")

    if search_button:
        previous_job = st.session_state.get("mast_search_job")
        if previous_job:
            previous_job["cancellation"].cancel()
        st.session_state["observations"] = []
        st.session_state["products"] = []
        st.session_state["previews"] = []
        st.session_state.pop("observation_editor", None)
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
                "Mission": obs.get("obs_collection", ""),
                "Instrument": obs.get("instrument_name", ""),
                "Score caméra": observation_instrument_score(obs),
                "Date": date,
                "Filtres": obs.get("filters", ""),
                "Type": obs.get("dataproduct_type", ""),
                "Couverture": obs.get("s_region", ""),
            })
        id_to_obs = {str(get_obsid(obs)): obs for obs in observations}
        st.caption(
            "Cochez une ou plusieurs observations pour charger leurs produits FITS. "
            "La colonne « Prévisualiser » n’autorise qu’une seule observation."
        )
        observation_col, preview_col = st.columns([3, 2], gap="large")
        with observation_col:
            st.data_editor(
                pd.DataFrame(rows),
                key="observation_editor",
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
                    st.session_state["products"] = loaded
                    st.session_state["previews"] = previews
                    st.session_state["products_key"] = ",".join(selected_ids)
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

    products = st.session_state.get("products", [])
    if products:
        st.subheader("Images scientifiques FITS disponibles")
        st.caption(
            "Seuls les produits SCIENCE FITS adaptés à l’imagerie astronomique "
            "sont affichés. Le score qualité les classe pour la photo et les "
            "mosaïques ; la préférence fichier configurable dans "
            "core/dictionary.py détermine les produits présélectionnés."
        )
        product_rows = [{
            "Télécharger": product_preference_score(product) > 0,
            "Observation": product.get("_obsid", ""),
            "Mission": product.get("_mission", ""),
            "Filtres utilisés": product.get("_filters") or "Non renseignés",
            "Nom": product.get("productFilename", ""),
            "Type": product.get("productType", ""),
            "Score qualité": product_quality_score(product),
            "Préférence fichier": product_preference_score(product),
            "Taille (Mo)": round(product_size(product) / 1_000_000, 2),
            "Produit": product.get("productSubGroupDescription", ""),
        } for product in products]
        editor_key = f"product_editor_{st.session_state.get('products_key', 'default')}"
        edited = st.data_editor(
            pd.DataFrame(product_rows),
            key=editor_key,
            width="stretch",
            hide_index=True,
            num_rows="fixed",
            disabled=[
                "Observation", "Mission", "Filtres utilisés", "Nom",
                "Type", "Score qualité", "Préférence fichier", "Taille (Mo)",
                "Produit",
            ],
            column_config={
                "Télécharger": st.column_config.CheckboxColumn(
                    "Télécharger", help="Cocher les fichiers à télécharger."
                ),
                "Nom": st.column_config.TextColumn("Nom du produit", width="large"),
                "Score qualité": st.column_config.NumberColumn(
                    "Score qualité",
                    help="Classement photo/mosaïque calculé dans core/dictionary.py.",
                ),
                "Préférence fichier": st.column_config.NumberColumn(
                    "Préférence fichier",
                    help="Score de préférence défini par mission dans core/dictionary.py.",
                ),
            },
        )
        selected_indices = [
            index for index, value in enumerate(edited["Télécharger"].tolist()) if value
        ]
        st.write(f"{len(selected_indices)} produit(s) sélectionné(s).")
        if st.button("⬇️ Télécharger la sélection", type="primary"):
            if not selected_indices:
                st.warning("Cochez au moins un produit.")
            else:
                root = Path(st.session_state.get("download_root", DEFAULT_DOWNLOAD_DIR)).expanduser()
                root.mkdir(parents=True, exist_ok=True)
                progress = st.progress(0.0)
                status = st.empty()
                downloaded = skipped = 0
                errors = []
                total = len(selected_indices)
                for count, index in enumerate(selected_indices, start=1):
                    product = products[index]
                    target_name = safe_name(st.session_state.get("canonical", "cible"))
                    mission_name = safe_name(product.get("_mission") or "MAST")
                    obsid = safe_name(product.get("_obsid") or "observation")
                    destination = root / target_name / mission_name / obsid
                    destination.mkdir(parents=True, exist_ok=True)
                    filename = product.get("productFilename", "Fichier inconnu")
                    status.write(f"**Téléchargement {count}/{total} :** {filename}")
                    try:
                        result, _ = download_product(
                            product,
                            destination,
                            progress_callback=lambda fraction, n=count: progress.progress(
                                min((n - 1 + fraction) / total, 1.0)
                            ),
                        )
                        if result == "Déjà présent":
                            skipped += 1
                        else:
                            downloaded += 1
                    except Exception as exc:
                        errors.append(f"{filename} : {exc}")
                    progress.progress(count / total)
                status.success("Téléchargements terminés.")
                st.success(f"{downloaded} téléchargé(s), {skipped} déjà présent(s).")
                st.code(str(root))
                if errors:
                    st.error(f"{len(errors)} erreur(s) de téléchargement :")
                    for error in errors:
                        st.write(f"- {error}")
                else:
                    st.success("Tous les fichiers sélectionnés sont vérifiés.")

    data_root = Path(
        st.session_state.get("download_root", DEFAULT_DOWNLOAD_DIR)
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
