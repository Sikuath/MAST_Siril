import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from astropy.io import fits

MONO_SCRIPT = Path(__file__).with_name("Reparation_pixels_noirs_mono_JWST.py")


def process_file(filename):
    filepath = Path(filename).expanduser().resolve()
    if not filepath.is_file():
        raise FileNotFoundError(filepath)

    output = filepath.with_name(filepath.stem + "_REPAIRED" + filepath.suffix)
    mask_file = filepath.with_name(filepath.stem + "_REPAIR_MASK.fits")
    for destination in (output, mask_file):
        if destination.exists():
            raise FileExistsError(f"Le fichier de sortie existe déjà : {destination}")

    print(f"Ouverture de l'image : {filepath}", flush=True)
    with fits.open(filepath, memmap=False) as hdul:
        target_hdu = next((hdu for hdu in hdul if hdu.data is not None), None)
        if target_hdu is None or target_hdu.data.ndim != 3 or target_hdu.data.shape[0] != 3:
            raise ValueError("Le fichier doit contenir une image FITS RVB à trois plans (3, hauteur, largeur).")

        data = np.asarray(target_hdu.data, dtype=np.float32)
        print(f"Dimensions RVB : {data.shape}", flush=True)
        with tempfile.TemporaryDirectory(prefix=".mast_siril_rvb_", dir=filepath.parent) as temporary:
            print(f"Séparation des couches dans : {temporary}", flush=True)
            channel_files = []
            for index, channel in enumerate("RVB"):
                channel_file = Path(temporary) / f"{channel}.fits"
                fits.PrimaryHDU(data=data[index]).writeto(channel_file)
                channel_files.append(channel_file)
                print(f"Couche {channel} séparée : {channel_file}", flush=True)

            corrected = np.empty_like(data)
            masks = np.empty(data.shape, dtype=np.uint8)
            for index, (channel, channel_file) in enumerate(zip("RVB", channel_files)):
                print(f"Couche {channel} : lancement du script monochrome.", flush=True)
                try:
                    subprocess.run(
                        [sys.executable, "-u", str(MONO_SCRIPT), str(channel_file)],
                        check=True,
                    )
                except subprocess.CalledProcessError as exc:
                    raise RuntimeError(
                        f"Échec du script monochrome pour la couche {channel} "
                        f"(code {exc.returncode})."
                    ) from exc
                corrected[index] = fits.getdata(
                    channel_file.with_name(f"{channel}_REPAIRED.fits")
                )
                masks[index] = fits.getdata(
                    channel_file.with_name(f"{channel}_REPAIR_MASK.fits")
                )

        print("Recomposition et enregistrement de l'image RVB…", flush=True)
        target_hdu.data = corrected
        hdul.writeto(output, overwrite=False, output_verify="fix")

    fits.PrimaryHDU(data=masks).writeto(mask_file, overwrite=False)
    print(f"Image corrigée : {output}", flush=True)
    print(f"Carte des corrections RVB : {mask_file}", flush=True)
    print("L'image originale est intacte.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Réparation des pixels noirs RVB JWST")
    parser.add_argument("fichier", help="Fichier FITS couleur à trois plans RVB")
    args = parser.parse_args()
    process_file(args.fichier)