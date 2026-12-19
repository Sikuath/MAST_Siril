from pathlib import Path

import numpy as np
import streamlit as st

from core.lrvb import align_mosaics, common_mask, preview_rgb, preview_white_level
from core import siril
from core.siril import get_data_directory
from core.palettes import (
    CHANNELS,
    COEFFICIENT_LABELS,
    PRESETS,
    compose_palette,
    load_palettes,
    luminance_from_band,
    save_palette,
    save_palette_rgb,
)


def render():
    st.title("🎨 Recomposition et palettes")
    st.markdown(
        "Choisissez trois mosaïques par ordre de longueur d'onde croissante. "
        "Les palettes associent les bandes à des couleurs visibles. Le préréglage "
        "Hubble (SHO) mélange 80 % de la bande longue et 20 % de la moyenne en rouge, "
        "70 % de la moyenne et 30 % de la courte en vert, et la courte en bleu. "
        "Cela ne garantit pas que les filtres correspondent aux raies SII, Hα et OIII."
    )
    st.caption(
        "Les mosaïques sont alignées sur la couverture la plus étendue et à la "
        "résolution la plus faible. Les valeurs négatives du mélange sont ramenées à zéro. "
        "La luminance facultative est exportée séparément, sans être appliquée aux couleurs."
    )
    try:
        default_directory = get_data_directory()
    except RuntimeError as exc:
        st.error(f"Configuration du dossier de données invalide : {exc}")
        return
    folder = Path(st.text_input(
        "Dossier des mosaïques",
        value=st.session_state.get(
            "mosaic_output_dir", st.session_state.get("download_root", default_directory)
        ),
    )).expanduser()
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
            f"Longueur d'onde {channel.lower()}",
            mosaics,
            index=None,
            placeholder="Choisir une mosaïque",
            format_func=lambda path: str(path.relative_to(folder)),
            key=f"palette_channel_{channel}",
            width=600,
        )
        for channel in CHANNELS
    ]
    if st.button("Aligner les couches"):
        st.session_state.pop("palette_aligned", None)
        if any(path is None for path in selected):
            st.warning("Sélectionnez une mosaïque pour chaque bande.")
        else:
            try:
                with st.spinner("Lecture et alignement des mosaïques…"):
                    layers, header, units, reference = align_mosaics(selected, CHANNELS)
                    step = max(1, (max(layers[0].shape) + 1023) // 1024)
                    valid = common_mask(layers)
                    row, col = divmod(int(np.argmax(valid)), valid.shape[1])
                    preview_layers = [layer[row % step::step, col % step::step] for layer in layers]
                    white_level = preview_white_level(
                        compose_palette(preview_layers, PRESETS["Équilibrée"])
                    )
                st.session_state["palette_aligned"] = {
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

    aligned = st.session_state.get("palette_aligned")
    if not aligned or tuple(selected) != aligned["paths"]:
        if aligned:
            st.info("La sélection a changé : alignez à nouveau les couches.")
        return
    st.caption(
        f"Grille de référence : bande {aligned['reference'].lower()} — "
        f"{aligned['paths'][CHANNELS.index(aligned['reference'])].name}"
    )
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
    palettes = {**PRESETS, **personal}
    if st.session_state.get("palette_choice") not in palettes:
        st.session_state["palette_choice"] = "Équilibrée"
        for index, value in enumerate(PRESETS["Équilibrée"]):
            st.session_state[f"palette_coefficient_{index}"] = value
    for index, value in enumerate(PRESETS["Équilibrée"]):
        st.session_state.setdefault(f"palette_coefficient_{index}", value)

    def select_palette():
        values = palettes[st.session_state["palette_choice"]]
        for index, value in enumerate(values):
            st.session_state[f"palette_coefficient_{index}"] = value

    choice = st.selectbox(
        "Palette", list(palettes), key="palette_choice", on_change=select_palette,
        width=360,
    )
    preview_column, controls_column = st.columns([3, 2])
    with controls_column:
        st.caption("Modifiez les coefficients pour créer votre propre mélange.")
        values = []
        for index, label in enumerate(COEFFICIENT_LABELS):
            if index % 2 == 0:
                columns = st.columns(2)
            values.append(
                columns[index % 2].slider(
                    label, 0.0, 1.0, step=0.01, key=f"palette_coefficient_{index}"
                )
            )
        coefficients = tuple(values)
    try:
        preview = preview_rgb(
            compose_palette(aligned["preview_layers"], coefficients), aligned["white_level"]
        )
    except ValueError as exc:
        st.error(f"Impossible de créer l'aperçu : {exc}")
        return
    preview_column.image(preview, caption="Aperçu étiré pour l'affichage uniquement")

    with st.expander("Enregistrer une palette personnelle"):
        with st.form("save_personal_palette"):
            name = st.text_input("Nom de la palette")
            save = st.form_submit_button("Enregistrer la palette")
        if save:
            try:
                save_palette(name, coefficients)
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(f"Impossible d'enregistrer la palette : {exc}")
            else:
                st.success(f"Palette « {name.strip()} » enregistrée dans {siril.CONFIG_PATH}.")

    luminance_choice = st.selectbox(
        "Couche de luminance facultative",
        [None, *CHANNELS],
        format_func=lambda channel: "Aucune" if channel is None else f"Bande {channel.lower()}",
        help="Copie la bande alignée sans appliquer la palette ni l'étirement de l'aperçu.",
        width=360,
    )
    output_folder = st.text_input(
        "Dossier de sortie des couches FITS",
        value=str(folder),
        help="Les noms sont générés automatiquement : télescope_objet_couche.fit.",
        width=600,
    )
    if st.button("Enregistrer les couches FITS", type="primary"):
        if not output_folder.strip():
            st.error("Indiquez un dossier de sortie pour les couches FITS.")
        else:
            try:
                with st.spinner("Création des couches FITS…"):
                    rgb = compose_palette(aligned["layers"], coefficients)
                    label = choice if coefficients == palettes[choice] else "Personnalisee"
                    luminance = None
                    if luminance_choice is not None:
                        index = CHANNELS.index(luminance_choice)
                        luminance = luminance_from_band(
                            aligned["layers"][index], aligned["header"],
                            selected[index], aligned["units"][index],
                        )
                    outputs = save_palette_rgb(
                        output_folder, rgb, aligned["header"], selected, coefficients, label,
                        luminance=luminance,
                    )
            except (OSError, ValueError) as exc:
                st.error(f"Impossible d'enregistrer les couches FITS : {exc}")
            else:
                st.success(
                    "Couches FITS enregistrées : " + ", ".join(str(path) for path in outputs)
                )


render()
