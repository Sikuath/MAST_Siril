import altair as alt
import pandas as pd
import streamlit as st
from shapely.errors import GEOSException

from core.coverage import calculate_coverage, coverage_group, suggest_mosaic_observations
from core.mast import get_obsid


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


def coverage_chart(reference, filters, common):
    geometries = [
        item["geometry"] for item in filters.values() if item["geometry"] is not None
    ]
    bounds = [geometry.bounds for geometry in [reference, *geometries]]
    xmin = min(bound[0] for bound in bounds)
    ymin = min(bound[1] for bound in bounds)
    xmax = max(bound[2] for bound in bounds)
    ymax = max(bound[3] for bound in bounds)
    extent = max(xmax - xmin, ymax - ymin) * 1.1
    xmid = (xmin + xmax) / 2
    ymid = (ymin + ymax) / 2
    tolerance = extent / 3000
    records = [
        record
        for index, (name, item) in enumerate(filters.items())
        for record in boundary_records(item["geometry"], name, str(index), tolerance)
    ]
    x = alt.X(
        "x:Q", title="Est / ouest (minutes d'arc)",
        scale=alt.Scale(domain=[xmid + extent / 2, xmid - extent / 2], zero=False),
    )
    y = alt.Y(
        "y:Q", title="Nord / sud (minutes d'arc)",
        scale=alt.Scale(domain=[ymid - extent / 2, ymid + extent / 2], zero=False),
    )
    base = alt.Chart(alt.InlineData(values=records)).mark_line(strokeWidth=4).encode(
        x=x, y=y, color=alt.Color(
            "filtre:N",
            title="Groupe",
            legend=alt.Legend(orient="bottom", columns=1, labelLimit=0),
        ),
        detail="contour:N", order="point:Q", tooltip=["filtre:N"],
    )

    def outline(geometry, color, dashed):
        data = boundary_records(geometry, "", color, tolerance)
        return alt.Chart(alt.InlineData(values=data)).mark_line(
            color=color, strokeWidth=2, strokeDash=dashed
        ).encode(x=x, y=y, detail="contour:N", order="point:Q")

    return (
        base
        + outline(reference, "#ffffff", [6, 4])
        + outline(common, "#ffe066", [2, 3])
    ).properties(width=550, height=550).configure(
        background="#0a1121"
    ).configure_view(
        fill="#0a1121", stroke="#44536b"
    ).configure_axis(
        labelColor="#dce8f8", titleColor="#dce8f8", gridColor="#2b384d"
    ).configure_legend(
        labelColor="#dce8f8", titleColor="#dce8f8"
    )


def render_observation_coverage(observations, candidates=()):
    st.subheader("🗺️ Couverture des filtres")
    st.caption(
        "Cochez les observations à comparer. Les contours MAST sont des estimations "
        "par observation, pas les couvertures exactes des produits FITS. Les "
        "observations sont regroupées par filtres, mission, instrument et cible."
    )
    if not observations:
        st.info("Cochez au moins une observation pour comparer les couvertures.")
        return

    by_id = {str(get_obsid(obs)): obs for obs in observations}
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
    for name, item in filters.items():
        percentage = item["percentage"]
        missing = bool(item["unknown"])
        if percentage is None:
            display, status = "Indéterminée", "Empreinte indisponible"
        else:
            display = f"{'≥ ' if missing else ''}{percentage:.4f} %"
            if percentage >= 100 - 1e-8:
                status = "Complète (estimée)"
            elif missing:
                status = "Incomplète ou indéterminée"
            else:
                status = "Incomplète"
        if percentage is None or percentage < 100 - 1e-8:
            incomplete = True
        table.append({"Groupe": name, "Couverture de la référence": display, "État": status})
    st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
    if incomplete:
        st.warning(
            "Au moins une combinaison de filtres ne couvre pas entièrement la "
            "zone de référence, ou sa couverture est indéterminée. Ajoutez si "
            "possible des observations avant de charger leurs produits."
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
    chart_column, suggestions_column = st.columns([3, 2], gap="large")
    with chart_column:
        st.altair_chart(
            coverage_chart(reference, filters, common),
            width="content",
            height=min(1200, 590 + 15 * len(filters)),
            theme=None,
        )
    with suggestions_column:
        panel = st.expander(
            "🔎 Observations candidates", key="mosaic_candidates", on_change="rerun"
        )
        if panel.open:
            with panel:
                st.caption(
                    "Observations candidates du même groupe (filtres, mission, "
                    "instrument et cible), classées par gain estimé. La colonne "
                    "Télécharger reste synchronisée avec le tableau principal."
                )
                try:
                    suggestions, candidate_errors = suggest_mosaic_observations(
                        observations, candidates, reference_id
                    )
                except (ValueError, GEOSException) as exc:
                    st.error(f"Recherche des candidats impossible : {exc}")
                else:
                    selected_ids = {
                        str(get_obsid(observation))
                        for observation in observations
                    }
                    proposal_history = st.session_state.setdefault(
                        "mosaic_proposal_history", {}
                    )
                    suggestion_by_id = {
                        str(get_obsid(item["observation"])): item
                        for item in suggestions
                    }
                    proposal_history.update(suggestion_by_id)
                    proposal_by_id = {
                        **suggestion_by_id,
                        **{
                            obsid: proposal_history[obsid]
                            for obsid in selected_ids & proposal_history.keys()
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
                        selected_ids_key = "_".join(
                            sorted(selected_ids)
                        )
                        edited_suggestions = st.data_editor(
                            suggestion_rows,
                            key=f"mosaic_suggestions_{reference_id}_{selected_ids_key}",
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
                        next_selected_ids = (
                            selected_ids - proposal_ids
                        ) | selected_suggestions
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
