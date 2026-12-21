import json
import re
from pathlib import Path

import numpy as np
from astropy.wcs import WCS

from core.lrvb import common_mask, save_rgb_channels
from core import siril


CHANNELS = ("Courte", "Moyenne", "Longue")
COEFFICIENT_LABELS = ("R : longue", "R : moyenne", "V : moyenne", "V : courte", "B : courte")
PRESETS = {
    "Équilibrée": (0.7, 0.3, 0.6, 0.4, 1.0),
    "Courtes renforcées": (0.0, 0.15, 0.3, 0.7, 1.0),
    "Courtes douces": (0.0, 0.1, 0.6, 0.4, 1.0),
    "Moyennes renforcées": (0.2, 0.8, 0.8, 0.2, 0.8),
    "Courtes dominantes": (0.0, 0.1, 0.0, 1.0, 1.0),
    "Transitions douces": (0.5, 0.5, 0.5, 0.5, 1.0),
    "Or et bleu": (1.0, 0.0, 0.5, 0.5, 1.0),
    "Cyan et orange": (0.9, 0.1, 0.3, 0.7, 1.0),
    "Hubble (SHO)": (0.8, 0.2, 0.7, 0.3, 1.0),
    "Foraxx Pro": (0.6, 0.4, 0.4, 0.6, 1.0),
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


def compose_palette(layers, coefficients, gpu=None):
    coefficients = validate_coefficients(coefficients)
    if len(layers) != 3 or any(layer.shape != layers[0].shape for layer in layers):
        raise ValueError("Trois couches alignées sur la même grille sont nécessaires.")
    if gpu is not None:
        return gpu.compose(layers, coefficients)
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
        coefficients = validate_coefficients(coefficients)
        duplicate = next(
            (existing_name for existing_name, existing in result.items()
             if existing == coefficients),
            None,
        )
        if duplicate is not None:
            raise ValueError(
                f"Cette combinaison de coefficients existe déjà dans la palette « {duplicate} »."
            )
        result[name] = coefficients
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
        duplicate = next(
            (
                existing_name
                for existing_name, existing in palettes.items()
                if existing == coefficients
            ),
            None,
        )
        if duplicate is not None:
            raise ValueError(
                f"Cette combinaison de coefficients existe déjà dans la palette « {duplicate} »."
            )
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


def _object_name_from_header(reference_header):
    unavailable = {"", "UNKNOWN", "NONE", "N/A"}
    for keyword in ("OBJECT", "TARGNAME"):
        object_name = str(reference_header.get(keyword) or "").strip()
        if object_name and object_name.upper() not in unavailable:
            return object_name
    raise ValueError(
        "Nom d’objet absent des en-têtes FITS ; impossible de nommer les fichiers."
    )


def _filename_component(value, label):
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip()).strip("_")
    if not cleaned:
        raise ValueError(f"Le nom {label} ne permet pas de créer un nom de fichier.")
    return cleaned


def save_palette_rgb(
    output_folder, rgb, reference_header, paths, coefficients, palette_name,
    luminance=None,
):
    coefficients = validate_coefficients(coefficients)
    if len(paths) != len(CHANNELS):
        raise ValueError("Trois sources sont nécessaires pour l'export.")
    object_name = _object_name_from_header(reference_header)
    telescope = str(reference_header.get("TELESCOP") or "").strip()
    if telescope.upper() in {"", "UNKNOWN", "NONE", "N/A"}:
        raise ValueError("Nom du télescope absent de l’en-tête FITS de référence.")
    output_folder = Path(output_folder).expanduser()
    if not output_folder.is_dir():
        raise ValueError(f"Le dossier de sortie n’existe pas : {output_folder}")
    prefix = output_folder / (
        f"{_filename_component(telescope, 'du télescope')}_"
        f"{_filename_component(object_name, 'de l’objet')}"
    )
    header = WCS(reference_header).celestial.to_header()
    header["OBJECT"] = object_name
    header["TELESCOP"] = telescope
    safe_name = palette_name.encode("ascii", "backslashreplace").decode("ascii")
    header.add_history(f"Infrared false-color palette: {safe_name}")
    header.add_history("Negative output values clipped to zero; not photometric.")
    for channel, source in zip(CHANNELS, paths):
        source_name = Path(source).name.encode("ascii", "backslashreplace").decode("ascii")
        header.add_history(f"{channel}: {source_name}")
    header.add_history("Coefficients R-long R-mid G-mid G-short B-short: "
                       + " ".join(f"{value:g}" for value in coefficients))
    return save_rgb_channels(prefix, rgb, header, luminance=luminance, extension=".fit")


def luminance_from_band(layer, reference_header, source, unit):
    header = WCS(reference_header).celestial.to_header()
    for keyword in ("OBJECT", "TARGNAME", "TELESCOP"):
        if reference_header.get(keyword):
            header[keyword] = reference_header[keyword]
    if unit:
        header["BUNIT"] = unit
    source_name = Path(source).name.encode("ascii", "backslashreplace").decode("ascii")
    header.add_history(f"Luminance: aligned input band {source_name}")
    header.add_history("No palette mixing or display stretch applied.")
    return layer, header
