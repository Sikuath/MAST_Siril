import json
from pathlib import Path

import numpy as np
from astropy.wcs import WCS

from core.lrvb import common_mask, save_rgb_channels
from core import siril


CHANNELS = ("Courte", "Moyenne", "Longue")
COEFFICIENT_LABELS = ("R : longue", "R : moyenne", "V : moyenne", "V : courte", "B : courte")
PRESETS = {
    "Équilibrée": (0.8, 0.2, 0.7, 0.3, 1.0),
    "Courtes renforcées": (0.0, 0.15, 0.3, 0.7, 1.0),
    "Courtes douces": (0.0, 0.1, 0.6, 0.4, 1.0),
    "Moyennes renforcées": (0.2, 0.8, 0.8, 0.2, 0.8),
    "Courtes dominantes": (0.0, 0.1, 0.0, 1.0, 1.0),
    "Transitions douces": (0.6, 0.4, 0.4, 0.6, 1.0),
    "Or et bleu": (1.0, 0.0, 0.5, 0.5, 1.0),
    "Cyan et orange": (0.9, 0.1, 0.3, 0.7, 1.0),
}


def validate_coefficients(coefficients):
    if (
        not isinstance(coefficients, (tuple, list))
        or len(coefficients) != 5
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not np.isfinite(value)
            or not 0 <= value <= 1
            for value in coefficients
        )
    ):
        raise ValueError("Une palette doit contenir cinq coefficients entre 0 et 1.")
    return tuple(float(value) for value in coefficients)


def compose_palette(layers, coefficients):
    coefficients = validate_coefficients(coefficients)
    if len(layers) != 3 or any(layer.shape != layers[0].shape for layer in layers):
        raise ValueError("Trois couches alignées sur la même grille sont nécessaires.")
    short, middle, long = layers
    r_long, r_middle, g_middle, g_short, b_short = coefficients
    rgb = np.empty((3, *short.shape), dtype=np.float32)
    rgb[0] = r_long * long + r_middle * middle
    rgb[1] = g_middle * middle + g_short * short
    rgb[2] = b_short * short
    np.maximum(rgb, 0, out=rgb)
    rgb[:, ~common_mask(layers)] = np.nan
    return rgb


def _validate_palettes(data):
    if not isinstance(data, dict):
        raise ValueError("Le fichier de palettes doit contenir un objet JSON.")
    result = {}
    for name, coefficients in data.items():
        if not isinstance(name, str) or not name.strip() or name in PRESETS:
            raise ValueError("Nom de palette personnelle invalide ou réservé.")
        result[name] = validate_coefficients(coefficients)
    return result


def _palettes_from_config(config):
    palettes = _validate_palettes(config.get("personal_palettes", {}))
    imported = config.get("legacy_palettes_imported", False)
    if not isinstance(imported, bool):
        raise ValueError("Indicateur d'import des anciennes palettes invalide.")
    if imported:
        return palettes, False
    legacy = Path.home() / ".config" / "MAST_Siril" / "palettes.json"
    try:
        file = legacy.open(encoding="utf-8")
    except FileNotFoundError:
        return palettes, False
    with file:
        old_palettes = _validate_palettes(json.load(file))
    for name, coefficients in old_palettes.items():
        if name in palettes and palettes[name] != coefficients:
            raise ValueError(f"Conflit entre les palettes personnelles « {name} ».")
        palettes[name] = coefficients
    config["personal_palettes"] = palettes
    config["legacy_palettes_imported"] = True
    return palettes, True


def load_palettes():
    with siril._CONFIG_LOCK:
        config = siril._read_config()
        palettes, migrated = _palettes_from_config(config)
        if migrated:
            siril._write_config(config)
    return palettes


def save_palette(name, coefficients):
    name = name.strip()
    if not name or name in PRESETS:
        raise ValueError("Choisissez un nom non vide différent des palettes prédéfinies.")
    coefficients = validate_coefficients(coefficients)
    with siril._CONFIG_LOCK:
        config = siril._read_config()
        palettes, _ = _palettes_from_config(config)
        if name in palettes:
            raise ValueError("Une palette personnelle porte déjà ce nom.")
        palettes[name] = coefficients
        config["personal_palettes"] = palettes
        siril._write_config(config)


def rename_palette(name, new_name):
    new_name = new_name.strip()
    if not new_name or new_name in PRESETS:
        raise ValueError("Choisissez un nom non vide différent des palettes prédéfinies.")
    with siril._CONFIG_LOCK:
        config = siril._read_config()
        palettes, _ = _palettes_from_config(config)
        if name not in palettes:
            raise ValueError("Cette palette personnelle n'existe plus.")
        if new_name in palettes:
            raise ValueError("Une palette personnelle porte déjà ce nom.")
        palettes[new_name] = palettes.pop(name)
        config["personal_palettes"] = palettes
        siril._write_config(config)


def delete_palette(name):
    with siril._CONFIG_LOCK:
        config = siril._read_config()
        palettes, _ = _palettes_from_config(config)
        if name not in palettes:
            raise ValueError("Cette palette personnelle n'existe plus.")
        del palettes[name]
        config["personal_palettes"] = palettes
        siril._write_config(config)


def save_palette_rgb(
    prefix, rgb, reference_header, paths, coefficients, palette_name,
    luminance=None,
):
    coefficients = validate_coefficients(coefficients)
    if len(paths) != len(CHANNELS):
        raise ValueError("Trois sources sont nécessaires pour l'export.")
    header = WCS(reference_header).celestial.to_header()
    if reference_header.get("OBJECT"):
        header["OBJECT"] = reference_header["OBJECT"]
    safe_name = palette_name.encode("ascii", "backslashreplace").decode("ascii")
    header.add_history(f"Infrared false-color palette: {safe_name}")
    header.add_history("Negative output values clipped to zero; not photometric.")
    for channel, source in zip(CHANNELS, paths):
        source_name = Path(source).name.encode("ascii", "backslashreplace").decode("ascii")
        header.add_history(f"{channel}: {source_name}")
    header.add_history("Coefficients R-long R-mid G-mid G-short B-short: "
                       + " ".join(f"{value:g}" for value in coefficients))
    return save_rgb_channels(prefix, rgb, header, luminance=luminance)


def luminance_from_band(layer, reference_header, source, unit):
    header = WCS(reference_header).celestial.to_header()
    if reference_header.get("OBJECT"):
        header["OBJECT"] = reference_header["OBJECT"]
    if unit:
        header["BUNIT"] = unit
    source_name = Path(source).name.encode("ascii", "backslashreplace").decode("ascii")
    header.add_history(f"Luminance: aligned input band {source_name}")
    header.add_history("No palette mixing or display stretch applied.")
    return layer, header
