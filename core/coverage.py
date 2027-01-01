import math
import re
from collections import defaultdict
from itertools import combinations

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from shapely.geometry import Polygon
from shapely.ops import unary_union

from core.mast import get_obsid


def parse_region(value):
    tokens = str(value or "").strip().split()
    if not tokens:
        raise ValueError("Empreinte MAST absente.")
    kind = tokens.pop(0).upper()
    if tokens and tokens[0].upper() == "ICRS":
        tokens.pop(0)
    elif tokens and tokens[0][0].isalpha() and tokens[0].upper() != "NAN":
        raise ValueError(f"Repère céleste non pris en charge : {tokens[0]}.")
    if kind not in ("POLYGON", "CIRCLE"):
        raise ValueError(f"Type d'empreinte non pris en charge : {kind}.")
    try:
        numbers = np.array([float(token) for token in tokens], dtype=float)
    except ValueError as exc:
        raise ValueError("Coordonnées de l'empreinte invalides.") from exc
    if not np.isfinite(numbers).all():
        raise ValueError("Coordonnées de l'empreinte invalides.")
    if kind == "CIRCLE":
        if len(numbers) != 3 or not 0 < numbers[2] < 90:
            raise ValueError("Cercle MAST invalide ou trop étendu.")
        ra, dec, radius = numbers
        if not 0 <= ra <= 360 or not -90 <= dec <= 90:
            raise ValueError("Coordonnées du cercle MAST invalides.")
        circle = SkyCoord(ra=ra * u.deg, dec=dec * u.deg, frame="icrs")
        points = circle.directional_offset_by(
            np.linspace(0, 360, 128, endpoint=False) * u.deg, radius * u.deg
        )
        return np.column_stack((points.ra.deg, points.dec.deg))
    if len(numbers) < 6 or len(numbers) % 2:
        raise ValueError("Polygone MAST invalide.")
    points = numbers.reshape(-1, 2)
    if np.any((points[:, 0] < 0) | (points[:, 0] > 360)) or np.any(
        (points[:, 1] < -90) | (points[:, 1] > 90)
    ):
        raise ValueError("Coordonnées du polygone MAST invalides.")
    return points


def filter_name(observation):
    filters = str(observation.get("filters") or "").strip()
    if not filters:
        return f"Filtre non renseigné (observation {get_obsid(observation)})"
    return ";".join(part.strip().upper() for part in filters.split(";"))


def coverage_group(observation):
    return " · ".join((filter_name(observation), *coverage_context(observation)))

def coverage_context(observation):
    """Identifie le contexte commun indépendamment du filtre."""
    fields = ("obs_collection", "instrument_name", "target_name")
    values = []

    for field in fields:
        value = str(observation.get(field) or "").strip().upper()
        if value in {"", "UNKNOWN", "NONE", "N/A"}:
            value = f"{field} inconnu (observation {get_obsid(observation)})"
        values.append(value)

    return tuple(values)

def projection_center(points):
    coordinates = SkyCoord(ra=points[:, 0] * u.deg, dec=points[:, 1] * u.deg)
    vector = coordinates.cartesian.xyz.value.mean(axis=1)
    norm = np.linalg.norm(vector)
    if norm < 1e-12:
        raise ValueError("Impossible de déterminer le centre de la zone de référence.")
    vector /= norm
    return math.atan2(vector[1], vector[0]), math.asin(vector[2])


def project_region(points, center):
    lon = np.deg2rad(points[:, 0])
    lat = np.deg2rad(points[:, 1])
    lon0, lat0 = center
    delta = lon - lon0
    cos_distance = (
        np.sin(lat0) * np.sin(lat)
        + np.cos(lat0) * np.cos(lat) * np.cos(delta)
    )
    if np.any(cos_distance <= 0):
        raise ValueError("Empreinte trop éloignée de la zone de référence.")
    scale = np.sqrt(2 / (1 + cos_distance))
    to_arcmin = 180 * 60 / np.pi
    x = scale * np.cos(lat) * np.sin(delta) * to_arcmin
    y = scale * (
        np.cos(lat0) * np.sin(lat)
        - np.sin(lat0) * np.cos(lat) * np.cos(delta)
    ) * to_arcmin
    polygon = Polygon(np.column_stack((x, y)))
    if not polygon.is_valid or polygon.area <= 0:
        raise ValueError("Polygone MAST invalide ou de surface nulle.")
    return polygon


def project_observations(observations, reference_id):
    parsed = {}
    errors = {}
    by_id = {str(get_obsid(obs)): obs for obs in observations}
    for obsid, observation in by_id.items():
        try:
            parsed[obsid] = parse_region(observation.get("s_region"))
        except ValueError as exc:
            errors[obsid] = str(exc)
    reference_id = str(reference_id)
    if reference_id not in by_id:
        raise ValueError("L'observation de référence n'est pas sélectionnée.")
    if reference_id not in parsed:
        raise ValueError(
            f"Empreinte de référence indisponible : {errors[reference_id]}"
        )

    center = projection_center(parsed[reference_id])
    try:
        reference = project_region(parsed[reference_id], center)
    except ValueError as exc:
        raise ValueError(f"Empreinte de référence invalide : {exc}") from exc
    projected = {}
    for obsid in by_id:
        if obsid in parsed:
            try:
                projected[obsid] = project_region(parsed[obsid], center)
            except ValueError as exc:
                errors[obsid] = str(exc)
    return reference, projected, errors


def calculate_coverage(observations, reference_id):
    reference, projected, errors = project_observations(observations, reference_id)
    groups = defaultdict(list)
    unknown = defaultdict(list)
    contexts = {}
    context_groups = defaultdict(set)
    context_unknown = defaultdict(list)
    for observation in observations:
        obsid = str(get_obsid(observation))
        name = coverage_group(observation)
        context = coverage_context(observation)
        contexts[name] = context
        context_groups[context].add(name)
        if obsid in projected:
            groups[name].append(projected[obsid])
        if obsid in errors:
            unknown[name].append(obsid)
            context_unknown[context].append(obsid)

    filters = {}
    common = reference
    geometries = {
        name: unary_union(items) for name, items in groups.items()
    }
    mosaic_areas = {
        context: unary_union([
            geometries[name] for name in names if name in geometries
        ])
        for context, names in context_groups.items()
    }
    for name in sorted(set(groups) | set(unknown)):
        geometry = geometries.get(name)
        mosaic_area = mosaic_areas[contexts[name]]
        percentage = (
            min(100.0, geometry.intersection(reference).area / reference.area * 100)
            if geometry is not None else None
        )
        mosaic_percentage = (
            min(100.0, geometry.area / mosaic_area.area * 100)
            if geometry is not None and mosaic_area.area > 0 else None
        )
        filters[name] = {
            "geometry": geometry,
            "percentage": percentage,
            "unknown": unknown[name],
            "mosaic_percentage": mosaic_percentage,
            "mosaic_unknown": context_unknown[contexts[name]],
        }
        if common is not None:
            common = common.intersection(geometry) if geometry is not None else None
    return reference, filters, common, errors


def candidate_filter_tokens(observation):
    value = str(observation.get("filters") or "").strip().upper()
    if value in {"", "UNKNOWN", "NONE", "N/A"}:
        return frozenset()
    return frozenset(
        part
        for part in re.split(r"[;,+/\s]+", value)
        if part and not part.startswith("CLEAR") and part not in {"UNKNOWN", "NONE"}
    )


def matching_candidate_ids(
    observation, candidates, reference_id, observations, projected=None, proximity=None
):
    """Trouve deux candidates de filtres distincts pour la même zone du ciel."""
    obsid = str(get_obsid(observation))
    selected_filters = candidate_filter_tokens(observation)
    if any(
        str(observation.get(field) or "").strip().upper() in {"", "UNKNOWN", "NONE", "N/A"}
        for field in ("filters", "obs_collection", "instrument_name", "target_name")
    ) or not selected_filters:
        return {obsid}
    selected_contexts = {coverage_context(item) for item in observations}

    matching = [
        candidate for candidate in candidates
        if coverage_context(candidate) in selected_contexts
        and candidate_filter_tokens(candidate)
        and candidate_filter_tokens(candidate).isdisjoint(selected_filters)
    ]
    if projected is None:
        _, projected, _ = project_observations([*observations, observation, *matching], reference_id)
    if obsid not in projected:
        return {obsid}
    geometry = projected[obsid]
    selected_ids = {str(get_obsid(item)) for item in observations}
    eligible = {}

    def candidate_rank(item):
        if proximity is not None:
            return (proximity[item[0]], -item[2], item[0])
        return (-(item[0] in selected_ids), -item[2], item[0])

    for candidate in matching:
        candidate_id = str(get_obsid(candidate))
        other = projected.get(candidate_id)
        if other is None:
            continue
        overlap = geometry.intersection(other).area
        if overlap >= 0.90 * geometry.area and overlap >= 0.90 * other.area:
            tokens = candidate_filter_tokens(candidate)
            choice = (
                candidate_id, tokens, min(overlap / geometry.area, overlap / other.area)
            )
            previous = eligible.get(tokens)
            if previous is None or candidate_rank(choice) < candidate_rank(previous):
                eligible[tokens] = choice
    pairs = (
        (first, second)
        for first, second in combinations(eligible.values(), 2)
        if first[1].isdisjoint(second[1])
    )
    def pair_rank(pair):
        if proximity is not None:
            return (
                sum(proximity[item[0]] for item in pair),
                -min(item[2] for item in pair),
                tuple(sorted(item[0] for item in pair)),
            )
        return (
            -sum(item[0] in selected_ids for item in pair),
            -min(item[2] for item in pair),
            -sum(item[2] for item in pair),
            tuple(sorted(item[0] for item in pair)),
        )

    best = min(pairs, key=pair_rank, default=None)
    if best is None:
        return {obsid}
    first, second = best
    return {obsid, first[0], second[0]}


def suggest_mosaic_observations(observations, candidates, reference_id):
    reference, groups, _, _ = calculate_coverage(observations, reference_id)
    selected_ids = {str(get_obsid(obs)) for obs in observations}
    covered_groups = {
        name: item["geometry"] for name, item in groups.items()
        if item["geometry"] is not None
    }
    eligible = [
        obs for obs in candidates
        if str(get_obsid(obs)) not in selected_ids
        and coverage_group(obs) in covered_groups
    ]
    if not eligible:
        return [], {}

    _, projected, errors = project_observations([*observations, *eligible], reference_id)
    missing_areas = {
        name: reference.difference(covered) for name, covered in covered_groups.items()
    }
    known_areas = {
        name: reference.union(covered) for name, covered in covered_groups.items()
    }
    suggestions = []
    tolerance = reference.area * 1e-8
    for observation in eligible:
        obsid = str(get_obsid(observation))
        if obsid not in projected:
            continue
        geometry = projected[obsid]
        group = coverage_group(observation)
        covered = covered_groups[group]
        missing_gain = geometry.intersection(missing_areas[group]).area
        overlap = geometry.intersection(covered).area
        extension = (
            geometry.difference(known_areas[group]).area
            if overlap > tolerance else 0
        )
        if missing_gain <= tolerance and extension <= tolerance:
            continue
        suggestions.append({
            "observation": observation,
            "missing_percent": missing_gain / reference.area * 100,
            "extension_percent": extension / reference.area * 100,
            "overlap_percent": overlap / geometry.area * 100,
        })

    suggestions.sort(
        key=lambda item: (-item["missing_percent"], -item["extension_percent"],
                          str(get_obsid(item["observation"])))
    )
    return suggestions, {
        obsid: errors[obsid] for obsid in {str(get_obsid(obs)) for obs in eligible}
        if obsid in errors
    }
