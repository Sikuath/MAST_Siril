#!/usr/bin/env python3

import argparse
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import roman_datamodels
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import pixel_to_pixel
from reproject import reproject_exact
from reproject.mosaicking import find_optimal_celestial_wcs
from roman_datamodels.datamodels import ImageModel

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.mosaic_memory import (
    BLOCK_SIZE, MosaicScratch, MosaicScratchError, coadd_on_disk, mosaic_temporary_directory,
    write_float32_fits,
)
from core.siril import get_mosaic_temp_directory

if __package__:
    from .convert_ROMAN import _science_unit, _source_digest, _source_identity
else:
    from convert_ROMAN import _science_unit, _source_digest, _source_identity


ROMAN_SUFFIXES = ("_cal.fits", "_coadd.fits")


def clean_name(value):
    value = str(value).strip()
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", value)
    return value.strip("_") or "UNKNOWN"


def get_header_value(header, keyword, default="UNKNOWN"):
    value = header.get(keyword)
    if value in (None, ""):
        return default
    return str(value).strip()


def get_product_type(filename):
    name = filename.name.lower()
    for suffix in ROMAN_SUFFIXES:
        if name.endswith(suffix):
            return suffix[1:-5]
    return None


def _fallback_target(filename, product_type):
    if filename.parent.parent.name.upper() == "ROMAN":
        return filename.parent.parent.parent.name
    parts = filename.stem.split("_")
    if product_type == "coadd" and len(parts) >= 3:
        return "_".join(parts[:3])
    return parts[0]


def load_roman_image(filename, scratch=None):
    product_type = get_product_type(filename)
    if product_type is None:
        return None, "Type de produit Roman non pris en charge"

    try:
        with fits.open(filename, memmap=True) as hdul:
            hdu = hdul[0]
            header = hdu.header
            if header.get("ROMCONV") is not True:
                return None, "Fichier FITS non identifié comme conversion Roman"
            if str(header.get("TELESCOP") or "").strip().upper() != "ROMAN":
                return None, "Télescope Roman absent de l'en-tête"
            if hdu.data is None:
                return None, "Aucune donnée scientifique"

            data = np.asarray(hdu.data)
            if data.ndim != 2:
                return None, f"Image non 2D ({data.ndim} dimensions)"
            if not any(
                np.isfinite(data[y:y + BLOCK_SIZE[0], x:x + BLOCK_SIZE[1]]).any()
                for y in range(0, data.shape[0], BLOCK_SIZE[0])
                for x in range(0, data.shape[1], BLOCK_SIZE[1])
            ):
                return None, "Image vide ou valeurs invalides"

            wcs = WCS(header).celestial
            if not wcs.has_celestial or wcs.pixel_n_dim != 2:
                return None, "WCS céleste absent ou incompatible avec une image 2D"

            target = get_header_value(
                header,
                "OBJECT",
                get_header_value(
                    header, "TARGNAME", _fallback_target(filename, product_type)
                ),
            )
            metadata = {
                "target": target,
                "instrument": get_header_value(header, "INSTRUME"),
                "detector": get_header_value(header, "DETECTOR"),
                "filter": get_header_value(header, "FILTER"),
                "unit": get_header_value(header, "BUNIT"),
                "product_type": product_type,
                "gwerrpx": header.get("GWERRPX"),
            }
            if scratch is not None:
                data = scratch.copy(data, dtype=np.float32)
            else:
                data = data.astype(np.float32)
            return {
                "data": data,
                "wcs": wcs,
                "metadata": metadata,
                "filename": filename,
                "asdf_digest": header.get("ASDFSHA"),
            }, None
    except MosaicScratchError:
        raise
    except Exception as error:
        return None, str(error)


def discover_images(folder, scratch=None):
    print("\nRecherche des images Roman...")
    files = sorted(
        path
        for path in folder.rglob("*")
        if path.is_file() and get_product_type(path) is not None
    )
    print(f"{len(files)} fichier(s) _cal/_coadd détecté(s).")

    groups = defaultdict(list)
    ignored = []
    for index, filename in enumerate(files, 1):
        print(f"[{index}/{len(files)}] {filename.name}", end=" ", flush=True)
        image, error = load_roman_image(filename, scratch)
        if image is None:
            print("-> IGNORÉ", flush=True)
            ignored.append((filename, error))
        else:
            metadata = image["metadata"]
            key = (
                metadata["product_type"],
                metadata["target"],
                metadata["instrument"],
                metadata["filter"],
                metadata["unit"],
            )
            groups[key].append(image)
            print("-> OK", flush=True)
        print(f"MOSAIC_PROGRESS:SCAN:{index}:{len(files)}", flush=True)
    return groups, ignored


def photometric_factor(image):
    source = image["filename"].with_suffix(".asdf")
    digest = image["asdf_digest"]
    if not digest or not source.is_file():
        raise ValueError(f"ASDF d'origine ou empreinte manquante pour {image['filename'].name}.")
    identity = _source_identity(source)
    if _source_digest(source, None) != digest or _source_identity(source) != identity:
        raise ValueError(f"ASDF modifié ou différent du FITS : {source.name}.")
    with roman_datamodels.open(source) as model:
        if not isinstance(model, ImageModel) or _science_unit(model) != "DN/s":
            raise ValueError(f"Unité ASDF incompatible avec le FITS : {source.name}.")
        steps = model.meta.get("cal_step") or {}
        if str(steps.get("photom") or "").upper() != "COMPLETE":
            raise ValueError(f"Calibration photométrique non effectuée : {source.name}.")
        photometry = model.meta.get("photometry") or {}
        try:
            factor = float(photometry.get("conversion_megajanskys"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Facteur photométrique absent ou invalide : {source.name}.") from exc
        if not np.isfinite(factor) or factor <= 0:
            raise ValueError(f"Facteur photométrique absent ou invalide : {source.name}.")
    if _source_identity(source) != identity:
        raise ValueError(f"ASDF modifié pendant sa lecture : {source.name}.")
    return factor


def output_grid(images, reduction):
    if reduction not in (1, 1.5, 2, 3):
        raise ValueError("La réduction Roman doit être 1, 1.5, 2 ou 3.")
    inputs = []
    for image in images:
        data = image["data"]
        ymin, ymax, xmin, xmax = data.shape[0], 0, data.shape[1], 0
        for y in range(0, data.shape[0], BLOCK_SIZE[0]):
            for x in range(0, data.shape[1], BLOCK_SIZE[1]):
                valid = np.isfinite(data[y:y + BLOCK_SIZE[0], x:x + BLOCK_SIZE[1]])
                rows = np.flatnonzero(valid.any(axis=1))
                columns = np.flatnonzero(valid.any(axis=0))
                if rows.size:
                    ymin = min(ymin, y + rows[0])
                    ymax = max(ymax, y + rows[-1] + 1)
                    xmin = min(xmin, x + columns[0])
                    xmax = max(xmax, x + columns[-1] + 1)
        if ymax <= ymin:
            raise ValueError(f"Image sans données valides : {image['filename']}")
        slices = (slice(ymin, ymax), slice(xmin, xmax))
        inputs.append(((ymax - ymin, xmax - xmin), image["wcs"].slice(slices)))
    wcs, shape = find_optimal_celestial_wcs(inputs, auto_rotate=True)
    bounds = [-0.5, shape[1] - 0.5, -0.5, shape[0] - 0.5]
    for (height, width), input_wcs in inputs:
        x = np.linspace(-0.5, width - 0.5, 65)
        y = np.linspace(-0.5, height - 0.5, 65)
        edge_x = np.concatenate((x, x, np.full_like(y, -0.5), np.full_like(y, width - 0.5)))
        edge_y = np.concatenate((np.full_like(x, -0.5), np.full_like(x, height - 0.5), y, y))
        projected_x, projected_y = pixel_to_pixel(input_wcs, wcs, edge_x, edge_y)
        if not np.isfinite(projected_x).all() or not np.isfinite(projected_y).all():
            raise ValueError("Impossible de délimiter le champ céleste Roman.")
        bounds[0] = min(bounds[0], float(projected_x.min()))
        bounds[1] = max(bounds[1], float(projected_x.max()))
        bounds[2] = min(bounds[2], float(projected_y.min()))
        bounds[3] = max(bounds[3], float(projected_y.max()))
    left = math.floor(bounds[0] + 0.5)
    bottom = math.floor(bounds[2] + 0.5)
    wcs.wcs.crpix -= [left, bottom]
    shape = (math.ceil(bounds[3] - bottom + 0.5), math.ceil(bounds[1] - left + 0.5))
    native_shape = shape
    wcs.wcs.crpix = (wcs.wcs.crpix - 0.5) / reduction + 0.5
    wcs.wcs.cdelt *= reduction
    # The native bounds are rounded by reproject; one extra native pixel
    # prevents losing a partially covered edge when scaling the grid.
    shape = tuple(max(1, math.ceil((size + 1) / reduction)) for size in shape)
    print(
        f"Estimation float32 par couche (hors empreinte) : "
        f"{math.prod(native_shape) * 4 / 1e6:.1f} Mo à la résolution native, "
        f"{math.prod(shape) * 4 / 1e6:.1f} Mo après réduction."
    )
    return wcs, shape


def reproject_valid_mean(scratch):
    def project(input_data, output_projection, **kwargs):
        data, wcs = input_data
        has_invalid = any(
            not np.isfinite(data[y:y + BLOCK_SIZE[0], x:x + BLOCK_SIZE[1]]).all()
            for y in range(0, data.shape[0], BLOCK_SIZE[0])
            for x in range(0, data.shape[1], BLOCK_SIZE[1])
        )
        if not has_invalid:
            return reproject_exact(input_data, output_projection, **kwargs)
        clean = scratch.array(data.shape, np.float32)
        mask = scratch.array(data.shape, np.float32)
        for y in range(0, data.shape[0], BLOCK_SIZE[0]):
            for x in range(0, data.shape[1], BLOCK_SIZE[1]):
                block = (slice(y, y + BLOCK_SIZE[0]), slice(x, x + BLOCK_SIZE[1]))
                valid = np.isfinite(data[block])
                clean[block] = np.where(valid, data[block], 0)
                mask[block] = valid
        array, footprint = reproject_exact((clean, wcs), output_projection, **kwargs)
        mask_kwargs = {
            key: value for key, value in kwargs.items()
            if key not in ("output_array", "output_footprint", "return_footprint")
        }
        coverage = scratch.array(array.shape, np.float32)
        reproject_exact(
            (mask, wcs), output_projection, output_array=coverage,
            return_footprint=False, **mask_kwargs,
        )
        for y in range(0, array.shape[0], BLOCK_SIZE[0]):
            for x in range(0, array.shape[1], BLOCK_SIZE[1]):
                block = (slice(y, y + BLOCK_SIZE[0]), slice(x, x + BLOCK_SIZE[1]))
                weight = coverage[block]
                np.divide(array[block], weight, out=array[block], where=weight > 0)
                footprint[block] *= weight
        return array, footprint
    return project


def create_mosaic(
    images, metadata, output_folder, temp_directory=None, reduction=2,
    grid=None, compress=False,
):
    with MosaicScratch(temp_directory or output_folder) as scratch:
        return _create_mosaic(images, metadata, output_folder, scratch, reduction, grid, compress)


def _create_mosaic(images, metadata, output_folder, scratch, reduction, grid, compress):
    product_type, target, instrument, filter_name, unit = metadata
    detectors = sorted({image["metadata"]["detector"] for image in images})
    detector = detectors[0] if len(detectors) == 1 else "MULTIPLE"
    print("\n----------------------------------------")
    print(f"Cible      : {target}")
    print(f"Instrument : {instrument} / {', '.join(detectors)}")
    print(f"Filtre     : {filter_name}")
    print(f"Produit    : _{product_type}")
    print(f"Images     : {len(images)}")
    print("----------------------------------------")
    try:
        factors = []
        if unit.upper() == "DN/S":
            print("Calibration photométrique des tuiles en MJy/sr...")
            factors = [photometric_factor(image) for image in images]
            inputs = [
                (scratch.copy(image["data"], factor=factor), image["wcs"])
                for image, factor in zip(images, factors)
            ]
            output_unit = "MJy/sr"
        elif unit.upper() == "MJY/SR":
            inputs = [(image["data"], image["wcs"]) for image in images]
            output_unit = "MJy/sr"
        else:
            raise ValueError(f"Unité Roman non prise en charge : {unit}.")
        print("Calcul de la grille céleste commune...")
        wcs_out, shape_out = grid if grid is not None else output_grid(images, reduction)
        print(f"Dimensions : {shape_out}")
        print(f"Réduction : {reduction}x ; estimation float32 par fichier : {math.prod(shape_out) * 4 / 1e6:.1f} Mo")
        print("Reprojection et assemblage...")
        mosaic, footprint = coadd_on_disk(
            scratch, inputs, wcs_out, shape_out,
            reproject_function=reproject_valid_mean(scratch),
            blank_pixel_value=np.nan,
        )

        filename = "_".join(
            (
                clean_name(target),
                clean_name(instrument),
                clean_name(filter_name),
                clean_name(output_unit),
                product_type,
                "mosaic",
            )
        )
        output_file = output_folder / f"{filename}.fits"
        footprint_file = output_folder / f"{filename}_footprint.fits"
        header = wcs_out.to_header()
        header["TELESCOP"] = "ROMAN"
        header["OBJECT"] = target
        header["INSTRUME"] = instrument
        header["DETECTOR"] = detector
        header["FILTER"] = filter_name
        header["BUNIT"] = output_unit
        header["PRODTYPE"] = product_type
        header["NCOMBINE"] = len(images)
        header["REDUCT"] = (reduction, "Roman spatial reduction factor")
        errors = [image["metadata"].get("gwerrpx") for image in images]
        if all(isinstance(error, (int, float)) and np.isfinite(error) for error in errors):
            header["GWERRPX"] = (max(errors), "Max source GWCS/FITS error in source pixels")
        header.add_history(f"Roman detectors: {', '.join(detectors)}")
        header.add_history("Reprojected using spherical area-weighted means.")
        for image in images:
            header.add_history(f"Input Roman FITS: {image['filename'].name}")
        if factors:
            header.add_history("Roman photometric calibration DN/s to MJy/sr; no sky matching.")
            for image, factor in zip(images, factors):
                header.add_history(f"PHOTMJSR {image['filename'].name}: {factor:.12g}")
        header.add_history("Mosaic generated automatically by MAST_Siril.")

        def write(data, image_header, path):
            if compress:
                output = scratch.copy(data, dtype=np.float32)
                fits.HDUList([
                    fits.PrimaryHDU(),
                    fits.CompImageHDU(
                        data=output, header=image_header, compression_type="GZIP_2",
                        quantize_level=0,
                    ),
                ]).writeto(path, overwrite=True)
            else:
                write_float32_fits(scratch, data, image_header, path)

        write(mosaic, header, output_file)
        footprint_header = header.copy()
        footprint_header["BUNIT"] = "1"
        write(footprint, footprint_header, footprint_file)
        print(f"Mosaïque créée : {output_file.name}")
        return True
    except Exception as error:
        print(f"ERREUR pendant l'assemblage : {error}")
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Création automatique de mosaïques Roman."
    )
    parser.add_argument("folder", help="Dossier contenant les images FITS Roman.")
    parser.add_argument("--output", help="Dossier de sortie (facultatif).")
    parser.add_argument("--temp-dir", help="Dossier temporaire (par défaut : configuration).")
    parser.add_argument("--reduction", type=float, choices=(1, 1.5, 2, 3), default=2,
                        help="Facteur de réduction spatiale (défaut : 2).")
    parser.add_argument("--gzip2", action="store_true", help="Compression FITS GZIP2 sans quantification.")
    args = parser.parse_args()

    source_folder = Path(args.folder).expanduser().resolve()
    if not source_folder.is_dir():
        print("ERREUR : dossier source introuvable.")
        sys.exit(1)

    output_folder = (
        Path(args.output).expanduser().resolve()
        if args.output
        else source_folder / "MOSAICS_ROMAN"
    )
    output_folder.mkdir(parents=True, exist_ok=True)

    print("\n========================================")
    print("       MAST_Siril - ROMAN AUTO MOSAIC")
    print("========================================")
    print(f"Dossier source : {source_folder}")
    print(f"Dossier sortie : {output_folder}")

    temp_directory = args.temp_dir if args.temp_dir is not None else get_mosaic_temp_directory()
    with mosaic_temporary_directory(temp_directory) as temp_path, MosaicScratch(temp_path) as scratch:
        print(f"Dossier temporaire : {temp_path}")
        groups, ignored = discover_images(source_folder, scratch)
        print(f"\nGroupes identifiés : {len(groups)}")
        grid_images = defaultdict(list)
        output_groups = defaultdict(list)
        for (product, target, instrument, _filter, _unit), images in groups.items():
            grid_images[(target, instrument)].extend(images)
            output_groups[(product, target, instrument, _filter)].append(_unit)
        grids = {}
        grid_errors = {}
        for key, images in grid_images.items():
            try:
                grids[key] = output_grid(images, args.reduction)
                count = sum(1 for metadata in groups if metadata[1:3] == key)
                size = math.prod(grids[key][1]) * 4 * count / 1e6
                print(f"Estimation pour {count} couche(s) {key} : {size:.1f} Mo hors empreintes et compression.")
            except Exception as error:
                grid_errors[key] = str(error)
        success = 0
        failed = 0
        for index, (metadata, images) in enumerate(groups.items(), 1):
            print(f"MOSAIC_PROGRESS:CREATE:{index}:{len(groups)}", flush=True)
            grid_key = metadata[1:3]
            if len(output_groups[metadata[:4]]) > 1:
                print(f"ERREUR : unités multiples pour la même sortie {metadata[:4]}; traitement arrêté pour ce groupe.")
                failed += 1
            elif grid_key in grid_errors:
                print(f"ERREUR grille commune {grid_key} : {grid_errors[grid_key]}")
                failed += 1
            elif create_mosaic(
                images, metadata, output_folder, temp_path, args.reduction,
                grids[grid_key], args.gzip2,
            ):
                success += 1
            else:
                failed += 1

    print("\n========================================")
    print("           TRAITEMENT TERMINÉ")
    print("========================================")
    print(f"Dossier source   : {source_folder}")
    print(f"Groupes traités  : {len(groups)}")
    print(f"Mosaïques créées : {success}")
    print(f"Échecs           : {failed}")
    print(f"Images ignorées  : {len(ignored)}")
    if ignored:
        print("\nFICHIERS IGNORÉS")
        print("----------------")
        for filename, reason in ignored:
            print(f"{filename}\n  Raison : {reason}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
