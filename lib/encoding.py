"""Single source of truth for biological entity, relation and data encodings."""
from __future__ import annotations

import math
import re
from typing import Any

ENTITY_ENCODING = {
    "gene": {"shape": "hexagon", "font_style": "italic", "fill": "#DCEAFF", "stroke": "#42638A", "label": "Gene"},
    "protein": {"shape": "rounded_rect", "font_style": "normal", "fill": "#D8F2EC", "stroke": "#386C63", "label": "Protein"},
    "complex": {"shape": "octagon", "font_style": "normal", "fill": "#EAE0F5", "stroke": "#6B5583", "label": "Complex"},
    "cell": {"shape": "ellipse", "font_style": "normal", "fill": "#FFF0D5", "stroke": "#8A662D", "label": "Cell / cell type"},
    "compartment": {"shape": "dashed_rect", "font_style": "normal", "fill": "#EDF0F4", "stroke": "#5C6880", "label": "Compartment entity"},
    "entity": {"shape": "diamond", "font_style": "normal", "fill": "#E5EDF8", "stroke": "#5C6880", "label": "Entity (type unresolved)"},
}

RELATION_ENCODING = {
    "activate": {"label": "Activation", "stroke_width": 2.4, "dash": None, "marker_start": None, "marker_end": "marker-arrow", "geometry": "orthogonal"},
    "inhibit": {"label": "Inhibition", "stroke_width": 2.4, "dash": None, "marker_start": None, "marker_end": "marker-inhibit", "geometry": "orthogonal"},
    "bind": {"label": "Binding (non-directional)", "stroke_width": 2.2, "dash": None, "marker_start": None, "marker_end": None, "geometry": "orthogonal"},
    "modify": {"label": "Modification", "stroke_width": 2.2, "dash": None, "marker_start": None, "marker_end": "marker-modify", "geometry": "wave"},
    "transport": {"label": "Transport", "stroke_width": 4.0, "dash": "12 8", "marker_start": None, "marker_end": "marker-arrow", "geometry": "orthogonal"},
    "contain": {"label": "Containment (structural extension)", "stroke_width": 2.1, "dash": None, "marker_start": "marker-contain", "marker_end": "marker-arrow", "geometry": "orthogonal"},
    "sequence": {"label": "Sequence (structural extension)", "stroke_width": 2.0, "dash": "3 5", "marker_start": None, "marker_end": "marker-arrow", "geometry": "orthogonal"},
}


def edge_style(kind: str) -> tuple[str, str, str]:
    """Compatibility wrapper used by the renderer; all values come from the registry."""
    encoding = RELATION_ENCODING.get(kind, RELATION_ENCODING["activate"])
    stroke = f'stroke-width="{encoding["stroke_width"]:g}"'
    if encoding.get("dash"):
        stroke += f' stroke-dasharray="{encoding["dash"]}"'
    markers = ""
    if encoding.get("marker_start"):
        markers += f' marker-start="url(#{encoding["marker_start"]})"'
    if encoding.get("marker_end"):
        markers += f' marker-end="url(#{encoding["marker_end"]})"'
    return stroke, markers.strip(), str(encoding.get("geometry") or "orthogonal")


def _number(value: Any) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def data_value(element: dict[str, Any], field: str) -> float | None:
    for item in element.get("data_values", []):
        if str(item.get("field")) == field:
            return _number(item.get("value"))
    return None


def interpolate(encoding: dict[str, Any], value: float) -> tuple[Any, float | None]:
    domain = encoding.get("domain") or []
    target_range = encoding.get("range") or []
    if len(domain) < 2 or len(target_range) < 2:
        return None, None
    low, high = _number(domain[0]), _number(domain[-1])
    if low is None or high is None or math.isclose(low, high):
        return None, None
    fraction = max(0.0, min(1.0, (value - low) / (high - low)))
    segments = len(target_range) - 1
    position = min(segments - 1e-12, fraction * segments)
    index = max(0, min(segments - 1, int(position)))
    local = position - index
    first, second = target_range[index], target_range[index + 1]
    if all(isinstance(item, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", item) for item in (first, second)):
        a = [int(first[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(second[i:i + 2], 16) for i in (1, 3, 5)]
        rgb = [round(a[i] + (b[i] - a[i]) * local) for i in range(3)]
        return "#" + "".join(f"{channel:02X}" for channel in rgb), fraction
    a, b = _number(first), _number(second)
    if a is not None and b is not None:
        return a + (b - a) * local, fraction
    return first if local < 0.5 else second, fraction


def visual_for(element: dict[str, Any], target: str, channel: str, encodings: list[dict[str, Any]]) -> tuple[Any, dict[str, Any] | None]:
    for encoding in encodings:
        if encoding.get("target") != target or encoding.get("channel") != channel:
            continue
        value = data_value(element, str(encoding.get("field")))
        if value is None:
            return None, {"field": encoding.get("field"), "missing": True}
        mapped, fraction = interpolate(encoding, value)
        return mapped, {"field": encoding.get("field"), "value": value, "mapped": mapped, "domain_fraction": fraction, "encoding_id": encoding.get("id")}
    return None, None


def build_legend_encoding(graph: dict[str, Any]) -> dict[str, Any]:
    present_types = list(dict.fromkeys(str(node.get("type") or "entity").casefold() for node in graph.get("nodes", [])))
    present_edges = list(dict.fromkeys(str(edge.get("kind")) for edge in graph.get("edges", [])))
    mappings = []
    for target, elements in (("node", graph.get("nodes", [])), ("edge", graph.get("edges", []))):
        for element in elements:
            for encoding in graph.get("encodings", []):
                if encoding.get("target") != target:
                    continue
                source_item = next((item for item in element.get("data_values", []) if str(item.get("field")) == str(encoding.get("field"))), None)
                value = data_value(element, str(encoding.get("field")))
                mapped, fraction = interpolate(encoding, value) if value is not None else (None, None)
                row = {"target": target, "element_id": element.get("id"), "encoding_id": encoding.get("id"), "field": encoding.get("field"), "value": value, "mapped": mapped, "domain_fraction": fraction, "status": "mapped" if mapped is not None else "not_reported"}
                if source_item and isinstance(source_item.get("evidence"), dict):
                    row["evidence"] = {key: source_item["evidence"].get(key) for key in ("source", "table", "column", "row", "page", "quote") if source_item["evidence"].get(key) is not None}
                mappings.append(row)
    return {
        "schema": "sourcebound-pathway-encoding/v1",
        "case_id": graph.get("case_id"),
        "entities": {kind: dict(ENTITY_ENCODING[kind]) for kind in present_types if kind in ENTITY_ENCODING},
        "relations": {kind: dict(RELATION_ENCODING[kind]) for kind in present_edges if kind in RELATION_ENCODING},
        "data_encodings": graph.get("encodings", []),
        "element_mappings": mappings,
        "missing_data_policy": "Use the fixed entity/relation fallback, retain a not_reported mapping and mark the case incomplete; never coerce missing values to zero.",
        "structural_extensions": ["contain", "sequence"],
    }
