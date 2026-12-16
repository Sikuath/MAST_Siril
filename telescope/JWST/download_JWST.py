"""Règles JWST pour sélectionner et classer les produits à télécharger."""

import re
from urllib.parse import urlsplit

INSTRUMENTS = {
    "NIRCAM": {
        "priority": 1,
        "detectors": {
            "NRCA1": 100,
            "NRCA2": 100,
            "NRCA3": 100,
            "NRCA4": 100,
            "NRCB1": 100,
            "NRCB2": 100,
            "NRCB3": 100,
            "NRCB4": 100,
            "NRCALONG": 100,
            "NRCBLONG": 100,
        },
    },
    "MIRI": {
        "priority": 2,
        "detectors": {"MIRIMAGE": 100},
    },
    "NIRISS": {
        "priority": 3,
        "detectors": {"NIS": 100},
    },
}

FILE_TYPE_SCORES = (
    ("_i2d.fits", 100),
    ("_cal.fits", 85),
)


def is_imaging_product(filename, dataproduct_type):
    """Applique les critères JWST après les contrôles communs aux missions."""
    if filename.endswith("_i2d.fits"):
        return True
    if filename.endswith("_cal.fits"):
        return dataproduct_type == "IMAGE"
    return False


def product_quality_score(filename):
    if filename.endswith("_i2d.fits"):
        return 100
    if filename.endswith("_cal.fits"):
        return 70
    return 50


def exposure_identifiers(filename):
    match = re.fullmatch(
        r"jw(?P<programme>\d{5})(?P<observation>\d{3})(?P<visite>\d{3})_"
        r"(?P<groupe>\d{5})_\d{5}_[a-z0-9]+_i2d\.fits",
        str(filename or ""),
        re.IGNORECASE,
    )
    return match.groupdict() if match else None


def is_exposure_i2d_product(product, observation):
    if str(observation.get("obs_collection") or "").strip().upper() != "JWST":
        return False
    observation_id = observation.get("obsid", observation.get("observation_id"))
    parent_id = product.get("parent_obsid")
    if parent_id in (None, ""):
        parent_id = product.get("obsID")
    if observation_id in (None, "") or str(parent_id or "") != str(observation_id):
        return False
    if str(product.get("obs_collection") or "JWST").strip().upper() != "JWST":
        return False
    if str(product.get("productType") or "").strip().upper() != "SCIENCE":
        return False
    if not exposure_identifiers(product.get("productFilename")):
        return False
    try:
        level = float(product.get("calib_level"))
    except (TypeError, ValueError):
        return False
    if level != 2:
        return False
    if str(product.get("dataRights") or "").strip().upper() != "PUBLIC":
        return False
    try:
        uri = urlsplit(str(product.get("dataURI") or "").strip())
    except ValueError:
        return False
    if uri.scheme.lower() != "mast" or uri.netloc or not uri.path.lower().startswith("jwst/product/"):
        return False

    observation_filter = str(observation.get("filters") or "").strip().upper()
    product_filter = str(product.get("filters") or "").strip().upper()
    instrument = str(observation.get("instrument_name") or "").strip().upper()
    if not observation_filter or not instrument:
        return False
    product_instrument = str(product.get("instrument_name") or "").strip().upper()
    if product_instrument and product_instrument.split("/")[0] != instrument.split("/")[0]:
        return False
    if product_filter:
        product_parts = sorted(part.strip() for part in product_filter.split(";"))
        observation_parts = sorted(part.strip() for part in observation_filter.split(";"))
        if product_parts != observation_parts:
            return False
    return True