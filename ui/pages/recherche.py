from datetime import datetime, timedelta
from pathlib import Path
import shutil
import subprocess

import pandas as pd
import streamlit as st

from core.mast import (
    DEFAULT_DOWNLOAD_DIR,
    MISSIONS,
    download_product,
    fetch_preview_image,
    get_obsid,
    get_products,
    is_fits_product,
    is_recommended,
    mission_matches,
    observation_preview_url,
    product_size,
    resolve_target,
    safe_name,
    search_observations,
)


@st.cache_data(ttl=3600, show_spinner=False)
def cached_preview_image(preview_url):
    return fetch_preview_image(preview_url)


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
        st.session_state["observations"] = []
        st.session_state["products"] = []
        st.session_state.pop("observation_editor", None)
        st.session_state.pop("target", None)
        try:
            target_value = target_input.strip()
            if not target_value:
                raise ValueError("Saisissez un nom de cible ou des coordonnées.")
            with st.spinner("Recherche de la cible et des observations MAST…"):
                if "," in target_value:
                    parts = target_value.split(",")
                    if len(parts) != 2:
                        raise ValueError("Coordonnées attendues sous la forme RA, DEC.")
                    ra, dec = (float(part.strip()) for part in parts)
                    if not 0 <= ra < 360 or not -90 <= dec <= 90:
                        raise ValueError("RA doit être entre 0 et 360° et DEC entre -90 et 90°.")
                    canonical = target_value
                else:
                    ra, dec, canonical = resolve_target(target_value)
                observations = search_observations(ra, dec, radius)
                observations = [obs for obs in observations if mission_matches(obs, mission)]
                st.session_state["observations"] = observations
                st.session_state["canonical"] = canonical
                st.session_state["target"] = target_value
                st.session_state["download_root"] = download_root
                st.session_state["products"] = []
                initial_preview = next(
                    (obs for obs in observations if observation_preview_url(obs)),
                    observations[0] if observations else None,
                )
                st.session_state["selected_observation_ids"] = (
                    [str(get_obsid(initial_preview))] if initial_preview else []
                )
        except (ValueError, RuntimeError) as exc:
            st.error(f"Erreur de recherche : {exc}")

    observations = st.session_state.get("observations", [])
    if st.session_state.get("target"):
        canonical = st.session_state.get("canonical", st.session_state["target"])
        if observations:
            st.success(f"{len(observations)} observation(s) trouvée(s) pour {canonical}.")
        else:
            st.info(f"Aucune observation trouvée pour {canonical} avec ce filtre.")

    if observations:
        rows = []
        for obs in observations:
            mjd = obs.get("t_min")
            try:
                date = (datetime(1858, 11, 17) + timedelta(days=float(mjd))).date().isoformat()
            except (TypeError, ValueError, OverflowError):
                date = ""
            rows.append({
                "Explorer": str(get_obsid(obs))
                in st.session_state.get("selected_observation_ids", []),
                "obsid": str(get_obsid(obs)),
                "Cible": obs.get("target_name", ""),
                "Mission": obs.get("obs_collection", ""),
                "Instrument": obs.get("instrument_name", ""),
                "Date": date,
                "Filtres": obs.get("filters", ""),
                "Type": obs.get("dataproduct_type", ""),
                "Couverture": obs.get("s_region", ""),
            })
        id_to_obs = {str(get_obsid(obs)): obs for obs in observations}
        st.caption(
            "Cochez une ou plusieurs lignes dans la colonne « Explorer » ; "
            "l’aperçu de la première ligne cochée apparaît à droite."
        )
        observation_col, preview_col = st.columns([3, 2], gap="large")
        with observation_col:
            edited_observations = st.data_editor(
                pd.DataFrame(rows),
                key="observation_editor",
                width="stretch",
                hide_index=True,
                num_rows="fixed",
                disabled=[
                    "obsid", "Cible", "Mission", "Instrument", "Date",
                    "Filtres", "Type", "Couverture",
                ],
                column_config={
                    "Explorer": st.column_config.CheckboxColumn(
                        "Explorer",
                        help="Cochez les observations dont vous voulez charger les produits FITS.",
                    ),
                },
            )
        selected_ids = [
            str(get_obsid(observations[index]))
            for index, checked in enumerate(edited_observations["Explorer"].tolist())
            if checked
        ]
        st.session_state["selected_observation_ids"] = selected_ids
        with preview_col:
            st.subheader("👁️ Aperçu MAST")
            if selected_ids:
                preview_observation = id_to_obs[selected_ids[0]]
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
                            caption=f"Aperçu de l’observation {selected_ids[0]}",
                            width="stretch",
                        )
                    except (RuntimeError, ValueError) as exc:
                        st.error(f"Impossible d’afficher l’aperçu : {exc}")
                else:
                    st.info("Aucun aperçu JPEG MAST n’est disponible pour cette observation.")
                if len(selected_ids) > 1:
                    st.caption(
                        "L’aperçu affiche la première observation cochée dans le tableau."
                    )
            else:
                st.info("Cochez une observation dans le tableau pour afficher son aperçu.")
        if st.button("📦 Charger les produits FITS des observations sélectionnées"):
            if not selected_ids:
                st.warning("Sélectionnez au moins une observation.")
            else:
                loaded = []
                try:
                    with st.spinner("Récupération des produits MAST…"):
                        for obsid in selected_ids:
                            obs = id_to_obs[obsid]
                            for product in get_products(obsid):
                                if is_fits_product(product):
                                    loaded.append({
                                        **product,
                                        "_obsid": obsid,
                                        "_mission": obs.get("obs_collection", "MAST"),
                                        "_filters": obs.get("filters", ""),
                                    })
                    loaded.sort(key=lambda product: not is_recommended(product))
                    st.session_state["products"] = loaded
                    st.session_state["products_key"] = ",".join(selected_ids)
                except RuntimeError as exc:
                    st.error(f"Erreur de récupération des produits : {exc}")

    products = st.session_state.get("products", [])
    if products:
        st.subheader("Produits FITS disponibles")
        st.caption(
            "Les produits correspondant aux priorités définies pour chaque mission "
            "sont affichés en premier et présélectionnés."
        )
        product_rows = [{
            "Télécharger": is_recommended(product),
            "Observation": product.get("_obsid", ""),
            "Mission": product.get("_mission", ""),
            "Filtres utilisés": product.get("_filters") or "Non renseignés",
            "Nom": product.get("productFilename", ""),
            "Type": product.get("productType", ""),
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
                "Type", "Taille (Mo)", "Produit",
            ],
            column_config={
                "Télécharger": st.column_config.CheckboxColumn(
                    "Télécharger", help="Cocher les fichiers à télécharger."
                ),
                "Nom": st.column_config.TextColumn("Nom du produit", width="large"),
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
