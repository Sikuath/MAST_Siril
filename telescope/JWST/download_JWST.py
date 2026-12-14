"""Règles JWST pour sélectionner et classer les produits à télécharger."""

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