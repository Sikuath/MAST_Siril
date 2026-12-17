import json
import os
import tempfile
from pathlib import Path

import numpy as np
from astropy.wcs import WCS

from core.lrvb import common_mask, save_rgb_channels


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


def palette_file():
    return Path.home() / ".config" / "MAST_Siril" / "palettes.json"


def load_palettes(path):
    path = Path(path)
    try:
        file = path.open(encoding="utf-8")
    except FileNotFoundError:
        return {}
    with file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError("Le fichier de palettes doit contenir un objet JSON.")
    result = {}
    for name, coefficients in data.items():
        if not isinstance(name, str) or not name.strip() or name in PRESETS:
            raise ValueError("Nom de palette personnelle invalide ou réservé.")
        result[name] = validate_coefficients(coefficients)
    return result


def save_palette(path, name, coefficients):
    name = name.strip()
    if not name or name in PRESETS:
        raise ValueError("Choisissez un nom non vide différent des palettes prédéfinies.")
    coefficients = validate_coefficients(coefficients)
    path = Path(path)
    palettes = load_palettes(path)
    if name in palettes:
        raise ValueError("Une palette personnelle porte déjà ce nom.")
    palettes[name] = coefficients
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            json.dump(palettes, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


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
