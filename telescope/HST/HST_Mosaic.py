#!/usr/bin/env python3

import argparse
import filecmp
import gzip
import re
import sys
import tempfile
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from astropy.wcs.utils import pixel_to_pixel
from reproject.mosaicking import find_optimal_celestial_wcs
from scipy.ndimage import distance_transform_edt

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.mosaic_memory import (
    BLOCK_SIZE, MosaicScratch, MosaicScratchError, coadd_on_disk, image_blocks,
    mosaic_temporary_directory, write_float32_fits,
)
from core.siril import get_mosaic_compute_mode, get_mosaic_temp_directory


HST_SUFFIXES = ("_drc.fits", "_drz.fits", "_flc.fits", "_flt.fits")
DRIZZLE_INPUT = re.compile(
    r"(?:.*/)?([a-z0-9]{9})_(?:flt|flc)\.fits(?:\.gz)?\[sci,\s*([1-9]\d*)\]",
    re.IGNORECASE,
)


def drizzle_exposures(header):
    count = header.get("NDRIZIM")
    if not isinstance(count, int) or count <= 0:
        return None
    inputs = {
        int(match.group(1)): str(value).strip()
        for key, value in header.items()
        if (match := re.fullmatch(r"D(\d{3})DATA", key))
    }
    if set(inputs) != set(range(1, count + 1)):
        return None
    exposures = set()
    for value in inputs.values():
        match = DRIZZLE_INPUT.fullmatch(value)
        if not match:
            return None
        exposures.add((match.group(1).lower(), int(match.group(2))))
    return frozenset(exposures)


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
        with ExitStack() as stack:
            source = filename
            if filename.name.lower().endswith(".gz"):
                try:
                    source = stack.enter_context(
                        tempfile.TemporaryFile(dir=scratch.directory if scratch else None)
                    )
                except OSError as exc:
                    raise MosaicScratchError(f"Impossible de créer le FITS temporaire HST : {exc}") from exc
                with gzip.open(filename, "rb") as compressed:
                    while block := compressed.read(4 * 1024**2):
                        try:
                            source.write(block)
                        except OSError as exc:
                            raise MosaicScratchError(f"Impossible d'écrire le FITS temporaire HST : {exc}") from exc
                try:
                    source.seek(0)
                except OSError as exc:
                    raise MosaicScratchError(f"Impossible d'écrire le FITS temporaire HST : {exc}") from exc
            hdul = stack.enter_context(
                fits.open(
                    source,
                    mode="update" if filename.name.lower().endswith(".gz") else "readonly",
                    memmap=True,
                )
            )
            primary = hdul[0].header
            exposures = drizzle_exposures(primary)
            science_hdus = [hdu for hdu in hdul if hdu.name.upper() == "SCI"]
            if not science_hdus and hdul[0].shape:
                science_hdus = [hdul[0]]
            if not science_hdus:
                return [], ["Aucune extension scientifique SCI"]

            images = []
            errors = []
            for hdu in science_hdus:
                shape = hdu.shape
                if not shape or any(size == 0 for size in shape):
                    errors.append("Aucune donnée scientifique")
                    continue
                if len(shape) != 2:
                    errors.append(f"Image non 2D ({len(shape)} dimensions)")
                    continue

                wcs = WCS(hdu.header).celestial
                if not wcs.has_celestial or wcs.pixel_n_dim != 2:
                    errors.append("WCS céleste absent ou incompatible avec une image 2D")
                    continue
                if not any(np.any(np.isfinite(hdu.section[region])) for region in image_blocks(shape)):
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
                weight_hdu = None
                if not weight_hdus and product_type in ("drz", "drc"):
                    errors.append(f"SCI {version} sans carte WHT : image DRZ/DRC exclue")
                    continue
                if weight_hdus:
                    weight_hdu = weight_hdus[0]
                    if weight_hdu.shape != shape:
                        errors.append(f"Extension WHT incompatible avec SCI {version}")
                        continue
                    has_valid_weight = False
                    for region in image_blocks(shape):
                        data = hdu.section[region]
                        weights = weight_hdu.section[region]
                        if np.any(np.isfinite(data) & np.isfinite(weights) & (weights > 0)):
                            has_valid_weight = True
                            break
                    if not has_valid_weight:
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
                image_data = scratch.array(shape, np.float32) if scratch else np.empty(shape, np.float32)
                zero_count = 0
                valid_count = 0
                for region in image_blocks(shape):
                    data = hdu.section[region]
                    valid = np.isfinite(data)
                    zero_count += int(np.count_nonzero(valid & (data == 0)))
                    if weight_hdu is not None:
                        weights = weight_hdu.section[region]
                        valid &= np.isfinite(weights) & (weights > 0)
                    valid_count += int(np.count_nonzero(valid))
                    image_data[region] = np.where(valid, data, np.nan)
                images.append(
                    {
                        "data": image_data,
                        "has_weight_map": bool(weight_hdus),
                        "zero_count": zero_count,
                        "valid_count": valid_count,
                        "wcs": wcs,
                        "metadata": metadata,
                        "filename": filename,
                        "exposures": exposures,
                    }
                )
            if errors:
                for image in images:
                    image["exposures"] = None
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
    seen_by_size = defaultdict(list)
    for index, filename in enumerate(files, 1):
        print(f"[{index}/{len(files)}] {filename.name}", end=" ", flush=True)
        try:
            size = filename.stat().st_size
            duplicate = next(
                (other for other in seen_by_size[size] if filecmp.cmp(filename, other, shallow=False)),
                None,
            )
        except OSError as exc:
            ignored.append((filename, f"Comparaison des fichiers impossible : {exc}"))
            print(f"-> IGNORÉ : comparaison impossible : {exc}", flush=True)
            print(f"MOSAIC_PROGRESS:SCAN:{index}:{len(files)}", flush=True)
            continue
        if duplicate is not None:
            reason = f"Copie identique de {duplicate}"
            ignored.append((filename, reason))
            print(f"-> IGNORÉ : {reason}", flush=True)
            print(f"MOSAIC_PROGRESS:SCAN:{index}:{len(files)}", flush=True)
            continue
        images, errors = load_hst_images(filename, scratch)
        if not images:
            print("-> IGNORÉ", flush=True)
        else:
            seen_by_size[size].append(filename)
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
                wcs = image["wcs"]
                print(
                    f"  SCI : dimensions={image['data'].shape}, "
                    f"pixels valides={image['valid_count']}, zéros finis={image['zero_count']}, "
                    f"WHT={'oui' if image['has_weight_map'] else 'non'}, "
                    f"CRVAL={wcs.wcs.crval.tolist()}, CRPIX={wcs.wcs.crpix.tolist()}, "
                    f"matrice={wcs.pixel_scale_matrix.tolist()}",
                    flush=True,
                )
                if not image["has_weight_map"]:
                    print(
                        f"  AVERTISSEMENT : {filename.name} sans carte WHT ; "
                        "seuls les pixels non finis et les bords sont pris en compte.",
                        flush=True,
                    )
        ignored.extend((filename, error) for error in errors)
        print(f"MOSAIC_PROGRESS:SCAN:{index}:{len(files)}", flush=True)
    for key, images in groups.items():
        if key[0] not in ("drz", "drc"):
            continue
        by_file = defaultdict(list)
        for image in images:
            by_file[image["filename"]].append(image)
        candidates = []
        for filename, file_images in by_file.items():
            exposures = file_images[0]["exposures"]
            if (
                exposures is None or len(file_images) != 1
                or any(value == "UNKNOWN" for value in key[1:])
            ):
                print(
                    f"AVERTISSEMENT : expositions de {filename} non comparées "
                    "(métadonnées insuffisantes ou plusieurs images SCI).",
                    flush=True,
                )
                continue
            candidates.append((filename, exposures))
        candidates.sort(
            key=lambda item: (-len(item[1]), item[0].name.lower().startswith("hst_"), str(item[0]))
        )
        retained = []
        excluded = set()
        for filename, exposures in candidates:
            covered_by = next(
                (other for other, known in retained if exposures <= known), None
            )
            if covered_by is not None:
                reason = f"Expositions déjà représentées par {covered_by}"
                ignored.append((filename, reason))
                excluded.add(filename)
                print(f"AVERTISSEMENT : {filename} ignoré : {reason}.", flush=True)
            else:
                for other, known in retained:
                    if exposures & known:
                        print(
                            f"AVERTISSEMENT : {filename} et {other} partagent des "
                            "expositions mais contiennent aussi des expositions distinctes.",
                            flush=True,
                        )
                retained.append((filename, exposures))
        groups[key] = [image for image in images if image["filename"] not in excluded]
    return groups, ignored


def edge_weights(data):
    valid = np.isfinite(data)
    distance = distance_transform_edt(
        np.pad(valid, 1, constant_values=False)
    )[1:-1, 1:-1]
    width = max(1, min(256, round(min(data.shape) * 0.05)))
    return np.minimum(distance / width, 1).astype(np.float32)


def edge_weights_on_disk(data, scratch, gpu_weights=None):
    width = max(1, min(256, round(min(data.shape) * 0.05)))
    size = gpu_weights.block_size(width) if gpu_weights else BLOCK_SIZE[0]
    weights = scratch.array(data.shape, np.float64)
    for region in image_blocks(data.shape, (size, size)):
        window = tuple(
            slice(max(0, part.start - width), min(length, part.stop + width))
            for part, length in zip(region, data.shape)
        )
        block = data[window]
        if gpu_weights:
            local = gpu_weights.calculate(block, width)
        else:
            distance = distance_transform_edt(np.pad(np.isfinite(block), 1))[1:-1, 1:-1]
            local = np.minimum(distance / width, 1).astype(np.float32)
        inner = tuple(
            slice(part.start - source.start, part.stop - source.start)
            for part, source in zip(region, window)
        )
        weights[region] = local[inner]
    return weights


def _projected_bounds(data, wcs_in, wcs_out, shape):
    height, width = data.shape
    xs = np.linspace(-0.5, width - 0.5, 11)
    ys = np.linspace(-0.5, height - 0.5, 11)
    x = np.concatenate((xs, xs, np.full(11, -0.5), np.full(11, width - 0.5)))
    y = np.concatenate((np.full(11, -0.5), np.full(11, height - 0.5), ys, ys))
    out_x, out_y = pixel_to_pixel(wcs_in, wcs_out, x, y)
    if not np.all(np.isfinite(out_x)) or not np.all(np.isfinite(out_y)):
        return (0, shape[0], 0, shape[1])
    return (
        max(0, int(np.floor(out_y.min() + 0.5))),
        min(shape[0], int(np.ceil(out_y.max() + 0.5))),
        max(0, int(np.floor(out_x.min() + 0.5))),
        min(shape[1], int(np.ceil(out_x.max() + 0.5))),
    )


def coadd_hst_gpu(scratch, inputs, weights, wcs_out, shape, gpu, gpu_weights):
    mosaic = scratch.array(shape, np.float64)
    footprint = scratch.array(shape, np.float64)
    bounds = [_projected_bounds(data, wcs, wcs_out, shape) for data, wcs in inputs]
    size = gpu_weights.mosaic_block_size()
    for region in image_blocks(shape, (size, size)):
        tile_shape = tuple(part.stop - part.start for part in region)
        buffers = gpu_weights.create_mosaic_tile(tile_shape)
        for (data, wcs), weight, (top, bottom, left, right) in zip(inputs, weights, bounds):
            y0, y1 = max(top, region[0].start), min(bottom, region[0].stop)
            x0, x1 = max(left, region[1].start), min(right, region[1].stop)
            if y0 >= y1 or x0 >= x1:
                continue
            output_region = (slice(y0, y1), slice(x0, x1))
            local = (slice(y0 - region[0].start, y1 - region[0].start),
                     slice(x0 - region[1].start, x1 - region[1].start))
            tile_wcs = wcs_out[output_region]
            tile_size = (y1 - y0, x1 - x0)
            science = gpu.reproject((data, wcs), tile_wcs, tile_size, return_footprint=False)
            projected_weight = gpu.reproject(
                (weight, wcs), tile_wcs, tile_size, return_footprint=False
            )
            gpu_weights.accumulate_mosaic(buffers, tile_shape, local, science, projected_weight)
        total, coverage = gpu_weights.finish_mosaic(buffers, tile_shape)
        mosaic[region] = total
        footprint[region] = coverage
    return mosaic, footprint


def create_mosaic(images, metadata, output_folder, temp_directory=None, gpu=None, gpu_weights=None):
    with MosaicScratch(temp_directory or output_folder) as scratch:
        return _create_mosaic(images, metadata, output_folder, scratch, gpu, gpu_weights)


def _create_mosaic(images, metadata, output_folder, scratch, gpu=None, gpu_weights=None):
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
            edge_weights_on_disk(image["data"], scratch, gpu_weights)
            for image in images
        ]
        if gpu:
            mosaic, footprint = coadd_hst_gpu(
                scratch, inputs, weights, wcs_out, shape_out, gpu, gpu_weights
            )
        else:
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
        header.add_history("HST interpolation: GPU OpenCL." if gpu else "HST interpolation: CPU.")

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
    parser.add_argument(
        "--compute-mode", choices=("cpu", "gpu"),
        help="Mode de calcul HST (par défaut : configuration de l'application).",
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
        else source_folder / "MOSAICS_HST"
    )
    output_folder.mkdir(parents=True, exist_ok=True)

    print("\n========================================")
    print("       MAST_Siril - HST AUTO MOSAIC")
    print("========================================")
    print(f"Dossier source : {source_folder}")
    print(f"Dossier sortie : {output_folder}")
    print(f"Mode de calcul : {'GPU OpenCL - ' + gpu.device.name if gpu else 'CPU'}")
    if gpu:
        print("Poids des bords : GPU OpenCL.")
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
            print(f"MOSAIC_PROGRESS:CREATE:{index}:{len(groups)}", flush=True)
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
    if failed or not groups:
        if not groups:
            print("ERREUR : aucune image HST exploitable pour créer une mosaïque.")
        sys.exit(1)


if __name__ == "__main__":
    main()
