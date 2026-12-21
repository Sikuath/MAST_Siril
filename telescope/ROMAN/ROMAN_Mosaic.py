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
from reproject.mosaicking import find_optimal_celestial_wcs
from roman_datamodels.datamodels import ImageModel

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.mosaic_memory import (
    BLOCK_SIZE, MosaicScratch, MosaicScratchError, coadd_on_disk, image_blocks,
    mosaic_temporary_directory, write_float32_fits,
)
from core.siril import get_mosaic_compute_mode, get_mosaic_temp_directory
from telescope.HST.HST_Mosaic import coadd_hst_gpu, edge_weights_on_disk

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
            image_data = scratch.array(data.shape, np.float32) if scratch else np.empty(data.shape, np.float32)
            for block in image_blocks(data.shape):
                image_data[block] = np.where(np.isfinite(data[block]), data[block], np.nan)
            return {
                "data": image_data,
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
    inputs = [(image["data"], image["wcs"]) for image in images]
    wcs, shape = find_optimal_celestial_wcs(inputs, auto_rotate=True)
    native_shape = shape
    wcs.wcs.crpix = (wcs.wcs.crpix - 0.5) / reduction + 0.5
    wcs.wcs.cdelt *= reduction
    shape = tuple(max(1, math.ceil(size / reduction)) for size in shape)
    print(
        f"Estimation float32 par couche (hors empreinte) : "
        f"{math.prod(native_shape) * 4 / 1e6:.1f} Mo à la résolution native, "
        f"{math.prod(shape) * 4 / 1e6:.1f} Mo après réduction."
    )
    return wcs, shape


def create_mosaic(
    images, metadata, output_folder, temp_directory=None, reduction=2,
    grid=None, compress=False, gpu=None, gpu_weights=None,
):
    with MosaicScratch(temp_directory or output_folder) as scratch:
        return _create_mosaic(images, metadata, output_folder, scratch, reduction, grid, compress, gpu, gpu_weights)


def _create_mosaic(images, metadata, output_folder, scratch, reduction, grid, compress, gpu, gpu_weights):
    product_type, target, instrument, filter_name = metadata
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
        inputs = []
        for image in images:
            unit = image["metadata"]["unit"]
            if unit.upper() == "DN/S":
                factor = photometric_factor(image)
                factors.append((image, factor))
                data = scratch.copy(image["data"], factor=factor)
            elif unit.upper() == "MJY/SR":
                data = image["data"]
            else:
                raise ValueError(f"Unité Roman non prise en charge : {unit}.")
            inputs.append((data, image["wcs"]))
        if factors:
            print("Calibration photométrique des tuiles DN/s en MJy/sr effectuée.")
        output_unit = "MJy/sr"
        print("Calcul de la grille céleste commune...")
        wcs_out, shape_out = grid if grid is not None else output_grid(images, reduction)
        print(f"Dimensions : {shape_out}")
        print(f"Réduction : {reduction}x ; estimation float32 par fichier : {math.prod(shape_out) * 4 / 1e6:.1f} Mo")
        print("Reprojection et assemblage...")
        weights = [edge_weights_on_disk(data, scratch, gpu_weights) for data, _ in inputs]
        if gpu:
            mosaic, footprint = coadd_hst_gpu(scratch, inputs, weights, wcs_out, shape_out, gpu, gpu_weights)
        else:
            mosaic, footprint = coadd_on_disk(scratch, inputs, wcs_out, shape_out, weights)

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
        previous_outputs = [
            output_folder / "_".join((
                clean_name(target), clean_name(instrument), clean_name(name),
                clean_name(filter_name), clean_name(output_unit), product_type, "mosaic.fits",
            ))
            for name in detectors
        ]
        if any(path.exists() for path in previous_outputs):
            print(
                "AVERTISSEMENT : d'anciennes mosaïques par détecteur restent dans le dossier "
                "de sortie. Utilisez un dossier vide pour distinguer la mosaïque regroupée."
            )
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
        header.add_history("Roman edges weighted by distance to invalid pixels.")
        header.add_history("Roman interpolation: GPU OpenCL." if gpu else "Roman interpolation: CPU.")
        for image in images:
            header.add_history(f"Input Roman FITS: {image['filename'].name}")
        if factors:
            header.add_history("Roman photometric calibration DN/s to MJy/sr; no sky matching.")
            for image, factor in factors:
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
        footprint_header.add_history("Footprint is the sum of reprojected edge weights.")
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
    parser.add_argument(
        "--compute-mode", choices=("cpu", "gpu"),
        help="Mode de calcul Roman (par défaut : configuration de l'application).",
    )
    args = parser.parse_args()

    source_folder = Path(args.folder).expanduser().resolve()
    if not source_folder.is_dir():
        print("ERREUR : dossier source introuvable.")
        sys.exit(1)

    try:
        compute_mode = args.compute_mode or get_mosaic_compute_mode()
        gpu = None
        gpu_weights = None
        if compute_mode == "gpu":
            from core.opencl_reproject import OpenCLReprojector
            from telescope.HST.opencl_weights import OpenCLEdgeWeights
            gpu = OpenCLReprojector()
            gpu_weights = OpenCLEdgeWeights(gpu)
    except RuntimeError as exc:
        print(f"ERREUR : {exc}")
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
    print(f"Mode de calcul : {'GPU OpenCL - ' + gpu.device.name if gpu else 'CPU'}")
    if gpu:
        print("Poids des bords : GPU OpenCL.")
    print(f"MOSAIC_GPU_DEVICE:{'GPU:' + gpu.device.name if gpu else 'CPU'}", flush=True)

    temp_directory = args.temp_dir if args.temp_dir is not None else get_mosaic_temp_directory()
    with mosaic_temporary_directory(temp_directory) as temp_path, MosaicScratch(temp_path) as scratch:
        print(f"Dossier temporaire : {temp_path}")
        groups, ignored = discover_images(source_folder, scratch)
        print(f"\nGroupes identifiés : {len(groups)}")
        success = 0
        failed = 0
        for index, (metadata, images) in enumerate(groups.items(), 1):
            print(f"MOSAIC_PROGRESS:CREATE:{index}:{len(groups)}", flush=True)
            if create_mosaic(
                images, metadata, output_folder, temp_path, args.reduction,
                compress=args.gzip2, gpu=gpu, gpu_weights=gpu_weights,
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
