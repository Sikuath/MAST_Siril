from pathlib import Path

import streamlit as st

from core import siril
from core.lrvb import (
    CHANNELS,
    compose_lrvb,
    preview_rgb,
    preview_white_level,
)
from core.palettes import (
    COEFFICIENT_LABELS,
    PRESETS,
    compose_palette,
    load_palettes,
    save_lrvb_image,
)
from ui.composition_commun import align_layers, channel_swatch, show_alignment_messages


NATURAL_PALETTE = "Naturelle (R, V, B directs)"
NATURAL_COEFFICIENTS = (1.0, 0.0, 1.0, 0.0, 1.0)
LAYER_LABELS = {"L": "Luminance (L)", "R": "Rouge (R)", "V": "Vert (V)", "B": "Bleu (B)"}


def compose_color(layers, coefficients, luminance_weight, gpu=None):
    """Mélange R, V, B avec la palette, puis impose la luminance L."""
    luminance, red, green, blue = layers
    # La palette attend les couches dans l'ordre B, V, R.
    rgb = compose_palette([blue, green, red], coefficients, gpu=gpu)
    return compose_lrvb([luminance, *rgb], (luminance_weight, 1.0, 1.0, 1.0))


def prepare(selected, compute_mode):
    aligned = align_layers(selected, CHANNELS, compute_mode)
    aligned["white_level"] = preview_white_level(compose_color(
        aligned["preview_layers"], NATURAL_COEFFICIENTS, 1.0, gpu=aligned["gpu"]
    ))
    return aligned


def render(folder, mosaics, mosaic_labels, compute_mode, show_filters):
    choices_column, filters_column = st.columns([1, 1.25])
    with choices_column:
        selected = []
        for channel in CHANNELS:
            mosaic_column, color_column = st.columns([4, 1], vertical_alignment="bottom")
            selected.append(mosaic_column.selectbox(
                LAYER_LABELS[channel],
                mosaics,
                index=None,
                placeholder="Choisir une mosaïque",
                format_func=lambda path: mosaic_labels[path],
                key=f"lrvb_channel_{channel}",
                width="stretch",
            ))
            with color_column:
                channel_swatch(channel)
    with filters_column:
        show_filters()

    if st.button("Aligner les couches", key="lrvb_align"):
        st.session_state.pop("lrvb_aligned", None)
        if any(path is None for path in selected):
            st.warning("Sélectionnez une mosaïque pour chaque couche L, R, V et B.")
        else:
            try:
                with st.spinner("Lecture et alignement des mosaïques…"):
                    st.session_state["lrvb_aligned"] = prepare(selected, compute_mode)
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(f"Impossible d'aligner les couches : {exc}")

    aligned = st.session_state.get("lrvb_aligned")
    if not aligned:
        return
    if tuple(selected) != aligned["paths"] or compute_mode != aligned["compute_mode"]:
        st.info("La sélection ou le mode de calcul a changé : alignez à nouveau les couches.")
        return
    show_alignment_messages(aligned, CHANNELS)
    if not all(aligned["units"]) or len(set(aligned["units"])) > 1:
        st.warning(
            "Les unités FITS sont absentes ou différentes selon les couches. "
            "Vérifiez leur compatibilité avant d'interpréter le résultat."
        )

    try:
        personal = load_palettes()
    except (OSError, RuntimeError, ValueError) as exc:
        st.error(f"Impossible de charger les palettes personnelles ({siril.CONFIG_PATH}) : {exc}")
        return
    palettes = {NATURAL_PALETTE: NATURAL_COEFFICIENTS, **PRESETS, **personal}

    def select_palette():
        for index, value in enumerate(palettes[st.session_state["lrvb_palette"]]):
            st.session_state[f"lrvb_coefficient_{index}"] = value

    if st.session_state.get("lrvb_palette") not in palettes:
        st.session_state["lrvb_palette"] = NATURAL_PALETTE
        select_palette()
    for index, value in enumerate(palettes[st.session_state["lrvb_palette"]]):
        st.session_state.setdefault(f"lrvb_coefficient_{index}", value)

    choice = st.selectbox(
        "Palette", list(palettes), key="lrvb_palette", on_change=select_palette, width=360,
    )
    preview_column, controls_column = st.columns([3, 2])
    with controls_column:
        luminance_weight = st.slider(
            "Intensité de la luminance (L)", 0.0, 2.0, 1.0, step=0.01, key="lrvb_luminance"
        )
        st.caption("Modifiez les coefficients pour créer votre propre mélange.")
        values = []
        for index, label in enumerate(COEFFICIENT_LABELS):
            if index % 2 == 0:
                columns = st.columns(2)
            values.append(
                columns[index % 2].slider(
                    label, 0.0, 1.0, step=0.01, key=f"lrvb_coefficient_{index}"
                )
            )
        coefficients = tuple(values)
    try:
        preview = preview_rgb(
            compose_color(
                aligned["preview_layers"], coefficients, luminance_weight, gpu=aligned["gpu"]
            ),
            aligned["white_level"],
        )
    except (RuntimeError, ValueError) as exc:
        st.error(f"Impossible de créer l'aperçu : {exc}")
        return
    preview_column.image(preview, caption="Aperçu étiré pour l'affichage uniquement")

    st.subheader("Sortie LRVB (un seul fichier couleur)")
    output_folder = st.text_input(
        "Dossier de sortie de l'image FITS",
        value=str(folder),
        help="Le nom est généré automatiquement : télescope_objet_LRVB.fit.",
        key="lrvb_output",
        width=600,
    )
    if st.button("Enregistrer l'image couleur", type="primary", key="lrvb_save"):
        if not output_folder.strip():
            st.error("Indiquez un dossier de sortie.")
            return
        try:
            with st.spinner("Création de l'image couleur…"):
                output = save_lrvb_image(
                    Path(output_folder),
                    compose_color(
                        aligned["layers"], coefficients, luminance_weight, gpu=aligned["gpu"]
                    ),
                    aligned["header"],
                    selected,
                    coefficients,
                    choice if coefficients == palettes[choice] else "Personnalisee",
                    luminance_weight,
                )
        except (OSError, RuntimeError, ValueError) as exc:
            st.error(f"Impossible d'enregistrer l'image couleur : {exc}")
        else:
            st.success(f"Image couleur enregistrée : {output}")
