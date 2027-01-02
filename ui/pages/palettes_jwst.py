from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
import streamlit as st
from astropy.io import fits

from core.filtres import filtres_en_tete
from core.lrvb import (
    align_mosaics, common_mask, mosaic_footprint_path, preview_rgb, preview_white_level,
)
from core import siril
from core.siril import get_data_directory, get_mosaic_compute_mode
from core.palettes import (
    CHANNELS,
    COEFFICIENT_LABELS,
    PRESETS,
    compose_palette,
    load_palettes,
    save_palette,
    save_palette_rgb,
)
from ui.composition_4filtres import render as render_four_filters
from ui.composition_commun import channel_swatch
from ui.composition_lrvb import render as render_lrvb


RVB_MODULE = "RVB : canaux mono pour Siril"
LRVB_MODULE = "LRVB : image couleur"
FOUR_FILTER_MODULE = "4 filtres : image couleur"


def format_file_size(size):
    if size < 1_000:
        return f"{size} o"
    if size < 1_000_000:
        return f"{size / 1_000:.2f} Ko"
    if size < 1_000_000_000:
        return f"{size / 1_000_000:.2f} Mo"
    return f"{size / 1_000_000_000:.2f} Go"


@st.cache_data(show_spinner=False)
def read_mosaic_header(path, size, modified_ns):
    with fits.open(path, memmap=True) as hdul:
        image = hdul[0]
        if image.header.get("NAXIS") == 0 and len(hdul) > 1 and isinstance(hdul[1], fits.CompImageHDU):
            image = hdul[1]
        header = image.header
    return {
        key: header.get(key)
        for key in ("TELESCOP", "INSTRUME", "DETECTOR", "FILTER", "FILTER1", "FILTER2", "PUPIL")
    }


def release_aligned_layers():
    # Les couches alignées sont volumineuses : on ne garde que celles du module actif.
    st.session_state.pop("palette_aligned", None)
    st.session_state.pop("lrvb_aligned", None)
    st.session_state.pop("four_aligned", None)


def render():
    st.title("🎨 Recomposition et palettes")
    module = st.radio(
        "Module de recomposition",
        [RVB_MODULE, LRVB_MODULE, FOUR_FILTER_MODULE],
        key="composition_module",
        horizontal=True,
        on_change=release_aligned_layers,
    )
    if module == FOUR_FILTER_MODULE:
        st.markdown(
            "Choisissez quatre filtres et attribuez une couleur à chacun. Les niveaux "
            "de chaque filtre sont équilibrés, puis les quatre contributions colorées "
            "sont additionnées dans un seul fichier FITS couleur (fausses couleurs)."
        )
    elif module == LRVB_MODULE:
        st.markdown(
            "Choisissez quatre mosaïques L, R, V et B. La palette mélange les couches "
            "R, V et B, puis la luminance L fixe la brillance de chaque pixel. "
            "Le résultat est un seul fichier FITS couleur."
        )
    else:
        st.markdown(
            "Choisissez les mosaïques des canaux R, V et B (R pour la plus grande "
            "longueur d'onde, B pour la plus petite). Le préréglage "
            "Hubble (SHO) mélange 80 % du canal R et 20 % du canal V en rouge, "
            "70 % du canal V et 30 % du canal B en vert, et le canal B en bleu. "
            "Cela ne garantit pas que les filtres correspondent aux raies SII, Hα et OIII."
        )
        st.caption(
            "Les mosaïques sont alignées sur la couverture la plus étendue et à la "
            "résolution la plus faible. Les valeurs négatives du mélange sont ramenées à zéro. "
            "L'export produit trois canaux mono R, V et B, à reconstruire dans Siril."
        )
    try:
        default_directory = get_data_directory()
        compute_mode = get_mosaic_compute_mode()
    except RuntimeError as exc:
        st.error(f"Configuration invalide : {exc}")
        return
    st.caption(f"Mode de calcul configuré : {compute_mode.upper()}.")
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
        mosaics = sorted(
            path for path in folder.rglob("*.fits")
            if path.name.endswith(("_mosaic.fits", "_mosaic_REPAIRED.fits"))
            and path.is_file()
        )
        mosaic_stats = {path: path.stat() for path in mosaics}
        mosaic_labels = {
            path: f"{path.relative_to(folder)} ({format_file_size(mosaic_stats[path].st_size)})"
            for path in mosaics
        }
    except OSError as exc:
        st.error(f"Impossible de rechercher les mosaïques ou de lire leur taille : {exc}")
        return
    if not mosaics:
        st.info("Aucune mosaïque *_mosaic.fits ou *_mosaic_REPAIRED.fits trouvée dans ce dossier.")
        return

    def show_filters():
        st.subheader("Filtres détectés")
        rows = []
        unreadable = False
        for path in mosaics:
            relative_path = str(path.relative_to(folder))
            try:
                stats = mosaic_stats[path]
                header = read_mosaic_header(str(path), stats.st_size, stats.st_mtime_ns)
            except (OSError, ValueError) as exc:
                unreadable = True
                rows.append({
                    "Fichier": relative_path,
                    "Filtre": "En-tête illisible",
                    "Cibles indicatives": str(exc),
                })
                continue
            telescope = str(header.get("TELESCOP") or "").strip().upper()
            instrument = str(header.get("INSTRUME") or "").strip().upper()
            detected = filtres_en_tete(header)
            if not detected:
                rows.append({
                    "Fichier": relative_path,
                    "Filtre": "Non renseigné",
                    "Cibles indicatives": "Non identifiées",
                })
            for name, targets in detected:
                label = " / ".join(part for part in (telescope, instrument, name) if part)
                rows.append({
                    "Fichier": relative_path,
                    "Filtre": label,
                    "Cibles indicatives": (
                        "Filtre ou instrument non identifié" if targets is None
                        else ", ".join(targets) if targets
                        else "Aucune cible renseignée"
                    ),
                })
        if unreadable:
            st.warning("Certains en-têtes FITS sont illisibles ; consultez le tableau.")
        st.dataframe(
            pd.DataFrame(rows),
            hide_index=True,
            width="stretch",
            height=230,
            column_config={
                "Fichier": st.column_config.TextColumn(width=125),
                "Filtre": st.column_config.TextColumn(width=150),
                "Cibles indicatives": st.column_config.TextColumn(width=160),
            },
        )
        st.caption(
            "Cibles indicatives, pas une preuve de composition chimique. "
            "Les filtres de pupille JWST peuvent manquer dans les en-têtes des mosaïques."
        )

    if module == LRVB_MODULE:
        render_lrvb(folder, mosaics, mosaic_labels, compute_mode, show_filters)
        return
    if module == FOUR_FILTER_MODULE:
        render_four_filters(folder, mosaics, mosaic_labels, compute_mode, show_filters)
        return

    choices_column, filters_column = st.columns([1, 1.25])
    with choices_column:
        # Affichage R, V, B ; le traitement suit l'ordre de CHANNELS (B, V, R).
        selected = []
        for channel in reversed(CHANNELS):
            mosaic_column, color_column = st.columns([4, 1], vertical_alignment="bottom")
            selected.insert(0, mosaic_column.selectbox(
                f"Canal {channel}",
                mosaics,
                index=None,
                placeholder="Choisir une mosaïque",
                format_func=lambda path: mosaic_labels[path],
                key=f"palette_channel_{channel}",
                width="stretch",
            ))
            with color_column:
                channel_swatch(channel)
    with filters_column:
        show_filters()
    started = None
    if st.button("Aligner les couches"):
        st.session_state.pop("palette_aligned", None)
        if any(path is None for path in selected):
            st.warning("Sélectionnez une mosaïque pour chaque canal.")
        else:
            started = perf_counter()
            try:
                with st.spinner("Lecture et alignement des mosaïques…"):
                    gpu = None
                    if compute_mode == "gpu":
                        from core.opencl_palette import OpenCLPalette
                        from core.opencl_reproject import OpenCLReprojector

                        reprojector = OpenCLReprojector()
                        gpu = OpenCLPalette(reprojector)
                        layers, header, units, reference = align_mosaics(
                            selected, CHANNELS, reprojector=reprojector
                        )
                    else:
                        layers, header, units, reference = align_mosaics(selected, CHANNELS)
                    step = max(1, (max(layers[0].shape) + 1023) // 1024)
                    valid = common_mask(layers)
                    available = np.isfinite(layers[0])
                    for layer in layers[1:]:
                        available |= np.isfinite(layer)
                    common_pixels = int(np.count_nonzero(valid))
                    available_pixels = int(np.count_nonzero(available))
                    row, col = divmod(int(np.argmax(valid)), valid.shape[1])
                    preview_layers = [layer[row % step::step, col % step::step] for layer in layers]
                    white_level = preview_white_level(
                        compose_palette(preview_layers, PRESETS["Équilibrée"], gpu=gpu)
                    )
                st.session_state["palette_aligned"] = {
                    "paths": tuple(selected),
                    "compute_mode": compute_mode,
                    "gpu": gpu,
                    "layers": layers,
                    "header": header,
                    "units": units,
                    "reference": reference,
                    "preview_layers": preview_layers,
                    "white_level": white_level,
                    "common_pixels": common_pixels,
                    "available_pixels": available_pixels,
                    "missing_footprints": [
                        path.name for path in selected
                        if not mosaic_footprint_path(path).is_file()
                    ],
                }
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(f"Impossible d'aligner les couches : {exc}")

    aligned = st.session_state.get("palette_aligned")
    if not aligned or tuple(selected) != aligned["paths"]:
        if aligned:
            st.info("La sélection a changé : alignez à nouveau les couches.")
        return
    if aligned.get("compute_mode") != compute_mode:
        st.info("Le mode de calcul a changé : alignez à nouveau les couches.")
        return
    if "common_pixels" not in aligned:
        st.info("La vérification de couverture a changé : alignez à nouveau les couches.")
        return
    st.caption(
        f"Grille de référence : canal {aligned['reference']} — "
        f"{aligned['paths'][CHANNELS.index(aligned['reference'])].name}"
    )
    if aligned["missing_footprints"]:
        st.warning(
            "Masque de couverture absent pour : "
            + ", ".join(dict.fromkeys(aligned["missing_footprints"]))
            + ". Les pixels vides ne peuvent pas tous être identifiés."
        )
    common_pixels = aligned["common_pixels"]
    available_pixels = aligned["available_pixels"]
    if common_pixels < available_pixels:
        st.warning(
            f"Sur la grille d'alignement, {common_pixels / available_pixels * 100:.2f} % "
            "des pixels couverts sont communs aux trois canaux. Les zones sans "
            "données dans un canal restent absentes de la recomposition."
        )
    else:
        st.caption(
            "Sur la grille d'alignement, tous les pixels détectés sont communs "
            "aux trois canaux."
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
            compose_palette(aligned["preview_layers"], coefficients, gpu=aligned["gpu"]),
            aligned["white_level"],
        )
    except (RuntimeError, ValueError) as exc:
        st.error(f"Impossible de créer l'aperçu : {exc}")
        return
    preview_column.image(preview, caption="Aperçu étiré pour l'affichage uniquement")
    if started is not None:
        aligned["preparation_seconds"] = perf_counter() - started
    if "preparation_seconds" in aligned:
        st.caption(
            f"⏱️ Temps de préparation de l'aperçu : {aligned['preparation_seconds']:.2f} s "
            "(hors affichage dans le navigateur)."
        )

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

    st.subheader("Sortie RVB (canaux mono pour Siril)")
    output_folder = st.text_input(
        "Dossier de sortie des couches FITS",
        value=str(folder),
        help="Les noms sont générés automatiquement : télescope_objet_couche.fit.",
        width=600,
    )
    if st.button("Enregistrer les canaux R, V, B", type="primary"):
        if not output_folder.strip():
            st.error("Indiquez un dossier de sortie pour les couches FITS.")
        else:
            try:
                with st.spinner("Création des couches FITS…"):
                    rgb = compose_palette(aligned["layers"], coefficients, gpu=aligned["gpu"])
                    label = choice if coefficients == palettes[choice] else "Personnalisee"
                    outputs = save_palette_rgb(
                        output_folder, rgb, aligned["header"], selected, coefficients, label,
                    )
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(f"Impossible d'enregistrer les couches FITS : {exc}")
            else:
                st.success(
                    "Couches FITS enregistrées : " + ", ".join(str(path) for path in outputs)
                )


render()
