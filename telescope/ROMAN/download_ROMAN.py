"""Règles Roman pour sélectionner et classer les produits à télécharger."""

import re


INSTRUMENTS = {
    "WFI": {
        "priority": 1,
        "detectors": {f"SCA{number:02d}": 100 for number in range(1, 19)},
    },
}

FILE_TYPE_SCORES = (
    ("_coadd.asdf", 100),
    ("_cal.asdf", 80),
    ("mosaic", 100),
    ("coadd", 95),
    ("calibrated", 80),
)

ASDF_SUFFIXES = ("_cal.asdf", "_coadd.asdf")


def is_asdf_product(filename):
    return str(filename or "").lower().endswith(ASDF_SUFFIXES)


def is_imaging_product(filename, dataproduct_type, filters):
    return (
        dataproduct_type == "IMAGE"
        and (filename.endswith(".fits") or is_asdf_product(filename))
        and not any(
            keyword in " ".join((filename, str(filters or "").lower()))
            for keyword in ("grism", "prism", "dark")
        )
    )


def product_quality_score(filename):
    if "mosaic" in filename:
        return 100
    if "coadd" in filename:
        return 95
    return 70


def primary_product(observation):
    if (
        str(observation.get("intentType") or "").strip().lower() != "science"
        or not str(observation.get("instrument_name") or "").upper().startswith("WFI")
    ):
        return None
    data_uri = str(observation.get("dataURL") or "")
    match = re.fullmatch(
        r"mast:ROMAN/product/([a-z0-9._-]+_(?:cal|coadd)\.asdf)",
        data_uri,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    return {
        "productType": "SCIENCE",
        "productFilename": match.group(1),
        "dataURI": data_uri,
        "dataRights": observation.get("dataRights"),
    }
