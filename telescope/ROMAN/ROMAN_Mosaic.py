#!/usr/bin/env python3

import argparse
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
    MosaicScratch, MosaicScratchError, coadd_on_disk, mosaic_temporary_directory,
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
        with fits.open(filename, memmap=False) as hdul:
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
            if not np.isfinite(data).any():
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
            }
            data = data.astype(np.float32)
            if scratch is not None:
                data = scratch.copy(data)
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


def create_mosaic(images, metadata, output_folder, temp_directory=None):
    with MosaicScratch(temp_directory or output_folder) as scratch:
        return _create_mosaic(images, metadata, output_folder, scratch)


def _create_mosaic(images, metadata, output_folder, scratch):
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
        wcs_out, shape_out = find_optimal_celestial_wcs(inputs, auto_rotate=True)
        print(f"Dimensions : {shape_out}")
        print("Reprojection et assemblage...")
        mosaic, footprint = coadd_on_disk(scratch, inputs, wcs_out, shape_out)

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
        header.add_history(f"Roman detectors: {', '.join(detectors)}")
        if factors:
            header.add_history("Roman photometric calibration DN/s to MJy/sr; no sky matching.")
            for image, factor in zip(images, factors):
                header.add_history(f"PHOTMJSR {image['filename'].name}: {factor:.12g}")
        header.add_history("Mosaic generated automatically by MAST_Siril.")

        write_float32_fits(scratch, mosaic, header, output_file)
        footprint_header = header.copy()
        footprint_header["BUNIT"] = "1"
        write_float32_fits(scratch, footprint, footprint_header, footprint_file)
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
        success = 0
        failed = 0
        for index, (metadata, images) in enumerate(groups.items(), 1):
            print(f"MOSAIC_PROGRESS:CREATE:{index}:{len(groups)}", flush=True)
            if create_mosaic(images, metadata, output_folder, temp_path):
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
