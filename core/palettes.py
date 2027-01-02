import json
import re
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from core.lrvb import common_mask, save_rgb_channels
from core import siril


# Ordre des couches : longueurs d'onde croissantes.
CHANNELS = ("B", "V", "R")
COEFFICIENT_LABELS = ("R : canal R", "R : canal V", "V : canal V", "V : canal B", "B : canal B")
PRESETS = {
    "Équilibrée": (0.7, 0.3, 0.6, 0.4, 1.0),
    "B renforcé": (0.0, 0.15, 0.3, 0.7, 1.0),
    "B doux": (0.0, 0.1, 0.6, 0.4, 1.0),
    "V renforcé": (0.2, 0.8, 0.8, 0.2, 0.8),
    "B dominant": (0.0, 0.1, 0.0, 1.0, 1.0),
    "Transitions douces": (0.5, 0.5, 0.5, 0.5, 1.0),
    "Or et bleu": (1.0, 0.0, 0.5, 0.5, 1.0),
    "Cyan et orange": (0.9, 0.1, 0.3, 0.7, 1.0),
    "Hubble (SHO)": (0.8, 0.2, 0.7, 0.3, 1.0),
    "Foraxx Pro": (0.6, 0.4, 0.4, 0.6, 1.0),
}
# Couleurs par défaut, de la plus petite à la plus grande longueur d'onde.
FOUR_FILTER_COLORS = (
    ("Bleu", "#0000FF"),
    ("Cyan", "#00FFFF"),
    ("Orange", "#FF8000"),
    ("Rouge", "#FF0000"),
)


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


def _color_components(color):
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError(f"Couleur invalide : {color}")
    return np.array([int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)], dtype=np.float32)


def filter_levels(layers):
    """Noir et blanc de chaque filtre, pour comparer des niveaux très différents."""
    valid = common_mask(layers)
    levels = []
    for layer in layers:
        black, white = (float(value) for value in np.percentile(layer[valid], (1, 99.5)))
        if white <= black:
            black, white = 0.0, white if white > 0 else 1.0
        levels.append((black, white))
    return levels


def compose_four_filters(layers, colors, intensities, levels):
    if not len(layers) == len(colors) == len(intensities) == len(levels) == 4:
        raise ValueError("Quatre couches, couleurs et intensités sont nécessaires.")
    if any(layer.shape != layers[0].shape for layer in layers):
        raise ValueError("Les couches doivent être alignées sur la même grille.")
    components = [_color_components(color) for color in colors]
    # Indépendant des intensités, pour que les curseurs restent efficaces.
    scale = float(np.sum(components, axis=0).max())
    if scale == 0:
        raise ValueError("Choisissez au moins une couleur autre que le noir.")
    rgb = np.zeros((3, *layers[0].shape), dtype=np.float32)
    for layer, color, intensity, (black, white) in zip(
        layers, components, intensities, levels
    ):
        normalized = np.maximum((layer - black) / (white - black), 0) * (intensity / scale)
        for channel, weight in zip(rgb, color):
            if weight:
                channel += weight * normalized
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


def _output_target(output_folder, reference_header):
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
    return prefix, header


def save_lrvb_image(
    output_folder, rgb, reference_header, paths, coefficients, palette_name,
    luminance_weight,
):
    coefficients = validate_coefficients(coefficients)
    if rgb.ndim != 3 or rgb.shape[0] != 3 or len(paths) != 4:
        raise ValueError("Une image couleur et quatre sources L, R, V, B sont nécessaires.")
    prefix, header = _output_target(output_folder, reference_header)
    output = prefix.with_name(f"{prefix.name}_LRVB.fit")
    safe_name = palette_name.encode("ascii", "backslashreplace").decode("ascii")
    header.add_history(f"LRVB color image, palette: {safe_name}")
    header.add_history("Negative values clipped to zero; not photometric.")
    for channel, source in zip("LRVB", paths):
        source_name = Path(source).name.encode("ascii", "backslashreplace").decode("ascii")
        header.add_history(f"{channel}: {source_name}")
    header.add_history(f"Luminance weight: {luminance_weight:g}")
    header.add_history("Coefficients R<-R R<-V V<-V V<-B B<-B: "
                       + " ".join(f"{value:g}" for value in coefficients))
    # overwrite=False : un fichier existant lève une erreur au lieu d'être écrasé.
    fits.PrimaryHDU(data=rgb, header=header).writeto(output, overwrite=False)
    return output


def save_four_filter_image(
    output_folder, rgb, reference_header, paths, colors, intensities, levels,
):
    if rgb.ndim != 3 or rgb.shape[0] != 3 or len(paths) != 4:
        raise ValueError("Une image couleur et quatre sources sont nécessaires.")
    prefix, header = _output_target(output_folder, reference_header)
    output = prefix.with_name(f"{prefix.name}_4F.fit")
    header.add_history("Four-filter false-color image; balanced levels, not photometric.")
    for number, (source, color, intensity, (black, white)) in enumerate(
        zip(paths, colors, intensities, levels), start=1
    ):
        source_name = Path(source).name.encode("ascii", "backslashreplace").decode("ascii")
        header.add_history(f"Filter {number}: {source_name}")
        header.add_history(
            f"Filter {number}: color={color} intensity={intensity:g} "
            f"black={black:g} white={white:g}"
        )
    fits.PrimaryHDU(data=rgb, header=header).writeto(output, overwrite=False)
    return output


def save_palette_rgb(
    output_folder, rgb, reference_header, paths, coefficients, palette_name,
):
    coefficients = validate_coefficients(coefficients)
    if len(paths) != len(CHANNELS):
        raise ValueError("Trois sources sont nécessaires pour l'export.")
    prefix, header = _output_target(output_folder, reference_header)
    safe_name = palette_name.encode("ascii", "backslashreplace").decode("ascii")
    header.add_history(f"Infrared false-color palette: {safe_name}")
    header.add_history("Negative output values clipped to zero; not photometric.")
    for channel, source in zip(CHANNELS, paths):
        source_name = Path(source).name.encode("ascii", "backslashreplace").decode("ascii")
        header.add_history(f"{channel}: {source_name}")
    header.add_history("Coefficients R<-R R<-V V<-V V<-B B<-B: "
                       + " ".join(f"{value:g}" for value in coefficients))
    return save_rgb_channels(prefix, rgb, header, extension=".fit")
