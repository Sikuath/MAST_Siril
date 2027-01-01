from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import pixel_to_pixel, pixel_to_skycoord, proj_plane_pixel_scales
from reproject import reproject_interp


CHANNELS = ("L", "R", "V", "B")


def common_mask(layers):
    valid = np.isfinite(layers[0])
    for layer in layers[1:]:
        valid &= np.isfinite(layer)
    return valid


def load_mosaic(path):
    path = Path(path)
    with fits.open(path, memmap=False) as hdul:
        image = hdul[0]
        if image.data is None and len(hdul) > 1 and isinstance(hdul[1], fits.CompImageHDU):
            image = hdul[1]
        header = image.header.copy()
        if image.data is None or image.data.ndim != 2:
            raise ValueError(f"Image FITS 2D absente : {path}")
        data = np.asarray(image.data, dtype=np.float32)
    wcs = WCS(header).celestial
    if not wcs.has_celestial or wcs.pixel_n_dim != 2:
        raise ValueError(f"WCS céleste 2D absent : {path}")
    footprint_path = path.with_name(f"{path.stem}_footprint.fits")
    if footprint_path.exists():
        with fits.open(footprint_path, memmap=True) as hdul:
            footprint = hdul[0]
            if footprint.data is None and len(hdul) > 1 and isinstance(hdul[1], fits.CompImageHDU):
                footprint = hdul[1]
            if footprint.data is None or footprint.data.shape != data.shape:
                raise ValueError(f"Masque de couverture incompatible : {footprint_path}")
            footprint_wcs = WCS(footprint.header).celestial
            if not footprint_wcs.has_celestial or footprint_wcs.pixel_n_dim != 2:
                raise ValueError(f"WCS du masque de couverture absent : {footprint_path}")
            height, width = data.shape
            x = np.array([0, width - 1, 0, width - 1, (width - 1) / 2])
            y = np.array([0, 0, height - 1, height - 1, (height - 1) / 2])
            fx, fy = pixel_to_pixel(wcs, footprint_wcs, x, y)
            if not np.allclose(fx, x, rtol=0, atol=1e-4) or not np.allclose(
                fy, y, rtol=0, atol=1e-4
            ):
                raise ValueError(f"WCS du masque de couverture incompatible : {footprint_path}")
            weights = footprint.data
            data[~np.isfinite(weights) | (weights <= 0)] = np.nan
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


def pixel_scale(wcs):
    scales = np.asarray(proj_plane_pixel_scales(wcs), dtype=float)
    if scales.size != 2 or not np.isfinite(scales).all() or np.any(scales == 0):
        raise ValueError("Échelle de pixel céleste invalide.")
    return float(np.sqrt(np.prod(np.abs(scales))))


def align_mosaics(paths, channels=CHANNELS, reprojector=None):
    if not channels or len(paths) != len(channels):
        if channels == CHANNELS:
            raise ValueError("Sélectionnez une mosaïque pour chaque canal LRVB.")
        raise ValueError("Sélectionnez une mosaïque pour chaque couche.")

    loaded = {}
    for path in paths:
        path = Path(path)
        if path not in loaded:
            data, wcs, header = load_mosaic(path)
            try:
                area = sky_area(wcs, data.shape)
                scale = pixel_scale(wcs)
            except ValueError as exc:
                raise ValueError(f"{path} : {exc}") from exc
            loaded[path] = (data, wcs, header, area, scale)
    reference_index = max(
        range(len(paths)), key=lambda index: loaded[Path(paths[index])][3]
    )
    reference_path = Path(paths[reference_index])
    reference_data, reference_wcs, reference_source_header, _, reference_scale = (
        loaded[reference_path]
    )
    target_scale = max(item[4] for item in loaded.values())
    scale_factor = target_scale / reference_scale
    if scale_factor < 1 + 1e-6:
        scale_factor = 1.0
    reference_wcs = reference_wcs.deepcopy()
    if scale_factor > 1:
        reference_wcs.wcs.crpix = (
            (reference_wcs.wcs.crpix - 0.5) / scale_factor + 0.5
        )
        if reference_wcs.wcs.has_cd():
            reference_wcs.wcs.cd = reference_wcs.wcs.cd * scale_factor
        else:
            reference_wcs.wcs.cdelt = reference_wcs.wcs.cdelt * scale_factor
    output_shape = tuple(
        int(np.ceil(size / scale_factor)) for size in reference_data.shape
    )
    reference_header = reference_wcs.to_header(relax=True)
    for keyword in ("OBJECT", "TARGNAME", "TELESCOP"):
        if reference_source_header.get(keyword):
            reference_header[keyword] = reference_source_header[keyword]

    layers = []
    units = []
    aligned = {}
    for path in paths:
        path = Path(path)
        data, wcs, header, _, _ = loaded[path]
        units.append(str(header.get("BUNIT", "")).strip())
        if path not in aligned:
            if path == reference_path and scale_factor == 1:
                aligned[path] = data
            else:
                if reprojector is None:
                    projected, footprint = reproject_interp(
                        (data, wcs), reference_wcs, shape_out=output_shape
                    )
                else:
                    try:
                        projected, footprint = reprojector.reproject(
                            (data, wcs), reference_wcs, shape_out=output_shape
                        )
                    except reprojector.cl.Error as exc:
                        raise RuntimeError(f"Reprojection GPU impossible : {exc}") from exc
                projected = np.asarray(projected, dtype=np.float32)
                projected[footprint <= 0] = np.nan
                aligned[path] = projected
        layers.append(aligned[path])

    if not common_mask(layers).any():
        if channels == CHANNELS:
            raise ValueError("Les quatre couches n'ont aucun pixel valide en commun.")
        raise ValueError("Les couches n'ont aucun pixel valide en commun.")
    return layers, reference_header, units, channels[reference_index]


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


def save_rgb_channels(prefix, rgb, header, luminance=None, extension=".fits"):
    if rgb.ndim != 3 or rgb.shape[0] != 3:
        raise ValueError("Trois couches RVB sont nécessaires pour l'export.")
    if luminance is not None and luminance[0].shape != rgb.shape[1:]:
        raise ValueError("La luminance doit être alignée sur les couches RVB.")
    prefix = Path(prefix)
    if prefix.suffix.lower() in (".fits", ".fit", ".fts"):
        prefix = prefix.with_suffix("")
    channels = ("R", "V", "B") if luminance is None else ("R", "V", "B", "L")
    outputs = tuple(
        prefix.with_name(f"{prefix.name}_{channel}{extension}") for channel in channels
    )
    existing = [path for path in outputs if path.exists()]
    if existing:
        raise FileExistsError(f"Un ou plusieurs fichiers existent déjà : {existing[0]}")

    for channel, data, output in zip(("R", "V", "B"), rgb, outputs):
        channel_header = header.copy()
        channel_header.add_history(f"Channel {channel}")
        fits.PrimaryHDU(data=data, header=channel_header).writeto(output, overwrite=False)
    if luminance is not None:
        data, luminance_header = luminance
        fits.PrimaryHDU(data=data, header=luminance_header).writeto(outputs[-1], overwrite=False)
    return outputs


def save_rgb_layers(prefix, rgb, reference_header, paths, coefficients):
    if len(paths) != len(CHANNELS) or len(coefficients) != len(CHANNELS):
        raise ValueError("Quatre sources et quatre coefficients sont nécessaires.")
    header = WCS(reference_header).celestial.to_header()
    if reference_header.get("OBJECT"):
        header["OBJECT"] = reference_header["OBJECT"]
    header.add_history("LRVB channel scaled to weighted luminance.")
    header.add_history("Negative input values clipped to zero; not photometric.")
    for channel, source, coefficient in zip(CHANNELS, paths, coefficients):
        header.add_history(f"{channel}: {Path(source).name}; coefficient={coefficient:g}")
    return save_rgb_channels(prefix, rgb, header)
