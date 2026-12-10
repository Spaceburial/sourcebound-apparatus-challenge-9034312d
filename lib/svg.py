"""Deterministic, layered, editable SVG renderer for relationship and data graphs."""
from __future__ import annotations

import html
import heapq
import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .encoding import ENTITY_ENCODING, RELATION_ENCODING, build_legend_encoding, edge_style, interpolate, visual_for
from .evidence import normalize_text
from .fonts import FontManager


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def xid(value: Any) -> str:
    result = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value)).strip("-") or "item"
    return result if result[0].isalpha() or result[0] == "_" else f"x-{result}"


def load_template(kind: str, template_dir: str | Path) -> dict[str, Any]:
    directory = Path(template_dir)
    name = "chart.json" if kind == "chart" else "pathway.json" if kind == "pathway" else "schematic.json"
    result = json.loads((directory / name).read_text(encoding="utf-8"))
    if result.get("inherits"):
        base = json.loads((directory / result["inherits"]).read_text(encoding="utf-8"))
        base.update({key: value for key, value in result.items() if key != "inherits"})
        result = base
    return result


def defs_block() -> str:
    return """<defs>
  <marker id="marker-arrow" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="10" markerHeight="10" orient="auto" markerUnits="strokeWidth"><path id="glyph-arrow" d="M 0 0 L 12 6 L 0 12 z" fill="#34445C"/></marker>
  <marker id="marker-arrow-start" viewBox="0 0 12 12" refX="1" refY="6" markerWidth="10" markerHeight="10" orient="auto-start-reverse" markerUnits="strokeWidth"><path id="glyph-arrow-start" d="M 0 0 L 12 6 L 0 12 z" fill="#34445C"/></marker>
  <marker id="marker-inhibit" viewBox="0 0 8 16" refX="1" refY="8" markerWidth="9" markerHeight="14" orient="auto" markerUnits="strokeWidth"><path id="glyph-inhibit" d="M 1 0 L 1 16" fill="none" stroke="#34445C" stroke-width="2.2"/></marker>
  <marker id="marker-modify" viewBox="0 0 14 12" refX="13" refY="6" markerWidth="11" markerHeight="10" orient="auto" markerUnits="strokeWidth"><path id="glyph-modify" d="M 1 1 L 13 6 L 1 11 L 5 6 z" fill="#FFFFFF" stroke="#34445C" stroke-width="1.5"/></marker>
  <marker id="marker-contain" viewBox="0 0 12 12" refX="2" refY="6" markerWidth="10" markerHeight="10" orient="auto-start-reverse" markerUnits="strokeWidth"><path id="glyph-contain" d="M 6 0 L 12 6 L 6 12 L 0 6 z" fill="#FFFFFF" stroke="#34445C" stroke-width="1.5"/></marker>
</defs>"""


def evidence_desc(evidence: dict[str, Any]) -> str:
    return f"Source: {evidence.get('source', '')}; page: {evidence.get('page', '')}; row: {evidence.get('row', '')}; field: {evidence.get('field', '')}\nQuote: {evidence.get('quote', '')}"


def svg_header(graph: dict[str, Any], font: FontManager) -> list[str]:
    width, height = graph["width"], graph["height"]
    title_id = "figure-title"
    return [f'<svg id="figure" xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="{title_id}">', f'<title id="{title_id}">{esc(graph["title"])}</title>', '<desc id="figure-description">Deterministic source-bound figure. Scientific element provenance is retained in element desc fields and evidence.json.</desc>', defs_block(), f'<metadata id="figure-case-metadata">{esc(json.dumps({"case_id": graph["case_id"], "kind": graph["kind"], "extraction": graph.get("metadata", {}).get("extraction")}, ensure_ascii=False))}</metadata>']


def add_title(parts: list[str], graph: dict[str, Any], font: FontManager, size: int) -> None:
    parts.append(f'<text id="title-text" x="{graph["width"] / 2:.2f}" y="48" text-anchor="middle" font-family="{esc(font.family)}" font-size="{size}" font-weight="600" fill="#172033">{esc(graph["title"])}</text>')


def _ranks(graph: dict[str, Any]) -> tuple[dict[str, int], list[list[str]]]:
    ids = [node["id"] for node in graph["nodes"]]
    forward = [edge for edge in graph["edges"] if edge["direction"] != "both"]
    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in forward:
        outgoing[edge["src"]].append(edge)
    colors = {node_id: 0 for node_id in ids}
    back_edges: set[str] = set()

    def visit(node_id: str) -> None:
        colors[node_id] = 1
        for edge in outgoing[node_id]:
            dst = edge["dst"]
            if colors.get(dst) == 1:
                back_edges.add(edge["id"])
            elif colors.get(dst) == 0:
                visit(dst)
        colors[node_id] = 2

    for node_id in ids:
        if colors[node_id] == 0:
            visit(node_id)
    adjacency: dict[str, list[str]] = defaultdict(list)
    indegree = {node_id: 0 for node_id in ids}
    for edge in forward:
        if edge["id"] in back_edges:
            continue
        adjacency[edge["src"]].append(edge["dst"])
        indegree[edge["dst"]] += 1
    rank = {node_id: 0 for node_id in ids}
    queue = [node_id for node_id in ids if indegree[node_id] == 0]
    while queue:
        src = queue.pop(0)
        for dst in adjacency[src]:
            rank[dst] = max(rank[dst], rank[src] + 1)
            indegree[dst] -= 1
            if indegree[dst] == 0:
                queue.append(dst)
    graph.setdefault("metadata", {})["layout_back_edges"] = sorted(back_edges)
    groups: dict[int, list[str]] = defaultdict(list)
    for node_id in ids:
        groups[rank[node_id]].append(node_id)
    ordered = [groups[key] for key in sorted(groups)]
    positions = {node_id: index for group in ordered for index, node_id in enumerate(group)}
    for _ in range(3):
        for level in range(1, len(ordered)):
            def barycenter(node_id: str) -> float:
                values = [positions[edge["src"]] for edge in graph["edges"] if edge["dst"] == node_id and rank[edge["src"]] == level - 1]
                return sum(values) / len(values) if values else positions[node_id]
            ordered[level].sort(key=lambda node_id: (barycenter(node_id), positions[node_id]))
            positions.update({node_id: index for index, node_id in enumerate(ordered[level])})
        for level in range(len(ordered) - 2, -1, -1):
            def reverse_barycenter(node_id: str) -> float:
                values = [positions[edge["dst"]] for edge in graph["edges"] if edge["src"] == node_id and rank[edge["dst"]] == level + 1]
                return sum(values) / len(values) if values else positions[node_id]
            ordered[level].sort(key=lambda node_id: (reverse_barycenter(node_id), positions[node_id]))
            positions.update({node_id: index for index, node_id in enumerate(ordered[level])})
    return rank, ordered


def _compact_group(ids: list[str], layouts: dict[str, dict[str, Any]], x0: float, x1: float, y0: float, y1: float) -> bool:
    if not ids or any(layouts[node_id].get("manual_position") for node_id in ids):
        return False
    for columns in range(1, len(ids) + 1):
        rows = [ids[index:index + columns] for index in range(0, len(ids), columns)]
        column_widths = [max(layouts[row[column]]['w'] for row in rows if column < len(row)) for column in range(columns)]
        row_heights = [max(layouts[node_id]['h'] for node_id in row) for row in rows]
        total_width = sum(column_widths) + 24 * (columns - 1)
        total_height = sum(row_heights) + 16 * (len(rows) - 1)
        if total_width > x1 - x0 or total_height > y1 - y0:
            continue
        origin_x, origin_y = (x0 + x1 - total_width) / 2, (y0 + y1 - total_height) / 2
        for row_index, row in enumerate(rows):
            for column, node_id in enumerate(row):
                box = layouts[node_id]
                left = origin_x + sum(column_widths[:column]) + 24 * column + (column_widths[column] - box['w']) / 2
                top = origin_y + sum(row_heights[:row_index]) + 16 * row_index + (row_heights[row_index] - box['h']) / 2
                box.update({"x": left, "y": top, "cx": left + box['w'] / 2, "cy": top + box['h'] / 2})
        return True
    return False


def _rectangles_overlap(first: dict[str, Any], second: dict[str, Any], margin: float = 0.0) -> bool:
    return min(first['x'] + first['w'], second['x'] + second['w']) - max(first['x'], second['x']) > margin and min(first['y'] + first['h'], second['y'] + second['h']) - max(first['y'], second['y']) > margin


def _segment_intersects_box(first: tuple[float, float], second: tuple[float, float], box: dict[str, Any], margin: float = 4.0) -> bool:
    x1, y1 = first
    x2, y2 = second
    left, right = box['x'] - margin, box['x'] + box['w'] + margin
    top, bottom = box['y'] - margin, box['y'] + box['h'] + margin
    if abs(y1 - y2) < 0.01:
        return top <= y1 <= bottom and max(left, min(x1, x2)) < min(right, max(x1, x2)) if left < right else False
    if abs(x1 - x2) < 0.01:
        return left <= x1 <= right and max(top, min(y1, y2)) < min(bottom, max(y1, y2))
    return False


def _grid_route(start: tuple[float, float], end: tuple[float, float], obstacles: list[dict[str, Any]], width: float, height: float, via: tuple[float, float] | None = None) -> list[tuple[float, float]] | None:
    """Bounded Dijkstra routing on orthogonal free-space coordinate lines."""
    def leg(origin: tuple[float, float], goal: tuple[float, float]) -> list[tuple[float, float]] | None:
        if origin == goal:
            return [origin]
        x_min, x_max = max(0, min(20, origin[0], goal[0])), min(width, max(width - 20, origin[0], goal[0]))
        y_min, y_max = max(0, min(28, origin[1], goal[1])), min(height, max(height - 24, origin[1], goal[1]))
        xs = sorted({number for value in (origin[0], goal[0]) for number in [value]} | {candidate for box in obstacles for candidate in (box['x'] - 16, box['x'] + box['w'] + 16) if x_min <= candidate <= x_max})
        ys = sorted({number for value in (origin[1], goal[1]) for number in [value]} | {candidate for box in obstacles for candidate in (box['y'] - 18, box['y'] + box['h'] + 18) if y_min <= candidate <= y_max})
        if origin[0] not in xs or origin[1] not in ys or goal[0] not in xs or goal[1] not in ys:
            return None
        first = (origin[0], origin[1], None)
        queue = [(0.0, 0.0, origin[1], origin[0], first)]
        best = {first: 0.0}
        previous: dict[tuple[float, float, str | None], tuple[float, float, str | None]] = {}
        while queue:
            priority, _, _, _, state = heapq.heappop(queue)
            if best.get(state, math.inf) < priority:
                continue
            x, y, last_direction = state
            if (x, y) == goal:
                route = [(x, y)]
                current = state
                while current != first:
                    current = previous[current]
                    route.append((current[0], current[1]))
                route.reverse()
                return route
            for direction, candidates in (('h', [(other, y) for other in xs]), ('v', [(x, other) for other in ys])):
                for nx, ny in candidates:
                    if abs(nx - x) + abs(ny - y) < 0.01 or abs(nx - x) > 0.01 and abs(ny - y) > 0.01:
                        continue
                    if nx < x_min or nx > x_max or ny < y_min or ny > y_max or any(_segment_intersects_box((x, y), (nx, ny), box) for box in obstacles):
                        continue
                    turn = 18.0 if last_direction is not None and last_direction != direction else 0.0
                    cost = priority + abs(nx - x) + abs(ny - y) + turn
                    target = (nx, ny, direction)
                    if cost < best.get(target, math.inf) - 0.001:
                        best[target] = cost
                        previous[target] = state
                        heapq.heappush(queue, (cost, 0.0 if not turn else 1.0, ny, nx, target))
        return None

    if via is None:
        return leg(start, end)
    first = leg(start, via)
    second = leg(via, end)
    if not first or not second:
        return None
    return first + second[1:]


def _detour_route(points: list[tuple[float, float]], edge_id: str, src_id: str, dst_id: str, layouts: dict[str, dict[str, Any]], used_channels: list[float], top: float, bottom: float, canvas: tuple[float, float] | None = None) -> tuple[list[tuple[float, float]], float | None]:
    crossings = any(_segment_intersects_box(points[index], points[index + 1], box) for index in range(len(points) - 1) for node_id, box in layouts.items() if node_id not in (src_id, dst_id))
    if not crossings:
        return points, None
    sx, sy = points[0]
    ex, ey = points[-1]
    left, right = min(sx, ex), max(sx, ex)
    obstacles = [box for box in layouts.values() if box['x'] < right + 8 and box['x'] + box['w'] > left - 8]
    candidates = [channel for box in obstacles for channel in (box['y'] - 19, box['y'] + box['h'] + 19)]
    candidates.extend([top + 4, bottom - 4])
    candidates = sorted(set(candidates), key=lambda channel: (abs(channel - (sy + ey) / 2), channel))
    for y in candidates:
        if not top <= y <= bottom or any(abs(y - old) < 18 for old in used_channels):
            continue
        probe = [(sx, y), (ex, y)]
        if any(_segment_intersects_box(probe[0], probe[1], box) for node_id, box in layouts.items() if node_id not in (src_id, dst_id)):
            continue
        route = [(sx, sy), (sx, y), (ex, y), (ex, ey)]
        if any(_segment_intersects_box(route[index], route[index + 1], box) for index in range(len(route) - 1) for node_id, box in layouts.items() if node_id not in (src_id, dst_id)):
            continue
        used_channels.append(y)
        return route, y
    if canvas:
        route = _grid_route(points[0], points[-1], [box for node_id, box in layouts.items() if node_id not in (src_id, dst_id)], canvas[0], canvas[1])
        if route:
            corridors = [(abs(first[1] - (points[0][1] + points[-1][1]) / 2), first[1]) for first, second in zip(route, route[1:]) if abs(first[1] - second[1]) < 0.01]
            return route, min(corridors)[1] if corridors else None
    return points, None


ZONE_ALIASES = [
    ("nuclear_membrane", ("nuclear membrane", "nuclear envelope", "核膜")),
    ("mitochondrial_membrane", ("mitochondrial membrane", "线粒体膜")),
    ("0", ("extracellular", "extracellular space", "胞外", "outside")),
    ("1", ("membrane", "plasma membrane", "cell membrane", "细胞膜", "质膜", "膜")),
    ("2", ("cytoplasm", "cytoplasmic", "cytosol", "cytosolic", "intracellular", "胞内", "细胞质")),
    ("3", ("nucleus", "nuclear", "核内", "细胞核")),
]


def _zone_key(value: Any) -> str:
    text = str(value or "").strip().casefold()
    for key, aliases in ZONE_ALIASES:
        if any(text == alias.casefold() for alias in aliases):
            return key
    return text


def _zone_specs(graph: dict[str, Any]) -> list[dict[str, Any]]:
    provided = []
    for index, zone in enumerate(graph.get("zones") or []):
        if isinstance(zone, str):
            provided.append({"id": f"zone-{index + 1}", "label": zone})
        elif isinstance(zone, dict) and (zone.get("label") or zone.get("name")):
            provided.append({"id": str(zone.get("id") or f"zone-{index + 1}"), "label": str(zone.get("label") or zone.get("name"))})
    known = {_zone_key(zone["label"]) for zone in provided}
    for node in graph.get("nodes", []):
        value = node.get("zone") or node.get("compartment")
        if value and _zone_key(value) not in known:
            provided.append({"id": f"zone-{len(provided) + 1}", "label": str(value)})
            known.add(_zone_key(value))
    if any(not (node.get("zone") or node.get("compartment")) for node in graph.get("nodes", [])):
        provided.append({"id": "zone-unassigned", "label": "Compartment not specified", "unassigned": True})
    provided.sort(key=lambda zone: 999 if zone.get("unassigned") else int(_zone_key(zone["label"])) if _zone_key(zone["label"]).isdigit() else 99)
    return provided


def _wave_points(points: list[tuple[float, float]], amplitude: float = 3.2, step: float = 9.0) -> list[tuple[float, float]]:
    """Piecewise-linear sinusoid with exact semantic endpoints; editable as an SVG path."""
    if len(points) < 2:
        return points
    result = [points[0]]
    for first, second in zip(points, points[1:]):
        dx, dy = second[0] - first[0], second[1] - first[1]
        length = math.hypot(dx, dy)
        if length < 1:
            continue
        count = max(2, int(length / step))
        nx, ny = -dy / length, dx / length
        for index in range(1, count + 1):
            fraction = index / count
            # Zero displacement at segment boundaries keeps orthogonal junctions connected.
            displacement = amplitude * math.sin(fraction * math.pi * 2 * max(1, round(length / 18))) * math.sin(fraction * math.pi)
            result.append((first[0] + dx * fraction + nx * displacement, first[1] + dy * fraction + ny * displacement))
    result[-1] = points[-1]
    return result


def _path_data(points: list[tuple[float, float]]) -> str:
    return ' '.join(('M' if index == 0 else 'L') + f' {x:.2f} {y:.2f}' for index, (x, y) in enumerate(points))


def _node_shape(node: dict[str, Any], layout: dict[str, Any], fill: str, stroke: str) -> str:
    """Entity geometry is redundant with color and remains distinguishable in grayscale."""
    node_id = xid(node["id"])
    kind = str(node.get("type") or "entity").casefold()
    shape = ENTITY_ENCODING.get(kind, ENTITY_ENCODING["entity"])["shape"]
    x, y, w, h = layout["x"], layout["y"], layout["w"], layout["h"]
    common = f'id="shape-{node_id}" fill="{fill}" stroke="{stroke}" stroke-width="1.8"'
    if shape == "ellipse":
        return f'<ellipse {common} cx="{layout["cx"]:.2f}" cy="{layout["cy"]:.2f}" rx="{w / 2:.2f}" ry="{h / 2:.2f}"/>'
    if shape in {"hexagon", "octagon", "diamond"}:
        if shape == "diamond":
            points = [(layout["cx"], y), (x + w, layout["cy"]), (layout["cx"], y + h), (x, layout["cy"])]
        else:
            inset = min(w * 0.16, 24)
            points = [(x + inset, y), (x + w - inset, y), (x + w, y + h * 0.25), (x + w, y + h * 0.75), (x + w - inset, y + h), (x + inset, y + h), (x, y + h * 0.75), (x, y + h * 0.25)]
            if shape == "hexagon":
                points = [points[index] for index in (0, 1, 2, 4, 5, 7)]
        return f'<polygon {common} points="' + ' '.join(f'{px:.2f},{py:.2f}' for px, py in points) + '"/>'
    radius = 12 if shape == "rounded_rect" else 3
    dash = ' stroke-dasharray="6 4"' if shape == "dashed_rect" else ""
    return f'<rect {common} x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="{radius}"{dash}/>'


def render_schematic(graph: dict[str, Any], out: Path, font: FontManager, template: dict[str, Any]) -> tuple[dict[str, Any], str]:
    colors = template["colors"]
    typography = template["typography"]
    settings = template["layout"]
    width, height = graph["width"], graph["height"]
    zones = _zone_specs(graph) if graph["kind"] == "pathway" else []
    present_entity_types = list(dict.fromkeys(str(node.get("type") or "entity").casefold() for node in graph.get("nodes", [])))
    present_relation_types = list(dict.fromkeys(edge["kind"] for edge in graph.get("edges", [])))
    legend_height_planned = 48 + (26 + 32 * len(present_entity_types) if present_entity_types else 0) + (26 + 42 * len(present_relation_types) if present_relation_types else 0) + 78 * len(graph.get("encodings", []))
    right_reserve = 250 if graph.get("nodes") or graph.get("edges") else 60
    content_left = 190 if zones else 70
    content_right = width - right_reserve
    content_top, content_bottom = 95, height - 55
    parts = svg_header(graph, font)
    parts.append('<g id="layer-background">')
    parts.append(f'<rect id="background" x="0" y="0" width="{width}" height="{height}" fill="#FFFFFF"/>')
    parts.append('</g>')
    parts.append('<g id="layer-title">')
    add_title(parts, graph, font, typography["title_size"])
    parts.append('</g>')

    zone_bounds: dict[str, tuple[float, float, float, float]] = {}
    membrane_leaflets: dict[str, list[float]] = {}
    if zones:
        band_height = (content_bottom - content_top) / len(zones)
        zone_colors = template.get("zone_colors", ["#F7FAFC"])
        parts.append('<g id="layer-zones">')
        for index, zone in enumerate(zones):
            y = content_top + index * band_height
            zone_bounds[zone["id"]] = (52, y, content_right - 40, band_height)
            zone_bounds[_zone_key(zone["label"])] = zone_bounds[zone["id"]]
            parts.append(f'<g id="{xid(zone["id"])}" data-zone-key="{esc(_zone_key(zone["label"]))}"><rect id="{xid(zone["id"])}-rect" x="52" y="{y:.2f}" width="{content_right - 40:.2f}" height="{band_height:.2f}" fill="{zone_colors[index % len(zone_colors)]}" stroke="#D5DCE5" stroke-width="1"/><text id="{xid(zone["id"])}-label" x="68" y="{y + 28:.2f}" font-family="{esc(font.family)}" font-size="15" fill="#526078">{esc(zone["label"])}</text>')
            if _zone_key(zone["label"]) == "1":
                outer_y, inner_y = y + band_height * 0.36, y + band_height * 0.64
                membrane_leaflets[zone["id"]] = [outer_y, inner_y]
                membrane_leaflets["1"] = [outer_y, inner_y]
                parts.append(f'<line id="{xid(zone["id"])}-leaflet-extracellular" x1="52" y1="{outer_y:.2f}" x2="{content_right - 40:.2f}" y2="{outer_y:.2f}" stroke="#9AA8B8" stroke-width="4" stroke-linecap="round"/>')
                parts.append(f'<line id="{xid(zone["id"])}-leaflet-cytoplasmic" x1="52" y1="{inner_y:.2f}" x2="{content_right - 40:.2f}" y2="{inner_y:.2f}" stroke="#9AA8B8" stroke-width="4" stroke-linecap="round"/>')
            parts.append('</g>')
        parts.append('</g>')
    else:
        parts.append('<g id="layer-zones"/>')

    ranks, ordered = _ranks(graph)
    node_map = {node["id"]: node for node in graph["nodes"]}
    layouts: dict[str, dict[str, Any]] = {}
    group_index = {node_id: level for level, group in enumerate(ordered) for node_id in group}
    for level, group in enumerate(ordered):
        count = len(group)
        for index, node_id in enumerate(group):
            node = node_map[node_id]
            lines = font.wrap(node["label"], settings["node_text_max_width"], typography["label_size"])
            text_width = max(font.measure(line, typography["label_size"]) for line in lines)
            box_width = max(settings["node_min_width"], min(settings["node_max_width"], text_width + 2 * settings["node_padding_x"]))
            box_height = max(settings["node_min_height"], 30 + len(lines) * (typography["label_size"] + 4))
            node_scale, _ = visual_for(node, "node", "scale", graph.get("encodings", []))
            if isinstance(node_scale, (int, float)) and node_scale > 0:
                box_width *= float(node_scale)
                box_height *= float(node_scale)
            if len(ordered) == 1:
                cx = (content_left + content_right) / 2
            else:
                cx = content_left + (level + 0.5) * (content_right - content_left) / len(ordered)
            cy = content_top + (index + 1) * (content_bottom - content_top) / (count + 1)
            zone_value = node.get("zone") or node.get("compartment") or ("Compartment not specified" if zones else "")
            if zones and zone_value:
                zone = _zone_specs(graph)
                matching = next((z for z in zone if _zone_key(z["label"]) == _zone_key(zone_value)), None)
                if matching:
                    z_index = zone.index(matching)
                    band_height = (content_bottom - content_top) / len(zone)
                    peers = [n for n in graph["nodes"] if _zone_key(n.get("zone") or n.get("compartment") or "Compartment not specified") == _zone_key(zone_value) and group_index[n["id"]] == level]
                    peer_index = peers.index(node)
                    cy = content_top + z_index * band_height + (peer_index + 1) * band_height / (len(peers) + 1)
            if node.get("x") is not None:
                raw_x = float(node["x"])
                cx = raw_x * width if 0 <= raw_x <= 1 else raw_x
            if node.get("y") is not None:
                raw_y = float(node["y"])
                cy = raw_y * height if 0 <= raw_y <= 1 else raw_y
            layouts[node_id] = {"x": cx - box_width / 2, "y": cy - box_height / 2, "w": box_width, "h": box_height, "cx": cx, "cy": cy, "rank": ranks[node_id], "lines": lines, "manual_position": node.get("x") is not None or node.get("y") is not None, "zone_key": _zone_key(zone_value) if zones else "", "column": level, "data_scale": float(node_scale) if isinstance(node_scale, (int, float)) else None}
            if node.get("transmembrane"):
                matching = next((z for z in zones if z["id"] in membrane_leaflets and (_zone_key(z["label"]) == _zone_key(zone_value) or _zone_key(zone_value) == "1")), None)
                if matching:
                    outer_y, inner_y = membrane_leaflets[matching["id"]]
                    center_y = (outer_y + inner_y) / 2
                    spanning_height = inner_y - outer_y + 30
                    layouts[node_id].update({"cy": center_y, "y": center_y - spanning_height / 2, "h": spanning_height, "manual_position": True, "transmembrane_leaflets": [outer_y, inner_y]})

    layout_warnings: list[dict[str, Any]] = []
    arrangement: dict[tuple[Any, Any], list[str]] = defaultdict(list)
    for node_id, box in layouts.items():
        arrangement[(box['zone_key'], box['column'])].append(node_id)
    rank_width = (content_right - content_left) / max(1, len(ordered))
    orientation = 'horizontal'
    if not zones and any(box['w'] + 24 > rank_width for box in layouts.values()):
        orientation = 'vertical'
    rank_height = (content_bottom - content_top) / max(1, len(ordered))
    for (zone_value, level), node_ids in arrangement.items():
        if orientation == 'vertical':
            region = (content_left + 8, content_right - 8, content_top + level * rank_height + 10, content_top + (level + 1) * rank_height - 10)
        else:
            region = (content_left + level * rank_width + 8, content_left + (level + 1) * rank_width - 8, content_top + 12, content_bottom - 12)
            if zones and zone_value in zone_bounds:
                _, zone_y, _, zone_height = zone_bounds[zone_value]
                region = (region[0], region[1], zone_y + 10, zone_y + zone_height - 12)
        if not _compact_group(node_ids, layouts, *region):
            x0, x1, y0, y1 = region
            overflow = [node_id for node_id in node_ids if layouts[node_id]['x'] < x0 or layouts[node_id]['x'] + layouts[node_id]['w'] > x1 or layouts[node_id]['y'] < y0 or layouts[node_id]['y'] + layouts[node_id]['h'] > y1]
            overlap = [node_id for index, node_id in enumerate(node_ids) if any(_rectangles_overlap(layouts[node_id], layouts[other]) for other in node_ids[index + 1:])]
            if overflow or overlap:
                layout_warnings.append({"nodes": node_ids, "reason": "node dimensions cannot fit the allocated rank/compartment region without overlap", "outside_region": overflow, "overlapping": overlap})
    graph.setdefault('metadata', {})['layout_orientation'] = orientation
    routing_obstacles = dict(layouts)
    if graph.get('edges'):
        routing_obstacles['__reserved_legend__'] = {'x': width - 228, 'y': 73, 'w': 195, 'h': legend_height_planned}

    parts.append('<g id="layer-edges" fill="none" stroke="#34445C">')
    label_parts: list[str] = []
    edge_routes: list[dict[str, Any]] = []
    used_channels: list[float] = []
    pair_edges: dict[tuple[str, str], list[str]] = defaultdict(list)
    for edge in graph["edges"]:
        pair_edges[tuple(sorted((edge["src"], edge["dst"])))].append(edge["id"])
    for edge in graph["edges"]:
        src, dst = layouts[edge["src"]], layouts[edge["dst"]]
        pair = pair_edges[tuple(sorted((edge["src"], edge["dst"])))]
        lane = pair.index(edge["id"])
        offset = (lane - (len(pair) - 1) / 2) * 24 if len(pair) > 1 else 0
        max_offset = max(0, min(src["h"], dst["h"]) / 2 - 10)
        offset = max(-max_offset, min(max_offset, offset))
        if abs(src["cx"] - dst["cx"]) < 5:
            if src["cy"] <= dst["cy"]:
                sx, sy, ex, ey = src["cx"] + offset, src["y"] + src["h"] + 5, dst["cx"] + offset, dst["y"] - 8
            else:
                sx, sy, ex, ey = src["cx"] + offset, src["y"] - 5, dst["cx"] + offset, dst["y"] + dst["h"] + 8
            mid_x = (sx + ex) / 2 + 32
            points = [(sx, sy), (mid_x, sy), (mid_x, ey), (ex, ey)]
            label_x, label_y = mid_x + 8, (sy + ey) / 2
        else:
            if src["cx"] < dst["cx"]:
                sx, ex = src["x"] + src["w"] + 6, dst["x"] - 9
            else:
                sx, ex = src["x"] - 6, dst["x"] + dst["w"] + 9
            sy, ey = src["cy"] + offset, dst["cy"] + offset
            mid_x = (sx + ex) / 2
            points = [(sx, sy), (mid_x, sy), (mid_x, ey), (ex, ey)]
            label_x, label_y = mid_x, (sy + ey) / 2 - 11 if abs(sy - ey) < 5 else (sy + ey) / 2 - 5
        channel_y = None
        is_feedback = edge["id"] in graph.get("metadata", {}).get("layout_back_edges", [])
        if is_feedback:
            left_channel = min(box["x"] for box in layouts.values()) - 42
            right_channel = max(box["x"] + box["w"] for box in layouts.values()) + 42
            outer_x = left_channel if left_channel >= 24 else min(width - 24, right_channel)
            candidate = [(sx, sy), (outer_x, sy), (outer_x, ey), (ex, ey)]
            if not any(_segment_intersects_box(candidate[index], candidate[index + 1], box) for index in range(len(candidate) - 1) for node_id, box in routing_obstacles.items() if node_id not in (edge["src"], edge["dst"])):
                points = candidate
            else:
                routed = _grid_route((sx, sy), (ex, ey), [box for node_id, box in routing_obstacles.items() if node_id not in (edge["src"], edge["dst"])], width, height, via=(outer_x, (sy + ey) / 2))
                if routed:
                    points = routed
            label_x, label_y = outer_x + 8, (sy + ey) / 2
        if len(graph["nodes"]) > 2 and not is_feedback:
            points, channel_y = _detour_route(points, edge["id"], edge["src"], edge["dst"], routing_obstacles, used_channels, content_top - 20, content_bottom + 16, canvas=(width, height))
        if channel_y is not None:
            label_x, label_y = (sx + ex) / 2, channel_y - 9
        label_box = None
        if edge.get("label"):
            label_width = font.measure(edge["label"], typography["edge_label_size"]) + 12
            label_height = typography["edge_label_size"] + 8
            segments = sorted(zip(points, points[1:]), key=lambda pair: -math.hypot(pair[1][0] - pair[0][0], pair[1][1] - pair[0][1]))
            candidates: list[tuple[float, float]] = []
            for first, second in segments:
                mx, my = (first[0] + second[0]) / 2, (first[1] + second[1]) / 2
                if abs(first[1] - second[1]) < 0.01:
                    for level in range(3):
                        distance = label_height / 2 + 8 + level * 28
                        candidates.extend([(mx, my - distance), (mx, my + distance)])
                elif abs(first[0] - second[0]) < 0.01:
                    for level in range(3):
                        distance = label_width / 2 + 10 + level * 30
                        candidates.extend([(mx + distance, my), (mx - distance, my)])
                else:
                    candidates.append((mx, my - label_height / 2 - 8))
            candidates.extend([(label_x, label_y - label_height / 2), ((sx + ex) / 2, (sy + ey) / 2 - label_height)])
            found_label = False
            for center_x, center_y in candidates:
                probe_box = {'x': center_x - label_width / 2, 'y': center_y - label_height / 2, 'w': label_width, 'h': label_height}
                if probe_box['x'] < 24 or probe_box['y'] < 70 or probe_box['x'] + probe_box['w'] > width - 24 or probe_box['y'] + probe_box['h'] > height - 24:
                    continue
                if any(_rectangles_overlap(probe_box, box, 0.2) for box in routing_obstacles.values()):
                    continue
                if any(route.get('label_box') and _rectangles_overlap(probe_box, route['label_box'], 0.2) for route in edge_routes):
                    continue
                label_box = probe_box
                label_x, label_y = center_x, probe_box['y'] + label_height - 4
                found_label = True
                break
            if not found_label:
                layout_warnings.append({"edge": edge["id"], "reason": "edge label could not be placed without covering a node or another edge label"})
        now_crosses = any(_segment_intersects_box(points[index], points[index + 1], box) for index in range(len(points) - 1) for node_id, box in routing_obstacles.items() if node_id not in (edge['src'], edge['dst']))
        if now_crosses:
            layout_warnings.append({"edge": edge["id"], "reason": "orthogonal edge crosses a non-endpoint node"})
        stroke, markers, geometry = edge_style(edge["kind"])
        mapped_width, width_info = visual_for(edge, "edge", "stroke_width", graph.get("encodings", []))
        if isinstance(mapped_width, (int, float)) and mapped_width > 0:
            stroke = re.sub(r'stroke-width="[^"]+"', f'stroke-width="{mapped_width:.3f}"', stroke)
        edge_id = xid(edge["id"])
        geometry_points = _wave_points(points) if geometry == "wave" else points
        path = _path_data(geometry_points)
        encoded_attributes = f' data-encoding-id="{esc(width_info["encoding_id"])}"' if width_info and width_info.get("encoding_id") else ""
        parts.append(f'<g id="relation-{edge_id}" data-src="{xid(edge["src"])}" data-dst="{xid(edge["dst"])}" data-kind="{edge["kind"]}"><desc>{esc(evidence_desc(edge["evidence"]))}</desc><path id="edge-{edge_id}" d="{path}" {stroke} {markers} stroke-linejoin="round" data-geometry="{geometry}"{encoded_attributes}/></g>')
        if label_box is not None:
            label_parts.append(f'<g id="relation-label-{edge_id}"><rect id="relation-label-bg-{edge_id}" x="{label_box["x"]:.2f}" y="{label_box["y"]:.2f}" width="{label_width:.2f}" height="{label_height:.2f}" rx="3" fill="#FFFFFF" fill-opacity="0.96"/><text id="edge-label-{edge_id}" x="{label_x:.2f}" y="{label_y:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typography["edge_label_size"]}" fill="#34445C">{esc(edge["label"])}</text></g>')
        edge_routes.append({"id": edge["id"], "src": edge["src"], "dst": edge["dst"], "points": points, "geometry_points": geometry_points, "channel_y": channel_y, "feedback": is_feedback, "label_box": label_box, "stroke_width": mapped_width if isinstance(mapped_width, (int, float)) else RELATION_ENCODING[edge["kind"]]["stroke_width"]})
    parts.append('</g>')

    parts.append('<g id="layer-nodes">')
    for node in graph["nodes"]:
        layout = layouts[node["id"]]
        node_type = node["type"].casefold()
        encoding = ENTITY_ENCODING.get(node_type, ENTITY_ENCODING["entity"])
        fill = encoding["fill"]
        mapped_fill, fill_info = visual_for(node, "node", "fill", graph.get("encodings", []))
        if isinstance(mapped_fill, str):
            fill = mapped_fill
        stroke_color = encoding["stroke"]
        encoded_attributes = f' data-encoding-id="{esc(fill_info["encoding_id"])}"' if fill_info and fill_info.get("encoding_id") else ""
        metadata_attributes = "".join(f' data-{key.replace("_", "-")}="{esc(node[key])}"' for key in ("canonical_name", "species", "state") if node.get(key))
        parts.append(f'<g id="node-{xid(node["id"])}" data-entity-id="{xid(node["id"])}" data-entity-type="{esc(node["type"])}" data-shape="{encoding["shape"]}" data-x="{layout["x"]:.3f}" data-y="{layout["y"]:.3f}" data-width="{layout["w"]:.3f}" data-height="{layout["h"]:.3f}" data-transmembrane="{str(bool(node.get("transmembrane"))).lower()}"{metadata_attributes}{encoded_attributes}><desc>{esc(evidence_desc(node["evidence"]))}</desc>{_node_shape(node, layout, fill, stroke_color)}</g>')
    parts.append('</g>')
    parts.append('<g id="layer-labels">')
    terminus_layout: list[dict[str, Any]] = []
    for node in graph["nodes"]:
        layout = layouts[node["id"]]
        lines = layout["lines"]
        line_height = typography["label_size"] + 4
        start_y = layout["cy"] - (len(lines) - 1) * line_height / 2 + typography["label_size"] * 0.34
        font_style = ENTITY_ENCODING.get(node["type"].casefold(), ENTITY_ENCODING["entity"])["font_style"]
        italic = f' font-style="{font_style}"'
        span_text = "".join(f'<tspan x="{layout["cx"]:.2f}" y="{start_y + index * line_height:.2f}">{esc(line)}</tspan>' for index, line in enumerate(lines))
        parts.append(f'<text id="label-{xid(node["id"])}" data-for="node-{xid(node["id"])}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typography["label_size"]}" fill="#172033"{italic}>{span_text}</text>')
        for terminus in ("N", "C"):
            zone_name = node.get("termini", {}).get(terminus)
            if not zone_name:
                continue
            matching = [zone for zone in zones if normalize_text(zone.get("label")) == normalize_text(zone_name)]
            if not matching:
                matching = [zone for zone in zones if _zone_key(zone.get("label")) == _zone_key(zone_name)]
            leaflets = layout.get("transmembrane_leaflets")
            if len(matching) != 1 or not leaflets:
                layout_warnings.append({"node": node["id"], "terminus": terminus, "reason": "terminus zone is absent, ambiguous or lacks a rendered membrane reference; marker omitted"})
                continue
            zone_box = zone_bounds[matching[0]["id"]]
            zone_center = zone_box[1] + zone_box[3] / 2
            if zone_center < leaflets[0] - 1:
                side, terminus_y = "outer", layout["y"] + 16
            elif zone_center > leaflets[1] + 1:
                side, terminus_y = "inner", layout["y"] + layout["h"] - 7
            else:
                side, terminus_y = "membrane", layout["cy"] + 20
            terminus_x = layout["x"] + 8 if terminus == "N" else layout["x"] + layout["w"] - 8
            anchor = "start" if terminus == "N" else "end"
            parts.append(f'<text id="terminus-{terminus}-{xid(node["id"])}" x="{terminus_x:.2f}" y="{terminus_y:.2f}" text-anchor="{anchor}" data-terminus-zone="{esc(str(zone_name))}" data-side="{side}" font-family="{esc(font.family)}" font-size="12" font-weight="600" fill="#526078">{terminus}<title>{esc(terminus + " terminus: " + zone_name)}</title></text>')
            terminus_layout.append({"node_id": node["id"], "terminus": terminus, "zone": str(zone_name), "x": round(terminus_x, 2), "y": round(terminus_y, 2), "side": side, "zone_center": zone_center, "membrane_leaflets": leaflets})
    parts.extend(label_parts)
    parts.append('</g>')

    annotation_layout: list[dict[str, Any]] = []
    if graph.get('annotations'):
        parts.append('<g id="layer-annotations">')
        font_size = typography['edge_label_size']
        line_height = font_size + 6
        legend_obstacle = {'x': width - 228, 'y': 73, 'w': 195, 'h': legend_height_planned}
        for annotation in graph['annotations']:
            resolved = []
            for target in annotation['targets']:
                matches = [node_id for node_id, node in node_map.items() if target == node_id or normalize_text(target) == normalize_text(node['label'])]
                if len(matches) == 1 and matches[0] not in resolved:
                    resolved.append(matches[0])
            if not resolved:
                annotation_layout.append({'id': annotation['id'], 'targets': [], 'reason': 'annotation target is absent or ambiguous'})
                layout_warnings.append({'annotation': annotation['id'], 'reason': 'no unambiguous node target was available for rendering'})
                continue
            lines = font.wrap(annotation['text'], min(240, width * 0.28), font_size)
            box_width = max(font.measure(line, font_size) for line in lines) + 22
            box_height = max(38, len(lines) * line_height + 20)
            target = layouts[resolved[0]]
            candidates = [(target['cx'] - box_width / 2, target['y'] - box_height - 24), (target['cx'] - box_width / 2, target['y'] + target['h'] + 24), (target['x'] - box_width - 24, target['cy'] - box_height / 2), (target['x'] + target['w'] + 24, target['cy'] - box_height / 2)]
            if annotation.get('x') is not None and annotation.get('y') is not None:
                explicit_x = float(annotation['x']) * width if 0 <= float(annotation['x']) <= 1 else float(annotation['x'])
                explicit_y = float(annotation['y']) * height if 0 <= float(annotation['y']) <= 1 else float(annotation['y'])
                candidates.insert(0, (explicit_x - box_width / 2, explicit_y - box_height / 2))

            def placement(candidate: tuple[float, float], target_id: str) -> tuple[float, dict[str, Any], list[tuple[float, float]]]:
                x, y = candidate
                box = {'x': x, 'y': y, 'w': box_width, 'h': box_height}
                target_box = layouts[target_id]
                nx = max(target_box['x'], min(target_box['cx'], target_box['x'] + target_box['w']))
                ny = max(target_box['y'], min(target_box['cy'], target_box['y'] + target_box['h']))
                ax = max(x, min(nx, x + box_width))
                ay = max(y, min(ny, y + box_height))
                points = [(nx, ny), (ax, ay)]
                score = sum(max(0.0, limit) for limit in (34 - x, 82 - y, x + box_width - width + 34, y + box_height - height + 24)) * 10000
                obstacles = [node_box for node_id, node_box in layouts.items() if node_id != target_id] + [route['label_box'] for route in edge_routes if route.get('label_box')] + [item['box'] for item in annotation_layout if item.get('box')] + [legend_obstacle]
                # The connector is intended to end at this target's boundary.
                score += sum(_rectangles_overlap(box, obstacle) * 100000 for obstacle in obstacles)
                score += sum(_segment_intersects_box(points[0], points[1], obstacle) * 100000 for obstacle in obstacles)
                score += abs(x - target['x']) * 0.001 + abs(y - target['y']) * 0.001
                return score, box, points

            score, chosen_box, connector = min((placement(candidate, resolved[0]) for candidate in candidates), key=lambda value: value[0])
            annotation_layout.append({'id': annotation['id'], 'targets': resolved, 'box': chosen_box, 'connector_points': connector, 'score': score})
            if score >= 10000:
                layout_warnings.append({'annotation': annotation['id'], 'reason': 'annotation or its connector has a canvas or geometry collision', 'score': score})
            parts.append(f'<g id="annotation-{xid(annotation["id"])}" data-targets="{esc("|".join(resolved))}"><desc>{esc(evidence_desc(annotation["evidence"]))}</desc><rect id="annotation-bg-{xid(annotation["id"])}" x="{chosen_box["x"]:.2f}" y="{chosen_box["y"]:.2f}" width="{chosen_box["w"]:.2f}" height="{chosen_box["h"]:.2f}" rx="6" fill="#FFF8E6" stroke="#92703C" stroke-width="1.2"/>')
            span_text = ''.join(f'<tspan x="{chosen_box["x"] + chosen_box["w"] / 2:.2f}" y="{chosen_box["y"] + 24 + index * line_height:.2f}">{esc(line)}</tspan>' for index, line in enumerate(lines))
            parts.append(f'<text id="annotation-text-{xid(annotation["id"])}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{font_size}" fill="#5A4420">{span_text}</text>')
            for target_id in resolved:
                _, _, connector = placement((chosen_box['x'], chosen_box['y']), target_id)
                points_text = ' '.join(f'{x:.2f},{y:.2f}' for x, y in connector)
                parts.append(f'<polyline id="annotation-link-{xid(annotation["id"])}-{xid(target_id)}" points="{points_text}" fill="none" stroke="#92703C" stroke-width="1.1" stroke-dasharray="4 3"/>')
            parts.append('</g>')
        parts.append('</g>')

    if graph.get("legend", True) and (present_entity_types or present_relation_types or graph.get("encodings")):
        legend_x = width - 228
        legend_y = 105
        parts.append('<g id="layer-legend">')
        parts.append(f'<rect id="legend-background" x="{legend_x - 12}" y="{legend_y - 32}" width="222" height="{legend_height_planned}" rx="8" fill="#FFFFFF" stroke="#D5DCE5"/><text id="legend-title" x="{legend_x}" y="{legend_y - 8}" font-family="{esc(font.family)}" font-size="{typography["legend_size"]}" font-weight="600" fill="#172033">Visual encoding</text>')
        cursor_y = legend_y + 20
        if present_entity_types:
            parts.append(f'<text id="legend-entity-heading" x="{legend_x}" y="{cursor_y}" font-family="{esc(font.family)}" font-size="12" font-weight="600" fill="#526078">Entity type / typography</text>')
            cursor_y += 12
            for kind in present_entity_types:
                cursor_y += 30
                encoding = ENTITY_ENCODING.get(kind, ENTITY_ENCODING["entity"])
                swatch_layout = {"x": legend_x, "y": cursor_y - 14, "w": 34, "h": 22, "cx": legend_x + 17, "cy": cursor_y - 3}
                swatch = _node_shape({"id": f"legend-entity-{kind}", "type": kind}, swatch_layout, encoding["fill"], encoding["stroke"])
                parts.append(f'<g id="legend-entity-{xid(kind)}" data-entity-type="{esc(kind)}" data-shape="{encoding["shape"]}">{swatch}<text id="legend-entity-label-{xid(kind)}" x="{legend_x + 45}" y="{cursor_y + 2}" font-family="{esc(font.family)}" font-size="12" font-style="{encoding["font_style"]}" fill="#172033">{esc(encoding["label"])}</text></g>')
            cursor_y += 12
        if present_relation_types:
            parts.append(f'<text id="legend-relation-heading" x="{legend_x}" y="{cursor_y + 8}" font-family="{esc(font.family)}" font-size="12" font-weight="600" fill="#526078">Relationship semantics</text>')
            cursor_y += 18
            for kind in present_relation_types:
                cursor_y += 38
                stroke, markers, geometry = edge_style(kind)
                line_points = [(legend_x, cursor_y), (legend_x + 45, cursor_y)]
                path = _path_data(_wave_points(line_points, 2.2, 6) if geometry == "wave" else line_points)
                parts.append(f'<g id="legend-{kind}" data-kind="{kind}"><path id="legend-edge-{kind}" d="{path}" fill="none" stroke="#34445C" {stroke} {markers} data-geometry="{geometry}"/><text id="legend-label-{kind}" x="{legend_x + 55}" y="{cursor_y + 4}" font-family="{esc(font.family)}" font-size="11" fill="#172033">{esc(RELATION_ENCODING[kind]["label"])}</text></g>')
            cursor_y += 12
        for encoding in graph.get("encodings", []):
            cursor_y += 22
            title = str(encoding.get("label") or encoding["field"]) + (" (" + str(encoding["unit"]) + ")" if encoding.get("unit") else "")
            parts.append(f'<g id="legend-data-{xid(encoding["id"])}" data-encoding-id="{xid(encoding["id"])}" data-channel="{encoding["channel"]}" data-field="{esc(encoding["field"])}"><text id="legend-data-title-{xid(encoding["id"])}" x="{legend_x}" y="{cursor_y}" font-family="{esc(font.family)}" font-size="12" font-weight="600" fill="#526078">{esc(title)} → {esc(encoding["channel"])}</text>')
            low, high = encoding["domain"]
            for tick_index, value in enumerate((low, (low + high) / 2, high)):
                mapped, _ = interpolate(encoding, value)
                item_x = legend_x + tick_index * 64
                item_y = cursor_y + 24
                if encoding["channel"] == "fill":
                    parts.append(f'<rect id="legend-data-swatch-{xid(encoding["id"])}-{tick_index}" x="{item_x}" y="{item_y - 12}" width="40" height="12" fill="{mapped}" stroke="#7A8798" stroke-width="0.6" data-value="{value:g}" data-mapped="{mapped}"/>')
                elif encoding["channel"] == "scale":
                    parts.append(f'<rect id="legend-data-swatch-{xid(encoding["id"])}-{tick_index}" x="{item_x}" y="{item_y - 12 * float(mapped):.2f}" width="{18 * float(mapped):.2f}" height="{12 * float(mapped):.2f}" fill="#E5EDF8" stroke="#5C6880" data-value="{value:g}" data-mapped="{mapped:.4f}"/>')
                else:
                    parts.append(f'<path id="legend-data-swatch-{xid(encoding["id"])}-{tick_index}" d="M {item_x} {item_y - 5} H {item_x + 40}" stroke="#34445C" stroke-width="{float(mapped):.3f}" data-value="{value:g}" data-mapped="{mapped:.4f}"/>')
                parts.append(f'<text id="legend-data-tick-{xid(encoding["id"])}-{tick_index}" x="{item_x}" y="{cursor_y + 43}" font-family="{esc(font.family)}" font-size="10" fill="#526078">{value:g}</text>')
            parts.append('</g>')
            cursor_y += 56
        parts.append('</g>')
    else:
        parts.append('<g id="layer-legend"/>')
    parts.append('</svg>')
    layout_rows = [{"id": node_id, **values} for node_id, values in layouts.items()]
    legend_registry = build_legend_encoding(graph)
    info = {"width": width, "height": height, "layout": layout_rows, "data_map": legend_registry["element_mappings"], "warnings": layout_warnings, "renderer": "measured_rank_zone_orthogonal_svg", "zone_count": len(zones), "zone_bounds": zone_bounds, "membrane_leaflets": membrane_leaflets, "legend_height": legend_height_planned, "legend_encoding": legend_registry, "orientation": orientation, "edge_routes": edge_routes, "termini": terminus_layout, "annotations": annotation_layout}
    return info, "\n".join(parts) + "\n"


def relative_luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return 0.5
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4 for channel in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def palette_assign(graph: dict[str, Any], palette: list[str]) -> tuple[dict[str, str], dict[str, Any]]:
    mapping: dict[str, str] = {}
    luminances: list[float] = []
    for index, series in enumerate(graph.get("series", [])):
        color = str(series.get("color") or palette[index % len(palette)])
        if index and not series.get("color"):
            current = relative_luminance(color)
            if abs(current - luminances[-1]) < 0.08:
                alternatives = [(min(abs(relative_luminance(candidate) - old) for old in luminances), candidate) for candidate in palette if candidate not in mapping.values()]
                if alternatives:
                    color = max(alternatives)[1]
        mapping[series["id"]] = color
        luminances.append(relative_luminance(color))
    differences = [abs(luminances[i] - luminances[i - 1]) for i in range(1, len(luminances))]
    check = {"check": "adjacent series grayscale luminance separation", "result": "pass" if all(value >= 0.05 for value in differences) else "warning", "minimum_adjacent_luminance_difference": min(differences) if differences else None, "mapping": mapping}
    return mapping, check


def nice_ticks(vmin: float, vmax: float, include_zero: bool = False) -> tuple[float, float, list[float]]:
    if include_zero:
        vmin, vmax = min(0, vmin), max(0, vmax)
    if math.isclose(vmin, vmax):
        padding = max(1.0, abs(vmin) * 0.1)
        vmin, vmax = vmin - padding, vmax + padding
    raw = (vmax - vmin) / 5
    magnitude = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    residual = raw / magnitude
    step = (1 if residual <= 1 else 2 if residual <= 2 else 5 if residual <= 5 else 10) * magnitude
    low = math.floor(vmin / step) * step
    high = math.ceil(vmax / step) * step
    count = int(round((high - low) / step)) + 1
    ticks = [low + i * step for i in range(max(2, min(count, 12)))]
    return low, high, ticks


def number_text(value: float) -> str:
    if math.isclose(value, 0, abs_tol=1e-12):
        return "0"
    if abs(value) >= 10000 or abs(value) < 0.001:
        return f"{value:.2e}"
    return f"{value:.5g}"


def render_chart(graph: dict[str, Any], out: Path, font: FontManager, template: dict[str, Any]) -> tuple[dict[str, Any], str]:
    width, height = graph["width"], graph["height"]
    typo, layout = template["typography"], template["layout"]
    parts = svg_header(graph, font)
    parts.extend(['<g id="layer-background">', f'<rect id="background" x="0" y="0" width="{width}" height="{height}" fill="#FFFFFF"/>', '</g>', '<g id="layer-title">'])
    add_title(parts, graph, font, typo["title_size"])
    parts.append('</g>')
    series = graph["series"]
    colors, palette_check = palette_assign(graph, template["palette"])
    left = layout["left"]
    right = width - layout["right"] - (layout["legend_width"] if series else 0)
    top, bottom = layout["top"], height - layout["bottom"]
    plot_width, plot_height = right - left, bottom - top
    categories: list[Any] = []
    numeric_x = True
    for item in series:
        for point in item["rows"]:
            if not isinstance(point["x"], (int, float)):
                numeric_x = False
                if point["x"] not in categories:
                    categories.append(point["x"])
            elif not numeric_x and str(point["x"]) not in categories:
                categories.append(str(point["x"]))
    if not numeric_x:
        for item in series:
            for point in item["rows"]:
                value = str(point["x"]) if isinstance(point["x"], (int, float)) else point["x"]
                if value not in categories:
                    categories.append(value)
    all_y = [point["y"] - float(point.get("err", 0)) for item in series for point in item["rows"]] + [point["y"] + float(point.get("err", 0)) for item in series for point in item["rows"]]
    is_bar = any(item.get("chart_type", graph.get("chart_type", "bar")) == "bar" for item in series) or graph.get("chart_type") == "bar"
    y_min, y_max, y_ticks = nice_ticks(min(all_y), max(all_y), include_zero=is_bar)
    numeric_values = [float(point["x"]) for item in series for point in item["rows"] if isinstance(point["x"], (int, float))]
    x_min = x_max = 0.0
    x_ticks: list[float] = []
    if numeric_x:
        x_min, x_max, x_ticks = nice_ticks(min(numeric_values), max(numeric_values), include_zero=False)

    numeric_x_inset = 20 if plot_width > 80 else 4
    mark_y_inset = 0 if is_bar else min(12, plot_height * 0.03)

    def x_pos(value: Any) -> float:
        if numeric_x:
            return left + numeric_x_inset + (float(value) - x_min) / (x_max - x_min) * (plot_width - 2 * numeric_x_inset)
        value = str(value) if isinstance(value, (int, float)) else value
        return left + (categories.index(value) + 0.5) * plot_width / max(1, len(categories))

    def y_pos(value: float) -> float:
        return bottom - mark_y_inset - (value - y_min) / (y_max - y_min) * (plot_height - 2 * mark_y_inset)

    parts.append('<g id="layer-axes" stroke="#798697" fill="none">')
    parts.append(f'<path id="axis-lines" d="M {left} {top} V {bottom} H {right}" stroke="#526078" stroke-width="1.4"/>')
    for tick in y_ticks:
        y = y_pos(tick)
        parts.append(f'<path id="y-grid-{xid(number_text(tick))}" d="M {left} {y:.2f} H {right}" stroke="#DFE4EA" stroke-width="1"/>')
        parts.append(f'<path id="y-tick-{xid(number_text(tick))}" d="M {left - 6} {y:.2f} H {left}" stroke="#526078"/>')
    for tick in x_ticks:
        x = x_pos(tick)
        parts.append(f'<path id="x-grid-{xid(number_text(tick))}" d="M {x:.2f} {top} V {bottom}" stroke="#EEF1F5" stroke-width="1"/>')
    parts.append('</g>')
    parts.append('<g id="layer-tick-labels">')
    for tick in y_ticks:
        y = y_pos(tick)
        parts.append(f'<text id="y-tick-label-{xid(number_text(tick))}" x="{left - 11}" y="{y + 5:.2f}" text-anchor="end" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{number_text(tick)}</text>')
    if numeric_x:
        for tick in x_ticks:
            x = x_pos(tick)
            parts.append(f'<text id="x-tick-label-{xid(number_text(tick))}" x="{x:.2f}" y="{bottom + 25}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{number_text(tick)}</text>')
    else:
        for index, category in enumerate(categories):
            x = left + (index + 0.5) * plot_width / max(1, len(categories))
            lines = font.wrap(str(category), plot_width / max(1, len(categories)) - 8, typo["tick_size"])
            spans = "".join(f'<tspan x="{x:.2f}" y="{bottom + 24 + line * (typo["tick_size"] + 3)}">{esc(value)}</tspan>' for line, value in enumerate(lines))
            parts.append(f'<text id="x-category-{index + 1}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{spans}</text>')
    parts.append('</g>')

    data_map: list[dict[str, Any]] = []
    parts.append('<g id="layer-data-marks">')
    value_labels: list[str] = []
    point_total = sum(len(item["rows"]) for item in series)
    if numeric_x:
        distinct_positions = sorted({x_pos(value) for value in numeric_values})
        gaps = [distinct_positions[index] - distinct_positions[index - 1] for index in range(1, len(distinct_positions)) if distinct_positions[index] > distinct_positions[index - 1]]
        group_width = min(140.0, min(gaps) * 0.74, 2 * (numeric_x_inset - 6)) if gaps else min(56.0, plot_width * 0.18, 2 * (numeric_x_inset - 6))
    else:
        group_width = plot_width / max(1, len(categories)) * 0.74
    bar_width = group_width / max(1, len(series))

    def mapped_row(mark_id: str, item: dict[str, Any], point: dict[str, Any]) -> dict[str, Any]:
        ev = point["evidence"]
        row = {"mark": mark_id, "series": item["name"], "x": point.get("x_raw", point["x"]), "y": point["y_raw"], "table": ev.get("table") or ev.get("source"), "column": ev.get("column") or ev.get("field"), "x_column": point.get("x_column"), "row": ev.get("row"), "value": point["y_raw"], "quote": ev.get("quote")}
        if point.get("err") is not None:
            row.update({"error": point.get("err_raw"), "error_column": point.get("error_column"), "error_label": point.get("error_label")})
        if point.get("n") is not None:
            row.update({"n": point.get("n"), "n_column": point.get("n_column")})
        return row

    def error_geometry(point: dict[str, Any], x: float, mark_id: str, color: str) -> str:
        if point.get("err") is None:
            return ""
        upper, lower = y_pos(point["y"] + point["err"]), y_pos(point["y"] - point["err"])
        description = evidence_desc(point["error_evidence"]) + f"\nError meaning: {point.get('error_label')}; header: {point.get('error_label_evidence', {}).get('quote', '')}"
        path = f"M {x:.2f} {upper:.2f} V {lower:.2f} M {x - 5:.2f} {upper:.2f} H {x + 5:.2f} M {x - 5:.2f} {lower:.2f} H {x + 5:.2f}"
        return f'<g id="error-group-{xid(mark_id)}"><desc>{esc(description)}</desc><path id="error-{xid(mark_id)}" d="{path}" fill="none" stroke="{color}" stroke-width="1.5"/></g>'

    for s_index, item in enumerate(series):
        chart_type = item.get("chart_type", graph.get("chart_type", "bar"))
        color = colors[item["id"]]
        rows = sorted(item["rows"], key=lambda point: x_pos(point["x"]))
        if chart_type in ("line", "scatter"):
            if chart_type == "line" and len(rows) > 1:
                path = " ".join(("M" if index == 0 else "L") + f" {x_pos(point['x']):.2f} {y_pos(point['y']):.2f}" for index, point in enumerate(rows))
                parts.append(f'<path id="series-line-{xid(item["id"])}" d="{path}" fill="none" stroke="{color}" stroke-width="2.4" stroke-linejoin="round"/>')
            for point in rows:
                x, y = x_pos(point["x"]), y_pos(point["y"])
                mark_id = point["id"]
                ev = point["evidence"]
                parts.append(error_geometry(point, x, mark_id, color))
                parts.append(f'<g id="mark-{xid(mark_id)}" data-series="{xid(item["id"])}"><desc>{esc(evidence_desc(ev))}</desc><circle id="point-{xid(mark_id)}" cx="{x:.2f}" cy="{y:.2f}" r="5" fill="{color}" stroke="#FFFFFF" stroke-width="1.2"/></g>')
                data_map.append(mapped_row(mark_id, item, point))
        else:
            for point in item["rows"]:
                category_center = x_pos(point["x"])
                x = category_center - group_width / 2 + s_index * bar_width + 1
                y_value = y_pos(point["y"])
                y_zero = y_pos(max(y_min, min(0, y_max)))
                y = min(y_value, y_zero)
                bar_height = max(1.0, abs(y_zero - y_value))
                mark_id = point["id"]
                ev = point["evidence"]
                parts.append(error_geometry(point, category_center - group_width / 2 + s_index * bar_width + bar_width / 2, mark_id, color))
                parts.append(f'<g id="mark-{xid(mark_id)}" data-series="{xid(item["id"])}"><desc>{esc(evidence_desc(ev))}</desc><rect id="bar-{xid(mark_id)}" x="{x:.2f}" y="{y:.2f}" width="{max(1, bar_width - 2):.2f}" height="{bar_height:.2f}" fill="{color}" fill-opacity="0.88"/></g>')
                data_map.append(mapped_row(mark_id, item, point))
        if point_total <= 45:
            for point in rows:
                x, y = x_pos(point["x"]), y_pos(point["y"])
                if chart_type not in ("line", "scatter"):
                    category_center = x_pos(point["x"])
                    x = category_center - group_width / 2 + s_index * bar_width + bar_width / 2
                if point.get("err") is not None:
                    y = y_pos(point["y"] + point["err"]) if point["y"] >= 0 else y_pos(point["y"] - point["err"])
                label_y = y - 8 if point["y"] >= 0 else y + 17
                value_labels.append(f'<text id="value-{xid(point["id"])}" x="{x:.2f}" y="{label_y:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["value_size"]}" fill="#34445C">{esc(point["y_raw"])}</text>')
    parts.append('</g>')
    parts.append('<g id="layer-data-labels">')
    parts.extend(value_labels)
    parts.append('</g>')

    def axis_text(axis: str, fallback: str) -> str:
        settings = graph.get("axes", {}).get(axis, {}) if isinstance(graph.get("axes"), dict) else {}
        label = str(settings.get("label") or fallback)
        unit = str(settings.get("unit") or "")
        return f"{label} [{unit}]" if unit and unit not in label else label

    x_label = axis_text("x", "Category" if not numeric_x else "X")
    y_label = axis_text("y", series[0]["name"] if len(series) == 1 else "Value")
    parts.append('<g id="layer-axis-labels">')
    parts.append(f'<text id="x-axis-title" x="{(left + right) / 2:.2f}" y="{height - 25}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["axis_size"]}" fill="#172033">{esc(x_label)}</text>')
    parts.append(f'<text id="y-axis-title" x="28" y="{(top + bottom) / 2:.2f}" text-anchor="middle" transform="rotate(-90 28 {(top + bottom) / 2:.2f})" font-family="{esc(font.family)}" font-size="{typo["axis_size"]}" fill="#172033">{esc(y_label)}</text>')
    parts.append('</g>')
    parts.append('<g id="layer-legend">')
    legend_y = top + 24
    for item in series:
        x, y = right + 28, legend_y
        lines = font.wrap(item["name"], layout["legend_width"] - 85, typo["legend_size"])
        error_labels = sorted({str(point.get("error_label")) for point in item["rows"] if point.get("err") is not None and point.get("error_label")})
        if len(error_labels) == 1:
            lines.extend(font.wrap(f"Error: {error_labels[0]}", layout["legend_width"] - 85, typo["legend_size"] - 1))
        color = colors[item["id"]]
        spans = "".join(f'<tspan x="{x + 28}" y="{y + 2 + line_index * (typo["legend_size"] + 4)}">{esc(line)}</tspan>' for line_index, line in enumerate(lines))
        parts.append(f'<g id="legend-series-{xid(item["id"])}"><desc>{esc(evidence_desc(item["evidence"]))}</desc><rect id="legend-swatch-{xid(item["id"])}" x="{x}" y="{y - 13}" width="18" height="18" rx="3" fill="{color}"/><text id="legend-label-{xid(item["id"])}" font-family="{esc(font.family)}" font-size="{typo["legend_size"]}" fill="#172033">{spans}</text></g>')
        legend_y += max(42, len(lines) * (typo["legend_size"] + 4) + 14)
    parts.append('</g>')
    parts.append('<g id="layer-annotations">')
    for annotation in graph.get("annotations", []):
        try:
            ax = float(annotation.get("x")) if annotation.get("x") is not None else 0.52
            ay = float(annotation.get("y")) if annotation.get("y") is not None else 0.12
            x = left + (ax * plot_width if 0 <= ax <= 1 else ax)
            y = top + (ay * plot_height if 0 <= ay <= 1 else ay)
        except (ValueError, TypeError):
            x, y = left + plot_width * 0.52, top + plot_height * 0.12
        parts.append(f'<g id="annotation-{xid(annotation["id"])}"><desc>{esc(evidence_desc(annotation["evidence"]))}</desc><rect id="annotation-bg-{xid(annotation["id"])}" x="{x - 7:.2f}" y="{y - 20:.2f}" width="{font.measure(annotation["text"], 15) + 14:.2f}" height="27" rx="4" fill="#FFFFFF" fill-opacity="0.94" stroke="#D5DCE5"/><text id="annotation-text-{xid(annotation["id"])}" x="{x:.2f}" y="{y:.2f}" font-family="{esc(font.family)}" font-size="15" fill="#172033">{esc(annotation["text"])}</text></g>')
    parts.append('</g>')
    parts.append('</svg>')
    warnings = []
    expected_errors = sum(1 for item in series for point in item["rows"] if point.get("err") is not None)
    info = {"width": width, "height": height, "plot_bounds": {"left": left, "right": right, "top": top, "bottom": bottom}, "layout": [], "data_map": data_map, "warnings": warnings, "renderer": "source_value_svg_chart", "palette_check": palette_check, "axis_scale": {"x": [x_min, x_max] if numeric_x else categories, "y": [y_min, y_max], "y_ticks": y_ticks, "x_ticks": x_ticks}, "point_count": point_total, "value_labels_rendered": point_total <= 45, "error_bars_rendered": expected_errors, "error_bars_expected": expected_errors, "unrendered_error_points": []}
    return info, "\n".join(parts) + "\n"


def render_figure(graph: dict[str, Any], out: str | Path, font: FontManager, template_dir: str | Path) -> tuple[dict[str, Any], str]:
    output = Path(out)
    output.mkdir(parents=True, exist_ok=True)
    template = load_template(graph["kind"], template_dir)
    if graph["kind"] == "chart":
        info, content = render_chart(graph, output, font, template)
    else:
        info, content = render_schematic(graph, output, font, template)
    (output / "figure.svg").write_text(content, encoding="utf-8", newline="\n")
    return info, content
