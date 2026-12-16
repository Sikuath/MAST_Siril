from shapely.errors import GEOSException

from core.coverage import project_observations
from core.mast import get_obsid
from telescope.JWST.download_JWST import is_exposure_i2d_product


def select_jwst_products(products, observations, reference_id):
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
            overlaps = reference.intersection(projected[obsid]).area > 0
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
