"""Deterministic layered SVG for apparatus, numbered procedures and route swimlanes."""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .fonts import FontManager
from .svg import _grid_route, esc, evidence_desc, svg_header, xid

FLOW_STYLE = {
    "material": {"color": "#2166AC", "dash": "", "label": "Material: solid arrow"},
    "recycle": {"color": "#1B7F5A", "dash": "9 5", "label": "Recycle/return: dashed arrow"},
    "waste": {"color": "#A34A32", "dash": "7 4 2 4", "label": "Waste outlet: dash-dot arrow"},
    "energy": {"color": "#A96A00", "dash": "12 4", "label": "Energy: long-dash arrow"},
    "information": {"color": "#6B5B95", "dash": "2 5", "label": "Information/control: dotted arrow"},
}

# LibreOffice's SVG-to-PDF path renders DejaVu text about 1.28 times wider than PIL's regular-face metrics.
# A conservative shared factor prevents SVG-only checks from approving clipped PDF text.
TEXT_EXPORT_SCALE = 1.35


def _wrap(font: FontManager, text: Any, max_width: float, size: int) -> list[str]:
    return font.wrap(str(text), max_width / TEXT_EXPORT_SCALE, size)


def _text(lines: list[str], element_id: str, x: float, y: float, font: FontManager, size: int = 18, anchor: str = "middle", color: str = "#172033", weight: str = "400", line_height: float | None = None) -> str:
    height = line_height or size * 1.28
    spans = []
    for index, line in enumerate(lines):
        dy = 0 if index == 0 else height
        spans.append(f'<tspan id="{element_id}-line-{index + 1}" x="{x:.2f}" dy="{dy:.2f}">{esc(line)}</tspan>')
    return f'<text id="{element_id}" x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" font-family="{esc(font.family)}" font-size="{size}" font-weight="{weight}" fill="{color}">' + "".join(spans) + "</text>"


def _simplify(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    unique = []
    for point in points:
        point = (float(point[0]), float(point[1]))
        if not unique or math.dist(point, unique[-1]) > 0.02:
            unique.append(point)
    changed = True
    while changed and len(unique) > 2:
        changed = False
        result = [unique[0]]
        for index in range(1, len(unique) - 1):
            a, b, c = result[-1], unique[index], unique[index + 1]
            if (abs(a[0] - b[0]) < 0.02 and abs(b[0] - c[0]) < 0.02) or (abs(a[1] - b[1]) < 0.02 and abs(b[1] - c[1]) < 0.02):
                changed = True
                continue
            result.append(b)
        result.append(unique[-1])
        unique = result
    return unique


def _path(points: list[tuple[float, float]]) -> str:
    return "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in points)


def _rank_parts(graph: dict[str, Any]) -> tuple[dict[str, int], list[list[str]], set[str]]:
    ids = [part["id"] for part in graph.get("parts", [])]
    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pipe in graph.get("pipes", []):
        if pipe.get("kind") != "recycle":
            outgoing[pipe["from"]].append(pipe)
    color = {part_id: 0 for part_id in ids}
    back: set[str] = set()

    def visit(part_id: str) -> None:
        color[part_id] = 1
        for pipe in outgoing[part_id]:
            target = pipe["to"]
            if color.get(target) == 1:
                back.add(pipe["id"])
            elif color.get(target) == 0:
                visit(target)
        color[part_id] = 2

    for part_id in ids:
        if color[part_id] == 0:
            visit(part_id)
    indegree = {part_id: 0 for part_id in ids}
    adjacency: dict[str, list[str]] = defaultdict(list)
    for pipe in graph.get("pipes", []):
        if pipe["id"] in back or pipe.get("kind") == "recycle":
            continue
        adjacency[pipe["from"]].append(pipe["to"])
        indegree[pipe["to"]] += 1
    rank = {part_id: 0 for part_id in ids}
    queue = [part_id for part_id in ids if indegree[part_id] == 0]
    while queue:
        src = queue.pop(0)
        for dst in adjacency[src]:
            rank[dst] = max(rank[dst], rank[src] + 1)
            indegree[dst] -= 1
            if indegree[dst] == 0:
                queue.append(dst)
    groups: dict[int, list[str]] = defaultdict(list)
    for part_id in ids:
        groups[rank[part_id]].append(part_id)
    return rank, [groups[key] for key in sorted(groups)], back


def _stub(point: tuple[float, float], side: str, distance: float = 26.0) -> tuple[float, float]:
    x, y = point
    return {"left": (x - distance, y), "right": (x + distance, y), "top": (x, y - distance), "bottom": (x, y + distance)}[side]


def _overlap(first: dict[str, Any], second: dict[str, Any], margin: float = 0.0) -> bool:
    return min(first["x"] + first["w"], second["x"] + second["w"]) - max(first["x"], second["x"]) > margin and min(first["y"] + first["h"], second["y"] + second["h"]) - max(first["y"], second["y"]) > margin


def _pipe_label(points: list[tuple[float, float]], text: str, font: FontManager, obstacles: list[dict[str, Any]], used: list[dict[str, Any]], canvas_width: float, canvas_height: float) -> tuple[dict[str, float] | None, float, float]:
    if not text:
        return None, 0, 0
    width = font.measure(text, 14) * TEXT_EXPORT_SCALE + 14
    candidates = sorted(((math.dist(a, b), index, a, b) for index, (a, b) in enumerate(zip(points, points[1:]))), reverse=True)
    for length, _, a, b in candidates:
        if length < 24:
            continue
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        offsets = [(0, -28), (0, 12), (0, -56), (0, 40), (0, -84), (0, 68), (-width / 2 - 10, -10), (width / 2 + 10, -10)] if abs(a[1] - b[1]) < 0.02 else [(12, -width / 2), (-12 - width, -width / 2)]
        for dx, dy in offsets:
            box = {"x": mx + dx - (width / 2 if abs(a[1] - b[1]) < 0.02 else 0), "y": my + dy, "w": width, "h": 24}
            if box["x"] >= 4 and box["y"] >= 4 and box["x"] + box["w"] <= canvas_width - 4 and box["y"] + box["h"] <= canvas_height - 4 and not any(_overlap(box, obstacle, 0) for obstacle in obstacles + used):
                return box, box["x"] + width / 2, box["y"] + 17
    return None, 0, 0


def _apparatus_markers() -> str:
    markers = ["<defs>"]
    for kind, style in FLOW_STYLE.items():
        markers.append(f'<marker id="app-arrow-{kind}" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="9" markerHeight="9" orient="auto-start-reverse" markerUnits="strokeWidth"><path id="app-arrow-glyph-{kind}" d="M 0 0 L 12 6 L 0 12 z" fill="{style["color"]}"/></marker>')
    markers.append('<marker id="app-arrow-sequence" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="8" markerHeight="8" orient="auto"><path id="app-arrow-glyph-sequence" d="M 0 0 L 12 6 L 0 12 z" fill="#526078"/></marker>')
    markers.append("</defs>")
    return "".join(markers)


def render_apparatus(graph: dict[str, Any], out: str | Path, font: FontManager) -> tuple[dict[str, Any], str]:
    warnings: list[str] = []
    data_map: list[dict[str, Any]] = []
    width = int(graph.get("width", 1200))
    stage_count = len(graph.get("stages", []))
    title_lines = _wrap(font, graph.get("title") or "Experimental apparatus and technical route", width - 100, 25)
    title_height = max(70.0, 40 + 30 * len(title_lines))
    apparatus_top = title_height + 30
    if not graph.get("metadata", {}).get("canvas_explicit") and stage_count > 4:
        width = min(3000, max(width, 230 + stage_count * 235))
        graph["width"] = width
    ranks, grouped, layout_back = _rank_parts(graph)
    graph.setdefault("metadata", {})["layout_back_edges"] = sorted(layout_back)
    part_by_id = {part["id"]: part for part in graph.get("parts", [])}
    part_boxes: dict[str, dict[str, Any]] = {}
    wrapped_labels: dict[str, list[str]] = {}
    if grouped:
        left, right = 90.0, width - 90.0
        rank_width = (right - left) / len(grouped)
        for rank, ids in enumerate(grouped):
            for part_id in ids:
                part = part_by_id[part_id]
                box_width = max(125.0, min(245.0, rank_width - 85))
                words = str(part["label"]).split() or [str(part["label"])]
                longest_word = max(font.measure(word, 18) for word in words)
                box_width = max(box_width, min(245.0, longest_word * TEXT_EXPORT_SCALE + 30))
                lines = _wrap(font, part["label"], box_width - 26, 18)
                parameter_lines = []
                for value in part.get("parameters", []):
                    parameter_lines.extend(_wrap(font, value, box_width - 28, 13))
                box_height = max(88.0, 38 + 22 * len(lines) + 17 * len(parameter_lines))
                part_boxes[part_id] = {"id": part_id, "x": 0.0, "y": 0.0, "w": box_width, "h": box_height, "rank": rank, "lines": lines, "parameter_lines": parameter_lines}
                wrapped_labels[part_id] = lines
        group_heights = [sum(part_boxes[part_id]["h"] for part_id in ids) + 34 * (len(ids) - 1) for ids in grouped]
        apparatus_height = max(group_heights, default=0) + 110
        for rank, ids in enumerate(grouped):
            total_height = sum(part_boxes[part_id]["h"] for part_id in ids) + 34 * (len(ids) - 1)
            y = apparatus_top + 48 + (max(group_heights) - total_height) / 2
            for part_id in ids:
                box = part_boxes[part_id]
                box["x"] = left + rank * rank_width + (rank_width - box["w"]) / 2
                box["y"] = y
                box["cx"], box["cy"] = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
                y += box["h"] + 34
    else:
        apparatus_height = 0

    # Materialize every interface coordinate from the final part geometry.
    for part in graph.get("parts", []):
        box = part_boxes[part["id"]]
        by_side: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for interface in part.get("interfaces", []):
            by_side[interface["side"]].append(interface)
        for side, interfaces in by_side.items():
            for index, interface in enumerate(interfaces):
                fraction = (index + 1) / (len(interfaces) + 1)
                if isinstance(interface.get("offset"), (int, float)):
                    fraction = min(0.9, max(0.1, 0.5 + float(interface["offset"])))
                if side in {"left", "right"}:
                    interface["x"] = box["x"] + (box["w"] if side == "right" else 0)
                    interface["y"] = box["y"] + box["h"] * fraction
                else:
                    interface["x"] = box["x"] + box["w"] * fraction
                    interface["y"] = box["y"] + (box["h"] if side == "bottom" else 0)
                interface["coordinate_frame"] = "figure.svg viewBox"
        part["interface"] = dict(part["interfaces"][0])
        data_map.append({"mark": part["id"], "element_id": part["id"], "element_type": "part", "svg_id": f"part-{xid(part['id'])}", "evidence": part["evidence"]})
        for interface in part["interfaces"]:
            data_map.append({"mark": f"{part['id']}.{interface['id']}", "element_id": f"{part['id']}.{interface['id']}", "element_type": "interface", "svg_id": f"interface-{xid(part['id'])}-{xid(interface['id'])}", "x": interface["x"], "y": interface["y"], "mapping_status": "layout_geometry"})

    # Steps and route sizes are computed before the SVG header so canvas and exports agree.
    step_boxes: dict[str, dict[str, Any]] = {}
    steps_height = 0.0
    if graph.get("steps"):
        y = apparatus_top + apparatus_height + 55
        step_x, step_width = 175.0, width - 270.0
        for step in graph["steps"]:
            lines = _wrap(font, step["text"], step_width - 42, 17)
            height = max(58.0, 26 + 22 * len(lines))
            step_boxes[step["id"]] = {"id": step["id"], "x": step_x, "y": y, "w": step_width, "h": height, "lines": lines}
            y += height + 34
        steps_height = y - (apparatus_top + apparatus_height) + 15

    route_top = apparatus_top + apparatus_height + steps_height + (45 if graph.get("stages") else 0)
    route_height = 0.0
    route_rows: dict[str, float] = {}
    stage_cells: dict[str, Any] = {}
    if graph.get("stages"):
        route_left, route_right = 205.0, width - 65.0
        column_width = (route_right - route_left) / len(graph["stages"])
        content_width = column_width - 24
        route_rows = {"objective": 0.0, "methods": 0.0, "outputs": 0.0}
        wrapped_route: dict[tuple[str, str], list[str]] = {}
        for stage in graph["stages"]:
            for field in ("objective", "methods", "outputs"):
                value = stage.get(field, [])
                text = "\n".join(value) if isinstance(value, list) else str(value or "Not reported")
                lines = []
                for source_line in text.splitlines() or [""]:
                    lines.extend(_wrap(font, source_line, content_width, 15))
                wrapped_route[(stage["id"], field)] = lines
                route_rows[field] = max(route_rows[field], 42 + 21 * len(lines))
        wrapped_headers = {stage["id"]: _wrap(font, f"{stage['no']}. {stage['label']}", content_width + 4, 17) for stage in graph["stages"]}
        wrapped_milestones = {stage["id"]: _wrap(font, "Milestone: " + stage["milestone"], content_width + 4, 12) if stage.get("milestone") else [] for stage in graph["stages"]}
        header_height = max(88.0, max(48 + 22 * len(wrapped_headers[stage["id"]]) + 15 * len(wrapped_milestones[stage["id"]]) for stage in graph["stages"]))
        route_height = 100 + header_height + sum(route_rows.values()) + 65
        stage_cells = {"left": route_left, "right": route_right, "column_width": column_width, "wrapped": wrapped_route, "headers": wrapped_headers, "milestones": wrapped_milestones, "header_height": header_height}

    legend_kinds = [kind for kind in FLOW_STYLE if any(pipe.get("kind") == kind and pipe.get("direction") != "none" for pipe in graph.get("pipes", []))]
    legend_has_connection = any(pipe.get("direction") == "none" for pipe in graph.get("pipes", []))
    legend_count = len(legend_kinds) + int(legend_has_connection) + int(bool(graph.get("stages")))
    legend_height = max(105.0, 68 + 32 * math.ceil(max(1, legend_count) / 2))
    required_height = route_top + route_height + legend_height if graph.get("stages") else apparatus_top + apparatus_height + steps_height + legend_height
    if not graph.get("metadata", {}).get("canvas_explicit"):
        graph["height"] = max(480, min(2400, int(math.ceil(required_height))))
        if required_height > 2400:
            warnings.append(f"Required layout height {math.ceil(required_height)} exceeds the 2400 px canvas limit; content is retained but the result is non-complete until paginated or shortened.")
    elif required_height > graph["height"] + 1:
        warnings.append(f"Explicit canvas height {graph['height']} is smaller than required layout height {math.ceil(required_height)}; output remains non-complete until canvas/content is revised.")
    height = int(graph["height"])
    content_bottom = route_top + route_height - 65 if graph.get("stages") else max([box["y"] + box["h"] for box in step_boxes.values()] or [max([box["y"] + box["h"] for box in part_boxes.values()] or [0])])
    legend_top = height - legend_height

    parts: list[str] = svg_header(graph, font)
    parts.insert(2, _apparatus_markers())
    parts.extend(['<g id="layer-background">', f'<rect id="background" x="0" y="0" width="{width}" height="{height}" fill="#FFFFFF"/>', '</g>', '<g id="layer-title">'])
    parts.append(_text(title_lines, "title-text", width / 2, 42, font, 25, "middle", "#172033", "600"))
    parts.append("</g>")

    if graph.get("parts"):
        parts.append('<g id="layer-apparatus-panels">')
        parts.append(_text(["Apparatus and material flow"], "apparatus-panel-title", 70, apparatus_top, font, 17, "start", "#526078", "600"))
        parts.append("</g>")
        parts.append('<g id="layer-apparatus-pipes" fill="none">')
        pipe_routes = []
        label_boxes: list[dict[str, Any]] = []
        obstacles = list(part_boxes.values())
        for pipe in graph.get("pipes", []):
            source = next(item for item in part_by_id[pipe["from"]]["interfaces"] if item["id"] == pipe["from_interface"])
            target = next(item for item in part_by_id[pipe["to"]]["interfaces"] if item["id"] == pipe["to_interface"])
            start, end = (source["x"], source["y"]), (target["x"], target["y"])
            source_stub, target_stub = _stub(start, source["side"]), _stub(end, target["side"])
            middle = _grid_route(source_stub, target_stub, obstacles, width, height)
            if middle is None:
                warnings.append(f"Pipe {pipe['id']} could not be orthogonally routed without crossing a part; it was not drawn.")
                continue
            points = _simplify([start, source_stub] + middle + [target_stub, end])
            if len(points) < 2 or any(abs(a[0] - b[0]) > 0.02 and abs(a[1] - b[1]) > 0.02 for a, b in zip(points, points[1:])):
                warnings.append(f"Pipe {pipe['id']} failed orthogonal path construction and was not drawn.")
                continue
            style = FLOW_STYLE[pipe["kind"]]
            dash = f' stroke-dasharray="{style["dash"]}"' if style["dash"] else ""
            marker_end = f' marker-end="url(#app-arrow-{pipe["kind"]})"' if pipe["direction"] in {"forward", "both"} else ""
            marker_start = f' marker-start="url(#app-arrow-{pipe["kind"]})"' if pipe["direction"] == "both" else ""
            group_id = f"flow-{xid(pipe['id'])}"
            parts.append(f'<g id="{group_id}" data-from="{xid(pipe["from"])}" data-to="{xid(pipe["to"])}" data-from-interface="{xid(pipe["from_interface"])}" data-to-interface="{xid(pipe["to_interface"])}" data-kind="{pipe["kind"]}" data-direction="{pipe["direction"]}"><desc>{esc(evidence_desc(pipe["evidence"]))}</desc><path id="pipe-{xid(pipe["id"])}" d="{_path(points)}" stroke="{style["color"]}" stroke-width="2.4" stroke-linejoin="round"{dash}{marker_end}{marker_start}/></g>')
            label_box, label_x, label_y = _pipe_label(points, pipe.get("medium", ""), font, obstacles, label_boxes, width, height)
            if pipe.get("medium") and label_box is None:
                warnings.append(f"Pipe {pipe['id']} medium label was omitted because no collision-free label position was found.")
            if label_box is not None:
                label_boxes.append(label_box)
                parts.append(f'<g id="flow-label-{xid(pipe["id"])}"><rect id="flow-label-bg-{xid(pipe["id"])}" x="{label_box["x"]:.2f}" y="{label_box["y"]:.2f}" width="{label_box["w"]:.2f}" height="24" rx="3" fill="#FFFFFF" fill-opacity="0.95"/>{_text([pipe["medium"]], "pipe-label-" + xid(pipe["id"]), label_x, label_y, font, 14, "middle", style["color"])}</g>')
            pipe["points"] = points
            pipe_routes.append({"id": pipe["id"], "from": pipe["from"], "to": pipe["to"], "from_interface": pipe["from_interface"], "to_interface": pipe["to_interface"], "points": points, "label_box": label_box})
            data_map.append({"mark": pipe["id"], "element_id": pipe["id"], "element_type": "pipe", "svg_id": f"pipe-{xid(pipe['id'])}", "evidence": pipe["evidence"], "points": points})
        parts.append("</g>")
        parts.append('<g id="layer-apparatus-parts">')
        for part in graph.get("parts", []):
            box = part_boxes[part["id"]]
            shape_id = f"part-shape-{xid(part['id'])}"
            parts.append(f'<g id="part-{xid(part["id"])}" data-part-id="{xid(part["id"])}" data-part-type="{esc(part.get("type", "unit"))}" data-independent="{str(bool(part.get("independent"))).lower()}"><desc>{esc(evidence_desc(part["evidence"]))}</desc><rect id="{shape_id}" x="{box["x"]:.2f}" y="{box["y"]:.2f}" width="{box["w"]:.2f}" height="{box["h"]:.2f}" rx="12" fill="#F4F8FC" stroke="#34445C" stroke-width="1.8"/>')
            first_baseline = box["y"] + 28
            parts.append(_text(box["lines"], f"part-label-{xid(part['id'])}", box["cx"], first_baseline, font, 18, "middle", "#172033", "600"))
            if box["parameter_lines"]:
                parts.append(_text(box["parameter_lines"], f"part-parameters-{xid(part['id'])}", box["cx"], first_baseline + 22 * len(box["lines"]) + 5, font, 13, "middle", "#526078"))
            if part.get("quantity") is not None:
                parts.append(_text([f"Quantity: {part['quantity']}"], f"part-quantity-{xid(part['id'])}", box["cx"], box["y"] + box["h"] - 10, font, 12, "middle", "#526078"))
            if part.get("independent"):
                parts.append(_text(["standalone"], f"part-independent-{xid(part['id'])}", box["cx"], box["y"] + box["h"] - 10, font, 12, "middle", "#526078"))
            for interface in part["interfaces"]:
                interface_label = interface.get("label")
                parts.append(f'<g id="interface-{xid(part["id"])}-{xid(interface["id"])}" data-part="{xid(part["id"])}" data-interface="{xid(interface["id"])}" data-side="{interface["side"]}" data-layout-only="true"><circle id="port-{xid(part["id"])}-{xid(interface["id"])}" cx="{interface["x"]:.2f}" cy="{interface["y"]:.2f}" r="4" fill="#FFFFFF" stroke="#34445C" stroke-width="1.5"/><title>{esc(part["label"])}: {esc(interface_label or interface["id"])}</title></g>')
            parts.append("</g>")
        parts.append("</g>")
    else:
        pipe_routes = []

    if graph.get("steps"):
        parts.append('<g id="layer-steps">')
        step_title_y = apparatus_top + apparatus_height + 30
        parts.append(_text(["Procedure — source order"], "steps-panel-title", 70, step_title_y, font, 17, "start", "#526078", "600"))
        for index, step in enumerate(graph["steps"]):
            box = step_boxes[step["id"]]
            cy = box["y"] + box["h"] / 2
            if index:
                previous = step_boxes[graph["steps"][index - 1]["id"]]
                path = [(110, previous["y"] + previous["h"] / 2 + 15), (110, cy - 15)]
                parts.append(f'<path id="step-sequence-{graph["steps"][index - 1]["id"]}-{step["id"]}" d="{_path(path)}" fill="none" stroke="#526078" stroke-width="1.8" marker-end="url(#app-arrow-sequence)"/>')
            parts.append(f'<g id="step-{xid(step["id"])}" data-step-no="{step["no"]}"><desc>{esc(evidence_desc(step["evidence"]))}</desc><circle id="step-number-circle-{xid(step["id"])}" cx="110" cy="{cy:.2f}" r="20" fill="#E8F0F8" stroke="#2166AC" stroke-width="1.8"/>{_text([str(step["no"])], "step-number-" + xid(step["id"]), 110, cy + 6, font, 17, "middle", "#172033", "600")}<rect id="step-box-{xid(step["id"])}" x="{box["x"]:.2f}" y="{box["y"]:.2f}" width="{box["w"]:.2f}" height="{box["h"]:.2f}" rx="8" fill="#FAFBFD" stroke="#C9D4E2"/>{_text(box["lines"], "step-text-" + xid(step["id"]), box["x"] + 20, box["y"] + 26, font, 17, "start")}</g>')
            data_map.append({"mark": step["id"], "element_id": step["id"], "element_type": "step", "svg_id": f"step-{xid(step['id'])}", "evidence": step["evidence"], "no": step["no"]})
        transition_count = 0
        for step in graph["steps"]:
            for field in ("next", "depends_on"):
                for target in step.get(field, []):
                    if target not in step_boxes or target == step["id"]:
                        continue
                    source_index = graph["steps"].index(step)
                    target_index = next(index for index, item in enumerate(graph["steps"]) if item["id"] == target)
                    if field == "next" and target_index == source_index + 1:
                        transition_id = f"{step['id']}.{field}.{target}"
                        data_map.append({"mark": transition_id, "element_id": transition_id, "element_type": "step_transition", "svg_id": f"step-sequence-{step['id']}-{target}", "evidence": step.get("transition_evidence", {}).get(f"{field}:{target}"), "shared_source_order_connector": True})
                        continue
                    source_box, target_box = step_boxes[step["id"]], step_boxes[target]
                    channel = width - 38 - 12 * (transition_count % 4)
                    transition_count += 1
                    path = _simplify([(source_box["x"] + source_box["w"], source_box["y"] + source_box["h"] / 2), (channel, source_box["y"] + source_box["h"] / 2), (channel, target_box["y"] + target_box["h"] / 2), (target_box["x"] + target_box["w"], target_box["y"] + target_box["h"] / 2)])
                    dash = ' stroke-dasharray="7 4"' if target_index < source_index or field == "depends_on" else ""
                    transition_id = f"{step['id']}.{field}.{target}"
                    parts.append(f'<path id="step-transition-{field}-{xid(step["id"])}-{xid(target)}" d="{_path(path)}" fill="none" stroke="#6B5B95" stroke-width="1.6"{dash} marker-end="url(#app-arrow-sequence)"/>')
                    data_map.append({"mark": transition_id, "element_id": transition_id, "element_type": "step_transition", "svg_id": f"step-transition-{field}-{xid(step['id'])}-{xid(target)}", "evidence": step.get("transition_evidence", {}).get(f"{field}:{target}")})
        parts.append("</g>")

    stage_layout = []
    route_paths = []
    if graph.get("stages"):
        parts.append('<g id="layer-route-grid">')
        parts.append(_text(["Technical route — stage × objective / method / output"], "route-panel-title", 70, route_top - 18, font, 17, "start", "#526078", "600"))
        header_y = route_top + 38
        row_y = header_y + stage_cells["header_height"]
        row_positions = {}
        row_labels = {"objective": "Objective", "methods": "Method", "outputs": "Output"}
        for field in ("objective", "methods", "outputs"):
            row_positions[field] = row_y
            parts.append(f'<rect id="route-lane-{field}" x="55" y="{row_y:.2f}" width="140" height="{route_rows[field]:.2f}" fill="#F3F6FA" stroke="#C9D4E2"/>')
            parts.append(_text([row_labels[field]], f"route-lane-label-{field}", 125, row_y + route_rows[field] / 2 + 5, font, 15, "middle", "#34445C", "600"))
            row_y += route_rows[field]
        parts.append("</g>")
        parts.append('<g id="layer-route-stages">')
        stage_ids = [stage["id"] for stage in graph["stages"]]
        for index, stage in enumerate(graph["stages"]):
            x = stage_cells["left"] + index * stage_cells["column_width"]
            w = stage_cells["column_width"]
            parts.append(f'<g id="stage-{xid(stage["id"])}" data-stage-no="{stage["no"]}"><desc>{esc(evidence_desc(stage["evidence"]))}</desc><rect id="stage-header-{xid(stage["id"])}" x="{x:.2f}" y="{header_y:.2f}" width="{w:.2f}" height="{stage_cells["header_height"]:.2f}" fill="#E7F0F8" stroke="#8BA6BF"/><title>{esc(stage["label"])}</title>')
            label_lines = stage_cells["headers"][stage["id"]]
            parts.append(_text(label_lines, f"stage-label-{xid(stage['id'])}", x + w / 2, header_y + 25, font, 17, "middle", "#172033", "600"))
            if stage.get("milestone"):
                milestone_lines = stage_cells["milestones"][stage["id"]]
                milestone_y = header_y + 34 + 22 * len(label_lines)
                parts.append(_text(milestone_lines, f"stage-milestone-{xid(stage['id'])}", x + w / 2, milestone_y, font, 12, "middle", "#526078"))
                data_map.append({"mark": f"{stage['id']}.milestone", "element_id": f"{stage['id']}.milestone", "element_type": "stage_field", "svg_id": f"stage-milestone-{xid(stage['id'])}", "evidence": stage.get("milestone_evidence", stage["evidence"])})
            for field in ("objective", "methods", "outputs"):
                y = row_positions[field]
                h = route_rows[field]
                lines = stage_cells["wrapped"][(stage["id"], field)]
                missing = not stage.get(field)
                parts.append(f'<g id="stage-{field}-{xid(stage["id"])}" data-stage="{xid(stage["id"])}" data-field="{field}"><rect id="stage-cell-{field}-{xid(stage["id"])}" x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{"#FFF8F2" if missing else "#FFFFFF"}" stroke="#C9D4E2"/>')
                parts.append(_text(lines, f"stage-text-{field}-{xid(stage['id'])}", x + w / 2, y + 25, font, 15, "middle", "#8A5A44" if missing else "#172033"))
                parts.append("</g>")
                if not missing:
                    data_map.append({"mark": f"{stage['id']}.{field}", "element_id": f"{stage['id']}.{field}", "element_type": "stage_field", "svg_id": f"stage-{field}-{xid(stage['id'])}", "evidence": stage.get(f"{field}_evidence", stage["evidence"])})
            parts.append("</g>")
            stage_layout.append({"id": stage["id"], "x": x, "y": header_y, "w": w, "h": stage_cells["header_height"], "no": stage["no"]})
            data_map.append({"mark": stage["id"], "element_id": stage["id"], "element_type": "stage", "svg_id": f"stage-{xid(stage['id'])}", "evidence": stage["evidence"], "no": stage["no"]})
        drawn_dependencies = set()
        for target_index in range(1, len(graph["stages"])):
            source_id, target_id = graph["stages"][target_index - 1]["id"], graph["stages"][target_index]["id"]
            if source_id in graph["stages"][target_index].get("depends_on", []):
                continue
            sx = stage_cells["left"] + (target_index - 0.5) * stage_cells["column_width"]
            tx = stage_cells["left"] + (target_index + 0.5) * stage_cells["column_width"]
            points = _simplify([(sx, header_y), (sx, route_top + 18), (tx, route_top + 18), (tx, header_y)])
            path_id = f"stage-sequence-{xid(source_id)}-{xid(target_id)}"
            parts.append(f'<path id="{path_id}" data-from="{xid(source_id)}" data-to="{xid(target_id)}" d="{_path(points)}" fill="none" stroke="#526078" stroke-width="1.8" marker-end="url(#app-arrow-sequence)"/>')
            route_paths.append({"id": path_id, "from": source_id, "to": target_id, "points": points, "semantic": "source_order"})
        for target_index, stage in enumerate(graph["stages"]):
            for source_id in stage.get("depends_on", []):
                if source_id not in stage_ids:
                    continue
                source_index = stage_ids.index(source_id)
                if (source_id, stage["id"]) in drawn_dependencies:
                    continue
                drawn_dependencies.add((source_id, stage["id"]))
                sx = stage_cells["left"] + (source_index + 0.5) * stage_cells["column_width"]
                tx = stage_cells["left"] + (target_index + 0.5) * stage_cells["column_width"]
                if source_index < target_index:
                    points = _simplify([(sx, header_y), (sx, route_top + 18), (tx, route_top + 18), (tx, header_y)])
                    dash = ""
                else:
                    bottom = row_y + 28 + 12 * len(route_paths)
                    points = _simplify([(sx, row_y), (sx, bottom), (tx, bottom), (tx, row_y)])
                    dash = ' stroke-dasharray="7 4"'
                path_id = f"stage-dependency-{xid(source_id)}-{xid(stage['id'])}"
                parts.append(f'<path id="{path_id}" data-from="{xid(source_id)}" data-to="{xid(stage["id"])}" d="{_path(points)}" fill="none" stroke="#526078" stroke-width="1.8"{dash} marker-end="url(#app-arrow-sequence)"/>')
                route_paths.append({"id": path_id, "from": source_id, "to": stage["id"], "points": points})
                dependency_id = f"{stage['id']}.depends_on.{source_id}"
                data_map.append({"mark": dependency_id, "element_id": dependency_id, "element_type": "stage_dependency", "svg_id": path_id, "evidence": stage.get("dependency_evidence", {}).get(source_id)})
        parts.append("</g>")

    if route_paths:
        content_bottom = max([content_bottom] + [point[1] for route in route_paths for point in route["points"]])
    if content_bottom > legend_top + 0.5:
        overlap_message = "Scientific content overlaps or extends beyond the reserved legend/canvas area; revise or paginate before completion."
        if overlap_message not in warnings:
            warnings.append(overlap_message)

    # The legend is generated from the same flow registry as actual pipe geometry.
    parts.append('<g id="layer-legend">')
    legend_y = legend_top + 48
    parts.append(_text(["Encoding"], "legend-title", 60, legend_top + 20, font, 14, "start", "#526078", "600"))
    column_step = width / 2
    for index, kind in enumerate(legend_kinds):
        style = FLOW_STYLE[kind]
        dash = f' stroke-dasharray="{style["dash"]}"' if style["dash"] else ""
        x = 60 + (index % 2) * column_step
        y = legend_y + (index // 2) * 32
        parts.append(f'<g id="legend-flow-{kind}"><path id="legend-flow-line-{kind}" d="M {x:.2f} {y:.2f} H {x + 45:.2f}" fill="none" stroke="{style["color"]}" stroke-width="2.2"{dash} marker-end="url(#app-arrow-{kind})"/>{_text([style["label"]], "legend-flow-label-" + kind, x + 58, y + 5, font, 12, "start", "#34445C")}</g>')
    if legend_has_connection:
        index = len(legend_kinds)
        x = 60 + (index % 2) * column_step
        y = legend_y + (index // 2) * 32
        parts.append(f'<g id="legend-physical-connection"><path id="legend-physical-connection-line" d="M {x:.2f} {y:.2f} H {x + 45:.2f}" fill="none" stroke="#526078" stroke-width="2.2"/>{_text(["Physical connection: no arrow"], "legend-physical-connection-label", x + 58, y + 5, font, 12, "start", "#34445C")}</g>')
    if graph.get("stages"):
        index = len(legend_kinds) + int(legend_has_connection)
        x = 60 + (index % 2) * column_step
        y = legend_y + (index // 2) * 32
        parts.append(_text(["Solid: order; dashed: feedback"], "legend-route-dependency", x, y + 5, font, 12, "start", "#526078"))
    parts.append("</g>")
    parts.append("</svg>")

    svg = "\n".join(parts) + "\n"
    output = Path(out)
    output.mkdir(parents=True, exist_ok=True)
    (output / "figure.svg").write_text(svg, encoding="utf-8", newline="\n")
    graph["layout"] = list(part_boxes.values())
    info = {
        "width": width, "height": height, "layout": list(part_boxes.values()), "step_layout": list(step_boxes.values()), "stage_layout": stage_layout,
        "pipe_routes": pipe_routes, "route_paths": route_paths, "data_map": data_map, "warnings": warnings,
        "title_lines": title_lines, "title_height": title_height, "content_bottom": content_bottom, "legend_top": legend_top, "route_bounds": ({"left": stage_cells["left"], "right": stage_cells["right"], "top": route_top, "bottom": row_y} if graph.get("stages") else None),
        "renderer": "sourcebound_apparatus_orthogonal_swimlane_v1", "panels": {"apparatus": bool(graph.get("parts")), "procedure": bool(graph.get("steps")), "technical_route": bool(graph.get("stages"))},
    }
    return info, svg
