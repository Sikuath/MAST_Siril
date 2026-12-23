from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
CACHE_VERSION = 1

# Durée de validité du cache : 30 jours.
# Une valeur de None désactive l'expiration automatique.
CACHE_MAX_AGE_DAYS = 30

_LOCK = threading.RLock()


# ---------------------------------------------------------------------
# Identifiant du cache
# ---------------------------------------------------------------------

def _context_hash(context: dict[str, Any]) -> str:
    """
    Génère une empreinte stable du contexte de recherche.

    Le cache est indépendant de la liste des observations sélectionnées :
    on peut donc réutiliser les produits déjà récupérés si la sélection
    change, tant que la cible, le rayon et la mission restent identiques.
    """

    serialized = json.dumps(
        context,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:20]


def _cache_path(context: dict[str, Any]) -> Path:
    return CACHE_DIR / f"products_cache_{_context_hash(context)}.json"


# ---------------------------------------------------------------------
# Création et lecture du cache
# ---------------------------------------------------------------------

def _empty_cache(context: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": CACHE_VERSION,
        "context": context,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "completed": {},
    }


def _is_cache_expired(data: dict[str, Any]) -> bool:
    if CACHE_MAX_AGE_DAYS is None:
        return False

    updated_at = data.get("updated_at")

    if not updated_at:
        return True

    try:
        timestamp = datetime.fromisoformat(updated_at)
        age = datetime.now(timezone.utc) - timestamp

        return age > timedelta(days=CACHE_MAX_AGE_DAYS)

    except (TypeError, ValueError):
        return True


def load_products_cache(
    context: dict[str, Any],
    force_refresh: bool = False,
) -> dict[str, Any]:
    """
    Charge le cache correspondant au contexte.

    force_refresh=True ignore les données précédentes et repart
    d'un cache vide.
    """

    path = _cache_path(context)

    with _LOCK:
        if force_refresh or not path.exists():
            return _empty_cache(context)

        try:
            with path.open("r", encoding="utf-8") as file:
                data = json.load(file)
        except json.JSONDecodeError as exc:
            raise ValueError(f"fichier JSON invalide ({path}) : {exc}") from exc

        if not isinstance(data, dict):
            raise ValueError(f"format de cache invalide : {path}")
        if data.get("version") != CACHE_VERSION or _is_cache_expired(data):
            return _empty_cache(context)
        if data.get("context") != context:
            raise ValueError(f"contexte de cache incorrect : {path}")
        completed = data.get("completed")
        if not isinstance(completed, dict) or any(
            not isinstance(products, list)
            or any(not isinstance(product, dict) for product in products)
            for products in completed.values()
        ):
            raise ValueError(f"produits en cache invalides : {path}")
        return data


# ---------------------------------------------------------------------
# Sauvegarde atomique
# ---------------------------------------------------------------------

def save_products_cache(
    context: dict[str, Any],
    cache: dict[str, Any],
) -> None:
    """
    Sauvegarde le cache JSON de manière atomique.

    Le fichier temporaire est créé dans le même répertoire afin que
    os.replace() puisse remplacer le fichier sans laisser de JSON
    partiellement écrit.
    """

    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    path = _cache_path(context)

    cache["updated_at"] = datetime.now(timezone.utc).isoformat()

    with _LOCK:
        fd, temporary_path = tempfile.mkstemp(
            prefix=".products_cache_",
            suffix=".tmp",
            dir=CACHE_DIR,
        )

        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(
                    cache,
                    file,
                    ensure_ascii=False,
                    indent=2,
                )

                file.flush()
                os.fsync(file.fileno())

            os.replace(temporary_path, path)

        except Exception:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass

            raise


# ---------------------------------------------------------------------
# Gestion des observations
# ---------------------------------------------------------------------

def get_cached_products(
    cache: dict[str, Any],
    obsid: str | int,
) -> list[dict[str, Any]] | None:
    """
    Retourne les produits d'une observation si elle est déjà traitée.

    None : observation absente du cache.
    []   : observation traitée, mais aucun produit image valide.
    """

    products = cache.get("completed", {}).get(str(obsid))

    if products is None:
        return None

    if not isinstance(products, list):
        return None

    return products


def is_observation_cached(
    cache: dict[str, Any],
    obsid: str | int,
) -> bool:
    """
    Vérifie si une observation a déjà été traitée.
    """

    return str(obsid) in cache.get("completed", {})


def store_observation_products(
    context: dict[str, Any],
    cache: dict[str, Any],
    obsid: str | int,
    products: list[dict[str, Any]],
) -> None:
    """
    Enregistre les produits d'une observation et sauvegarde
    immédiatement le cache sur disque.
    """

    with _LOCK:
        current = load_products_cache(context)
        updated = {
            **current,
            "completed": {
                **cache.get("completed", {}),
                **current["completed"],
                str(obsid): products,
            },
        }
        save_products_cache(context, updated)
        cache.update(updated)


# ---------------------------------------------------------------------
# Statistiques
# ---------------------------------------------------------------------

def cache_statistics(
    cache: dict[str, Any],
    selected_obsids: list[str | int],
) -> dict[str, int]:
    """
    Calcule le nombre d'observations disponibles dans le cache
    pour la sélection courante.
    """

    cached_count = sum(
        1
        for obsid in selected_obsids
        if get_cached_products(cache, obsid) is not None
    )

    return {
        "total": len(selected_obsids),
        "cached": cached_count,
        "remaining": len(selected_obsids) - cached_count,
    }


# ---------------------------------------------------------------------
# Suppression du cache courant
# ---------------------------------------------------------------------

def clear_products_cache(context: dict[str, Any]) -> None:
    """
    Supprime le cache correspondant au contexte de recherche.
    """

    path = _cache_path(context)

    with _LOCK:
        path.unlink(missing_ok=True)