from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import pixel_to_skycoord
from reproject import reproject_interp


CHANNELS = ("L", "R", "V", "B")


def common_mask(layers):
    valid = np.isfinite(layers[0])
    for layer in layers[1:]:
        valid &= np.isfinite(layer)
    return valid


def load_mosaic(path):
    with fits.open(path, memmap=False) as hdul:
        header = hdul[0].header.copy()
        if hdul[0].data is None or hdul[0].data.ndim != 2:
            raise ValueError(f"Image FITS 2D absente : {path}")
        data = np.asarray(hdul[0].data, dtype=np.float32)
    wcs = WCS(header).celestial
    if not wcs.has_celestial or wcs.pixel_n_dim != 2:
        raise ValueError(f"WCS céleste 2D absent : {path}")
    if not np.isfinite(data).any():
        raise ValueError(f"Aucun pixel valide : {path}")
    return data, wcs, header


def sky_area(wcs, shape):
    height, width = shape
    x_edge = np.linspace(-0.5, width - 0.5, 17)
    y_edge = np.linspace(-0.5, height - 0.5, 17)
    x = np.concatenate((
        x_edge[:-1],
        np.full(16, width - 0.5),
        x_edge[:0:-1],
        np.full(16, -0.5),
    ))
    y = np.concatenate((
        np.full(16, -0.5),
        y_edge[:-1],
        np.full(16, height - 0.5),
        y_edge[:0:-1],
    ))
    boundary = pixel_to_skycoord(x, y, wcs, origin=0).cartesian.xyz.value.T
    center = pixel_to_skycoord(
        (width - 1) / 2, (height - 1) / 2, wcs, origin=0
    ).cartesian.xyz.value
    if not np.isfinite(boundary).all() or not np.isfinite(center).all():
        raise ValueError("Impossible de déterminer l'emprise céleste de la mosaïque.")
    following = np.roll(boundary, -1, axis=0)
    numerator = np.abs(np.einsum("ij,j->i", np.cross(boundary, following), center))
    denominator = (
        1 + boundary @ center + following @ center
        + np.einsum("ij,ij->i", boundary, following)
    )
    area = float(np.sum(2 * np.arctan2(numerator, denominator)))
    if not 0 < area < 2 * np.pi:
        raise ValueError("Emprise céleste invalide pour la mosaïque.")
    return area


def align_mosaics(paths):
    if len(paths) != len(CHANNELS):
        raise ValueError("Sélectionnez une mosaïque pour chaque canal LRVB.")

    loaded = {}
    for path in paths:
        path = Path(path)
        if path not in loaded:
            data, wcs, header = load_mosaic(path)
            try:
                area = sky_area(wcs, data.shape)
            except ValueError as exc:
                raise ValueError(f"{path} : {exc}") from exc
            loaded[path] = (data, wcs, header, area)
    reference_index = max(
        range(len(paths)), key=lambda index: loaded[Path(paths[index])][3]
    )
    reference_path = Path(paths[reference_index])
    reference_data, reference_wcs, reference_header, _ = loaded[reference_path]
    layers = []
    units = []
    aligned = {reference_path: reference_data}
    for path in paths:
        path = Path(path)
        data, wcs, header, _ = loaded[path]
        units.append(str(header.get("BUNIT", "")).strip())
        if path not in aligned:
            data, footprint = reproject_interp(
                (data, wcs), reference_wcs, shape_out=reference_data.shape
            )
            data = np.asarray(data, dtype=np.float32)
            data[footprint <= 0] = np.nan
            aligned[path] = data
        layers.append(aligned[path])

    if not common_mask(layers).any():
        raise ValueError("Les quatre couches n'ont aucun pixel valide en commun.")
    return layers, reference_header, units, CHANNELS[reference_index]


def compose_lrvb(layers, coefficients):
    if len(layers) != len(CHANNELS) or len(coefficients) != len(CHANNELS):
        raise ValueError("Quatre couches et quatre coefficients sont nécessaires.")
    if any(not np.isfinite(value) or value < 0 for value in coefficients):
        raise ValueError("Les coefficients doivent être positifs ou nuls.")
    if any(layer.shape != layers[0].shape for layer in layers):
        raise ValueError("Les couches doivent être alignées sur la même grille.")

    valid = common_mask(layers)
    rgb = np.empty((3, *layers[0].shape), dtype=np.float32)
    for output, layer, coefficient in zip(rgb, layers[1:], coefficients[1:]):
        np.maximum(layer, 0, out=output)
        output *= coefficient
    intensity = rgb.mean(axis=0)
    luminance = np.maximum(layers[0], 0) * coefficients[0]
    np.divide(luminance, intensity, out=intensity, where=intensity > 0)
    rgb *= intensity
    rgb[:, ~valid] = np.nan
    return rgb


def preview_white_level(rgb):
    finite = rgb[np.isfinite(rgb)]
    if not finite.size:
        raise ValueError("Aucun pixel valide à afficher.")
    return float(np.percentile(finite, 99.5))


def preview_rgb(rgb, white_level):
    if white_level <= 0:
        return np.zeros((*rgb.shape[1:], 3), dtype=np.uint8)
    scaled = np.nan_to_num(rgb, nan=0.0, posinf=0.0, neginf=0.0)
    scaled = np.arcsinh(np.maximum(scaled, 0) / white_level * 10) / np.arcsinh(10)
    return np.moveaxis((np.clip(scaled, 0, 1) * 255).astype(np.uint8), 0, -1)


def save_rgb(path, rgb, reference_header, paths, coefficients):
    header = WCS(reference_header).celestial.to_header()
    header["CTYPE3"] = "RGB"
    header["CRPIX3"] = 1.0
    header["CRVAL3"] = 1.0
    header["CDELT3"] = 1.0
    header["WCSAXES"] = 3
    if reference_header.get("OBJECT"):
        header["OBJECT"] = reference_header["OBJECT"]
    header.add_history("LRVB composition: RGB scaled to weighted luminance.")
    header.add_history("Negative input values clipped to zero; not photometric.")
    for channel, source, coefficient in zip(CHANNELS, paths, coefficients):
        header.add_history(f"{channel}: {Path(source).name}; coefficient={coefficient:g}")
    fits.PrimaryHDU(data=rgb, header=header).writeto(path, overwrite=False)
