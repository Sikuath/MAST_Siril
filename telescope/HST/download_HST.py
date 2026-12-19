"""Règles HST pour sélectionner et classer les produits à télécharger."""

INSTRUMENTS = {
    "ACS": {
        "priority": 1,
        "detectors": {
            "WFC": 100,   # Grand champ visible : choix principal
            "HRC": 65,    # Haute résolution, champ réduit
            "SBC": 50,    # Imagerie UV spécialisée
        },
    },
    "WFC3": {
        "priority": 2,
        "detectors": {
            "UVIS": 100,  # UV et visible : excellent choix
            "IR": 80,     # Infrarouge
        },
    },
    "WFPC2": {
        "priority": 3,
        "detectors": {
            "WF": 90,     # Grand champ
            "PC": 70,     # Haute résolution, champ réduit
        },
    },
    "NICMOS": {
        "priority": 4,
        "detectors": {
            "NIC1": 60,
            "NIC2": 70,
            "NIC3": 80,
        },
    },
    "FOC": {
        "priority": 5,
        "detectors": {
            "FOC": 50,
        },
    },
}

FILE_TYPE_SCORES = (
    ("_drc.fits", 100),
    ("_drz.fits", 95),
    ("_flc.fits", 85),
    ("_flt.fits", 80),
)


def is_imaging_product(filename):
    """Applique les critères HST après les contrôles communs aux missions."""
    valid_suffixes = (
        "_drz.fits",
        "_drc.fits",
        "_drw.fits",
        "_flt.fits",
        "_flc.fits",
    )
    uncompressed_filename = filename[:-3] if filename.endswith(".gz") else filename
    return uncompressed_filename.endswith(valid_suffixes)


def product_quality_score(filename):
    if filename.endswith("_drc.fits"):
        return 100
    if filename.endswith("_drz.fits"):
        return 95
    if filename.endswith("_drw.fits"):
        return 90
    if filename.endswith("_flc.fits"):
        return 70
    if filename.endswith("_flt.fits"):
        return 65
    return 50
