HST_INSTRUMENTS = {
    "ACS": {
        "priority": 1,
        "detectors": {
            "WFC": 100,
            "HRC": 70,
            "SBC": 60,
        },
    },
    "WFC3": {
        "priority": 2,
        "detectors": {
            "UVIS": 100,
            "IR": 80,
        },
    },
    "WFPC2": {
        "priority": 3,
        "detectors": {
            "PC": 80,
            "WF": 100,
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
    "STIS": {
        "priority": 5,
        "detectors": {
            "CCD": 70,
            "NUV-MAMA": 40,
            "FUV-MAMA": 40,
        },
    },
    "FOC": {
        "priority": 6,
        "detectors": {},
    },
}

TELESCOPE_INSTRUMENTS = {
    "JWST": {
        "NIRCAM": {"priority": 1, "detectors": {"SHORT": 100, "LONG": 100}},
        "NIRSPEC": {"priority": 2, "detectors": {"NRS1": 100, "NRS2": 100}},
        "MIRI": {"priority": 3, "detectors": {"IM": 100, "IMAGE": 100}},
        "NIRISS": {"priority": 4, "detectors": {"NIS": 100}},
        "FGS": {"priority": 5, "detectors": {"GUIDER": 70}},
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