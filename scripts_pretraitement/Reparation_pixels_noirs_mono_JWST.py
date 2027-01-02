import argparse
import time
import traceback

import numpy as np

from pathlib import Path
from astropy.io import fits
from scipy import ndimage


# ==========================================================
# PARAMETRES
# ==========================================================

MAX_HOLE_SIZE = 2500
ZERO_THRESHOLD_PERCENTILE = 90
SMOOTH_SIGMA = 1.5


def log(message):
    print(str(message), flush=True)


# ==========================================================
# DETECTION DES ZONES A CORRIGER
# ==========================================================

def detect_defects(data):

    log("Recherche des pixels non finis et des zones noires…")
    # Pixels non numériques
    nan_mask = ~np.isfinite(data)

    # Recherche des petites zones noires
    zero_mask = data == 0

    labels, count = ndimage.label(zero_mask)

    if count == 0:
        return nan_mask

    sizes = np.bincount(labels.ravel())

    positive = data[np.isfinite(data) & (data > 0)]

    if positive.size == 0:
        return nan_mask

    threshold = np.percentile(
        positive,
        ZERO_THRESHOLD_PERCENTILE
    )

    repaired_zeros = np.zeros(data.shape, dtype=bool)
    objects = ndimage.find_objects(labels)
    log(f"Zones noires détectées : {count:,}. Analyse des zones à réparer…")
    next_report = time.monotonic() + 5

    for label_id, bounds in enumerate(objects, 1):

        if time.monotonic() >= next_report:
            log(f"Zones analysées : {label_id - 1:,} / {count:,}.")
            next_report = time.monotonic() + 5

        size = sizes[label_id]

        # Éviter les grandes zones sans données
        if size > MAX_HOLE_SIZE or bounds is None:
            continue

        region = tuple(
            slice(max(0, part.start - 3), min(length, part.stop + 3))
            for part, length in zip(bounds, data.shape)
        )
        component = labels[region] == label_id

        # Examiner la couronne autour du défaut
        ring = ndimage.binary_dilation(
            component,
            iterations=3
        ) & ~component & ~zero_mask[region] & ~nan_mask[region]

        surrounding = data[region][ring]

        if surrounding.size == 0:
            continue

        # Ne corriger que les trous entourés
        # de pixels relativement lumineux
        if np.median(surrounding) > threshold:
            repaired_zeros[region] |= component

    log("Analyse des zones noires terminée.")
    return nan_mask | repaired_zeros


# ==========================================================
# RECONSTRUCTION DES PIXELS
# ==========================================================

def repair_image(data):

    invalid = ~np.isfinite(data)

    # Détection des zones noires suspectes
    defects = detect_defects(data)

    if not np.any(defects):
        return data.copy(), defects

    valid = ~defects & np.isfinite(data)

    if not np.any(valid):
        raise RuntimeError(
            "Aucun pixel valide pour reconstruire l'image."
        )

    log(f"Pixels à reconstruire : {np.count_nonzero(defects):,}")

    # Remplacement provisoire par le pixel valide le plus proche
    distances, indices = ndimage.distance_transform_edt(
        defects,
        return_indices=True
    )

    repaired = data.copy()

    nearest = data[tuple(indices)]

    repaired[defects] = nearest[defects]

    # Lissage local pour éviter les répétitions de pixels
    smoothed = ndimage.gaussian_filter(
        repaired,
        sigma=SMOOTH_SIGMA
    )

    # Ne modifier que les pixels défectueux
    repaired[defects] = smoothed[defects]

    return repaired, defects


# ==========================================================
# PROGRAMME PRINCIPAL
# ==========================================================

def main():

    import sirilpy as s

    siril = s.SirilInterface()

    try:

        if not siril.connect():
            raise RuntimeError("Connexion à Siril impossible.")

        s.ensure_installed("astropy")
        s.ensure_installed("scipy")

        log("")
        log("======================================")
        log("       JWST STAR REPAIR")
        log("======================================")

        # ------------------------------------------
        # 1. Image ouverte dans Siril
        # ------------------------------------------

        with siril.image_lock():

            img = siril.get_image()

            if img is None:
                raise RuntimeError("Aucune image ouverte.")

            data = img.data.copy()
            filename = siril.get_image_filename()

        filepath = Path(filename).resolve()

        log(f"Image : {filepath}")
        log(f"Dimensions : {data.shape}")

        # ------------------------------------------
        # 2. Vérification du FITS original
        # ------------------------------------------

        if not filepath.is_file():
            raise FileNotFoundError(filepath)

        output = filepath.with_name(
            filepath.stem + "_REPAIRED" + filepath.suffix
        )

        # ------------------------------------------
        # 3. Reconstruction
        # ------------------------------------------

        if data.ndim != 2:
            raise RuntimeError(
                "Cette version est prévue pour les images monochromes 2D."
            )

        corrected, defects = repair_image(data)

        # ------------------------------------------
        # 4. Statistiques
        # ------------------------------------------

        nan_before = np.count_nonzero(~np.isfinite(data))
        nan_after = np.count_nonzero(~np.isfinite(corrected))

        log("")
        log("--- RESULTATS ---")
        log(f"Pixels NaN avant : {nan_before:,}")
        log(f"Pixels NaN après : {nan_after:,}")
        log(f"Pixels reconstruits : {np.count_nonzero(defects):,}")

        # ------------------------------------------
        # 5. Conservation du FITS original
        # ------------------------------------------

        with fits.open(filepath, memmap=False) as hdul:

            target_hdu = None

            for hdu in hdul:

                if hdu.data is not None:

                    if hdu.data.shape == data.shape:
                        target_hdu = hdu
                        break

            if target_hdu is None:
                raise RuntimeError(
                    "Impossible de retrouver l'image dans le FITS original."
                )

            # Remplacement des données dans une COPIE du FITS
            target_hdu.data = corrected.astype(np.float32)

            hdul.writeto(
                output,
                overwrite=True,
                output_verify="fix"
            )

        # ------------------------------------------
        # 6. Sauvegarde de la carte de correction
        # ------------------------------------------

        mask_file = filepath.with_name(
            filepath.stem + "_REPAIR_MASK.fits"
        )

        fits.PrimaryHDU(
            data=defects.astype(np.uint8)
        ).writeto(mask_file, overwrite=True)

        # ------------------------------------------
        # 7. Fin
        # ------------------------------------------

        log("")
        log("======================================")
        log("       CORRECTION TERMINEE")
        log("======================================")

        log(f"Image corrigée : {output}")
        log(f"Carte des corrections : {mask_file}")

        log("")
        log("L'image originale est intacte.")

    except Exception:

        log("")
        log("ERREUR :")
        log(traceback.format_exc())

        raise


def process_file(filename):
    filepath = Path(filename).expanduser().resolve()
    if not filepath.is_file():
        raise FileNotFoundError(filepath)

    output = filepath.with_name(filepath.stem + "_REPAIRED" + filepath.suffix)
    mask_file = filepath.with_name(filepath.stem + "_REPAIR_MASK.fits")
    for destination in (output, mask_file):
        if destination.exists():
            raise FileExistsError(f"Le fichier de sortie existe déjà : {destination}")

    with fits.open(filepath, memmap=False) as hdul:
        target_hdu = next((hdu for hdu in hdul if hdu.data is not None), None)
        if target_hdu is None or target_hdu.data.ndim != 2:
            raise ValueError("Le fichier doit contenir une image monochrome 2D.")

        data = np.asarray(target_hdu.data, dtype=np.float32)
        corrected, defects = repair_image(data)
        target_hdu.data = corrected.astype(np.float32)
        hdul.writeto(output, overwrite=False, output_verify="fix")

    fits.PrimaryHDU(data=defects.astype(np.uint8)).writeto(mask_file, overwrite=False)
    log(f"Pixels reconstruits : {np.count_nonzero(defects):,}")
    log(f"Image corrigée : {output}")
    log(f"Carte des corrections : {mask_file}")
    log("L'image originale est intacte.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Réparation des pixels noirs monochromes JWST")
    parser.add_argument("fichier", nargs="?", help="Fichier FITS à traiter ; sans argument, utilise Siril")
    args = parser.parse_args()
    if args.fichier:
        process_file(args.fichier)
    else:
        main()
