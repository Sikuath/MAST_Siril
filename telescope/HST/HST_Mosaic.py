#!/usr/bin/env python3

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from reproject.mosaicking import find_optimal_celestial_wcs
from scipy.ndimage import distance_transform_edt

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.mosaic_memory import (
    MosaicScratch, MosaicScratchError, coadd_on_disk, mosaic_temporary_directory,
    write_float32_fits,
)
from core.siril import get_mosaic_temp_directory


HST_SUFFIXES = ("_drc.fits", "_drz.fits", "_flc.fits", "_flt.fits")


def get_header_value(primary, science, keyword, default="UNKNOWN"):
    value = science.get(keyword)
    if value in (None, ""):
        value = primary.get(keyword)
    if value in (None, ""):
        return default
    return str(value).strip()


def get_filter(primary, science):
    filter_name = get_header_value(primary, science, "FILTER", "")
    unavailable = {"", "CLEAR", "CLEAR1L", "CLEAR2L", "N/A", "NONE", "UNKNOWN"}
    if filter_name.upper() not in unavailable:
        return filter_name

    filters = [
        str(header.get(key, "")).strip()
        for header in (science, primary)
        for key in ("FILTER1", "FILTER2", "FILTNAM1", "FILTNAM2")
        if header.get(key)
        and str(header.get(key)).strip().upper() not in unavailable
    ]
    return "_".join(dict.fromkeys(filters)) or "UNKNOWN"


def clean_name(value):
    value = str(value).strip()
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", value)
    return value.strip("_") or "UNKNOWN"


def get_product_type(filename):
    name = filename.name.lower()
    for suffix in HST_SUFFIXES:
        if name.endswith(suffix) or name.endswith(f"{suffix}.gz"):
            return suffix[:-5].lstrip("_")
    return None


def load_hst_images(filename, scratch=None):
    product_type = get_product_type(filename)
    if product_type is None:
        return [], ["Type de produit HST non pris en charge"]

    try:
        with fits.open(filename, memmap=False) as hdul:
            primary = hdul[0].header
            science_hdus = [hdu for hdu in hdul if hdu.name.upper() == "SCI"]
            if not science_hdus and hdul[0].data is not None:
                science_hdus = [hdul[0]]
            if not science_hdus:
                return [], ["Aucune extension scientifique SCI"]

            images = []
            errors = []
            for hdu in science_hdus:
                if hdu.data is None:
                    errors.append("Aucune donnée scientifique")
                    continue
                data = np.asarray(hdu.data)
                if data.ndim != 2:
                    errors.append(f"Image non 2D ({data.ndim} dimensions)")
                    continue

                wcs = WCS(hdu.header).celestial
                if not wcs.has_celestial or wcs.pixel_n_dim != 2:
                    errors.append("WCS céleste absent ou incompatible avec une image 2D")
                    continue
                if not np.any(np.isfinite(data)):
                    errors.append("Image vide ou valeurs invalides")
                    continue

                version = hdu.header.get("EXTVER", 1)
                weight_hdus = [
                    item for item in hdul
                    if item.name.upper() == "WHT"
                    and item.header.get("EXTVER", 1) == version
                ]
                if len(weight_hdus) > 1:
                    errors.append(f"Plusieurs extensions WHT pour SCI {version}")
                    continue
                valid = np.isfinite(data)
                if weight_hdus:
                    weight_data = weight_hdus[0].data
                    if weight_data is None or weight_data.shape != data.shape:
                        errors.append(f"Extension WHT incompatible avec SCI {version}")
                        continue
                    valid &= np.isfinite(weight_data) & (weight_data > 0)
                    if not np.any(valid):
                        errors.append(f"Aucun pixel valide dans WHT pour SCI {version}")
                        continue

                metadata = {
                    "target": get_header_value(primary, hdu.header, "TARGNAME"),
                    "instrument": get_header_value(primary, hdu.header, "INSTRUME"),
                    "detector": get_header_value(primary, hdu.header, "DETECTOR"),
                    "filter": get_filter(primary, hdu.header),
                    "unit": get_header_value(primary, hdu.header, "BUNIT"),
                    "product_type": product_type,
                }
                image_data = np.where(valid, data, np.nan).astype(np.float32)
                if scratch is not None:
                    image_data = scratch.copy(image_data)
                images.append(
                    {
                        "data": image_data,
                        "has_weight_map": bool(weight_hdus),
                        "wcs": wcs,
                        "metadata": metadata,
                        "filename": filename,
                    }
                )
            return images, errors
    except MosaicScratchError:
        raise
    except Exception as error:
        return [], [str(error)]


def discover_images(folder, scratch=None):
    print("\nRecherche des images HST...")
    files = sorted(
        path
        for path in folder.rglob("*")
        if path.is_file() and get_product_type(path) is not None
    )
    print(f"{len(files)} fichier(s) _drc/_drz/_flc/_flt détecté(s).")

    groups = defaultdict(list)
    ignored = []
    for index, filename in enumerate(files, 1):
        print(f"[{index}/{len(files)}] {filename.name}", end=" ", flush=True)
        images, errors = load_hst_images(filename, scratch)
        if not images:
            print("-> IGNORÉ", flush=True)
        else:
            for image in images:
                metadata = image["metadata"]
                key = (
                    metadata["product_type"],
                    metadata["target"],
                    metadata["instrument"],
                    metadata["detector"],
                    metadata["filter"],
                    metadata["unit"],
                )
                groups[key].append(image)
            print(f"-> {len(images)} image(s)", flush=True)
            for image in images:
                if not image["has_weight_map"]:
                    print(
                        f"  AVERTISSEMENT : {filename.name} sans carte WHT ; "
                        "seuls les pixels non finis et les bords sont pris en compte.",
                        flush=True,
                    )
        ignored.extend((filename, error) for error in errors)
        print(f"MOSAIC_PROGRESS:SCAN:{index}:{len(files)}", flush=True)
    return groups, ignored


def edge_weights(data):
    valid = np.isfinite(data)
    distance = distance_transform_edt(
        np.pad(valid, 1, constant_values=False)
    )[1:-1, 1:-1]
    width = max(1, min(256, round(min(data.shape) * 0.05)))
    return np.minimum(distance / width, 1).astype(np.float32)


def create_mosaic(images, metadata, output_folder, temp_directory=None):
    with MosaicScratch(temp_directory or output_folder) as scratch:
        return _create_mosaic(images, metadata, output_folder, scratch)


def _create_mosaic(images, metadata, output_folder, scratch):
    product_type, target, instrument, detector, filter_name, unit = metadata
    print("\n----------------------------------------")
    print(f"Cible      : {target}")
    print(f"Instrument : {instrument} / {detector}")
    print(f"Filtre     : {filter_name}")
    print(f"Produit    : _{product_type}")
    print(f"Images     : {len(images)}")
    print("----------------------------------------")

    inputs = [(image["data"], image["wcs"]) for image in images]
    try:
        print("Calcul de la grille céleste commune...")
        wcs_out, shape_out = find_optimal_celestial_wcs(inputs, auto_rotate=True)
        print(f"Dimensions : {shape_out}")
        print("Reprojection et assemblage...")
        weights = [
            scratch.copy(edge_weights(image["data"]), dtype=np.float64)
            for image in images
        ]
        mosaic, footprint = coadd_on_disk(scratch, inputs, wcs_out, shape_out, weights)

        filename = "_".join(
            (
                clean_name(target),
                clean_name(instrument),
                clean_name(detector),
                clean_name(filter_name),
                clean_name(unit),
                product_type,
                "mosaic",
            )
        )
        output_file = output_folder / f"{filename}.fits"
        footprint_file = output_folder / f"{filename}_footprint.fits"
        header = wcs_out.to_header()
        header["TELESCOP"] = "HST"
        header["OBJECT"] = target
        header["INSTRUME"] = instrument
        header["DETECTOR"] = detector
        header["FILTER"] = filter_name
        header["BUNIT"] = unit
        header["PRODTYPE"] = product_type
        header["NCOMBINE"] = len(images)
        header.add_history("Mosaic generated automatically by MAST_Siril.")
        header.add_history("HST edges weighted by distance to invalid pixels.")

        write_float32_fits(scratch, mosaic, header, output_file)
        footprint_header = header.copy()
        footprint_header["BUNIT"] = "1"
        footprint_header.add_history("Footprint is the sum of reprojected edge weights.")
        write_float32_fits(scratch, footprint, footprint_header, footprint_file)
        print(f"Mosaïque créée : {output_file.name}")
        return True
    except Exception as error:
        print(f"ERREUR pendant l'assemblage : {error}")
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Création automatique de mosaïques HST."
    )
    parser.add_argument("folder", help="Dossier contenant les images FITS HST.")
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
        else source_folder / "MOSAICS_HST"
    )
    output_folder.mkdir(parents=True, exist_ok=True)

    print("\n========================================")
    print("       MAST_Siril - HST AUTO MOSAIC")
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
