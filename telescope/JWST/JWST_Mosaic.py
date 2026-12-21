#!/usr/bin/env python3

import argparse
import re
import sys
import warnings
from pathlib import Path
from collections import defaultdict

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from reproject import reproject_interp
from reproject.mosaicking import find_optimal_celestial_wcs

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.mosaic_memory import (
    MosaicScratch, MosaicScratchError, coadd_on_disk, image_blocks,
    mosaic_temporary_directory, write_float32_fits,
)
from core.siril import get_mosaic_compute_mode, get_mosaic_temp_directory
from telescope.HST.HST_Mosaic import coadd_hst_gpu, edge_weights_on_disk


# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

# Pour cette première version, on ne traite que les produits
# JWST de niveau 3 (_i2d).
JWST_SUFFIX = "_i2d.fits"
MIN_BACKGROUND_OVERLAP = 100

# Produits spectroscopiques à écarter.
EXCLUDED_MODES = (
    "WFSS",
    "GRISM",
    "MRS",
    "TSGRISM",
    "SOSS",
)

# ---------------------------------------------------------
# OUTILS
# ---------------------------------------------------------


def get_header_value(primary, science, keyword, default="UNKNOWN"):
    """Recherche une information dans les en-têtes FITS."""

    value = science.get(keyword)

    if value in (None, ""):
        value = primary.get(keyword)

    if value in (None, ""):
        return default

    return str(value).strip()


def clean_name(value):
    """Transforme une valeur en nom de fichier exploitable."""

    value = str(value).strip()
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", value)

    return value.strip("_") or "UNKNOWN"


def load_jwst_image(filename, scratch=None):
    """Charge une image JWST et vérifie son WCS."""

    try:
        with fits.open(filename, memmap=True) as hdul:

            primary = hdul[0].header

            # Recherche de l'extension scientifique.
            if "SCI" in hdul:
                science = hdul["SCI"]
            else:
                science = hdul[0]

            shape = science.shape
            if not shape or any(size == 0 for size in shape):
                return None, "Aucune donnée scientifique"

            if len(shape) != 2:
                return None, f"Image non 2D ({len(shape)} dimensions)"

            # Récupération du WCS.
            wcs = WCS(science.header).celestial

            if not wcs.has_celestial:
                return None, "WCS céleste absent"

            if wcs.pixel_n_dim != 2:
                return None, "WCS non compatible avec une image 2D"

            # Métadonnées nécessaires au regroupement.
            metadata = {
                "target": get_header_value(
                    primary, science.header, "TARGNAME"
                ),
                "instrument": get_header_value(
                    primary, science.header, "INSTRUME"
                ),
                "filter": get_header_value(
                    primary, science.header, "FILTER"
                ),
                "exp_type": get_header_value(
                    primary, science.header, "EXP_TYPE"
                ),
                "unit": get_header_value(
                    primary, science.header, "BUNIT"
                ),
                "telescope": get_header_value(
                    primary, science.header, "TELESCOP"
                ),
            }

            # Exclusion des modes spectroscopiques.
            mode = metadata["exp_type"].upper()

            if any(item in mode for item in EXCLUDED_MODES):
                return None, f"Mode non photographique : {mode}"

            if not any(np.any(np.isfinite(science.section[region])) for region in image_blocks(shape)):
                return None, "Image vide ou valeurs invalides"
            version = science.header.get("EXTVER", 1)
            weight_hdus = [
                hdu for hdu in hdul
                if hdu.name.upper() == "WHT" and hdu.header.get("EXTVER", 1) == version
            ]
            if len(weight_hdus) > 1:
                return None, f"Plusieurs extensions WHT pour SCI {version}"
            weight_hdu = weight_hdus[0] if weight_hdus else None
            if weight_hdu is not None:
                if weight_hdu.shape != shape:
                    return None, f"Extension WHT incompatible avec SCI {version}"
                has_valid_weight = False
                for region in image_blocks(shape):
                    values = science.section[region]
                    weight = weight_hdu.section[region]
                    if np.any(np.isfinite(values) & np.isfinite(weight) & (weight > 0)):
                        has_valid_weight = True
                        break
                if not has_valid_weight:
                    return None, f"Aucun pixel valide dans WHT pour SCI {version}"
            data = scratch.array(shape, np.float32) if scratch else np.empty(shape, np.float32)
            for region in image_blocks(shape):
                values = science.section[region]
                valid = np.isfinite(values)
                if weight_hdu is not None:
                    weight = weight_hdu.section[region]
                    valid &= np.isfinite(weight) & (weight > 0)
                data[region] = np.where(valid, values, np.nan)

            return {
                "data": data,
                "has_weight_map": weight_hdu is not None,
                "wcs": wcs,
                "metadata": metadata,
                "filename": filename,
            }, None

    except MosaicScratchError:
        raise
    except Exception as error:
        return None, str(error)


# ---------------------------------------------------------
# DÉTECTION DES IMAGES
# ---------------------------------------------------------


def discover_images(folder, scratch=None):

    print("\nRecherche des images JWST...")

    files = sorted(
        path for path in folder.rglob("*")
        if path.is_file()
        and path.name.lower().endswith(JWST_SUFFIX)
    )

    print(f"{len(files)} fichier(s) _i2d détecté(s).")

    groups = defaultdict(list)

    ignored = []

    for index, filename in enumerate(files, 1):

        print(
            f"[{index}/{len(files)}] "
            f"{filename.name}",
            end=" ",
            flush=True,
        )

        image, error = load_jwst_image(filename, scratch)

        if image is None:
            print("-> IGNORÉ", flush=True)
            ignored.append((filename, error))
        else:
            metadata = image["metadata"]

            # Une mosaïque par cible, instrument, filtre,
            # mode d'observation et unité physique.
            key = (
                metadata["target"],
                metadata["instrument"],
                metadata["filter"],
                metadata["exp_type"],
                metadata["unit"],
            )

            groups[key].append(image)

            print("-> OK", flush=True)
            if not image["has_weight_map"]:
                print(
                    f"  AVERTISSEMENT : {filename.name} sans carte WHT ; "
                    "seuls les pixels non finis et les bords sont pris en compte.",
                    flush=True,
                )

        print(
            f"MOSAIC_PROGRESS:SCAN:{index}:{len(files)}",
            flush=True,
        )

    return groups, ignored


# ---------------------------------------------------------
# CRÉATION DES MOSAÏQUES
# ---------------------------------------------------------


def create_mosaic(images, metadata, output_folder, temp_directory=None, gpu=None, gpu_weights=None):
    with MosaicScratch(temp_directory or output_folder) as scratch:
        return _create_mosaic(images, metadata, output_folder, scratch, gpu, gpu_weights)


def _reproject_cpu(input_data, output_projection, shape_out, **kwargs):
    if kwargs.get("output_array") is None:
        kwargs["output_array"] = np.empty(shape_out, dtype=np.float32)
    return reproject_interp(input_data, output_projection, shape_out=shape_out, **kwargs)


def background_offsets(images, scratch, gpu=None):
    if len(images) == 1:
        return np.zeros(1, dtype=np.float64), []

    largest = max(image["data"].size for image in images)
    differences = scratch.array((largest,), np.float64)
    overlaps = []
    neighbours = [set() for _ in images]
    for i, first in enumerate(images):
        for j in range(i + 1, len(images)):
            second = images[j]
            count = 0
            for region in image_blocks(first["data"].shape):
                shape = tuple(part.stop - part.start for part in region)
                projector = gpu.reproject if gpu else _reproject_cpu
                projected = projector(
                    (second["data"], second["wcs"]), first["wcs"][region],
                    shape_out=shape, return_footprint=False,
                )
                reference = first["data"][region]
                valid = np.isfinite(reference) & np.isfinite(projected)
                n_valid = int(np.count_nonzero(valid))
                if n_valid:
                    differences[count:count + n_valid] = (
                        projected[valid].astype(np.float64) - reference[valid]
                    )
                    count += n_valid
            if count >= MIN_BACKGROUND_OVERLAP:
                median = float(np.median(differences[:count], overwrite_input=True))
                overlaps.append((i, j, count, median))
                neighbours[i].add(j)
                neighbours[j].add(i)

    connected = {0}
    pending = [0]
    while pending:
        for index in neighbours[pending.pop()] - connected:
            connected.add(index)
            pending.append(index)
    if len(connected) != len(images):
        missing = ", ".join(str(images[index]["filename"]) for index in range(len(images))
                            if index not in connected)
        raise ValueError(
            f"Fond de ciel indéterminé : recouvrements insuffisants "
            f"(minimum {MIN_BACKGROUND_OVERLAP} pixels valides) pour {missing}."
        )

    matrix = np.zeros((len(overlaps), len(images) - 1), dtype=np.float64)
    measurements = np.empty(len(overlaps), dtype=np.float64)
    for row, (i, j, _, median) in enumerate(overlaps):
        if i:
            matrix[row, i - 1] = -1
        if j:
            matrix[row, j - 1] = 1
        measurements[row] = median
    offsets = np.zeros(len(images), dtype=np.float64)
    offsets[1:] = np.linalg.lstsq(matrix, measurements, rcond=None)[0]
    return offsets, overlaps


def coadd_jwst_in_blocks(scratch, inputs, wcs, shape, gpu=None, gpu_weights=None):
    if gpu and gpu_weights is None:
        from telescope.HST.opencl_weights import OpenCLEdgeWeights
        gpu_weights = OpenCLEdgeWeights(gpu)
    weights = [edge_weights_on_disk(data, scratch, gpu_weights) for data, _ in inputs]
    if gpu:
        return coadd_hst_gpu(scratch, inputs, weights, wcs, shape, gpu, gpu_weights)
    return coadd_on_disk(scratch, inputs, wcs, shape, weights)


def _create_mosaic(images, metadata, output_folder, scratch, gpu=None, gpu_weights=None):

    target, instrument, filter_name, exp_type, unit = metadata

    print("\n----------------------------------------")
    print(f"Cible      : {target}")
    print(f"Instrument : {instrument}")
    print(f"Filtre     : {filter_name}")
    print(f"Mode       : {exp_type}")
    print(f"Images     : {len(images)}")
    print("----------------------------------------")

    if len(images) < 1:
        return False

    try:
        print("Vérification et correction relative du fond de ciel...")
        if len(images) == 1:
            print("Une seule image : aucun écart de fond ne peut être vérifié.")
        else:
            print("Attention : cette correction peut modifier le signal diffus.")
        offsets, overlaps = background_offsets(images, scratch, gpu)
        print(f"Référence du fond : {images[0]['filename']}")
        for image, offset in zip(images, offsets):
            print(f"  {image['filename']} : décalage soustrait = {offset:.8g} {unit}")
        for i, j, count, median in overlaps:
            residual = median - (offsets[j] - offsets[i])
            print(f"  Recouvrement {i + 1}/{j + 1} : {count} pixels, résidu = {residual:.8g} {unit}")
        inputs = []
        for image, offset in zip(images, offsets):
            data = image["data"]
            if offset != 0:
                corrected = scratch.array(data.shape, np.float32)
                for region in image_blocks(data.shape):
                    values = data[region].astype(np.float64) - offset
                    if np.any(np.abs(values[np.isfinite(values)]) > np.finfo(np.float32).max):
                        raise ValueError("La correction du fond dépasse la plage float32.")
                    corrected[region] = values
                data = corrected
            inputs.append((data, image["wcs"]))

        print("Calcul de la grille céleste commune...")

        wcs_out, shape_out = find_optimal_celestial_wcs(
            inputs,
            auto_rotate=True
        )

        print(f"Dimensions : {shape_out}")

        print("Reprojection et assemblage...")

        mosaic, footprint = coadd_jwst_in_blocks(
            scratch, inputs, wcs_out, shape_out, gpu, gpu_weights
        )

        # Construction du nom de fichier.
        filename = "_".join([
            clean_name(target),
            clean_name(instrument),
            clean_name(filter_name),
            "mosaic",
        ])

        output_file = output_folder / f"{filename}.fits"
        footprint_file = output_folder / f"{filename}_footprint.fits"

        # En-tête de la mosaïque.
        header = wcs_out.to_header()

        header["TELESCOP"] = "JWST"
        header["OBJECT"] = target
        header["INSTRUME"] = instrument
        header["FILTER"] = filter_name
        header["BUNIT"] = unit
        header["NCOMBINE"] = len(images)

        header.add_history(
            "Mosaic generated automatically by MAST_Siril."
        )
        header.add_history(
            "JWST interpolation: GPU OpenCL." if gpu else "JWST interpolation: CPU."
        )
        header.add_history("Edges weighted by distance to invalid pixels.")
        header.add_history("Background offsets from overlaps; first image is reference.")
        for image, offset in zip(images, offsets):
            name = Path(image["filename"]).name.encode("ascii", "backslashreplace").decode("ascii")
            header.add_history(f"Background subtracted: {name} = {offset:.17g} {unit}")

        # Écriture des fichiers.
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


# ---------------------------------------------------------
# PROGRAMME PRINCIPAL
# ---------------------------------------------------------


def main():

    parser = argparse.ArgumentParser(
        description="Création automatique de mosaïques JWST."
    )

    parser.add_argument(
        "folder",
        help="Dossier contenant les images FITS JWST."
    )

    parser.add_argument(
        "--output",
        help="Dossier de sortie (facultatif)."
    )
    parser.add_argument(
        "--temp-dir",
        help="Dossier temporaire (par défaut : configuration de l'application)."
    )
    parser.add_argument(
        "--compute-mode", choices=("cpu", "gpu"),
        help="Mode de calcul JWST (par défaut : configuration de l'application)."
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
        else source_folder / "MOSAICS_JWST"
    )

    output_folder.mkdir(parents=True, exist_ok=True)

    print("\n========================================")
    print("       MAST_Siril - AUTO MOSAIC")
    print("========================================")

    print(f"Dossier source : {source_folder}")
    print(f"Dossier sortie : {output_folder}")
    print(f"Mode de calcul : {'GPU OpenCL - ' + gpu.device.name if gpu else 'CPU'}")
    monitor_device = f"GPU:{gpu.device.name}" if gpu else "CPU"
    print(f"MOSAIC_GPU_DEVICE:{monitor_device}", flush=True)

    temp_directory = args.temp_dir if args.temp_dir is not None else get_mosaic_temp_directory()
    with mosaic_temporary_directory(temp_directory) as temp_path, MosaicScratch(temp_path) as scratch:
        print(f"Dossier temporaire : {temp_path}")
        groups, ignored = discover_images(source_folder, scratch)

        print(f"\nGroupes identifiés : {len(groups)}")

        success = 0
        failed = 0

        for index, (metadata, images) in enumerate(groups.items(), 1):
            print(
                f"MOSAIC_PROGRESS:CREATE:{index}:{len(groups)}",
                flush=True,
            )

            if create_mosaic(images, metadata, output_folder, temp_path, gpu, gpu_weights):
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