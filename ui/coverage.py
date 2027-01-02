import altair as alt
import pandas as pd
import streamlit as st
from shapely.errors import GEOSException
from shapely.geometry import box
from shapely.strtree import STRtree

from core.coverage import (
    calculate_coverage,
    candidate_filter_tokens,
    coverage_group,
    matching_candidate_ids,
    parse_region,
    project_observations,
    project_region,
    projection_center,
    suggest_mosaic_observations,
)
from core.dictionary import telescope_key
from core.mast import get_obsid, science_image_product_type
from core.sky_background import (
    coverage_wcs,
    dss_request_parameters,
    fetch_dss_fits,
    project_dss_background,
)


def boundary_records(geometry, label, prefix, tolerance):
    if geometry is None or geometry.is_empty:
        return []
    geometry = geometry.simplify(tolerance, preserve_topology=True)
    if geometry.geom_type == "Polygon":
        polygons = [geometry]
    elif hasattr(geometry, "geoms"):
        return [
            record
            for index, part in enumerate(geometry.geoms)
            for record in boundary_records(part, label, f"{prefix}-{index}", tolerance)
        ]
    else:
        return []
    records = []
    for polygon in polygons:
        for index, ring in enumerate([polygon.exterior, *polygon.interiors]):
            records.extend(
                {
                    "x": x,
                    "y": y,
                    "point": order,
                    "contour": f"{prefix}-{index}",
                    "filtre": label,
                }
                for order, (x, y) in enumerate(ring.coords)
            )
    return records


def coverage_bounds(reference, filters, scale=1.1):
    geometries = [
        item["geometry"] for item in filters.values() if item["geometry"] is not None
    ]
    bounds = [geometry.bounds for geometry in [reference, *geometries]]
    xmin = min(bound[0] for bound in bounds)
    ymin = min(bound[1] for bound in bounds)
    xmax = max(bound[2] for bound in bounds)
    ymax = max(bound[3] for bound in bounds)
    extent = max(xmax - xmin, ymax - ymin) * scale
    xmid = (xmin + xmax) / 2
    ymid = (ymin + ymax) / 2
    return (xmid - extent / 2, ymid - extent / 2,
            xmid + extent / 2, ymid + extent / 2)


@st.cache_data(ttl=24 * 3600, max_entries=32, show_spinner=False)
def cached_dss_background(center, bounds):
    wcs = coverage_wcs(center, bounds)
    parameters = dss_request_parameters(wcs, 550)
    return project_dss_background(fetch_dss_fits(parameters), wcs)


def coverage_cells(bounds):
    xmin, ymin, xmax, ymax = bounds
    step = (xmax - xmin) / 10
    return [
        {
            "cell": row * 10 + col,
            "x": xmin + col * step, "x2": xmin + (col + 1) * step,
            "y": ymin + row * step, "y2": ymin + (row + 1) * step,
        }
        for row in range(10) for col in range(10)
    ]


def cell_candidate_groups(
    observations, candidates, reference_id, cell, existing_groups=(), group_size=3,
):
    if group_size not in (3, 4):
        raise ValueError("La grille nécessite trois ou quatre filtres.")
    selected_filters = {
        tokens for obs in observations
        if len(tokens := candidate_filter_tokens(obs)) == 1
    }
    pool = {
        str(get_obsid(obs)): obs for obs in candidates
        if candidate_filter_tokens(obs) in selected_filters
    }
    pool.update({str(get_obsid(obs)): obs for obs in observations})
    _, projected, errors = project_observations(list(pool.values()), reference_id)
    area = box(cell["x"], cell["y"], cell["x2"], cell["y2"])
    matching = {
        obsid: candidate_filter_tokens(obs)
        for obsid, obs in pool.items()
        if len(candidate_filter_tokens(obs)) == 1 and obsid in projected
        and projected[obsid].intersection(area).area >= (1 - 1e-8) * area.area
    }
    ids = sorted(matching)
    if len(set(matching.values())) < group_size:
        return [], errors
    tree = STRtree([projected[obsid] for obsid in ids])
    neighbors = [set() for _ in ids]
    for anchor_index, anchor_id in enumerate(ids):
        anchor = projected[anchor_id]
        anchor_tokens = matching[anchor_id]
        for index in tree.query(anchor):
            if index <= anchor_index:
                continue
            obsid = ids[index]
            if not anchor_tokens.isdisjoint(matching[obsid]):
                continue
            geometry = projected[obsid]
            overlap = anchor.intersection(geometry).area
            if (
                overlap >= (0.99 - 1e-8) * anchor.area
                and overlap >= (0.99 - 1e-8) * geometry.area
            ):
                neighbors[anchor_index].add(index)
                neighbors[index].add(anchor_index)
    selected_ids = {str(get_obsid(obs)) for obs in observations}
    existing = {frozenset(group) for group in existing_groups}
    assigned = set().union(*existing)
    center = area.centroid
    distance = {obsid: projected[obsid].centroid.distance(center) for obsid in ids}
    best = None
    best_rank = None
    selected_indexes = {index for index, obsid in enumerate(ids) if obsid in selected_ids}

    def search(group_indexes, available, selected_count, total_distance):
        nonlocal best, best_rank
        needed = group_size - len(group_indexes)
        if not needed:
            group = tuple(ids[index] for index in group_indexes)
            if set(group) & assigned and frozenset(group) not in existing:
                return
            rank = (-selected_count, total_distance, group)
            if best_rank is None or rank < best_rank:
                best, best_rank = group, rank
            return
        if len(available) < needed:
            return
        if best_rank is not None:
            max_selected = selected_count + min(needed, len(available & selected_indexes))
            if max_selected < -best_rank[0]:
                return
            if max_selected == -best_rank[0]:
                minimum_distance = total_distance + sum(
                    sorted(distance[ids[index]] for index in available)[:needed]
                )
                tolerance = max(1e-12, abs(best_rank[1]) * 1e-12)
                if minimum_distance > best_rank[1] + tolerance:
                    return
                if minimum_distance == best_rank[1]:
                    remaining = sorted(available)
                    distances = {distance[ids[index]] for index in remaining}
                    if len(distances) == 1:
                        tied_distance = sum(
                            (distance[ids[index]] for index in remaining[:needed]),
                            total_distance,
                        )
                        first_group = tuple(
                            ids[index] for index in (*group_indexes, *remaining[:needed])
                        )
                        if tied_distance == best_rank[1] and first_group >= best_rank[2]:
                            return
        for index in sorted(available):
            following = {other for other in available & neighbors[index] if other > index}
            search(
                (*group_indexes, index), following,
                selected_count + (index in selected_indexes),
                total_distance + distance[ids[index]],
            )

    search((), set(range(len(ids))), 0, 0.0)
    return ([best] if best else []), errors


def coverage_chart(
    reference, filters, common, background=None, background_opaque=False,
    selected_point=None, visible_groups=None, bounds=None,
):
    if bounds is None:
        bounds = coverage_bounds(reference, filters)
    xmin, ymin, xmax, ymax = bounds
    extent = xmax - xmin
    tolerance = extent / 3000
    if visible_groups is None:
        visible_groups = set(filters)
    records = [
        record
        for index, (name, item) in enumerate(filters.items())
        if name in visible_groups
        for record in boundary_records(item["geometry"], name, str(index), tolerance)
    ]
    x = alt.X(
        "x:Q", title="Est / ouest (minutes d'arc)",
        scale=alt.Scale(domain=[xmax, xmin], zero=False, nice=False),
        axis=alt.Axis(grid=False),
    )
    y = alt.Y(
        "y:Q", title="Nord / sud (minutes d'arc)",
        scale=alt.Scale(domain=[ymin, ymax], zero=False, nice=False),
        axis=alt.Axis(grid=False),
    )
    base = alt.Chart(alt.InlineData(values=records)).mark_line(strokeWidth=4).encode(
        x=x, y=y, color=alt.Color(
            "filtre:N",
            title="Groupe",
            scale=alt.Scale(domain=list(filters)),
            legend=alt.Legend(
                orient="bottom", columns=1, labelLimit=0,
                values=[name for name in filters if name in visible_groups],
            ),
        ),
        detail="contour:N", order="point:Q", tooltip=["filtre:N"],
    )

    def outline(geometry, color, dashed):
        data = boundary_records(geometry, "", color, tolerance)
        return alt.Chart(alt.InlineData(values=data)).mark_line(
            color=color, strokeWidth=2, strokeDash=dashed
        ).encode(x=x, y=y, detail="contour:N", order="point:Q")

    layers = []
    if background:
        image = alt.Chart(alt.InlineData(values=[{
            "x": xmax, "x2": xmin, "y": ymax, "y2": ymin, "url": background,
        }])).mark_image(
            opacity=1 if background_opaque else 0.25,
            align="left", baseline="top", aspect=False
        ).encode(x=x, x2="x2:Q", y=y, y2="y2:Q", url="url:N")
        layers.append(image)
    grid = [{"x": xmin + extent * index / 10, "y": ymin + extent * index / 10}
            for index in range(11)]
    layers.extend((
        alt.Chart(alt.InlineData(values=grid)).mark_rule(color="#aab8ca", opacity=0.4).encode(x=x),
        alt.Chart(alt.InlineData(values=grid)).mark_rule(color="#aab8ca", opacity=0.4).encode(y=y),
        base, outline(reference, "#ffffff", [6, 4]),
                   outline(common, "#ffe066", [2, 3])))
    if selected_point:
        layers.append(alt.Chart(alt.InlineData(values=[selected_point])).mark_text(
            text="✓", color="white", stroke="black", strokeWidth=1, fontSize=20, clip=True,
        ).encode(x=x, y=y))
    click = alt.selection_point(name="cell_click", fields=["cell"], toggle=False, clear=False)
    cells = alt.Chart(alt.InlineData(values=coverage_cells((xmin, ymin, xmax, ymax)))).mark_rect(
        fill="white", fillOpacity=0, clip=True,
    ).encode(x=x, x2="x2:Q", y=y, y2="y2:Q").add_params(click)
    layers.append(cells)
    return alt.layer(*layers).properties(width=550, height=550).configure(
        background="#0a1121"
    ).configure_view(
        fill="#0a1121", stroke="#44536b"
    ).configure_axis(
        labelColor="#dce8f8", titleColor="#dce8f8", gridColor="#2b384d"
    ).configure_legend(
        labelColor="#dce8f8", titleColor="#dce8f8"
    )


def render_product_coverage(
    observations, represented_ids, reference_id, has_selected_products, unlinked_count=0,
):
    st.subheader("🗺️ Couverture estimée des produits sélectionnés")
    st.caption(
        "Cette grille utilise les empreintes des observations associées aux produits cochés. "
        "Elle ne représente pas nécessairement les contours ni les pixels réels des fichiers."
    )
    if not has_selected_products:
        st.info("Cochez au moins un produit pour afficher sa couverture estimée.")
        return

    if unlinked_count:
        st.warning(
            f"{unlinked_count} produit(s) sélectionné(s) sans observation associée : "
            "leur couverture est indéterminée."
        )
    selected = [
        obs for obs in observations if str(get_obsid(obs)) in represented_ids
    ]
    missing = represented_ids - {str(get_obsid(obs)) for obs in selected}
    if missing:
        st.warning(
            "Observations associées introuvables pour la grille : "
            + ", ".join(sorted(missing))
        )
    if not selected:
        st.warning("Aucune observation associée aux produits sélectionnés n'est disponible.")
        return

    ordered = sorted(selected, key=lambda obs: str(get_obsid(obs)) != str(reference_id))
    for obs in ordered:
        try:
            points = parse_region(obs.get("s_region"))
            project_region(points, projection_center(points))
        except (ValueError, GEOSException):
            continue
        reference_id = str(get_obsid(obs))
        break
    else:
        st.warning("Aucune empreinte valide ne permet d'afficher la grille des produits.")
        return

    try:
        reference, filters, common, errors = calculate_coverage(selected, reference_id)
    except (ValueError, GEOSException) as exc:
        st.error(f"Couverture des produits impossible à calculer : {exc}")
        return
    if errors:
        st.warning(
            "Empreintes indisponibles ou invalides pour les observations : "
            + ", ".join(f"{obsid} ({error})" for obsid, error in errors.items())
        )
    st.caption(
        f"Référence : observation {reference_id}. Contours colorés : groupes représentés ; "
        "blanc pointillé : référence ; jaune : zone commune connue."
    )
    show_background = st.checkbox(
        "Afficher le fond de ciel DSS sur la grille des produits",
        value=True,
        key="product_coverage_dss_background",
    )
    background = None
    if show_background:
        st.caption(
            "Fond indicatif DSS2 rouge, fourni par STScI/MAST ; "
            "[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) "
            "et [titulaires des droits](https://archive.stsci.edu/publishing/data-use)."
        )
        try:
            reference_obs = next(obs for obs in selected if str(get_obsid(obs)) == reference_id)
            center = tuple(projection_center(parse_region(reference_obs.get("s_region"))))
            background, survey, partial = cached_dss_background(
                center, coverage_bounds(reference, filters)
            )
            if partial:
                st.warning(f"Le fond DSS ({survey}) ne couvre qu'une partie de la grille.")
        except (OSError, RuntimeError, ValueError) as exc:
            st.warning(f"Fond de ciel DSS indisponible : {exc}")
    st.altair_chart(
        coverage_chart(reference, filters, common, background),
        width="content",
        height=min(1200, 590 + 15 * len(filters)),
        theme=None,
        key="product_coverage_chart",
    )


def reset_coverage_grid_mode():
    st.session_state.pop("coverage_grid_groups", None)
    st.session_state.pop("coverage_clicked_point", None)
    st.session_state.pop("coverage_click_error", None)
    st.session_state.pop("coverage_click_unavailable", None)
    st.session_state["coverage_click_revision"] = (
        st.session_state.get("coverage_click_revision", 0) + 1
    )


def render_observation_coverage(observations, candidates=()):
    st.subheader("🗺️ Couverture des filtres")
    st.caption(
        "Cochez les observations à comparer. Les contours MAST sont des estimations "
        "par observation, pas les couvertures exactes des produits FITS. Les "
        "observations sont regroupées par filtres, mission, instrument et cible."
    )
    st.caption(
        "La référence ne représente qu'une observation. La couverture mosaïque "
        "est estimée sur l'union des empreintes des filtres sélectionnés pour "
        "une même mission, un même instrument et une même cible."
    )
    grid_filter_count = st.radio(
        "Nombre de filtres pour la grille",
        (3, 4),
        format_func=lambda count: f"{count} filtres",
        horizontal=True,
        key="coverage_grid_filter_count",
        on_change=reset_coverage_grid_mode,
    )
    if not observations:
        st.session_state.pop("coverage_grid_groups", None)
        st.info("Cochez au moins une observation pour comparer les couvertures.")
        return

    by_id = {str(get_obsid(obs)): obs for obs in observations}
    grid_groups = [
        group for group in st.session_state.get("coverage_grid_groups", [])
        if len(group) == grid_filter_count and set(group) <= by_id.keys()
    ]
    st.session_state["coverage_grid_groups"] = grid_groups
    reference_id = st.selectbox(
        "Zone de référence",
        list(by_id),
        key="coverage_reference",
        format_func=lambda obsid: (
            f"{obsid} · {coverage_group(by_id[obsid])}"
        ),
        help="Le pourcentage indique la part de cette observation couverte par chaque filtre.",
        width=600,
    )
    try:
        reference, filters, common, errors = calculate_coverage(
            observations, reference_id
        )
    except (ValueError, GEOSException) as exc:
        st.error(f"Comparaison des couvertures impossible : {exc}")
        return

    table = []
    incomplete = False
    mosaic_incomplete = False
    for name, item in filters.items():
        percentage = item["percentage"]
        missing = bool(item["unknown"])
        if percentage is None:
            display, status = "Indéterminée", "Empreinte indisponible"
        else:
            display = f"{'≥ ' if missing else ''}{percentage:.4f} %"
            if percentage >= 100 - 1e-8:
                status = "Référence complète (estimée)"
            elif missing:
                status = "Incomplète ou indéterminée"
            else:
                status = "Incomplète"
        if percentage is None or percentage < 100 - 1e-8:
            incomplete = True
        mosaic_percentage = item["mosaic_percentage"]
        mosaic_unknown = bool(item["mosaic_unknown"])
        if mosaic_percentage is None:
            mosaic_display, mosaic_status = "Indéterminée", "Empreinte indisponible"
        else:
            mosaic_display = f"{mosaic_percentage:.4f} %"
            if mosaic_unknown:
                mosaic_status = "Indéterminée : empreintes manquantes"
            elif mosaic_percentage >= 100 - 1e-8:
                mosaic_status = "Complète (estimée)"
            else:
                mosaic_status = "Incomplète"
        if mosaic_percentage is None or mosaic_percentage < 100 - 1e-8 or mosaic_unknown:
            mosaic_incomplete = True
        table.append({
            "Groupe": name,
            "Couverture de la référence": display,
            "État": status,
            "Couverture mosaïque estimée": mosaic_display,
            "État mosaïque": mosaic_status,
        })
    st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
    if incomplete:
        st.warning(
            "Au moins une combinaison de filtres ne couvre pas entièrement la "
            "zone de référence, ou sa couverture est indéterminée. Ajoutez si "
            "possible des observations avant de charger leurs produits."
        )
    if mosaic_incomplete:
        st.warning(
            "La couverture de la mosaïque est incomplète ou indéterminée pour "
            "au moins un groupe, même si la référence est entièrement couverte."
        )
    st.caption(
        "Ces pourcentages utilisent les empreintes des observations, pas les "
        "pixels des fichiers sélectionnés ou téléchargés ; ils ne garantissent "
        "pas la couverture de la mosaïque ni de la recomposition."
    )
    if len(filters) < 2:
        st.info("Cochez plusieurs filtres pour comparer leur couverture.")
    if any(not str(observation.get("filters") or "").strip() for observation in observations):
        st.warning("Au moins une observation n'indique pas ses filtres.")
    if errors:
        st.warning(
            f"{len(errors)} empreinte(s) indisponible(s), invalides ou hors de la "
            "zone calculable. Les pourcentages concernés sont des minima."
        )
        with st.expander("Détail des empreintes indisponibles"):
            for obsid, error in errors.items():
                st.text(f"{obsid} : {error}")
    if common is not None:
        shared = min(100.0, common.area / reference.area * 100)
        qualifier = "au moins " if errors else ""
        st.caption(
            f"Zone commune connue : {qualifier}{shared:.4f} % de la référence."
        )
    else:
        st.caption("Zone commune indéterminée faute d'empreintes pour un groupe.")
    st.caption(
        "Contours colorés : couverture regroupée ; blanc pointillé : "
        "référence ; jaune : zone commune connue dans la référence."
    )
    suggestion_error = None
    try:
        suggestions, candidate_errors = suggest_mosaic_observations(
            observations, candidates, reference_id
        )
    except (ValueError, GEOSException) as exc:
        suggestion_error = exc
        suggestions, candidate_errors = [], {}
        st.warning(f"Recherche des candidats impossible : {exc}")
    chart_column, suggestions_column = st.columns([3, 2], gap="large")
    with chart_column:
        st.caption(
            "Groupes affichés sur la carte (sans effet sur la sélection ni les calculs) :"
        )
        visible_groups = {
            name for name in filters
            if st.checkbox(name, value=True, key=f"coverage_visible_{name}")
        }
        show_background = st.checkbox(
            "Afficher le fond de ciel DSS",
            value=True,
            key="coverage_dss_background",
            help="Image DSS récupérée sur STScI/MAST et reprojetée sur la grille.",
        )
        background_opaque = st.checkbox(
            "Afficher le fond DSS sans transparence",
            key="coverage_dss_opaque",
            disabled=not show_background,
        )
        reference_observation = by_id[reference_id]
        is_roman_coadd = (
            telescope_key(reference_observation.get("obs_collection")) == "Roman"
            and science_image_product_type({
                "obs_collection": reference_observation.get("obs_collection"),
                "productFilename": reference_observation.get("dataURL"),
            }) == "COADD"
        )
        # Leave whole edge cells beyond the selected COADD tiles.
        bounds = coverage_bounds(reference, filters, scale=1.3 if is_roman_coadd else 1.1)
        background = None
        if show_background:
            st.caption(
                "Fond indicatif DSS2 rouge (POSS-II/UKSTU), fourni par STScI/MAST ; "
                "[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) "
                "et [titulaires des droits](https://archive.stsci.edu/publishing/data-use). "
                "L'image peut différer des observations sélectionnées."
            )
            try:
                center = tuple(projection_center(parse_region(by_id[reference_id].get("s_region"))))
                with st.spinner("Chargement du fond DSS…"):
                    background, survey, partial = cached_dss_background(center, bounds)
                if partial:
                    st.warning(f"Le fond DSS ({survey}) ne couvre qu'une partie de la grille.")
            except (OSError, RuntimeError, ValueError) as exc:
                st.warning(f"Fond de ciel DSS indisponible : {exc}")
        st.caption(
            f"Cliquez sur une case pour sélectionner un seul groupe de {grid_filter_count} filtres, "
            "parmi les filtres déjà cochés, en privilégiant ces observations. "
            "Chaque observation doit "
            "indiquer un seul filtre scientifique (hors CLEAR). Chaque empreinte doit "
            "couvrir toute la case et se recouvrir à au moins 99 % dans les deux sens "
            "avec chacune des autres."
        )
        revision = st.session_state.get("coverage_click_revision", 0)
        previous_point = st.session_state.get("coverage_clicked_point")
        selected_point = (
            previous_point["point"]
            if previous_point
            and previous_point["reference_id"] == reference_id
            and set(previous_point["ids"]) <= set(by_id) else None
        )
        chart = st.altair_chart(
            coverage_chart(
                reference, filters, common, background, background_opaque, selected_point,
                visible_groups=visible_groups, bounds=bounds,
            ),
            width="content",
            height=min(1200, 590 + 15 * len(filters)),
            theme=None,
            key=f"coverage_click_{revision}",
            on_select="rerun",
        )
        clicked = chart.selection.get("cell_click", [])
        if clicked:
            cell_id = clicked[0].get("cell")
            st.session_state["coverage_click_revision"] = revision + 1
            if not isinstance(cell_id, int) or not 0 <= cell_id < 100:
                st.session_state["coverage_click_error"] = "La case sélectionnée est invalide."
            else:
                cell = coverage_cells(bounds)[cell_id]
                selected_ids = {str(get_obsid(item)) for item in observations}
                history = st.session_state.get("mosaic_proposal_history", {})
                proposals = {
                    **{obsid: history[obsid] for obsid in selected_ids & history.keys()},
                    **{str(get_obsid(item["observation"])): item for item in suggestions},
                }
                try:
                    groups, click_errors = cell_candidate_groups(
                        observations, candidates, reference_id, cell,
                        existing_groups=grid_groups,
                        group_size=grid_filter_count,
                    )
                except (ValueError, RuntimeError, GEOSException) as exc:
                    groups = []
                    click_errors = {}
                    st.session_state["coverage_click_error"] = (
                        f"Sélection sur la grille impossible : {exc}"
                    )
                if not groups and "coverage_click_error" not in st.session_state:
                    st.session_state["coverage_click_error"] = (
                        f"Aucun groupe de {grid_filter_count} filtres ne couvre entièrement "
                        "cette case avec un recouvrement d'au moins 99 % dans les deux sens."
                    )
                elif groups:
                    matches = {obsid for group in groups for obsid in group}
                    st.session_state["selected_observation_ids"] = list(dict.fromkeys(
                        str(get_obsid(item)) for item in [*candidates, *observations]
                        if str(get_obsid(item)) in selected_ids | matches
                    ))
                    linked = st.session_state.setdefault("mosaic_linked_candidate_groups", [])
                    for group in groups:
                        newly_selected = set(group) - selected_ids
                        if newly_selected:
                            linked.append(sorted(newly_selected))
                    known = {frozenset(group) for group in grid_groups}
                    st.session_state["coverage_grid_groups"] = [
                        *grid_groups,
                        *(group for group in groups if frozenset(group) not in known),
                    ]
                    st.session_state["mosaic_last_selected_candidate_ids"] = sorted(matches)
                    st.session_state["mosaic_rejected_candidate_ids"] = sorted(
                        set(st.session_state.get("mosaic_rejected_candidate_ids", [])) - matches
                    )
                    st.session_state["mosaic_extension_ids"] = sorted(
                        set(st.session_state.get("mosaic_extension_ids", []))
                        | {str(get_obsid(item["observation"])) for item in proposals.values()
                           if str(get_obsid(item["observation"])) in matches
                           and item["extension_percent"] > 0}
                    )
                    st.session_state.setdefault("mosaic_proposal_history", {}).update({
                        str(get_obsid(item["observation"])): item for item in suggestions
                    })
                    st.session_state["coverage_clicked_point"] = {
                        "reference_id": reference_id,
                        "ids": sorted(matches),
                        "point": {"x": (cell["x"] + cell["x2"]) / 2,
                                  "y": (cell["y"] + cell["y2"]) / 2},
                    }
                    st.session_state["mosaic_candidates"] = True
                    st.session_state.pop("coverage_click_error", None)
                if click_errors:
                    st.session_state["coverage_click_unavailable"] = (
                        f"{len(click_errors)} observation(s) n'ont pas pu être évaluées "
                        "pour cette case : empreinte absente, invalide ou hors zone calculable."
                    )
            st.rerun()
        click_error = st.session_state.pop("coverage_click_error", None)
        if click_error:
            st.warning(click_error)
        unavailable = st.session_state.pop("coverage_click_unavailable", None)
        if unavailable:
            st.warning(unavailable)
    with suggestions_column:
        panel = st.expander(
            "🔎 Candidats probales", key="mosaic_candidates", on_change="rerun"
        )
        if panel.open:
            with panel:
                st.caption(
                    "Observations du même groupe (filtres, mission, "
                    "instrument et cible), classées par gain estimé. La colonne "
                    "Télécharger reste synchronisée avec le tableau principal. "
                    "Indépendamment du choix pour la grille, cocher un candidat "
                    "sélectionne aussi deux candidats de "
                    "filtres différents déjà sélectionnés, avec un recouvrement "
                    "d'au moins 90 % dans les deux sens. Si deux candidats "
                    "compatibles manquent, la sélection est refusée. Décocher un "
                    "candidat barre ceux qui sont retirés avec lui ; ils restent "
                    "visibles et peuvent être recochés. Le dernier groupe sélectionné "
                    "apparaît en gris. La réinitialisation décoche les candidats et "
                    "efface leurs marques. La sélection globale coche toutes les "
                    "candidats du tableau, même sans groupe de trois filtres."
                )
                if suggestion_error is not None:
                    st.error(f"Recherche des candidats impossible : {suggestion_error}")
                else:
                    selected_ids = {
                        str(get_obsid(observation))
                        for observation in observations
                    }
                    last_selected_ids = set(
                        st.session_state.get("mosaic_last_selected_candidate_ids", [])
                    ) & selected_ids
                    st.session_state["mosaic_last_selected_candidate_ids"] = sorted(
                        last_selected_ids
                    )
                    rejected_ids = set(
                        st.session_state.get("mosaic_rejected_candidate_ids", [])
                    ) - selected_ids
                    st.session_state["mosaic_rejected_candidate_ids"] = sorted(rejected_ids)
                    proposal_history = st.session_state.setdefault(
                        "mosaic_proposal_history", {}
                    )
                    suggestion_by_id = {
                        str(get_obsid(item["observation"])): item
                        for item in suggestions
                    }
                    proposal_history.update(suggestion_by_id)
                    reset_ids = set(st.session_state.get("mosaic_reset_candidate_ids", []))
                    proposal_by_id = {
                        **suggestion_by_id,
                        **{
                            obsid: proposal_history[obsid]
                            for obsid in (selected_ids | rejected_ids | reset_ids) & proposal_history.keys()
                            if obsid not in suggestion_by_id
                        },
                    }
                    proposal_items = sorted(
                        proposal_by_id.values(),
                        key=lambda item: (
                            -item["missing_percent"],
                            -item["extension_percent"],
                            str(get_obsid(item["observation"])),
                        ),
                    )
                    if proposal_items:
                        reset_column, select_column = st.columns(2)
                        reset_clicked = reset_column.button(
                            "Réinitialiser les candidates", key="reset_mosaic_candidates"
                        )
                        select_clicked = select_column.button(
                            "Sélectionner toutes les candidates", key="select_all_mosaic_candidates"
                        )
                        if reset_clicked:
                            proposal_ids = set(proposal_by_id)
                            removed_ids = selected_ids & proposal_ids
                            st.session_state["selected_observation_ids"] = [
                                str(get_obsid(observation))
                                for observation in observations
                                if str(get_obsid(observation)) not in removed_ids
                            ]
                            st.session_state["mosaic_reset_candidate_ids"] = sorted(
                                reset_ids | removed_ids | rejected_ids
                            )
                            st.session_state["mosaic_rejected_candidate_ids"] = []
                            st.session_state["mosaic_last_selected_candidate_ids"] = []
                            st.session_state["mosaic_linked_candidate_groups"] = []
                            st.session_state["mosaic_extension_ids"] = sorted(
                                set(st.session_state.get("mosaic_extension_ids", []))
                                - removed_ids
                            )
                            st.session_state.pop("mosaic_candidate_error", None)
                            st.session_state["mosaic_suggestions_revision"] = (
                                st.session_state.get("mosaic_suggestions_revision", 0) + 1
                            )
                            st.rerun()
                        if select_clicked:
                            proposal_ids = set(proposal_by_id)
                            next_selected_ids = selected_ids | proposal_ids
                            st.session_state["selected_observation_ids"] = list(
                                dict.fromkeys(
                                    str(get_obsid(observation))
                                    for observation in [*candidates, *observations]
                                    if str(get_obsid(observation)) in next_selected_ids
                                )
                            )
                            st.session_state["mosaic_rejected_candidate_ids"] = sorted(
                                rejected_ids - next_selected_ids
                            )
                            st.session_state["mosaic_last_selected_candidate_ids"] = []
                            st.session_state["mosaic_extension_ids"] = sorted(
                                (
                                    set(st.session_state.get("mosaic_extension_ids", []))
                                    - proposal_ids
                                    | {
                                        obsid for obsid, item in proposal_by_id.items()
                                        if item["extension_percent"] > 0
                                    }
                                ) & next_selected_ids
                            )
                            st.session_state.pop("mosaic_candidate_error", None)
                            st.session_state["mosaic_suggestions_revision"] = (
                                st.session_state.get("mosaic_suggestions_revision", 0) + 1
                            )
                            st.rerun()
                        candidate_error = st.session_state.pop("mosaic_candidate_error", None)
                        if candidate_error:
                            st.warning(candidate_error)
                        suggestion_rows = pd.DataFrame([{
                            "Télécharger": (
                                str(get_obsid(item["observation"])) in selected_ids
                            ),
                            "Observation": str(get_obsid(item["observation"])),
                            "Télescope": item["observation"].get("obs_collection", ""),
                            "Instrument": item["observation"].get("instrument_name", ""),
                            "Filtres": item["observation"].get("filters", ""),
                            "Référence ajoutée (%)": round(item["missing_percent"], 4),
                            "Extension (%)": round(item["extension_percent"], 4),
                            "Recouvrement (%)": round(item["overlap_percent"], 4),
                        } for item in proposal_items])
                        displayed_suggestions = suggestion_rows
                        rejected_rows = suggestion_rows.index[
                            suggestion_rows["Observation"].isin(rejected_ids)
                        ]
                        last_selected_rows = suggestion_rows.index[
                            suggestion_rows["Observation"].isin(last_selected_ids)
                        ]
                        if len(rejected_rows):
                            # Le tableau canvas ne prend pas en charge le texte barré CSS.
                            displayed_suggestions = suggestion_rows.style.format(
                                lambda value: "".join(f"{char}\u0336" for char in str(value)),
                                subset=(rejected_rows, suggestion_rows.columns.drop("Télécharger")),
                                precision=4,
                            )
                        if len(last_selected_rows):
                            if displayed_suggestions is suggestion_rows:
                                displayed_suggestions = suggestion_rows.style.format(precision=4)
                            displayed_suggestions = displayed_suggestions.set_properties(
                                subset=(
                                    last_selected_rows,
                                    suggestion_rows.columns.drop("Télécharger"),
                                ),
                                **{"background-color": "#555555"},
                            )
                        selected_ids_key = "_".join(
                            sorted(selected_ids)
                        )
                        editor_key = f"mosaic_suggestions_{reference_id}_{selected_ids_key}"
                        revision = st.session_state.get("mosaic_suggestions_revision", 0)
                        if revision:
                            editor_key = f"{editor_key}_r{revision}"
                        edited_suggestions = st.data_editor(
                            displayed_suggestions,
                            key=editor_key,
                            column_config={
                                "Télécharger": st.column_config.CheckboxColumn(
                                    "Télécharger",
                                    help=(
                                        "Cochez pour l'ajouter ou décochez-la "
                                        "pour la retirer de la sélection."
                                    ),
                                )
                            },
                            disabled=[
                                column for column in suggestion_rows.columns
                                if column != "Télécharger"
                            ],
                            hide_index=True,
                            num_rows="fixed",
                            width="stretch",
                        )
                        selected_suggestions = set(
                            edited_suggestions.loc[
                                edited_suggestions["Télécharger"], "Observation"
                            ]
                        )
                        proposal_ids = set(proposal_by_id)
                        previous_suggestions = selected_ids & proposal_ids
                        added = selected_suggestions - previous_suggestions
                        removed = previous_suggestions - selected_suggestions
                        linked_groups = [
                            set(group) & selected_ids
                            for group in st.session_state.get("mosaic_linked_candidate_groups", [])
                        ]
                        linked_groups = [group for group in linked_groups if group]
                        try:
                            if len(added) > 1:
                                st.session_state["mosaic_candidate_error"] = (
                                    "Sélectionnez une seule candidate à la fois pour "
                                    "former un groupe de trois filtres différents."
                                )
                                st.session_state["mosaic_suggestions_revision"] = revision + 1
                                st.rerun()
                            matches_by_id = {
                                obsid: matching_candidate_ids(
                                    proposal_by_id[obsid]["observation"],
                                    [item["observation"] for item in proposal_items],
                                    reference_id,
                                    observations,
                                )
                                for obsid in added
                            }
                            if any(len(matches) != 3 for matches in matches_by_id.values()):
                                st.session_state["mosaic_candidate_error"] = (
                                    "Sélection impossible : deux candidates de filtres "
                                    "différents avec un recouvrement d'au moins 90 % "
                                    "sont nécessaires."
                                )
                                st.session_state["mosaic_suggestions_revision"] = revision + 1
                                st.rerun()
                            for changed_ids, select in ((added, True), (removed, False)):
                                for obsid in changed_ids:
                                    if select:
                                        last_selected_ids = matches_by_id[obsid]
                                        newly_selected = matches_by_id[obsid] - selected_ids
                                        selected_suggestions.update(newly_selected)
                                        if newly_selected:
                                            linked_groups.append(newly_selected)
                                    else:
                                        group_to_remove = {obsid}
                                        remaining = []
                                        for group in linked_groups:
                                            if obsid in group:
                                                group_to_remove.update(group)
                                            else:
                                                remaining.append(group)
                                        group_to_remove.discard(str(reference_id))
                                        if obsid == str(reference_id):
                                            selected_suggestions.add(obsid)
                                        selected_suggestions.difference_update(group_to_remove)
                                        linked_groups = remaining
                        except (ValueError, GEOSException) as exc:
                            st.error(f"Regroupement des candidates impossible : {exc}")
                            return reference_id
                        st.session_state["mosaic_linked_candidate_groups"] = [
                            sorted(group) for group in linked_groups
                        ]
                        next_selected_ids = (
                            selected_ids - proposal_ids
                        ) | selected_suggestions
                        st.session_state["mosaic_last_selected_candidate_ids"] = sorted(
                            last_selected_ids & next_selected_ids
                        )
                        rejected_ids.update((selected_ids - next_selected_ids) & proposal_ids)
                        rejected_ids.difference_update(next_selected_ids)
                        st.session_state["mosaic_rejected_candidate_ids"] = sorted(rejected_ids)
                        extension_ids = (
                            set(st.session_state.get("mosaic_extension_ids", []))
                            - proposal_ids
                            | {
                                obsid for obsid in selected_suggestions
                                if proposal_by_id[obsid]["extension_percent"] > 0
                            }
                        ) & next_selected_ids
                        st.session_state["mosaic_extension_ids"] = sorted(extension_ids)
                        if next_selected_ids != selected_ids:
                            st.session_state["selected_observation_ids"] = list(
                                dict.fromkeys(
                                    str(get_obsid(observation))
                                    for observation in [*candidates, *observations]
                                    if str(get_obsid(observation))
                                    in next_selected_ids
                                )
                            )
                            st.rerun()
                        st.caption(
                            "Gains rapportés à la surface de référence ; recouvrement "
                            "rapporté à celle du candidat. Une extension exige un "
                            "recouvrement avec une observation du même groupe. "
                            "Les contours sont estimés et les fichiers FITS restent à vérifier. "
                            "Des empreintes sélectionnées manquantes peuvent surestimer les gains."
                        )
                    else:
                        st.info(
                            "Aucune observation candidate ne complète la couverture connue."
                        )
                    if candidate_errors:
                        st.warning(
                            f"{len(candidate_errors)} observation(s) non évaluables "
                            "automatiquement : empreinte absente, invalide ou hors zone calculable."
                        )
                        ignored = {
                            str(get_obsid(obs)): obs for obs in candidates
                            if str(get_obsid(obs)) in candidate_errors
                        }
                        st.dataframe(
                            pd.DataFrame([{
                                "Observation": obsid,
                                "Télescope": obs.get("obs_collection", ""),
                                "Instrument": obs.get("instrument_name", ""),
                                "Filtres": obs.get("filters", ""),
                                "Motif": candidate_errors[obsid],
                            } for obsid, obs in ignored.items()]),
                            hide_index=True,
                            width="stretch",
                        )
                        st.caption(
                            "Ajoutez-les, chargez leurs produits FITS, puis cochez les fichiers "
                            "à examiner. Leur couverture reste indéterminée sans empreinte valide."
                        )
                        manually_selected = st.multiselect(
                            "Observations à examiner manuellement",
                            list(ignored),
                            format_func=lambda obsid: (
                                f"{obsid} · {coverage_group(ignored[obsid])}"
                            ),
                            key="manual_mosaic_candidates",
                        )
                        if st.button(
                            "Ajouter à la sélection", disabled=not manually_selected
                        ):
                            selected = {
                                str(get_obsid(obs)) for obs in observations
                            } | set(manually_selected)
                            ordered = dict.fromkeys(
                                str(get_obsid(obs)) for obs in [*candidates, *observations]
                                if str(get_obsid(obs)) in selected
                            )
                            st.session_state["selected_observation_ids"] = list(ordered)
                            st.rerun()
    return reference_id
