"""Éléments communs aux modules de composition qui produisent une image couleur."""

import numpy as np
import streamlit as st

from core.lrvb import align_mosaics, common_mask, mosaic_footprint_path


# Les couleurs des canaux sont fixes : simples repères, contrairement au module 4 filtres.
CHANNEL_COLORS = {
    "L": "rgba(160, 160, 160, 0.45)",
    "R": "#FF0000",
    "V": "#00FF00",
    "B": "#0000FF",
}


def channel_swatch(channel):
    """Carré de couleur présenté comme un sélecteur de couleur Streamlit."""
    # La marge basse compense celle, négative, que Streamlit applique au Markdown.
    st.markdown(
        '<div style="margin-bottom:1rem">'
        '<div style="font-size:0.875rem;margin-bottom:0.25rem">Couleur</div>'
        f'<div title="Canal {channel}" style="width:2.5rem;height:2.5rem;'
        "border-radius:0.5rem;border:1px solid rgba(128,128,128,0.6);"
        f'background:{CHANNEL_COLORS[channel]}"></div></div>',
        unsafe_allow_html=True,
    )


def align_layers(selected, channels, compute_mode):
    """Aligne les mosaïques et prépare les couches réduites pour l'aperçu."""
    reprojector = gpu = None
    if compute_mode == "gpu":
        from core.opencl_palette import OpenCLPalette
        from core.opencl_reproject import OpenCLReprojector

        reprojector = OpenCLReprojector()
        gpu = OpenCLPalette(reprojector)
    layers, header, units, reference = align_mosaics(
        selected, channels, reprojector=reprojector
    )
    valid = common_mask(layers)
    available = np.logical_or.reduce([np.isfinite(layer) for layer in layers])
    step = max(1, (max(layers[0].shape) + 1023) // 1024)
    row, col = divmod(int(np.argmax(valid)), valid.shape[1])
    return {
        "paths": tuple(selected),
        "compute_mode": compute_mode,
        "gpu": gpu,
        "layers": layers,
        "header": header,
        "units": units,
        "reference": reference,
        "preview_layers": [layer[row % step::step, col % step::step] for layer in layers],
        "coverage": np.count_nonzero(valid) / np.count_nonzero(available),
        "missing_footprints": [
            path.name for path in selected
            if not mosaic_footprint_path(path).is_file()
        ],
    }


def show_alignment_messages(aligned, channels):
    reference = aligned["paths"][channels.index(aligned["reference"])]
    st.caption(f"Grille de référence : couche {aligned['reference']} — {reference.name}")
    if aligned["missing_footprints"]:
        st.warning(
            "Masque de couverture absent pour : "
            + ", ".join(dict.fromkeys(aligned["missing_footprints"]))
            + ". Les pixels vides ne peuvent pas tous être identifiés."
        )
    if aligned["coverage"] < 1:
        st.warning(
            f"Sur la grille d'alignement, {aligned['coverage'] * 100:.2f} % des pixels "
            "couverts sont communs aux quatre couches."
        )
