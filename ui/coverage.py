import altair as alt
import pandas as pd
import streamlit as st
from shapely.errors import GEOSException

from core.coverage import calculate_coverage, coverage_group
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


def render_observation_coverage(observations):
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
    st.altair_chart(
        coverage_chart(reference, filters, common),
        width="content",
        height=min(1200, 590 + 15 * len(filters)),
        theme=None,
    )
    return reference_id
