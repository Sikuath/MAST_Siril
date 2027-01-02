import sqlite3
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from time import perf_counter
from collections import Counter
from datetime import datetime, timedelta
from functools import partial
import html
from pathlib import Path
import shutil
import subprocess
import threading

import altair as alt
import pandas as pd
import streamlit as st
from shapely.errors import GEOSException
from core.coverage import calculate_coverage
from core.diagnostics import DiagnosticLog
from core.dictionary import telescope_key
from ui.coverage import render_observation_coverage, render_product_coverage
from ui.observation_table import declare_observation_table
from ui.download_resume import start_download
from ui.workflow_log import show_workflow_log, start_workflow_log
from core.downloads import MAX_PARALLEL_DOWNLOADS
from core.mast import (
    MISSIONS,
    SCIENCE_IMAGE_FILE_TYPES,
    MastRequestCancellation,
    MastRequestCancelled,
    fetch_preview_image,
    get_obsid,
    get_products,
    is_science_image_observation,
    mission_matches,
    observation_instrument_score,
    observation_preview_url,
    prepare_science_image_product,
    science_image_product_type,
    roman_primary_product,
    product_quality_score,
    product_size,
    product_preference_score,
    remote_product_size,
    resolve_target_or_coordinates,
    resize_preview_image,
    search_observations,
)
from core.database import (
    save_search,
    save_observations,
    get_observation_products,
    save_observation_products,
    get_observation_file_types,
    save_observation_file_types,
    mark_product_query_error,
    get_cached_search_observations,
    get_cached_search_by_target,
)

from core.product_selection import deduplicate_hst_downloads, select_jwst_products
from core.siril import get_data_directory
from telescope.JWST.download_JWST import exposure_identifiers



@st.cache_data(ttl=3600, show_spinner=False)
def cached_preview_image(preview_url):
    return resize_preview_image(fetch_preview_image(preview_url), max_dimension=2048)


@st.cache_data(ttl=3600, show_spinner=False)
def cached_remote_product_size(data_uri):
    return remote_product_size(data_uri)


observation_table = declare_observation_table()


def save_observation_selections(generation):
    if generation != st.session_state.get("observation_editor_generation", 0):
        return
    table_state = st.session_state.get(f"observation_table_{generation}")
    observations = st.session_state["observations"]
    if (
        not isinstance(table_state, dict)
        or not isinstance(table_state.get("selected_ids"), list)
        or not isinstance(table_state.get("preview_index"), int)
        or not 0 <= table_state["preview_index"] < len(observations)
    ):
        st.session_state["observation_editor_error"] = (
            "La sélection n'a pas pu être enregistrée. Veuillez réessayer."
        )
        return
    selected_ids = table_state["selected_ids"]
    st.session_state["selected_observation_ids"] = [
        str(get_obsid(obs))
        for obs in observations
        if str(get_obsid(obs)) in selected_ids
    ]
    st.session_state["preview_observation_index"] = table_state["preview_index"]


def run_observation_type_job(job):
    cancellation = job["cancellation"]
    remaining = iter(job["observations"])
    lock = job["lock"]

    def worker():
        while True:
            if cancellation.cancelled:
                return
            with lock:
                observation = next(remaining, None)
            if observation is None:
                return
            obsid = str(get_obsid(observation) or "").strip()
            try:
                cancellation.check()
                if not obsid:
                    raise ValueError("Identifiant d'observation absent.")
                try:
                    cached_types = get_observation_file_types(obsid, observation)
                except (sqlite3.Error, TypeError, ValueError, OSError) as exc:
                    with lock:
                        job["cache_warnings"].append(f"{obsid} : lecture des types : {exc}")
                    cached_types = None
                if cached_types is not None:
                    with lock:
                        job["results"][obsid] = cached_types
                        job["completed"] += 1
                    continue
                primary = roman_primary_product(observation)
                complete = True
                if primary:
                    try:
                        products = get_products(obsid, cancellation=cancellation)
                    except (RuntimeError, ValueError, TypeError, OSError) as exc:
                        complete = False
                        with lock:
                            job["errors"][obsid] = (
                                f"Liste MAST indisponible : {exc}. "
                                "Seule l'image principale est indiquée."
                            )
                        products = []
                    if not any(
                        product.get("dataURI") == primary["dataURI"]
                        for product in products
                    ):
                        products.append(primary)
                else:
                    try:
                        products = get_observation_products(obsid, observation=observation)
                    except (sqlite3.Error, TypeError, ValueError, OSError) as exc:
                        with lock:
                            job["cache_warnings"].append(f"{obsid} : {exc}")
                        products = None
                    if products is None:
                        products = get_products(obsid, cancellation=cancellation)
                cancellation.check()
                science_products = [
                    prepared
                    for product in products
                    if (prepared := prepare_science_image_product(product, observation))
                    is not None
                ]
                kinds = sorted({science_image_product_type(product) for product in science_products})
                label = ", ".join(kinds) if kinds else "Aucun produit compatible"
                if (
                    primary and science_products
                    and all(
                        product.get("productFilename") == primary.get("productFilename")
                        for product in science_products
                    )
                ):
                    label += " (image principale)"
                if complete:
                    cancellation.check()
                    try:
                        save_observation_file_types(obsid, observation, label)
                    except (sqlite3.Error, TypeError, ValueError, OSError) as exc:
                        with lock:
                            job["cache_warnings"].append(
                                f"{obsid} : enregistrement des types : {exc}"
                            )
                with lock:
                    job["results"][obsid] = label
                    job["completed"] += 1
            except MastRequestCancelled:
                return
            except (RuntimeError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
                with lock:
                    job["errors"][obsid] = str(exc)
                    job["completed"] += 1

    try:
        workers = min(1000, len(job["observations"]))
        if workers:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [executor.submit(worker) for _ in range(workers)]
                for future in futures:
                    future.result()
        job["status"] = "cancelled" if cancellation.cancelled else "completed"
    except (RuntimeError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
        job["error"] = str(exc)
        job["status"] = "error"
    finally:
        if job["status"] == "running":
            job["error"] = "Erreur inattendue ; consultez le journal de l'application."
            job["status"] = "error"


def filter_observations_by_file_type(observations, file_type, cancellation, diagnostic_log):
    matching = []
    labels = {}
    missing = []
    for observation in observations:
        cancellation.check()
        data_url = str(observation.get("dataURL") or "").strip()
        if not data_url:
            missing.append(observation)
            continue
        product = prepare_science_image_product(
            {"productType": "SCIENCE", "productFilename": data_url}, observation
        )
        if product and science_image_product_type(product) == file_type:
            matching.append(observation)
            labels[str(get_obsid(observation))] = f"{file_type} (fichier principal)"

    if missing:
        diagnostic_log.info(
            f"Vérification des produits de {len(missing)} observation(s) "
            "sans fichier principal renseigné."
        )
        job = {
            "status": "running",
            "observations": missing,
            "cancellation": cancellation,
            "lock": threading.Lock(),
            "completed": 0,
            "results": {},
            "errors": {},
            "cache_warnings": [],
        }
        run_observation_type_job(job)
        cancellation.check()
        if job["status"] != "completed" or job["errors"]:
            details = job.get("error") or "; ".join(
                f"{obsid} : {error}" for obsid, error in job["errors"].items()
            )
            raise RuntimeError(f"Vérification des types incomplète : {details}")
        for warning in job["cache_warnings"]:
            diagnostic_log.warning(f"Cache des types : {warning}")
        for observation in missing:
            obsid = str(get_obsid(observation))
            label = job["results"][obsid]
            if file_type in {kind.strip() for kind in label.split(",")}:
                matching.append(observation)
                labels[obsid] = label
    return matching, labels


def run_products_job(job):
    """Récupère les produits depuis SQLite ou MAST, avec jusqu'à cinq passages."""

    diagnostic_log = job["diagnostic_log"]
    cancel_event = job["cancel_event"]
    selected_ids = job["selected_ids"]
    id_to_obs = job["id_to_obs"]

    MAX_PASSES = 5
    MAX_WORKERS = 10

    loaded = []
    size_notices = []
    permanent_errors = []
    last_errors = {}
    outcomes = {}

    cached_count = 0
    fetched_count = 0
    cancelled = False

    pending_ids = list(selected_ids)

    diagnostic_log.info(
        f"Démarrage du chargement de {len(selected_ids)} observation(s) "
        f"avec {MAX_WORKERS} workers maximum."
    )

    def log_summary():
        diagnostic_log.info("Récapitulatif final des observations demandées :")
        for obsid in selected_ids:
            obsid = str(obsid)
            if obsid in outcomes:
                source, count = outcomes[obsid]
                diagnostic_log.info(
                    f"Observation {obsid} : {count} produit(s) scientifique(s), "
                    f"source {source}."
                )
            elif obsid in last_errors:
                diagnostic_log.warning(
                    f"Observation {obsid} : échec MAST, {last_errors[obsid]}."
                )
            elif obsid in missing_ids:
                diagnostic_log.warning(f"Observation {obsid} : métadonnées introuvables.")
            else:
                diagnostic_log.warning(f"Observation {obsid} : non traitée.")
        diagnostic_log.info(
            f"Bilan final : {len(selected_ids)} observation(s) demandée(s), "
            f"{len(outcomes)} traitée(s) "
            f"({cached_count} SQLite, {fetched_count} MAST), "
            f"{len(selected_ids) - len(outcomes)} non traitée(s) ou en échec ; "
            f"{len(loaded)} produit(s) scientifique(s) récupéré(s)."
        )

    missing_ids = set()

    def fetch_observation_products(obsid, obs):
        """Récupère et filtre les produits d'une observation."""

        observation_products = []
        size_notices_local = []
        size_unavailable = False

        roman_primary = roman_primary_product(obs)

        if roman_primary and not product_size(roman_primary):
            try:
                roman_primary["size"] = remote_product_size(
                    roman_primary["dataURI"]
                )
            except (OSError, RuntimeError) as exc:
                size_unavailable = True
                size_notices_local.append(
                    f"Taille indisponible pour "
                    f"{roman_primary['productFilename']} : {exc}"
                )

        products_for_observation = (
            [roman_primary]
            if roman_primary
            else get_products(obsid)
        )

        for product in products_for_observation:
            image_product = prepare_science_image_product(product, obs)

            if image_product is not None:
                observation_products.append({
                    **image_product,
                    "_obsid": obsid,
                    "_mission": obs.get("obs_collection", "MAST"),
                    "_filters": obs.get("filters", ""),
                })

        return {
            "products": observation_products,
            "size_notices": size_notices_local,
            "size_unavailable": size_unavailable,
            "error": None,
        }

    try:
        for pass_number in range(1, MAX_PASSES + 1):

            if cancel_event.is_set():
                cancelled = True
                break

            if not pending_ids:
                break

            if pass_number > 1:
                diagnostic_log.warning(
                    f"Passage {pass_number}/{MAX_PASSES} : "
                    f"nouvelle tentative sur {len(pending_ids)} observation(s)."
                )

            retry_ids = []
            pass_success = 0
            pass_failed = 0
            observations_to_fetch = []

            for index, obsid in enumerate(pending_ids, start=1):

                if cancel_event.is_set():
                    cancelled = True
                    break

                obsid = str(obsid)

                diagnostic_log.info(
                    f"Observation {obsid} : "
                    f"préparation {index}/{len(pending_ids)} "
                    f"(passage {pass_number}/{MAX_PASSES})."
                )

                obs = id_to_obs.get(obsid)

                if obs is None:
                    missing_ids.add(obsid)
                    permanent_errors.append(
                        f"Observation {obsid} : métadonnées introuvables."
                    )
                    diagnostic_log.error(
                        f"Observation {obsid} : métadonnées introuvables."
                    )
                    continue

                cached_products = None
                if pass_number == 1:
                    try:
                        cached_products = get_observation_products(obsid, observation=obs)
                    except (sqlite3.Error, TypeError, ValueError, OSError) as exc:
                        notice = (
                            f"SQLite : lecture impossible pour {obsid} : {exc}. "
                            "Interrogation de MAST."
                        )
                        size_notices.append(notice)
                        diagnostic_log.warning(notice)
                if cached_products is not None:
                    loaded.extend(cached_products)
                    cached_count += 1
                    pass_success += 1
                    outcomes[obsid] = ("SQLite", len(cached_products))
                    diagnostic_log.success(
                        f"Observation {obsid} : {len(cached_products)} "
                        "produit(s) scientifique(s) réutilisé(s) depuis SQLite."
                    )
                    if not cached_products:
                        size_notices.append(
                            f"Observation {obsid} : aucun produit "
                            "scientifique compatible trouvé (cache SQLite)."
                        )
                    continue

                observations_to_fetch.append((obsid, obs))

            # Les observations en cache ont été traitées.
            # En cas d'annulation, aucune nouvelle requête n'est lancée.
            if not cancelled and observations_to_fetch:

                diagnostic_log.info(
                    f"Récupération MAST : {len(observations_to_fetch)} "
                    f"observation(s), jusqu'à {MAX_WORKERS} requêtes simultanées."
                )

                with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:

                    pending_fetches = iter(observations_to_fetch)
                    futures = {}

                    def submit_next():
                        if cancel_event.is_set():
                            return False

                        try:
                            obsid, obs = next(pending_fetches)
                        except StopIteration:
                            return False

                        diagnostic_log.info(
                            f"Observation {obsid} : requête MAST lancée."
                        )

                        future = executor.submit(
                            fetch_observation_products,
                            obsid,
                            obs,
                        )
                        futures[future] = obsid
                        return True

                    # Remplit les cinq emplacements disponibles.
                    for _ in range(MAX_WORKERS):
                        if not submit_next():
                            break

                    # Récupère chaque résultat dès qu'il est disponible.
                    while futures:

                        done, _ = wait(
                            futures,
                            timeout=0.2,
                            return_when=FIRST_COMPLETED,
                        )

                        if not done:
                            continue

                        for future in done:
                            obsid = futures.pop(future)

                            try:
                                result = future.result()

                            except RuntimeError as exc:
                                pass_failed += 1
                                retry_ids.append(obsid)
                                last_errors[obsid] = str(exc)

                                diagnostic_log.error(
                                    f"Observation {obsid} : "
                                    f"erreur MAST : {exc}"
                                )

                                try:
                                    mark_product_query_error(obsid, str(exc))
                                except sqlite3.Error as db_exc:
                                    size_notices.append(
                                        f"SQLite : erreur non enregistrée "
                                        f"pour {obsid} : {db_exc}"
                                    )
                                    diagnostic_log.warning(
                                        f"SQLite : impossible d'enregistrer "
                                        f"l'erreur pour {obsid} : {db_exc}"
                                    )

                                continue

                            observation_products = result["products"]
                            observation_size_notices = result["size_notices"]
                            size_unavailable = result["size_unavailable"]

                            size_notices.extend(observation_size_notices)

                            for notice in observation_size_notices:
                                diagnostic_log.warning(notice)

                            fetched_count += 1
                            pass_success += 1
                            last_errors.pop(obsid, None)

                            loaded.extend(observation_products)
                            outcomes[obsid] = ("MAST", len(observation_products))

                            if observation_products:
                                diagnostic_log.success(
                                    f"Observation {obsid} : "
                                    f"{len(observation_products)} "
                                    "produit(s) scientifique(s) récupéré(s)."
                                )
                            else:
                                notice = (
                                    f"Observation {obsid} : aucun produit "
                                    "scientifique compatible trouvé."
                                )
                                size_notices.append(notice)
                                diagnostic_log.warning(notice)

                            # Sauvegarde SQLite dans le thread principal.
                            if not size_unavailable:
                                try:
                                    save_observation_products(
                                        obsid,
                                        observation_products,
                                        observation=id_to_obs[obsid],
                                    )
                                except (
                                    sqlite3.Error,
                                    TypeError,
                                    ValueError,
                                    OSError,
                                ) as exc:
                                    size_notices.append(
                                        f"SQLite : observation {obsid} "
                                        f"non enregistrée : {exc}"
                                    )
                                    diagnostic_log.warning(
                                        f"SQLite : sauvegarde impossible "
                                        f"pour {obsid} : {exc}"
                                    )

                        # Ne lance pas de nouvelles requêtes après annulation.
                        if not cancel_event.is_set():
                            while len(futures) < MAX_WORKERS:
                                if not submit_next():
                                    break

                    if cancel_event.is_set():
                        cancelled = True

            pending_ids = retry_ids

            diagnostic_log.info(
                f"Passage {pass_number}/{MAX_PASSES} terminé : "
                f"{pass_success} réussite(s), "
                f"{pass_failed} échec(s)."
            )

            if cancelled:
                break

        if cancel_event.is_set():
            cancelled = True
        errors = permanent_errors + [
            f"Observation {obsid} : "
            + (
                "dernière erreur MAST avant interruption : "
                if cancelled
                else f"échec après {MAX_PASSES} passages. Dernière erreur MAST : "
            )
            + error
            for obsid, error in last_errors.items()
        ]

        job["result"] = {
            "loaded": loaded,
            "size_notices": size_notices,
            "errors": errors,
            "cached_count": cached_count,
            "fetched_count": fetched_count,
        }

        log_summary()

        if cancelled:
            diagnostic_log.warning(
                "Chargement interrompu à la demande. "
                "Les résultats déjà traités sont conservés."
            )
            job["status"] = "cancelled"

        elif errors:
            diagnostic_log.warning(
                f"Chargement terminé avec {len(errors)} observation(s) "
                "en échec après les tentatives automatiques."
            )
            job["status"] = "completed"

        else:
            diagnostic_log.success(
                f"Chargement terminé : {cached_count} observation(s) "
                f"réutilisée(s), {fetched_count} récupérée(s) auprès de MAST."
            )
            job["status"] = "completed"

    except Exception as exc:
        job["result"] = {
            "loaded": loaded,
            "size_notices": size_notices,
            "errors": permanent_errors + [
                f"Observation {obsid} : {error}"
                for obsid, error in last_errors.items()
            ],
            "cached_count": cached_count,
            "fetched_count": fetched_count,
        }

        diagnostic_log.error(
            f"Erreur inattendue pendant le chargement des produits : {exc}"
        )
        log_summary()
        job["error"] = str(exc)
        job["status"] = "error"

def run_mast_search(job):
    cancellation = job["cancellation"]
    diagnostic_log = job["diagnostic_log"]
    diagnostic_log.info(f"Démarrage de la recherche : {job['target']}")
    diagnostic_log.info(f"Mission : {job['mission']} | Rayon : {job['radius']}°")

    def update_progress(percent):
        job["mast_progress"] = percent

    def update_counts(page):
        counts = Counter(job["counts"])
        for obs in page:
            if mission_matches(obs, job["mission"]) and is_science_image_observation(obs):
                telescope = telescope_key(obs.get("obs_collection"))
                telescope = telescope or str(obs.get("obs_collection") or "").strip() or "Inconnu"
                counts[telescope] += 1
        job["counts"] = dict(counts)

    try:
        target = job["target"].strip()
        file_type = job.get("file_type")
        observations = None
        cached_by_target = False

        # Pour une cible nommée, rechercher d'abord dans SQLite.
        if "," not in target:
            try:
                cached = get_cached_search_by_target(
                    target=target,
                    mission=job["mission"],
                    radius=job["radius"],
                )
            except Exception as exc:
                cached = None
                diagnostic_log.warning(
                    f"Lecture SQLite par cible impossible : {exc}"
                )

            if cached is not None and file_type and any(
                "dataURL" not in obs for obs in cached["observations"]
            ):
                diagnostic_log.info("Cache ancien sans fichier principal : recherche MAST nécessaire.")
                cached = None
            if cached is not None:
                ra = cached["ra"]
                dec = cached["dec"]
                canonical = cached["canonical"]
                observations = cached["observations"]
                cached_by_target = True

                diagnostic_log.success(
                    f"SQLite : {len(observations)} observations "
                    f"réutilisées pour {target}. "
                    "Résolution et recherche MAST évitées."
                )

        # Si aucun cache par nom, résolution habituelle.
        if not cached_by_target:
            ra, dec, canonical = resolve_target_or_coordinates(
                target,
                cancellation=cancellation,
                diagnostic_log=diagnostic_log,
            )

            cancellation.check()

            # Recherche par coordonnées : utile aussi après une résolution
            # de nom qui n'a pas trouvé de cache correspondant.
            try:
                observations = get_cached_search_observations(
                    ra=ra,
                    dec=dec,
                    radius=job["radius"],
                    mission=job["mission"],
                )
            except Exception as exc:
                observations = None
                diagnostic_log.warning(
                    f"Lecture SQLite par coordonnées impossible : {exc}. "
                    "Interrogation de MAST."
                )

            if observations is not None and file_type and any(
                "dataURL" not in obs for obs in observations
            ):
                diagnostic_log.info("Cache ancien sans fichier principal : recherche MAST nécessaire.")
                observations = None
            if observations is not None:
                diagnostic_log.success(
                    f"SQLite : {len(observations)} observations réutilisées. "
                    "Aucune requête MAST nécessaire."
                )

        if observations is not None:
            diagnostic_log.success(
                f"SQLite : {len(observations)} observations réutilisées. "
                "Aucune requête MAST nécessaire."
            )

        else:
            diagnostic_log.info(
                "Aucun résultat SQLite valide. Interrogation de MAST."
            )

            t_search = perf_counter()
            observations = search_observations(
                ra,
                dec,
                job["radius"],
                cancellation=cancellation,
                page_callback=update_counts,
                progress_callback=update_progress,
                mission=job["mission"],
                diagnostic_log=diagnostic_log,
            )
            t_received = perf_counter()

            cancellation.check()

            observations = [
                obs for obs in observations
                if mission_matches(obs, job["mission"])
                and is_science_image_observation(obs)
            ]
            t_filtered = perf_counter()

            diagnostic_log.info(
                f"Recherche MAST : {t_received - t_search:.2f} s"
            )
            diagnostic_log.info(
                f"Filtrage : {t_filtered - t_received:.2f} s"
            )

            # Enregistrement des observations dans SQLite.
            try:
                search_id = save_search(
                    target=job["target"],
                    canonical_target=canonical,
                    ra=ra,
                    dec=dec,
                    radius=job["radius"],
                    mission=job["mission"],
                )

                saved_count = save_observations(search_id, observations)

                diagnostic_log.success(
                    f"Base SQLite : {saved_count} observation(s) enregistrée(s)."
                )

            except Exception as exc:
                diagnostic_log.warning(
                    f"Enregistrement SQLite impossible : {exc}"
                )

        type_values = None
        if file_type:
            observations, type_values = filter_observations_by_file_type(
                observations, file_type, cancellation, diagnostic_log
            )
            diagnostic_log.info(
                f"Filtre {file_type} : {len(observations)} observation(s) retenue(s)."
            )

        t_sorted_start = perf_counter()
        observations.sort(
            key=observation_instrument_score,
            reverse=True,
        )
        t_sorted = perf_counter()

        diagnostic_log.info(
            f"Tri : {t_sorted - t_sorted_start:.2f} s"
        )
        diagnostic_log.success(
            f"Recherche terminée : {len(observations)} observations conservées."
        )

        cancellation.check()

        job["result"] = {
            "canonical": canonical,
            "observations": observations,
            "type_values": type_values,
        }
        job["status"] = "completed"

    except MastRequestCancelled:
        diagnostic_log.info("Recherche annulée.")
        job["status"] = "cancelled"

    except (ValueError, RuntimeError) as exc:
        diagnostic_log.error(f"Erreur lors de la recherche MAST : {exc}")
        job["error"] = str(exc)
        job["status"] = "error"

@st.fragment(run_every="1s")
def render_mast_diagnostics(
    diagnostic_log=None,
    expanded=False,
    history_key="mast_diagnostic_history",
    title="🟢 Console — diagnostics",
):
    """Affiche une console Matrix avec un historique indépendant."""

    if diagnostic_log is not None:
        diagnostic_log.drain()
        history = diagnostic_log.get_history()
        st.session_state[history_key] = history
        if diagnostic_log.workflow_log and diagnostic_log.workflow_log.error:
            st.error(
                f"Impossible d'écrire le journal de diagnostic : "
                f"{diagnostic_log.workflow_log.error}"
            )
    else:
        history = st.session_state.get(history_key, [])

    if not history:
        return

    colors = {
        "INFO": "#55ccff",
        "SUCCESS": "#00ff66",
        "WARNING": "#ffcc00",
        "ERROR": "#ff4444",
    }

    lines = []

    for event in history:
        timestamp = html.escape(event["timestamp"])
        level = html.escape(event["level"])
        message = html.escape(event["message"])
        color = colors.get(level, "#cccccc")

        lines.append(
            f'<div style="margin-bottom:3px;">'
            f'<span style="color:#777;">[{timestamp}]</span> '
            f'<span style="color:{color};font-weight:bold;">[{level}]</span> '
            f'<span style="color:#d0ffd0;">{message}</span>'
            f'</div>'
        )

    with st.expander(title, expanded=expanded):
        st.markdown(
            '<div style="'
            'background:#050b08;'
            'border:1px solid #164d2c;'
            'border-radius:6px;'
            'padding:12px;'
            'height:280px;'
            'overflow-y:auto;'
            'font-family:monospace;'
            'font-size:12px;'
            'line-height:1.5;'
            '">'
            + "".join(lines)
            + "</div>",
            unsafe_allow_html=True,
        )

@st.fragment(run_every="1s")
def render_mast_search_status():
    job = st.session_state.get("mast_search_job")
    if not job:
        return

    if job["status"] == "running":
        if job["cancellation"].cancelled:
            st.info("Annulation de la recherche MAST en cours…")
        else:
            percent = job.get("mast_progress")
            
            st.caption(
                "Observations d'images de niveau 2 ou 3 reçues par télescope. "
                "MAST les transmet par pages, après son calcul initial."
            )

                     
            if st.button("⏹ Arrêter la recherche MAST", key="cancel_mast_search"):
                job["cancellation"].cancel()
                st.rerun(scope="fragment")

    # Actualisation de la console, que la recherche soit en cours ou terminée.
    render_mast_diagnostics(
    job["diagnostic_log"],
    expanded=job["status"] == "running",
    history_key="mast_diagnostic_history",
    title="🟢 Console — recherche des observations",
    )
    if job["status"] == "running":
        return

    # Le journal a été récupéré avant la suppression du job.
    st.session_state.pop("mast_search_job", None)

    if job["status"] == "completed" and not job["cancellation"].cancelled:
        observations = job["result"]["observations"]
        previous_types = st.session_state.pop("observation_type_job", None)
        if previous_types:
            previous_types["cancellation"].cancel()
        st.session_state.pop("observation_type_values", None)
        st.session_state.pop("observation_type_report", None)
        st.session_state.pop("observation_types_auto_started", None)
        if job["result"].get("type_values") is not None:
            st.session_state["observation_type_values"] = job["result"]["type_values"]
            st.session_state["observation_types_auto_started"] = True
        st.session_state["observations"] = observations
        st.session_state["canonical"] = job["result"]["canonical"]
        st.session_state["target"] = job["target"]
        st.session_state["mast_search_radius"] = job["radius"]
        st.session_state["mast_search_mission"] = job["mission"]
        st.session_state["download_root"] = job["download_root"]
        st.session_state["products"] = []
        st.session_state["selected_observation_ids"] = []
        st.session_state["mosaic_extension_ids"] = []
        st.session_state["preview_observation_index"] = 0

    elif job["status"] == "cancelled" or job["cancellation"].cancelled:
        st.session_state["mast_search_notice"] = "Recherche MAST annulée."

    else:
        st.session_state["mast_search_error"] = job["error"]

    st.rerun()

@st.fragment(run_every="1s")
def render_observation_type_status():
    job = st.session_state.get("observation_type_job")
    if not job:
        return

    if job["status"] == "running":
        with job["lock"]:
            completed = job["completed"]
        total = len(job["observations"])
        st.progress(
            completed / total if total else 0,
            text=f"Types de fichiers : {completed}/{total} observation(s) traitée(s).",
        )
        if job["cancellation"].cancelled:
            st.info("Arrêt du chargement des types en cours…")
        elif st.button("⏹ Arrêter le chargement des types", key="cancel_observation_types"):
            job["cancellation"].cancel()
            st.rerun(scope="fragment")
        return

    st.session_state.pop("observation_type_job", None)
    if job["observations"] != st.session_state.get("observations", []):
        st.session_state["observation_type_report"] = {
            "notice": "Les observations ont changé ; les types précédents ont été ignorés.",
            "status": "stale", "errors": [], "cache_warnings": [],
        }
    else:
        values = st.session_state.setdefault("observation_type_values", {})
        values.update(job["results"])
        values.update({
            obsid: "Indisponible" for obsid in job["errors"]
            if obsid not in job["results"]
        })
        if job["status"] == "cancelled":
            notice = "Chargement des types arrêté ; les résultats obtenus sont conservés."
        elif job["status"] == "error":
            notice = f"Chargement des types interrompu : {job['error']}"
        else:
            notice = f"Types de fichiers chargés pour {len(job['results'])} observation(s)."
        if job["errors"]:
            notice += f" {len(job['errors'])} observation(s) en échec."
        if job["cache_warnings"]:
            notice += f" {len(job['cache_warnings'])} opération(s) SQLite en échec."
        st.session_state["observation_type_report"] = {
            "notice": notice,
            "status": job["status"],
            "errors": [
                f"{obsid or 'Identifiant absent'} : {error}"
                for obsid, error in job["errors"].items()
            ],
            "cache_warnings": list(job["cache_warnings"]),
        }
    st.rerun()


@st.fragment(run_every="1s")
def render_products_status(products_context):
    """Actualise le terminal et finalise le chargement des produits."""

    job = st.session_state.get("mast_products_job")

    if not job:
        return

    diagnostic_log = job["diagnostic_log"]

    # Terminal indépendant de celui de la recherche des observations.
    render_mast_diagnostics(
        diagnostic_log,
        expanded=job["status"] == "running",
        history_key="products_diagnostic_history",
        title="🟢 Console — chargement des produits",
    )

    if job["status"] == "running":
        if not job["cancel_event"].is_set():
            if st.button(
                "⏹ Arrêter le chargement",
                key="cancel_mast_products",
            ):
                job["cancel_event"].set()
                diagnostic_log.warning(
                    "Demande d'arrêt reçue. "
                    "L'observation en cours sera terminée."
                )
        else:
            st.info(
                "Arrêt demandé, attente de la fin de "
                "l'observation en cours…"
            )

        st.caption(
            "Récupération des produits MAST en cours… "
            "Le traitement s'arrêtera après l'observation en cours."
        )
        return

    if job["status"] == "error":
        st.error(
            f"Le chargement des produits a rencontré une erreur : "
            f"{job.get('error', 'Erreur inconnue')}"
        )

        # Les résultats déjà récupérés restent exploitables.
        if job.get("result") is None:
            return

    if job["status"] not in ("completed", "cancelled", "error"):
        return

    if job.get("finalized"):
        return

    if job["products_context"] != products_context:
        job["finalized"] = True
        st.warning(
            "La sélection ou la zone de référence a changé pendant le chargement. "
            "Rechargez les produits pour la sélection actuelle."
        )
        return

    result = job["result"]

    if result is None:
        return

    loaded = result["loaded"]
    errors = result["errors"]
    size_notices = result["size_notices"]

    # Tri identique à l'ancien traitement.
    loaded.sort(
        key=lambda product: (
            product_quality_score(product),
            product_preference_score(product),
        ),
        reverse=True,
    )

    # Sélection automatique JWST inchangée.
    automatic, notices = select_jwst_products(
        loaded,
        job["selected_observations"],
        job["coverage_reference"],
        extension_ids=job["extension_ids"],
    )

    notices.extend(size_notices)

    for index, product in enumerate(loaded):
        product["_auto_selected"] = index in automatic

    # Mise à jour de l'interface dans le thread principal.
    st.session_state["products"] = loaded
    st.session_state["products_key"] = ",".join(job["selected_ids"])
    st.session_state["products_selection_context"] = job["products_context"]
    st.session_state["workflow_observation_ids"] = list(job["selected_ids"])
    st.session_state["product_selection_notices"] = notices

    st.session_state["products_revision"] = (
        st.session_state.get("products_revision", 0) + 1
    )

    job["finalized"] = True

    st.info(
        f"SQLite : {result['cached_count']} observation(s) réutilisée(s), "
        f"{result['fetched_count']} récupérée(s) auprès de MAST."
    )

    if job["status"] == "cancelled":
        st.warning(
            "Chargement interrompu. Les produits déjà récupérés "
            "sont conservés."
        )

    if errors:
        st.warning(
            f"{len(errors)} observation(s) restent en échec après "
            "les tentatives automatiques. Voir le terminal pour le détail."
        )

    if loaded:
        st.success(
            f"{len(loaded)} produit(s) chargé(s). "
            f"{result['cached_count'] + result['fetched_count']}/"
            f"{len(job['selected_ids'])} observations traitées."
        )
    elif not errors:
        st.warning(
            "Aucune image scientifique compatible trouvée parmi les "
            "produits des observations sélectionnées."
        )
    # Reconstruit la page principale pour afficher le tableau des produits.
    st.rerun()

def represented_product_observations(products, selected_indices):
    selected_products = [products[index] for index in selected_indices]
    selected_uris = {
        str(product.get("dataURI") or "").strip()
        for product in selected_products
        if str(product.get("dataURI") or "").strip()
    }
    represented = {
        str(product.get("_obsid") or "")
        for product in products
        if str(product.get("dataURI") or "").strip() in selected_uris
    }
    represented.update(str(product.get("_obsid") or "") for product in selected_products)
    return represented - {""}


def missing_product_observations(products, selected_indices, observation_ids):
    represented = represented_product_observations(products, selected_indices)
    return sorted(set(map(str, observation_ids)) - represented)


@st.fragment(run_every="1s")
def render_download_controls(
    products, selected_indices, root, target, observation_ids
):
    job = st.session_state.get("download_job")
    state = job.snapshot() if job else None
    running = bool(state and state["status"] == "running")

    parallel = False
    if products:
        parallel = st.checkbox(
            f"Téléchargement parallèle ({MAX_PARALLEL_DOWNLOADS} fichiers maximum)",
            key="parallel_download",
            disabled=running,
            help=(
                f"Télécharge jusqu'à {MAX_PARALLEL_DOWNLOADS} fichiers simultanément "
                "pour toutes les missions. Le débit dépend de MAST et de votre connexion."
            ),
        )
    if products and st.button(
        "⬇️ Télécharger la sélection", type="primary", disabled=running
    ):
        if not selected_indices:
            st.warning("Cochez au moins un produit.")
        else:
            missing_observations = missing_product_observations(
                products, selected_indices, observation_ids
            )
            if missing_observations:
                st.warning(
                    "Certaines observations du tableau 1 ne sont pas "
                    "représentées dans les produits téléchargés : "
                    + ", ".join(sorted(missing_observations))
                )

            selected_products, duplicates = deduplicate_hst_downloads(
                [products[index] for index in selected_indices]
            )
            if duplicates:
                message = (
                    f"{len(duplicates)} produit(s) HST partagé(s) par plusieurs "
                    "observations ne seront téléchargés qu'une seule fois."
                )
                st.warning(message)
                log = st.session_state.get("workflow_log")
                if log:
                    log.write("TÉLÉCHARGEMENT", message, "WARNING")
            try:
                job = start_download(
                    selected_products,
                    root,
                    target,
                    parallel=parallel,
                )
            except (OSError, RuntimeError) as exc:
                st.error(f"Impossible de démarrer le téléchargement : {exc}")
                return
            state = job.snapshot()
            running = state["status"] == "running"

    if not job:
        return

    if job.workflow_log and job.workflow_log.error:
        st.error(f"Impossible d'écrire le journal de diagnostic : {job.workflow_log.error}")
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
        for error in state["errors"]:
            st.error(error)
        st.info(
            "Téléchargement en pause. Il pourra être repris ici, même après "
            "avoir fermé et rouvert l'application."
        )
        if st.button("▶️ Reprendre le téléchargement", key="resume_download"):
            try:
                start_download(
                    job.products, job.root, job.target, parallel=job.parallel,
                    workflow_log_path=job.workflow_log.path if job.workflow_log else None,
                )
            except (OSError, RuntimeError) as exc:
                st.error(f"Impossible de reprendre le téléchargement : {exc}")
                return
            st.rerun(scope="fragment")
        return

    if state["status"] == "cancelled":
        st.warning("Téléchargement arrêté. Les fichiers déjà terminés sont conservés.")
    elif state["status"] == "error" or state["errors"]:
        st.error("Téléchargements terminés avec des erreurs.")
        if job.failed_products and st.button(
            "↻ Reprendre les téléchargements en échec",
            key="retry_failed_downloads",
        ):
            try:
                start_download(
                    job.failed_products,
                    job.root,
                    job.target,
                    parallel=job.parallel,
                    workflow_log_path=(
                        job.workflow_log.path if job.workflow_log else None
                    ),
                )
            except (OSError, RuntimeError) as exc:
                st.error(f"Impossible de reprendre le téléchargement : {exc}")
                return
            st.rerun(scope="fragment")
    else:
        st.success("Tous les fichiers sélectionnés sont vérifiés.")
    st.write(f"{state['downloaded']} téléchargé(s), {state['skipped']} déjà présent(s).")
    st.code(str(job.root))
    for error in state["errors"]:
        st.error(error)


def render():
    logo_column, title_column = st.columns([1, 12], vertical_alignment="center")
    logo_column.image(
        Path(__file__).resolve().parents[2] / "assets" / "Icone.png",
        width=50,
    )
    title_column.title("Recherche MAST")
    st.caption("Exploration MAST et traitement Siril")
    show_workflow_log()
    st.markdown(
        "Recherchez des observations spatiales, choisissez les produits scientifiques, "
        "téléchargez-les pour en faire des mosaïques et lancer Siril pour les traiter."
    )
    try:
        default_directory = get_data_directory()
    except RuntimeError as exc:
        st.error(f"Configuration du dossier de données invalide : {exc}")
        return

    pending_search = st.session_state.pop("aladin_to_mast", None)
    if pending_search is not None:
        st.session_state["mast_target_input"] = pending_search["target"]
        st.session_state["mast_radius_input"] = pending_search["radius"]
        st.session_state["aladin_workflow_pending"] = True
    st.session_state.setdefault("mast_target_input", "M16")
    st.session_state.setdefault("mast_radius_input", 0.15)

    mission = st.selectbox(
        "Mission",
        MISSIONS,
        width=360,
        help=(
            "La mission choisie filtre les observations. "
            "Ses types de produits prioritaires sont ensuite mis en avant. "
            "TESS, Kepler et FUSE sont masquées, y compris avec « Toutes »."
        ),
    )
    file_types = SCIENCE_IMAGE_FILE_TYPES.get(telescope_key(mission), ())
    file_type = None
    if file_types:
        selected_type = st.selectbox(
            "Type de fichier à inclure dans le premier tableau",
            ("Tous les types", *file_types),
            width=360,
            help=(
                "Le filtre utilise le fichier principal de chaque observation. "
                "Si celui-ci est absent, ses produits sont vérifiés séparément."
            ),
        )
        if selected_type != "Tous les types":
            file_type = selected_type
            st.caption(
                "Les observations dont le fichier principal est d'un autre type "
                "sont exclues, même si elles peuvent avoir des produits associés."
            )

    with st.form("search_form"):
        col1, col2 = st.columns([3, 1])
        target_input = col1.text_input(
            "Cible astronomique",
            key="mast_target_input",
            help="Nom MAST ou coordonnées en degrés sous la forme RA, DEC (ex. 274.7, -13.8).",
            width=360,
        )
        col3, col4 = st.columns(2)
        radius = col1.number_input(
            "Rayon de recherche (degrés)",
            min_value=0.001,
            max_value=10.0,
            key="mast_radius_input",
            step=0.05,
            format="%.6f",
            width=260,
        )
        download_root = col2.text_input(
            "Dossier de téléchargement",
            value=default_directory,
        )
        search_button = st.form_submit_button("🔍 Rechercher dans MAST", type="primary")

    if search_button:
        log = st.session_state.get("workflow_log")
        if not st.session_state.pop("aladin_workflow_pending", False) or log is None:
            try:
                log = start_workflow_log(default_directory)
            except OSError as exc:
                st.error(f"Impossible de créer le journal de diagnostic : {exc}")
                return
            show_workflow_log()
        log.write("MAST", f"Recherche : cible={target_input}, mission={mission}, type={file_type or 'tous'}, rayon={radius}, téléchargement={download_root}")
        st.session_state["mast_diagnostic_history"] = []
        previous_job = st.session_state.get("mast_search_job")
        if previous_job:
            previous_job["cancellation"].cancel()
        previous_products_job = st.session_state.pop("mast_products_job", None)
        if previous_products_job and previous_products_job["status"] == "running":
            previous_products_job["cancel_event"].set()
        previous_types = st.session_state.pop("observation_type_job", None)
        if previous_types:
            previous_types["cancellation"].cancel()
        st.session_state.pop("observation_type_values", None)
        st.session_state.pop("observation_type_report", None)
        st.session_state.pop("observation_types_auto_started", None)
        st.session_state["observations"] = []
        st.session_state["products"] = []
        st.session_state["mosaic_proposal_history"] = {}
        st.session_state.pop("coverage_clicked_point", None)
        st.session_state.pop("coverage_grid_groups", None)
        st.session_state.pop("mosaic_linked_candidate_groups", None)
        st.session_state.pop("mosaic_last_selected_candidate_ids", None)
        st.session_state.pop("mosaic_rejected_candidate_ids", None)
        st.session_state.pop("mosaic_reset_candidate_ids", None)
        st.session_state.pop("mosaic_candidate_error", None)
        st.session_state.pop("mosaic_suggestions_revision", None)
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
            "diagnostic_log": DiagnosticLog(workflow_log=log, stage="MAST"),
            "counts": {},
            "download_root": download_root,
            "file_type": file_type,
            "mast_progress": None,
            "mission": mission,
            "radius": radius,
            "status": "running",
            "target": target_input,
        }
        st.session_state["mast_search_job"] = job
        threading.Thread(target=run_mast_search, args=(job,), daemon=True).start()

    if st.session_state.get("mast_search_job"):
        render_mast_search_status()
    else:
        render_mast_diagnostics(
            history_key="mast_diagnostic_history",
            title="🟢 Console — recherche des observations",
        )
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
        type_job = st.session_state.get("observation_type_job")
        if not type_job and not st.session_state.get("observation_types_auto_started"):
            type_job = {
                "status": "running",
                "observations": [dict(obs) for obs in observations],
                "cancellation": MastRequestCancellation(),
                "lock": threading.Lock(),
                "completed": 0,
                "results": {},
                "errors": {},
                "cache_warnings": [],
            }
            st.session_state["observation_type_job"] = type_job
            st.session_state["observation_types_auto_started"] = True
            st.session_state.pop("observation_type_report", None)
            threading.Thread(
                target=run_observation_type_job, args=(type_job,), daemon=True,
            ).start()
        render_observation_type_status()
        type_report = st.session_state.get("observation_type_report")
        if type_report:
            if type_report.get("status") == "error":
                st.error(type_report["notice"])
            elif type_report["errors"] or type_report["cache_warnings"]:
                st.warning(type_report["notice"])
            else:
                st.info(type_report["notice"])
            if type_report["errors"] or type_report["cache_warnings"]:
                with st.expander("Détail du chargement des types"):
                    for error in type_report["errors"]:
                        st.text(f"MAST : {error}")
                    for warning in type_report["cache_warnings"]:
                        st.text(f"SQLite : {warning}")
        type_values = st.session_state.get("observation_type_values", {})
        rows = []
        preview_index = st.session_state.get("preview_observation_index", 0)
        if not 0 <= preview_index < len(observations):
            preview_index = 0
            st.session_state["preview_observation_index"] = preview_index
        for obs in observations:
            mjd = obs.get("t_min")
            try:
                date = (datetime(1858, 11, 17) + timedelta(days=float(mjd))).date().isoformat()
            except (TypeError, ValueError, OverflowError):
                date = ""
            rows.append({
                "obsid": str(get_obsid(obs)),
                "Télescope": obs.get("obs_collection", ""),
                "Filtres": obs.get("filters", ""),
                "Instrument": obs.get("instrument_name", ""),
                "Score caméra": observation_instrument_score(obs),
                "Date": date,                
                "Type": obs.get("dataproduct_type", ""),
                "Types de fichiers": type_values.get(str(get_obsid(obs)), "Non chargé"),
                "Couverture": obs.get("s_region", ""),
            })
        id_to_obs = {str(get_obsid(obs)): obs for obs in observations}
        st.caption(
            "Cochez une ou plusieurs observations pour charger leurs produits FITS ou ASDF. "
            "Cliquez sur une ligne pour afficher son aperçu."
        )
        if any(telescope_key(obs.get("obs_collection")) == "Roman" for obs in observations):
            st.caption(
                "Roman : les types détectés ne sont pas tous nécessairement proposés ; "
                "le chargement peut se limiter à l'image principale."
            )
        observation_col, preview_col = st.columns([3, 2], gap="large")
        editor_generation = st.session_state.get("observation_editor_generation", 0)
        with observation_col:
            observation_table(
                rows=rows,
                selected_ids=st.session_state.get("selected_observation_ids", []),
                preview_index=preview_index,
                key=f"observation_table_{editor_generation}",
                on_change=partial(save_observation_selections, editor_generation),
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
        coverage_reference = render_observation_coverage(selected_observations, observations)
        products_context = (tuple(selected_ids), coverage_reference)
        previous_context = st.session_state.get("products_selection_context")
        if previous_context is not None and previous_context != products_context:
            st.session_state["products"] = []
            st.session_state.pop("products_selection_context", None)
            st.session_state.pop("product_selection_notices", None)
            st.warning(
                "Les observations ou la zone de référence ont changé. "
                "Rechargez leurs produits avant le téléchargement."
            )
        products_job = st.session_state.get("mast_products_job")
        products_running = (
            products_job is not None
            and products_job["status"] == "running"
        )

        if st.button(
            "📦 Charger les produits des observations cochées",
            disabled=products_running,
        ):
            if not selected_ids:
                st.warning("Cochez au moins une observation.")
            else:
                # Nouveau journal indépendant de celui de la recherche.
                st.session_state["products_diagnostic_history"] = []
                log = st.session_state.get("workflow_log")
                if log:
                    log.write("SÉLECTION", f"Référence : {coverage_reference}")
                    for observation in selected_observations:
                        log.write(
                            "SÉLECTION",
                            f"Observation {get_obsid(observation)} : "
                            f"mission={observation.get('obs_collection')}, "
                            f"instrument={observation.get('instrument_name')}, "
                            f"cible={observation.get('target_name')}, "
                            f"filtres={observation.get('filters')}, "
                            f"empreinte={observation.get('s_region')}",
                        )
                    try:
                        _, coverage, _, coverage_errors = calculate_coverage(
                            selected_observations, coverage_reference
                        )
                    except (ValueError, GEOSException) as exc:
                        log.write("COUVERTURE", f"Calcul impossible : {exc}", "WARNING")
                    else:
                        for name, item in coverage.items():
                            log.write(
                                "COUVERTURE",
                                f"{name} : référence={item['percentage']}, "
                                f"mosaïque={item['mosaic_percentage']}, "
                                f"empreintes inconnues={item['mosaic_unknown']}",
                            )
                        for obsid, error in coverage_errors.items():
                            log.write("COUVERTURE", f"{obsid} : {error}", "WARNING")
                job = {
                    "status": "running",
                    "diagnostic_log": DiagnosticLog(workflow_log=log, stage="PRODUITS"),
                    "cancel_event": threading.Event(),
                    "selected_ids": [str(obsid) for obsid in selected_ids],
                    "id_to_obs": {
                        str(obsid): dict(obs)
                        for obsid, obs in id_to_obs.items()
                    },
                    "selected_observations": [
                        dict(obs) for obs in selected_observations
                    ],
                    "coverage_reference": coverage_reference,
                    "extension_ids": list(
                        st.session_state.get("mosaic_extension_ids", [])
                    ),
                    "products_context": products_context,
                    "result": None,
                    "finalized": False,
                }
                st.session_state["mast_products_job"] = job

                threading.Thread(
                    target=run_products_job,
                    args=(job,),
                    daemon=True,
                ).start()

        # Deuxième terminal Matrix : actualisation automatique.
        render_products_status(products_context)

    products = st.session_state.get("products", [])
    for notice in st.session_state.get("product_selection_notices", []):
        st.warning(notice)
    selected_indices = []
    if products:
        st.subheader("Images scientifiques disponibles")
        st.caption(
            "Seuls les produits adaptés à l’imagerie "
            "astronomique "
            "sont affichés. Le score qualité les classe pour la photo et les "
            "mosaïques."
            "Vérifiez et ajustez la sélection avant téléchargement. Les empreintes "
            "MAST ne garantissent pas la couverture réelle des fichiers."
        )
        if any(str(product.get("productFilename") or "").lower().endswith(".asdf")
               for product in products):
            st.warning(
                "Les images Roman ASDF sont conservées et converties automatiquement "
                "en FITS après téléchargement. Le FITS contient l'image scientifique "
                "et un WCS approché, mais pas les données de qualité ni d'incertitude. "
                "Les FITS Roman convertis peuvent être assemblés dans la page "
                "Mosaïques. "
                "Seule l’image principale indiquée par l’observation est proposée "
                "lorsque son lien direct est disponible."
            )
        product_rows = [{
            "Télécharger": bool(product.get("_auto_selected")),
            "Produit": product.get("productSubGroupDescription", ""),
            "Observation": product.get("_obsid", ""),
            "Filtres utilisés": product.get("_filters") or "Non renseignés",
            "Préférence fichier": product_preference_score(product),
            "Nom": product.get("productFilename", ""),
            "Mission": product.get("_mission", ""),                        
            "Type": product.get("productType", ""),
            "Score qualité": product_quality_score(product),            
            "Taille (Mo)": round(product_size(product) / 1_000_000, 2),
            
        } for product in products]
        editor_key = f"product_editor_{st.session_state.get('products_key', 'default')}"
        revision = st.session_state.get("products_revision", 0)
        if revision:
            editor_key = f"{editor_key}_{revision}"
        edits = st.session_state.get(editor_key, {}).get("edited_rows", {})
        current_selection = [
            index for index, row in enumerate(product_rows)
            if edits.get(index, {}).get("Télécharger", row["Télécharger"])
        ]
        missing_for_display = set(missing_product_observations(
            products, current_selection,
            st.session_state.get("workflow_observation_ids", []),
        ))
        product_frame = pd.DataFrame(product_rows)
        missing_rows = [
            index for index, product in enumerate(products)
            if str(product.get("_obsid") or "") in missing_for_display
        ]
        styled_products = product_frame.style.format(precision=2)
        if missing_rows:
            styled_products = styled_products.set_properties(
                subset=(missing_rows, product_frame.columns.drop("Télécharger")),
                **{"background-color": "#805900", "color": "#ffffff"},
            )
        if st.session_state.get("workflow_observation_ids"):
            st.caption("En orange : produits d'observations non représentées dans la sélection.")
        edited = st.data_editor(
            styled_products,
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
        selected_products, duplicates = deduplicate_hst_downloads(
            [products[index] for index in selected_indices]
        )
        if duplicates:
            st.warning(
                f"{len(duplicates)} produit(s) HST identique(s) sont cochés plusieurs fois ; "
                "chaque produit partagé ne sera téléchargé qu'une fois."
            )
        if any(
            telescope_key(product.get("_mission") or product.get("obs_collection")) == "HST"
            and str(product.get("productFilename") or "").lower().removesuffix(".gz").endswith(
                ("_drz.fits", "_drc.fits")
            )
            for product in selected_products
        ):
            st.caption(
                "HST : la carte WHT est vérifiée après téléchargement ; "
                "les fichiers DRZ/DRC sans WHT seront exclus de la mosaïque."
            )
        total_size = sum(product_size(product) for product in selected_products)
        unknown_size = sum(
            product_size(product) <= 0 for product in selected_products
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
        if st.checkbox(
            "Afficher la grille des produits sélectionnés",
            key="show_product_coverage",
        ):
            represented_ids = represented_product_observations(products, selected_indices)
            render_product_coverage(
                observations,
                represented_ids,
                reference_id=st.session_state.get("coverage_reference"),
                has_selected_products=bool(selected_indices),
                unlinked_count=sum(
                    not str(products[index].get("_obsid") or "").strip()
                    for index in selected_indices
                ),
            )
        missing_observations = missing_product_observations(
            products, selected_indices,
            st.session_state.get("workflow_observation_ids", []),
        )
        if missing_observations:
            st.warning(
                "Aucun produit sélectionné ne représente les observations suivantes : "
                + ", ".join(missing_observations)
                + ". Leur couverture estimée n'est donc pas garantie dans la mosaïque."
            )

    render_download_controls(
    products,
    selected_indices,
    st.session_state.get("download_root", default_directory),
    st.session_state.get("canonical", "cible"),
    st.session_state.get("workflow_observation_ids", []),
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


if __name__ == "__main__":
    render()