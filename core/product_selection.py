from shapely.errors import GEOSException

from core.coverage import project_observations, suggest_mosaic_observations
from core.dictionary import telescope_key
from core.mast import get_obsid
from telescope.JWST.download_JWST import is_exposure_i2d_product


def deduplicate_hst_downloads(products):
    unique = []
    duplicates = []
    seen = set()
    for product in products:
        uri = str(product.get("dataURI") or "").strip()
        mission = telescope_key(product.get("_mission") or product.get("obs_collection"))
        if mission == "HST" and uri:
            if uri in seen:
                duplicates.append(product)
                continue
            seen.add(uri)
        unique.append(product)
    return unique, duplicates


def select_jwst_products(products, observations, reference_id, extension_ids=()):
    selected = set()
    notices = []
    jwst = [
        observation for observation in observations
        if str(observation.get("obs_collection") or "").strip().upper() == "JWST"
    ]
    if not jwst:
        return selected, notices
    if reference_id is None:
        return selected, [
            "Présélection JWST impossible : choisissez une zone de référence valide."
        ]
    extension_ids = {str(obsid) for obsid in extension_ids}
    extending_ids = set()
    if extension_ids:
        base_observations = [
            obs for obs in observations
            if str(get_obsid(obs)) not in extension_ids
            or str(get_obsid(obs)) == str(reference_id)
        ]
        extension_candidates = [
            obs for obs in jwst
            if str(get_obsid(obs)) in extension_ids
            and str(get_obsid(obs)) != str(reference_id)
        ]
        while base_observations and extension_candidates:
            try:
                suggestions, _ = suggest_mosaic_observations(
                    base_observations, extension_candidates, reference_id
                )
            except (ValueError, GEOSException) as exc:
                notices.append(f"Présélection des extensions impossible : {exc}")
                break
            else:
                new_ids = {
                    str(get_obsid(item["observation"]))
                    for item in suggestions
                    if item["extension_percent"] > 0
                }
                if not new_ids:
                    break
                extending_ids.update(new_ids)
                base_observations.extend(
                    obs for obs in extension_candidates
                    if str(get_obsid(obs)) in new_ids
                )
                extension_candidates = [
                    obs for obs in extension_candidates
                    if str(get_obsid(obs)) not in new_ids
                ]
    try:
        reference, projected, errors = project_observations(observations, reference_id)
    except (ValueError, GEOSException) as exc:
        return selected, [f"Présélection JWST impossible : {exc}"]

    seen_uris = set()
    for observation in jwst:
        obsid = str(get_obsid(observation))
        if obsid in errors:
            notices.append(f"Observation {obsid} : empreinte indisponible ({errors[obsid]}).")
            continue
        try:
            overlaps = (
                obsid in extending_ids
                or reference.intersection(projected[obsid]).area > 0
            )
        except GEOSException as exc:
            notices.append(f"Observation {obsid} : recouvrement incalculable ({exc}).")
            continue
        if not overlaps:
            notices.append(f"Observation {obsid} : hors de la zone de référence.")
            continue
        candidates = [
            (index, product)
            for index, product in enumerate(products)
            if str(product.get("_obsid") or "") == obsid
            and is_exposure_i2d_product(product, observation)
        ]
        if not candidates:
            notices.append(
                f"Observation {obsid} : aucune exposition individuelle _i2d.fits publique "
                "avec filtre et instrument vérifiables."
            )
        for index, product in candidates:
            uri = str(product["dataURI"]).strip()
            if uri not in seen_uris:
                selected.add(index)
                seen_uris.add(uri)
    return selected, notices
