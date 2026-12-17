from pathlib import Path

import numpy as np
import streamlit as st

from core.lrvb import (
    CHANNELS,
    align_mosaics,
    common_mask,
    compose_lrvb,
    preview_rgb,
    preview_white_level,
    save_rgb,
)
from core.mast import DEFAULT_DOWNLOAD_DIR


def render():
    st.title("🎨 Recomposition LRVB")
    st.markdown(
        "Choisissez une mosaïque FITS par couche. Les images restent linéaires et "
        "sont alignées sur la couverture de la mosaïque la plus étendue, à la "
        "résolution de pixel la plus faible parmi les couches sélectionnées. "
        "Les couches plus détaillées sont donc réduites avant recomposition, ce qui "
        "limite la mémoire sans conserver une résolution absente des autres couches. "
        "Aucun ajustement des niveaux n'est appliqué avant la recomposition."
    )
    st.caption(
        "La luminance remplace l'intensité RVB en préservant les proportions des "
        "couleurs. Les valeurs négatives sont ramenées à zéro : ce résultat est "
        "destiné à la visualisation, pas à la photométrie. Les zones hors de la "
        "grille de référence ne sont pas incluses."
    )

    default_folder = st.session_state.get(
        "mosaic_output_dir",
        st.session_state.get("download_root", DEFAULT_DOWNLOAD_DIR),
    )
    folder = Path(st.text_input("Dossier des mosaïques", value=default_folder)).expanduser()
    if not folder.is_dir():
        st.warning(f"Le dossier des mosaïques n'existe pas : {folder}")
        return
    try:
        mosaics = sorted(path for path in folder.rglob("*_mosaic.fits") if path.is_file())
    except OSError as exc:
        st.error(f"Impossible de rechercher les mosaïques : {exc}")
        return
    if not mosaics:
        st.info("Aucune mosaïque *_mosaic.fits trouvée dans ce dossier.")
        return

    selected = [
        st.selectbox(
            f"Couche {channel}",
            mosaics,
            index=None,
            placeholder="Choisir une mosaïque",
            format_func=lambda path: str(path.relative_to(folder)),
            key=f"lrvb_channel_{channel}",
        )
        for channel in CHANNELS
    ]
    if st.button("Aligner les couches"):
        st.session_state.pop("lrvb_aligned", None)
        if any(path is None for path in selected):
            st.warning("Sélectionnez une mosaïque pour chaque couche LRVB.")
        else:
            try:
                with st.spinner("Lecture et alignement des mosaïques…"):
                    layers, header, units, reference = align_mosaics(selected)
                    step = max(1, (max(layers[0].shape) + 1023) // 1024)
                    valid = common_mask(layers)
                    row, col = divmod(int(np.argmax(valid)), valid.shape[1])
                    preview_layers = [
                        layer[row % step::step, col % step::step] for layer in layers
                    ]
                    white_level = preview_white_level(
                        compose_lrvb(preview_layers, (1.0, 1.0, 1.0, 1.0))
                    )
                st.session_state["lrvb_aligned"] = {
                    "paths": tuple(selected),
                    "layers": layers,
                    "header": header,
                    "units": units,
                    "reference": reference,
                    "preview_layers": preview_layers,
                    "white_level": white_level,
                }
            except (OSError, ValueError) as exc:
                st.error(f"Impossible d'aligner les couches : {exc}")

    aligned = st.session_state.get("lrvb_aligned")
    if not aligned or tuple(selected) != aligned["paths"]:
        if aligned:
            st.info("La sélection a changé : alignez à nouveau les couches.")
        return

    units = aligned["units"]
    st.caption(
        f"Grille de référence : couche {aligned['reference']} — "
        f"{aligned['paths'][CHANNELS.index(aligned['reference'])].name}"
    )
    if not all(units) or len(set(units)) > 1:
        st.warning(
            "Les unités FITS sont absentes ou différentes selon les couches. "
            "Vérifiez leur compatibilité avant d'interpréter le résultat."
        )

    columns = st.columns(4)
    coefficients = tuple(
        column.slider(f"Coefficient {channel}", 0.0, 3.0, 1.0, 0.05)
        for channel, column in zip(CHANNELS, columns)
    )
    layers = aligned["layers"]
    try:
        preview = preview_rgb(
            compose_lrvb(aligned["preview_layers"], coefficients),
            aligned["white_level"],
        )
    except ValueError as exc:
        st.error(f"Impossible de créer l'aperçu : {exc}")
        return
    st.image(preview, caption="Aperçu étiré pour l'affichage uniquement")

    output = Path(st.text_input("Fichier FITS de sortie", value=str(folder / "LRVB.fits"))).expanduser()
    if st.button("Enregistrer le FITS LRVB", type="primary"):
        if output.suffix.lower() not in (".fits", ".fit", ".fts"):
            st.error("Le fichier de sortie doit avoir une extension FITS.")
        else:
            try:
                with st.spinner("Création du FITS LRVB…"):
                    rgb = compose_lrvb(layers, coefficients)
                    save_rgb(output, rgb, aligned["header"], selected, coefficients)
            except (OSError, ValueError) as exc:
                st.error(f"Impossible d'enregistrer le FITS : {exc}")
            else:
                st.success(f"FITS LRVB enregistré : {output}")


render()
