HST_INSTRUMENTS = {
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

TELESCOPE_INSTRUMENTS = {
    "JWST": {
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
        "detectors": {
            "MIRIMAGE": 100,
        },
    },
    "NIRISS": {
        "priority": 3,
        "detectors": {
            "NIS": 100,
        },
    },
},
    "Roman": {
        "WFI": {
            "priority": 1,
            "detectors": {f"SCA{number:02d}": 100 for number in range(1, 19)},
        },
    },
    "HST": HST_INSTRUMENTS,
    "Euclid": {
        "VIS": {"priority": 1, "detectors": {"VIS": 100}},
        "NISP": {"priority": 2, "detectors": {"NISP": 100}},
    },
    "Spitzer": {
        "IRAC": {
            "priority": 1,
            "detectors": {f"CH{number}": 100 for number in range(1, 5)},
        },
        "MIPS": {
            "priority": 2,
            "detectors": {"24": 100, "70": 80, "160": 60},
        },
        "IRS": {
            "priority": 3,
            "detectors": {"SL": 80, "LL": 80, "SH": 70, "LH": 70},
        },
    },
    "GALEX": {
        "GALEX": {"priority": 1, "detectors": {"FUV": 100, "NUV": 100}},
    },
    "TESS": {
        "PHOTOMETER": {
            "priority": 1,
            "detectors": {f"CCD{number}": 100 for number in range(1, 5)},
        },
    },
    "Kepler": {
        "PHOTOMETER": {"priority": 1, "detectors": {"CCD": 100}},
    },
    "Chandra": {
        "ACIS": {"priority": 1, "detectors": {"ACIS-I": 100, "ACIS-S": 90}},
        "HRC": {"priority": 2, "detectors": {"HRC-I": 80, "HRC-S": 70}},
    },
    "XMM": {
        "EPIC": {"priority": 1, "detectors": {"PN": 100, "MOS1": 90, "MOS2": 90}},
        "OM": {"priority": 2, "detectors": {"OPTICAL": 70}},
        "RGS": {"priority": 3, "detectors": {"RGS1": 60, "RGS2": 60}},
    },
    "FUSE": {
        "FUSE": {"priority": 1, "detectors": {"LWRS": 80, "MDRS": 80, "HIRS": 60}},
    },
}

# Each entry is (filename substring, preference score); larger scores rank first.
FILE_TYPE_SCORES = {
    "JWST": (
        ("_i2d.fits", 100),
        ("_cal.fits", 85),
    ),
    "Roman": (
        ("mosaic", 100),
        ("coadd", 95),
        ("calibrated", 80),
    ),
    "HST": (
        ("_drc.fits", 100),
        ("_drz.fits", 95),
        ("_flc.fits", 85),
        ("_flt.fits", 80),
    ),
    "Euclid": (
        ("le3", 100),
        ("mosaic", 95),
        ("coadd", 90),
        ("mer", 80),
        ("calibrated", 70),
    ),
    "Spitzer": (
        ("_pbcd.fits", 100),
        ("_bcd.fits", 85),
    ),
    "GALEX": (
        ("coadd", 100),
        ("intensity_map", 90),
        ("intensity", 80),
    ),
    "TESS": (
        ("_ffic.fits", 100),
    ),
    "Kepler": (
        ("ffi", 100),
        ("image", 80),
    ),
    "Chandra": (
        ("image", 100),
    ),
    "XMM": (
        ("image", 100),
    ),
    "FUSE": (),
}

MISSION_ALIASES = {
    "JWST": ("JWST",),
    "Roman": ("ROMAN", "NANCY GRACE ROMAN"),
    "HST": ("HST", "HUBBLE"),
    "Euclid": ("EUCLID",),
    "Spitzer": ("SPITZER",),
    "GALEX": ("GALEX",),
    "TESS": ("TESS",),
    "Kepler": ("KEPLER",),
    "Chandra": ("CHANDRA",),
    "XMM": ("XMM",),
    "FUSE": ("FUSE",),
}


def telescope_key(value):
    collection = str(value or "").strip().upper()
    return next(
        (
            telescope for telescope, aliases in MISSION_ALIASES.items()
            if any(alias in collection for alias in aliases)
        ),
        None,
    )


def product_type_score(telescope, filename):
    key = telescope_key(telescope)
    if key is None:
        return 0
    filename = str(filename or "").lower()
    return max(
        (
            score for pattern, score in FILE_TYPE_SCORES.get(key, ())
            if pattern.lower() in filename
        ),
        default=0,
    )


def instrument_score(telescope, instrument_name):
    key = telescope_key(telescope)
    if key is None:
        return 0
    name = str(instrument_name or "").upper()
    instruments = TELESCOPE_INSTRUMENTS.get(key, {})
    for instrument, details in instruments.items():
        if instrument.upper() not in name:
            continue
        detector_scores = [
            score for detector, score in details["detectors"].items()
            if detector.strip().upper() in name
        ]
        instrument_score = max(0, 100 - (details["priority"] - 1) * 10)
        detector_score = max(detector_scores, default=100)
        return round((instrument_score + detector_score) / 2)
    return 0

def is_imaging_product(product):
    """
    Filtre astrophotographique par mission.

    Conserve les images scientifiques calibrées adaptées
    à la photographie astronomique et aux mosaïques Siril.

    Exclut spectres, spectrophotométrie, séries temporelles,
    données techniques, previews et calibrations.
    """

    mission = telescope_key(product.get("obs_collection", ""))

    filename = str(
        product.get("productFilename", "")
    ).lower()

    dataproduct_type = str(
        product.get("dataproduct_type", "")
    ).upper()

    product_type = str(
        product.get("productType", "")
    ).upper()

    subgroup = str(
        product.get("productSubGroupDescription", "")
    ).upper()

    instrument = str(
        product.get("instrument_name", "")
    ).upper()

    description = str(
        product.get("description", "")
    ).lower()

    # --------------------------------------------------
    # 1. Exclusion globale des produits techniques
    # --------------------------------------------------

    excluded_product_types = {
        "CALIBRATION",
        "BIAS",
        "DARK",
        "FLAT",
        "WAVECAL",
        "NOISE",
        "WEIGHT",
        "AUXILIARY",
        "INFO",
        "CATALOG",
        "LIGHTCURVE",
        "TARGETPIXELS",
        "PREVIEW",
        "PREVIEW_FULL",
        "PREVIEW_1D",
        "PREVIEW_2D",
        "THUMBNAIL",
        "PREVIEW_THUMB",
        "WEBSERVICE",
    }

    if product_type in excluded_product_types:
        return False

    # --------------------------------------------------
    # 2. Niveau de calibration
    # --------------------------------------------------

    calib_level = product.get("calib_level")

    if calib_level is not None:
        try:
            if int(calib_level) < 2:
                return False
        except (ValueError, TypeError):
            pass

    # --------------------------------------------------
    # 3. Exclusion des données non imagées
    # --------------------------------------------------

    excluded_dataproduct_types = {
        "SPECTRUM",
        "SED",
        "TIMESERIES",
        "VISIBILITY",
        "EVENTLIST",
        "CATALOG",
        "ENGINEERING",
    }

    if dataproduct_type in excluded_dataproduct_types:
        return False

    # --------------------------------------------------
    # 4. Exclusion des produits spectroscopiques
    # --------------------------------------------------

    excluded_keywords = (
        "spectrum",
        "spectra",
        "spectrophot",
        "spectroscopy",
        "spectroscopic",
        "spec1d",
        "spec2d",
        "x1d",
        "x2d",
        "s1d",
        "s2d",
        "ifu",
        "grism",
        "grating",
        "wavecal",
        "wave_cal",
        "extracted",
        "extract",
        "timeseries",
        "time_series",
        "lightcurve",
        "light_curve",
        "eventlist",
        "event_list",
    )

    text_to_check = " ".join(
        (filename, subgroup.lower(), description, instrument.lower())
    )

    if any(keyword in text_to_check for keyword in excluded_keywords):
        return False

    # --------------------------------------------------
    # 5. Règles spécifiques par mission
    # --------------------------------------------------

    if mission == "HST":

        # Produits scientifiques d'imagerie Hubble
        valid_suffixes = (
            "_drz.fits",
            "_drc.fits",
            "_drw.fits",
            "_flt.fits",
            "_flc.fits",
        )

        if filename.endswith(valid_suffixes):
            return True

        # Exclure les produits intermédiaires WFPC2
        if any(
            suffix in filename
            for suffix in (
                "_c1f.fits",
                "_c1m.fits",
                "_d0f.fits",
                "_d0m.fits",
            )
        ):
            return False

        return dataproduct_type == "IMAGE"

    elif mission == "JWST":

        # Produits d'imagerie combinée
        if filename.endswith("_i2d.fits"):
            return True

        # Images calibrées individuelles
        if filename.endswith("_cal.fits"):
            return dataproduct_type == "IMAGE"

        # Rejeter les autres produits JWST
        return False

    elif mission == "Roman":

        return (
            dataproduct_type == "IMAGE"
            and filename.endswith(".fits")
        )

    elif mission == "Euclid":

        return (
            dataproduct_type == "IMAGE"
            and filename.endswith(".fits")
        )

    elif mission == "Spitzer":

        valid_suffixes = (
            "_pbcd.fits",
            "_bcd.fits",
        )

        return (
            dataproduct_type == "IMAGE"
            and filename.endswith(valid_suffixes)
        )

    elif mission == "GALEX":

        return dataproduct_type == "IMAGE"

    elif mission in ("TESS", "Kepler"):

        return (
            dataproduct_type == "IMAGE"
            and filename.endswith(".fits")
        )

    elif mission == "Chandra":

        # Imagerie X uniquement
        return (
            dataproduct_type == "IMAGE"
            and "ACIS" in instrument
        )

    elif mission == "XMM":

        # Imagerie X EPIC ou imagerie optique OM
        return (
            dataproduct_type == "IMAGE"
            and any(name in instrument for name in ("EPIC", "OM"))
        )

    # --------------------------------------------------
    # 6. Mission inconnue : filtre générique prudent
    # --------------------------------------------------

    return (
        dataproduct_type == "IMAGE"
        and filename.endswith(".fits")
    )

def product_quality_score(product):
    """
    Classe les produits scientifiques par qualité et intérêt photo.
    Plus le score est élevé, plus le produit est prioritaire.
    """

    mission = telescope_key(product.get("obs_collection", ""))

    filename = str(
        product.get("productFilename", "")
    ).lower()

    dataproduct_type = str(
        product.get("dataproduct_type", "")
    ).upper()

    product_type = str(
        product.get("productType", "")
    ).upper()

    instrument = str(
        product.get("instrument_name", "")
    ).upper()

    if not is_imaging_product(product):
        return 0

    if dataproduct_type != "IMAGE":
        return 0

    # JWST
    if mission == "JWST":
        if filename.endswith("_i2d.fits"):
            return 100
        if filename.endswith("_cal.fits"):
            return 70

    # Hubble
    elif mission == "HST":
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

    # Roman
    elif mission == "Roman":
        if "mosaic" in filename:
            return 100
        if "coadd" in filename:
            return 95
        return 70

    # Euclid
    elif mission == "Euclid":
        if "le3" in filename:
            return 100
        if "mosaic" in filename:
            return 95
        if "coadd" in filename:
            return 90
        if "mer" in filename:
            return 80
        return 70

    # Spitzer
    elif mission == "Spitzer":
        if filename.endswith("_pbcd.fits"):
            return 100
        if filename.endswith("_bcd.fits"):
            return 70

    # GALEX
    elif mission == "GALEX":
        if "coadd" in filename:
            return 100
        return 80

    # TESS / Kepler
    elif mission in ("TESS", "Kepler"):
        return 70

    # Chandra / XMM
    elif mission in ("Chandra", "XMM"):
        return 70

    return 50