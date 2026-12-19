#!/usr/bin/env python3
"""Conversion des images scientifiques Roman ASDF vers FITS."""

import argparse
import hashlib
import os
import tempfile
from pathlib import Path

import numpy as np
import roman_datamodels
from astropy.io import fits
from astropy.wcs import WCS
from roman_datamodels.datamodels import ImageModel, MosaicModel


MAX_WCS_ERROR_PIXELS = 0.1


def _check_cancelled(cancellation):
    if cancellation is not None:
        cancellation.check()


def _source_digest(path, cancellation):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while True:
            _check_cancelled(cancellation)
            chunk = source.read(8 * 1024 * 1024)
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)


def _source_identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _fits_wcs(gwcs, shape):
    if (
        gwcs is None
        or tuple(gwcs.world_axis_physical_types) != ("pos.eq.ra", "pos.eq.dec")
        or tuple(gwcs.world_axis_units) != ("deg", "deg")
    ):
        raise ValueError("WCS céleste Roman 2D absent ou incompatible.")
    height, width = shape
    header = gwcs.to_fits_sip(
        bounding_box=((-0.5, width - 0.5), (-0.5, height - 0.5)),
        max_pix_error=MAX_WCS_ERROR_PIXELS,
        max_inv_pix_error=MAX_WCS_ERROR_PIXELS,
    )
    wcs = WCS(header).celestial
    if not wcs.has_celestial or wcs.pixel_n_dim != 2:
        raise ValueError("Le WCS FITS produit n'est pas céleste et bidimensionnel.")
    x, y = np.meshgrid(
        np.linspace(-0.5, width - 0.5, 33),
        np.linspace(-0.5, height - 0.5, 33),
    )
    ra, dec = gwcs.pixel_to_world_values(x, y)
    fits_x, fits_y = wcs.all_world2pix(ra, dec, 0, quiet=True)
    error = np.hypot(fits_x - x, fits_y - y)
    if not np.isfinite(error).all():
        raise ValueError("Impossible de vérifier le WCS FITS sur toute la grille.")
    max_error = float(np.max(error))
    if max_error > MAX_WCS_ERROR_PIXELS:
        raise ValueError(
            f"Erreur WCS FITS de {max_error:.4f} pixel, supérieure à "
            f"{MAX_WCS_ERROR_PIXELS} pixel."
        )
    header["GWERRPX"] = (max_error, "Max GWCS/FITS error on validation grid (pixel)")
    return header


def _science_unit(model):
    steps = model.meta.get("cal_step") or {}
    flux = str(steps.get("flux") or "").upper()
    if flux == "COMPLETE":
        return "MJy/sr"
    if isinstance(model, ImageModel) and flux in {"INCOMPLETE", "SKIPPED", "N/A"}:
        return "DN/s"
    raise ValueError("Unité de l'image Roman indéterminable : étape flux non vérifiable.")


def _existing_conversion_matches(path, digest):
    try:
        with fits.open(path, memmap=True) as hdul:
            hdu = hdul[0]
            return (
                hdu.header.get("ROMCONV") is True
                and hdu.header.get("ASDFSHA") == digest
                and hdu.header.get("GWERRPX", float("inf")) <= MAX_WCS_ERROR_PIXELS
                and hdu.data is not None
                and hdu.data.ndim == 2
                and WCS(hdu.header).celestial.has_celestial
                and hdu.verify_checksum() == 1
                and hdu.verify_datasum() == 1
            )
    except (OSError, ValueError, TypeError, IndexError):
        return False


def convert_roman_asdf(source, cancellation=None):
    source = Path(source)
    if not source.name.lower().endswith(("_cal.asdf", "_coadd.asdf")):
        raise ValueError("Une image Roman _cal.asdf ou _coadd.asdf est requise.")
    output = source.with_suffix(".fits")
    source_identity = _source_identity(source)
    digest = _source_digest(source, cancellation)
    if _source_identity(source) != source_identity:
        raise RuntimeError(f"Le fichier ASDF a changé pendant sa lecture : {source}")
    if output.exists():
        if _existing_conversion_matches(output, digest):
            _check_cancelled(cancellation)
            if _source_identity(source) != source_identity:
                raise RuntimeError(f"Le fichier ASDF a changé pendant sa lecture : {source}")
            return output
        raise FileExistsError(f"FITS existant non reconnu ou différent, conservé : {output}")

    _check_cancelled(cancellation)
    with roman_datamodels.open(source) as model:
        if not isinstance(model, (ImageModel, MosaicModel)):
            raise ValueError(f"Modèle Roman non pris en charge : {type(model).__name__}.")
        data = np.asarray(model.data)
        if data.ndim != 2 or not np.isfinite(data).any():
            raise ValueError("L'image scientifique Roman doit être une image 2D non vide.")
        header = _fits_wcs(model.meta.get("wcs"), data.shape)
        header["BUNIT"] = _science_unit(model)
        header["TELESCOP"] = str(model.meta.get("telescope") or "ROMAN")
        instrument = model.meta.get("instrument") or {}
        for keyword, key in (
            ("INSTRUME", "name"), ("DETECTOR", "detector"), ("FILTER", "optical_element")
        ):
            if instrument.get(key):
                header[keyword] = str(instrument[key])
        header["ROMCONV"] = (True, "Roman ASDF converted by MAST_Siril")
        header["ASDFSHA"] = digest
        header.add_history(f"Science image converted from {source.name}.")
        header.add_history("WCS approximated from Roman GWCS; see GWERRPX.")
        _check_cancelled(cancellation)
        with tempfile.NamedTemporaryFile(
            prefix=f".{output.name}.", suffix=".part", dir=output.parent, delete=False
        ) as temporary:
            temp_path = Path(temporary.name)
        try:
            fits.PrimaryHDU(data=data, header=header).writeto(
                temp_path, overwrite=True, checksum=True
            )
            _check_cancelled(cancellation)
            if _source_identity(source) != source_identity:
                raise RuntimeError(f"Le fichier ASDF a changé pendant sa conversion : {source}")
            os.link(temp_path, output)
        finally:
            temp_path.unlink(missing_ok=True)
    return output


def main():
    parser = argparse.ArgumentParser(description="Convertir une image Roman ASDF en FITS.")
    parser.add_argument("source", help="Image Roman _cal.asdf ou _coadd.asdf.")
    args = parser.parse_args()
    try:
        output = convert_roman_asdf(args.source)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        parser.exit(1, f"Erreur de conversion : {exc}\n")
    print(f"FITS disponible : {output}")


if __name__ == "__main__":
    main()
