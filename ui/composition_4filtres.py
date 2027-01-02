from pathlib import Path

import streamlit as st

from core.lrvb import preview_rgb, preview_white_level
from core.palettes import (
    FOUR_FILTER_COLORS,
    compose_four_filters,
    filter_levels,
    save_four_filter_image,
)
from ui.composition_commun import align_layers, show_alignment_messages


CHANNELS = ("1", "2", "3", "4")
DEFAULT_COLORS = tuple(color for _, color in FOUR_FILTER_COLORS)


def prepare(selected, compute_mode):
    aligned = align_layers(selected, CHANNELS, compute_mode)
    aligned["levels"] = filter_levels(aligned["preview_layers"])
    aligned["white_level"] = preview_white_level(compose_four_filters(
        aligned["preview_layers"], DEFAULT_COLORS, (1.0,) * 4, aligned["levels"]
    ))
    return aligned


def render(folder, mosaics, mosaic_labels, compute_mode, show_filters):
    choices_column, filters_column = st.columns([1, 1.25])
    selected, colors, intensities = [], [], []
    with choices_column:
        st.caption("Classez les filtres de la plus petite à la plus grande longueur d'onde.")
        for channel, (color_name, color) in zip(CHANNELS, FOUR_FILTER_COLORS):
            mosaic_column, color_column = st.columns([4, 1], vertical_alignment="bottom")
            selected.append(mosaic_column.selectbox(
                f"Filtre {channel} ({color_name.lower()} par défaut)",
                mosaics,
                index=None,
                placeholder="Choisir une mosaïque",
                format_func=lambda path: mosaic_labels[path],
                key=f"four_filter_{channel}",
                width="stretch",
            ))
            colors.append(color_column.color_picker(
                "Couleur", color, key=f"four_color_{channel}"
            ))
    with filters_column:
        show_filters()

    if st.button("Aligner les couches", key="four_align"):
        st.session_state.pop("four_aligned", None)
        if any(path is None for path in selected):
            st.warning("Sélectionnez une mosaïque pour chacun des quatre filtres.")
        else:
            try:
                with st.spinner("Lecture et alignement des mosaïques…"):
                    st.session_state["four_aligned"] = prepare(selected, compute_mode)
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(f"Impossible d'aligner les couches : {exc}")

    aligned = st.session_state.get("four_aligned")
    if not aligned:
        return
    if tuple(selected) != aligned["paths"] or compute_mode != aligned["compute_mode"]:
        st.info("La sélection ou le mode de calcul a changé : alignez à nouveau les couches.")
        return
    show_alignment_messages(aligned, CHANNELS)

    preview_column, controls_column = st.columns([3, 2])
    with controls_column:
        for channel in CHANNELS:
            intensities.append(st.slider(
                f"Intensité du filtre {channel}", 0.0, 2.0, 1.0, step=0.01,
                key=f"four_intensity_{channel}",
            ))
    try:
        preview = preview_rgb(
            compose_four_filters(
                aligned["preview_layers"], colors, intensities, aligned["levels"]
            ),
            aligned["white_level"],
        )
    except ValueError as exc:
        st.error(f"Impossible de créer l'aperçu : {exc}")
        return
    preview_column.image(preview, caption="Aperçu étiré pour l'affichage uniquement")

    st.subheader("Sortie 4 filtres (un seul fichier couleur)")
    output_folder = st.text_input(
        "Dossier de sortie de l'image FITS",
        value=str(folder),
        help="Le nom est généré automatiquement : télescope_objet_4F.fit.",
        key="four_output",
        width=600,
    )
    if st.button("Enregistrer l'image couleur", type="primary", key="four_save"):
        if not output_folder.strip():
            st.error("Indiquez un dossier de sortie.")
            return
        try:
            with st.spinner("Création de l'image couleur…"):
                output = save_four_filter_image(
                    Path(output_folder),
                    compose_four_filters(
                        aligned["layers"], colors, intensities, aligned["levels"]
                    ),
                    aligned["header"],
                    selected,
                    colors,
                    intensities,
                    aligned["levels"],
                )
        except (OSError, RuntimeError, ValueError) as exc:
            st.error(f"Impossible d'enregistrer l'image couleur : {exc}")
        else:
            st.success(f"Image couleur enregistrée : {output}")
