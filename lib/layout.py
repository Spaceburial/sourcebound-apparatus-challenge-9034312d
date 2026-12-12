#!/usr/bin/env python3
"""Deterministic node layout, explicit interfaces, and orthogonal obstacle-aware routing."""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from typing import Any

from .fonts import FontMetrics


def _rect_contains(rect: dict[str, float], x: float, y: float, padding: float = 0.0) -> bool:
    return rect["x"] + padding < x < rect["x"] + rect["w"] - padding and rect["y"] + padding < y < rect["y"] + rect["h"] - padding


def _orientation(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: tuple[float, float], b: tuple[float, float], point: tuple[float, float]) -> bool:
    return abs(_orientation(a, b, point)) < 1e-7 and min(a[0], b[0]) - 1e-7 <= point[0] <= max(a[0], b[0]) + 1e-7 and min(a[1], b[1]) - 1e-7 <= point[1] <= max(a[1], b[1]) + 1e-7


def segments_intersect(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> bool:
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    if o1 * o2 < 0 and o3 * o4 < 0:
        return True
    return (_on_segment(a, b, c) or _on_segment(a, b, d) or _on_segment(c, d, a) or _on_segment(c, d, b))


def segment_hits_rect(a: tuple[float, float], b: tuple[float, float], rect: dict[str, float], inflate: float = 0.0) -> bool:
    left, right = rect["x"] - inflate, rect["x"] + rect["w"] + inflate
    top, bottom = rect["y"] - inflate, rect["y"] + rect["h"] + inflate
    dx, dy = b[0] - a[0], b[1] - a[1]
    parameters = [0.0, 1.0]
    if abs(dx) > 1e-12:
        parameters.extend([(left - a[0]) / dx, (right - a[0]) / dx])
    if abs(dy) > 1e-12:
        parameters.extend([(top - a[1]) / dy, (bottom - a[1]) / dy])
    parameters = sorted({min(1.0, max(0.0, value)) for value in parameters if -1e-9 <= value <= 1 + 1e-9})
    def strictly_inside(point: tuple[float, float]) -> bool:
        return left + 1e-7 < point[0] < right - 1e-7 and top + 1e-7 < point[1] < bottom - 1e-7
    if strictly_inside(a) or strictly_inside(b):
        return True
    return any(strictly_inside((a[0] + (start + end) * dx / 2, a[1] + (start + end) * dy / 2)) for start, end in zip(parameters, parameters[1:]) if end - start > 1e-9)


def simplify_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    cleaned = []
    for point in points:
        p = (round(float(point[0]), 2), round(float(point[1]), 2))
        if not cleaned or p != cleaned[-1]:
            cleaned.append(p)
    if len(cleaned) < 3:
        return cleaned
    result = [cleaned[0]]
    for index in range(1, len(cleaned) - 1):
        a, b, c = result[-1], cleaned[index], cleaned[index + 1]
        if abs(_orientation(a, b, c)) > 1e-6:
            result.append(b)
    result.append(cleaned[-1])
    return result


def _node_size(node: dict[str, Any], metrics: FontMetrics, figure_type: str, max_width: float = 240) -> tuple[float, float, list[str], list[str], bool]:
    route = figure_type in {"route", "workflow"}
    width = float(node.get("size", {}).get("w", max_width if route else 210))
    base_height = float(node.get("size", {}).get("h", 86 if route else 104))
    label_lines, truncated_label = metrics.wrap(node.get("label", ""), width - 28, 23, 3)
    spec_lines = []
    truncated_spec = False
    for spec in node.get("specs", [])[:3]:
        lines, truncated = metrics.wrap(str(spec), width - 30, 16, 2)
        spec_lines.extend(lines)
        truncated_spec = truncated_spec or truncated
    needed = 28 + len(label_lines) * metrics.line_height(23) + len(spec_lines) * metrics.line_height(16) + (16 if spec_lines else 4)
    height = max(base_height, needed)
    return width, height, label_lines, spec_lines, truncated_label or truncated_spec


def _ranks(ir: dict[str, Any]) -> dict[str, int]:
    nodes = ir["nodes"]
    stage_order = {stage["id"]: int(stage.get("order", index)) for index, stage in enumerate(ir.get("stages", []))}
    ranks = {}
    for index, node in enumerate(nodes):
        if node.get("rank") is not None:
            ranks[node["id"]] = int(node["rank"])
        elif node.get("stage") in stage_order:
            ranks[node["id"]] = stage_order[node["stage"]]
        else:
            ranks[node["id"]] = 0
    outgoing = defaultdict(list)
    for edge in ir["edges"]:
        if edge.get("kind") in {"recycle", "loop"}:
            continue
        source, target = edge["from"].get("node"), edge["to"].get("node")
        if source in ranks and target in ranks and source != target:
            outgoing[source].append(target)
    for _ in range(max(1, len(nodes))):
        changed = False
        for source, targets in outgoing.items():
            for target in targets:
                candidate = ranks[source] + 1
                if candidate > ranks[target] and candidate < len(nodes):
                    ranks[target] = candidate
                    changed = True
        if not changed:
            break
    minimum = min(ranks.values(), default=0)
    return {key: value - minimum for key, value in ranks.items()}


def _steps_panel(ir: dict[str, Any], x: float, y: float, width: float, metrics: FontMetrics) -> dict[str, Any]:
    steps = ir.get("steps", [])
    if not steps:
        return {}
    columns = 2 if len(steps) > 4 else 1
    rows = math.ceil(len(steps) / columns)
    row_height = 38
    height = 58 + rows * row_height
    entries = []
    for index, step in enumerate(steps):
        column = index // rows if columns == 2 else 0
        row = index % rows if columns == 2 else index
        entries.append({
            "id": step["id"], "no": step["no"], "text": step["text"],
            "x": x + 20 + column * width / columns,
            "y": y + 48 + row * row_height,
            "max_width": width / columns - 48,
        })
    return {"x": x, "y": y, "w": width, "h": height, "columns": columns, "entries": entries}


def _layout_route(ir: dict[str, Any], metrics: FontMetrics) -> dict[str, Any]:
    canvas = ir["canvas"]
    margin = float(canvas.get("margin", 48))
    stages = sorted(ir.get("stages", []), key=lambda item: (item.get("order", 0), item["id"]))
    lanes = sorted(ir.get("lanes", []), key=lambda item: (item.get("order", 0), item["id"]))
    if not stages:
        stage_ids = []
        for node in ir["nodes"]:
            if node.get("stage") not in stage_ids:
                stage_ids.append(node.get("stage"))
        stages = [{"id": value or "stage", "label": str(value or "Workflow"), "order": index} for index, value in enumerate(stage_ids)]
        ir["stages"] = stages
    if not lanes:
        lane_ids = []
        for node in ir["nodes"]:
            if node.get("lane") not in lane_ids:
                lane_ids.append(node.get("lane"))
        lanes = [{"id": value or "main", "label": str(value or "Methods and outputs"), "order": index} for index, value in enumerate(lane_ids)]
        ir["lanes"] = lanes
    stage_ids = [stage["id"] for stage in stages]
    lane_ids = [lane["id"] for lane in lanes]
    cell_width = 292.0
    lane_label_width = 168.0
    left = margin + lane_label_width
    top = 154.0
    cells: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for node in ir["nodes"]:
        stage = node.get("stage") if node.get("stage") in stage_ids else stage_ids[0]
        lane = node.get("lane") if node.get("lane") in lane_ids else lane_ids[0]
        node["stage"], node["lane"] = stage, lane
        cells[(stage, lane)].append(node)
    lane_heights = {}
    for lane in lane_ids:
        maximum = max((len(cells[(stage, lane)]) for stage in stage_ids), default=1)
        lane_heights[lane] = max(154.0, maximum * 122.0 + 28.0)
    natural_width = left + len(stage_ids) * cell_width + margin
    steps_natural_height = 58 + math.ceil(len(ir.get("steps", [])) / (2 if len(ir.get("steps", [])) > 4 else 1)) * 38 if ir.get("steps") else 0
    natural_height = top + sum(lane_heights.values()) + 34 + steps_natural_height + 142 + margin
    width = max(float(canvas.get("width", 1600)), natural_width) if canvas.get("auto_expand", True) else float(canvas.get("width", 1600))
    height = max(float(canvas.get("height", 1000)), natural_height) if canvas.get("auto_expand", True) else float(canvas.get("height", 1000))
    if width < natural_width:
        cell_width = max(190, (width - left - margin) / max(1, len(stage_ids)))
    layout_nodes = {}
    lane_layout = {}
    y = top
    warnings = []
    for lane in lanes:
        lane_height = lane_heights[lane["id"]]
        lane_label_lines, lane_label_truncated = metrics.wrap(lane.get("label", "Lane"), lane_label_width - 32, 18, 3)
        lane_layout[lane["id"]] = {"x": margin, "y": y, "w": width - 2 * margin, "h": lane_height, "label_x": margin + 18, "label_y": y + 28, "label_lines": lane_label_lines}
        if lane_label_truncated:
            warnings.append({"code": "text_truncated", "element_id": lane["id"], "message": "lane label was truncated"})
        for stage in stages:
            group = sorted(cells[(stage["id"], lane["id"])], key=lambda item: (item.get("order", 0), item["id"]))
            cell_x = left + stage_ids.index(stage["id"]) * cell_width
            for index, node in enumerate(group):
                node_width, node_height, label_lines, spec_lines, truncated = _node_size(node, metrics, "route", cell_width - 34)
                node_width = min(node_width, cell_width - 28)
                x = cell_x + (cell_width - node_width) / 2
                node_y = y + 16 + index * 122
                if node_y + node_height > y + lane_height - 6:
                    warnings.append({"code": "lane_overflow", "element_id": node["id"], "message": "node exceeds swimlane cell; increase canvas or split the cell"})
                layout_nodes[node["id"]] = {
                    "x": x, "y": node_y, "w": node_width, "h": node_height,
                    "cx": x + node_width / 2, "cy": node_y + node_height / 2,
                    "label_lines": label_lines, "spec_lines": spec_lines, "truncated": truncated,
                }
                if x < 0 or node_y < 0 or x + node_width > width or node_y + node_height > height:
                    warnings.append({"code": "canvas_overflow", "element_id": node["id"], "message": "route node exceeds fixed canvas"})
                if truncated:
                    warnings.append({"code": "text_truncated", "element_id": node["id"], "message": "label or specification was truncated"})
        y += lane_height
    stage_layout = []
    for index, stage in enumerate(stages):
        stage_layout.append({"id": stage["id"], "label": stage["label"], "x": left + index * cell_width, "y": 92, "w": cell_width, "h": 56, "milestone": stage.get("milestone", "")})
    steps_y = top + sum(lane_heights.values()) + 28
    steps = _steps_panel(ir, margin, steps_y, width - 2 * margin, metrics)
    legend_y = steps_y + (steps.get("h", 0) if steps else 0) + 18
    return {
        "width": width, "height": height, "margin": margin, "nodes": layout_nodes,
        "stages": stage_layout, "lanes": lane_layout, "zones": {}, "steps_panel": steps,
        "legend": {"x": margin, "y": legend_y, "w": width - 2 * margin, "h": 104},
        "warnings": warnings, "main_bottom": steps_y - 28,
    }


def _layout_layered(ir: dict[str, Any], metrics: FontMetrics) -> dict[str, Any]:
    canvas = ir["canvas"]
    margin = float(canvas.get("margin", 48))
    ranks = _ranks(ir)
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for node in ir["nodes"]:
        groups[ranks[node["id"]]].append(node)
    ncolumns = max(1, len(groups))
    column_width = 284.0
    row_height = 176.0
    top = 154.0
    max_rows = max((len(group) for group in groups.values()), default=1)
    steps_natural_height = 58 + math.ceil(len(ir.get("steps", [])) / (2 if len(ir.get("steps", [])) > 4 else 1)) * 38 if ir.get("steps") else 0
    natural_width = margin * 2 + ncolumns * column_width
    natural_height = top + max_rows * row_height + 36 + steps_natural_height + 142 + margin
    width = max(float(canvas.get("width", 1600)), natural_width) if canvas.get("auto_expand", True) else float(canvas.get("width", 1600))
    height = max(float(canvas.get("height", 1000)), natural_height) if canvas.get("auto_expand", True) else float(canvas.get("height", 1000))
    if width < natural_width:
        column_width = max(180, (width - 2 * margin) / ncolumns)
    if height < natural_height:
        row_height = max(118, (height - top - 220 - steps_natural_height) / max_rows)
    layout_nodes = {}
    warnings = []
    for rank, group in groups.items():
        ordered = sorted(group, key=lambda item: (str(item.get("lane", "")), item.get("order", 0), item["id"]))
        group_height = len(ordered) * row_height
        available_height = max_rows * row_height
        y_start = top + max(0, (available_height - group_height) / 2)
        x_center = margin + rank * column_width + column_width / 2
        for row, node in enumerate(ordered):
            node_width, node_height, label_lines, spec_lines, truncated = _node_size(node, metrics, ir["figure_type"], min(230, column_width - 40))
            if node.get("position"):
                position = node["position"]
                x = float(position.get("x", x_center - node_width / 2))
                y = float(position.get("y", y_start + row * row_height))
            else:
                x = x_center - node_width / 2
                y = y_start + row * row_height + (row_height - node_height) / 2
            if x < 0 or y < 0 or x + node_width > width or y + node_height > height:
                warnings.append({"code": "canvas_overflow", "element_id": node["id"], "message": "node exceeds canvas"})
            layout_nodes[node["id"]] = {
                "x": x, "y": y, "w": node_width, "h": node_height,
                "cx": x + node_width / 2, "cy": y + node_height / 2,
                "label_lines": label_lines, "spec_lines": spec_lines, "truncated": truncated,
            }
            if truncated:
                warnings.append({"code": "text_truncated", "element_id": node["id"], "message": "label or specification was truncated"})
    zone_layout = {}
    for zone in ir.get("zones", []):
        node_ids = zone.get("node_ids", zone.get("part_ids", []))
        boxes = [layout_nodes[node_id] for node_id in node_ids if node_id in layout_nodes]
        if zone.get("bounds"):
            bounds = zone["bounds"]
            box = {"x": float(bounds["x"]), "y": float(bounds["y"]), "w": float(bounds["w"]), "h": float(bounds["h"])}
        elif boxes:
            x1 = min(box["x"] for box in boxes) - 18
            y1 = min(box["y"] for box in boxes) - 38
            x2 = max(box["x"] + box["w"] for box in boxes) + 18
            y2 = max(box["y"] + box["h"] for box in boxes) + 18
            box = {"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1}
        else:
            continue
        box.update({"label": zone["label"], "id": zone["id"]})
        zone_layout[zone["id"]] = box
    main_bottom = top + max_rows * row_height + 24
    steps = _steps_panel(ir, margin, main_bottom, width - 2 * margin, metrics)
    legend_y = main_bottom + (steps.get("h", 0) if steps else 0) + 18
    return {
        "width": width, "height": height, "margin": margin, "nodes": layout_nodes,
        "stages": [], "lanes": {}, "zones": zone_layout, "steps_panel": steps,
        "legend": {"x": margin, "y": legend_y, "w": width - 2 * margin, "h": 104},
        "warnings": warnings, "main_bottom": main_bottom,
    }


def _port_position(box: dict[str, Any], port: dict[str, Any]) -> dict[str, Any]:
    side = port.get("side", "right")
    offset = float(port.get("offset", 0.5))
    if side == "right":
        x, y = box["x"] + box["w"], box["y"] + offset * box["h"]
    elif side == "left":
        x, y = box["x"], box["y"] + offset * box["h"]
    elif side == "top":
        x, y = box["x"] + offset * box["w"], box["y"]
    else:
        x, y = box["x"] + offset * box["w"], box["y"] + box["h"]
    return {"id": port["id"], "x": round(x, 2), "y": round(y, 2), "side": side, "offset": offset}


def _normal(side: str) -> tuple[int, int]:
    return {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}[side]


def _auto_port(box: dict[str, Any], other: dict[str, Any], is_source: bool) -> dict[str, Any]:
    dx, dy = other["cx"] - box["cx"], other["cy"] - box["cy"]
    if abs(dx) >= abs(dy):
        side = "right" if dx > 0 else "left"
    else:
        side = "bottom" if dy > 0 else "top"
    return {"id": "auto", "side": side, "offset": 0.5}


def _stub(port: dict[str, Any], length: float) -> tuple[float, float]:
    dx, dy = _normal(port["side"])
    return port["x"] + dx * length, port["y"] + dy * length


def _astar(start: tuple[float, float], end: tuple[float, float], start_port: dict[str, Any], end_port: dict[str, Any], width: float, height: float, obstacles: list[dict[str, Any]]) -> list[tuple[float, float]] | None:
    base_x = list(range(0, int(width) + 1, 20)) + [int(width)]
    base_y = list(range(0, int(height) + 1, 20)) + [int(height)]
    xs = sorted(set([float(x) for x in base_x] + [start[0], end[0]]))
    ys = sorted(set([float(y) for y in base_y] + [start[1], end[1]]))
    xi = {value: index for index, value in enumerate(xs)}
    yi = {value: index for index, value in enumerate(ys)}
    sx, sy, ex, ey = xi[start[0]], yi[start[1]], xi[end[0]], yi[end[1]]

    def point_ok(ix: int, iy: int) -> bool:
        x, y = xs[ix], ys[iy]
        if x < 4 or x > width - 4 or y < 4 or y > height - 4:
            return False
        return not any(_rect_contains(rect, x, y) for rect in obstacles)

    def edge_ok(a: tuple[int, int], b: tuple[int, int]) -> bool:
        pa, pb = (xs[a[0]], ys[a[1]]), (xs[b[0]], ys[b[1]])
        return not any(segment_hits_rect(pa, pb, rect) for rect in obstacles)

    start_state = (sx, sy, "start")
    distances = {start_state: 0.0}
    previous: dict[tuple[int, int, str], tuple[int, int, str]] = {}
    heap = [(0.0, 0, 0.0, sx, sy, "start")]
    counter = 0
    iterations = 0
    goal = None
    while heap and iterations < 80000:
        _, _, cost, ix, iy, last_direction = heapq.heappop(heap)
        iterations += 1
        state = (ix, iy, last_direction)
        if cost > distances.get(state, float("inf")) + 1e-6:
            continue
        if ix == ex and iy == ey:
            goal = state
            break
        for direction, dx, dy in (("R", 1, 0), ("L", -1, 0), ("D", 0, 1), ("U", 0, -1)):
            nx, ny = ix + dx, iy + dy
            if not (0 <= nx < len(xs) and 0 <= ny < len(ys)):
                continue
            if not point_ok(nx, ny) or not edge_ok((ix, iy), (nx, ny)):
                continue
            length = abs(xs[nx] - xs[ix]) + abs(ys[ny] - ys[iy])
            bend = 13.0 if last_direction not in {"start", direction} else 0.0
            new_cost = cost + length + bend
            new_state = (nx, ny, direction)
            if new_cost + 1e-6 < distances.get(new_state, float("inf")):
                distances[new_state] = new_cost
                previous[new_state] = state
                counter += 1
                heuristic = abs(xs[nx] - end[0]) + abs(ys[ny] - end[1])
                heapq.heappush(heap, (new_cost + heuristic, counter, new_cost, nx, ny, direction))
    if goal is None:
        return None
    states = [goal]
    while states[-1] != start_state:
        states.append(previous[states[-1]])
    states.reverse()
    return [(xs[ix], ys[iy]) for ix, iy, _ in states]


def _route_one(edge: dict[str, Any], source_port: dict[str, Any], target_port: dict[str, Any], width: float, height: float, obstacles: list[dict[str, Any]], bus_y: float | None = None) -> tuple[list[tuple[float, float]], str]:
    start = (source_port["x"], source_port["y"])
    end = (target_port["x"], target_port["y"])
    if bus_y is not None:
        a = _stub(source_port, 24)
        b = _stub(target_port, 24)
        points = [start, a, (a[0], bus_y), (b[0], bus_y), b, end]
        if not any(segment_hits_rect(points[i], points[i + 1], rect) for rect in obstacles for i in range(len(points) - 1)):
            return simplify_points(points), "dedicated_bus"
    for stub_length in (24.0, 40.0, 60.0):
        a, b = _stub(source_port, stub_length), _stub(target_port, stub_length)
        if any(_rect_contains(rect, *a) or _rect_contains(rect, *b) for rect in obstacles):
            continue
        if any(segment_hits_rect(start, a, rect) or segment_hits_rect(end, b, rect) for rect in obstacles):
            continue
        path = _astar(a, b, source_port, target_port, width, height, obstacles)
        if path:
            return simplify_points([start] + path + [end]), "orthogonal_astar"
    mid_x = (start[0] + end[0]) / 2
    fallback = simplify_points([start, (mid_x, start[1]), (mid_x, end[1]), end])
    return fallback, "fallback_collision_check_required"


def _label_position(points: list[tuple[float, float]]) -> dict[str, Any]:
    if len(points) < 2:
        return {"x": points[0][0] if points else 0, "y": points[0][1] if points else 0, "anchor": "middle"}
    segments = []
    for index, (a, b) in enumerate(zip(points, points[1:])):
        length = abs(b[0] - a[0]) + abs(b[1] - a[1])
        segments.append((length, index, a, b))
    length, index, a, b = max(segments, key=lambda item: item[0])
    x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    if a[0] == b[0]:
        x += 10
        anchor = "start"
    else:
        y -= 10
        anchor = "middle"
    return {"x": round(x, 2), "y": round(y, 2), "anchor": anchor, "segment": index}


def _place_edge_label(label: str, points: list[tuple[float, float]], metrics: FontMetrics, nodes: dict[str, Any], occupied: list[dict[str, Any]], width: float, height: float, source_port: dict[str, Any] | None = None, target_port: dict[str, Any] | None = None, connectors: list[tuple[tuple[float, float], tuple[float, float]]] | None = None) -> tuple[dict[str, Any], list[str], dict[str, Any], bool]:
    if not label:
        return {"x": 0, "y": 0, "anchor": "middle"}, [], {"x": 0, "y": 0, "w": 0, "h": 0}, True
    dx, dy = abs(points[0][0] - points[-1][0]), abs(points[0][1] - points[-1][1]) if len(points) > 1 else 0
    facing_sides = {source_port.get("side"), target_port.get("side")} if source_port and target_port else set()
    if facing_sides == {"left", "right"}:
        endpoint_gap = dx
    elif facing_sides == {"top", "bottom"}:
        endpoint_gap = dy
    else:
        endpoint_gap = max(dx, dy)
    max_label_width = max(52, min(230, endpoint_gap - 10))
    font_size = 14
    wrapped, truncated = metrics.wrap(label, max_label_width, font_size, 3)
    text_width = max((metrics.width(line, font_size) for line in wrapped), default=0)
    rect_w, rect_h = text_width + 12, len(wrapped) * 18 + 6
    segments = []
    for index, (a, b) in enumerate(zip(points, points[1:])):
        length = abs(b[0] - a[0]) + abs(b[1] - a[1])
        if length > 0.01:
            segments.append((index, a, b, length))
    segments.sort(key=lambda item: -item[3])
    candidates = []
    for segment_rank, (index, a, b, length) in enumerate(segments):
        for fraction in (0.5, 0.35, 0.65):
            x = a[0] + (b[0] - a[0]) * fraction
            y = a[1] + (b[1] - a[1]) * fraction
            if abs(a[1] - b[1]) < 0.01:
                for offset in (8.0, 38.0, 68.0, -8.0, -38.0, -68.0):
                    if offset > 0:
                        rect_x, rect_y = x - rect_w / 2, y + offset
                    else:
                        rect_x, rect_y = x - rect_w / 2, y + offset - rect_h
                    candidates.append((segment_rank * 40 + abs(offset) + abs(fraction - 0.5) * 30, rect_x, rect_y))
            else:
                for offset in (8.0, 38.0, 68.0, -8.0, -38.0, -68.0):
                    if offset > 0:
                        rect_x, rect_y = x + offset, y - rect_h / 2
                    else:
                        rect_x, rect_y = x + offset - rect_w, y - rect_h / 2
                    candidates.append((segment_rank * 40 + abs(offset) + abs(fraction - 0.5) * 30, rect_x, rect_y))
    if facing_sides == {"left", "right"} and dx > 0:
        center_x = (points[0][0] + points[-1][0]) / 2
        for segment_y in {points[0][1], points[-1][1]}:
            for offset in (8.0, -8.0, 38.0, -38.0, 68.0, -68.0):
                rect_x = center_x - rect_w / 2
                rect_y = segment_y + offset if offset > 0 else segment_y + offset - rect_h
                candidates.append((abs(offset), rect_x, rect_y))
    elif facing_sides == {"top", "bottom"} and dy > 0:
        center_y = (points[0][1] + points[-1][1]) / 2
        for segment_x in {points[0][0], points[-1][0]}:
            for offset in (8.0, -8.0, 38.0, -38.0, 68.0, -68.0):
                rect_x = segment_x + offset if offset > 0 else segment_x + offset - rect_w
                rect_y = center_y - rect_h / 2
                candidates.append((abs(offset), rect_x, rect_y))
    best = None
    best_score = float("inf")
    for cost, rect_x, rect_y in candidates:
        box = {"x": rect_x, "y": rect_y, "w": rect_w, "h": rect_h}
        outside = rect_x < 6 or rect_y < 84 or rect_x + rect_w > width - 6 or rect_y + rect_h > height - 6
        node_hits = sum(1 for node in nodes.values() if _boxes_overlap(box, node, 2))
        label_hits = sum(1 for other in occupied if _boxes_overlap(box, other, 3))
        line_hits = sum(1 for a, b in (connectors or []) if segment_hits_rect(a, b, box))
        penalty = (100000 if outside else 0) + node_hits * 10000 + label_hits * 5000 + line_hits * 500
        score = cost + penalty
        if score < best_score:
            best_score = score
            best = box
    clean = best_score < 10000
    position = {"x": best["x"] + best["w"] / 2, "y": best["y"] + 17, "anchor": "middle", "font_size": font_size}
    return position, wrapped, best, clean


def _boxes_overlap(a: dict[str, Any], b: dict[str, Any], gap: float = 0.0) -> bool:
    return not (a["x"] + a["w"] + gap <= b["x"] or b["x"] + b["w"] + gap <= a["x"] or a["y"] + a["h"] + gap <= b["y"] or b["y"] + b["h"] + gap <= a["y"])


def compute_layout(ir: dict[str, Any], metrics: FontMetrics) -> dict[str, Any]:
    if ir["figure_type"] in {"route", "workflow"} or ir.get("stages") or ir.get("lanes"):
        layout = _layout_route(ir, metrics)
    else:
        layout = _layout_layered(ir, metrics)
    node_by_id = {node["id"]: node for node in ir["nodes"]}
    for node_id, box in layout["nodes"].items():
        box["interfaces"] = {}
        for port in node_by_id[node_id].get("interfaces", []):
            box["interfaces"][port["id"]] = _port_position(box, port)
    obstacles = [{key: box[key] for key in ("x", "y", "w", "h")} for box in layout["nodes"].values()]
    layout["edges"] = {}
    occupied_labels: list[dict[str, Any]] = []
    recycle_count = 0
    for edge in ir["edges"]:
        source_id, target_id = edge["from"].get("node"), edge["to"].get("node")
        if source_id not in layout["nodes"] or target_id not in layout["nodes"]:
            layout["warnings"].append({"code": "unroutable_endpoint", "element_id": edge["id"], "message": "edge endpoint missing from layout"})
            continue
        source_box, target_box = layout["nodes"][source_id], layout["nodes"][target_id]
        source_node, target_node = node_by_id[source_id], node_by_id[target_id]
        source_port_id = edge["from"].get("interface")
        target_port_id = edge["to"].get("interface")
        if source_port_id and source_port_id in source_box["interfaces"]:
            source_port = source_box["interfaces"][source_port_id]
        else:
            source_port = _port_position(source_box, _auto_port(source_box, target_box, True))
            source_port["id"] = f"auto_{edge['id']}_from"
            source_box["interfaces"][source_port["id"]] = source_port
            layout["warnings"].append({"code": "layout_interface_generated", "element_id": edge["id"], "message": f"layout-only source interface {source_id}:{source_port['id']} generated; not a source claim"})
        if target_port_id and target_port_id in target_box["interfaces"]:
            target_port = target_box["interfaces"][target_port_id]
        else:
            target_port = _port_position(target_box, _auto_port(target_box, source_box, False))
            target_port["id"] = f"auto_{edge['id']}_to"
            target_box["interfaces"][target_port["id"]] = target_port
            layout["warnings"].append({"code": "layout_interface_generated", "element_id": edge["id"], "message": f"layout-only target interface {target_id}:{target_port['id']} generated; not a source claim"})
        bus_y = None
        if edge.get("kind") in {"recycle", "loop"} or edge.get("route") in {"top", "bottom"}:
            if edge.get("route") == "top":
                bus_y = max(86, min(source_box["y"], target_box["y"]) - 28)
            else:
                bus_y = layout["main_bottom"] - 12 + recycle_count * 22
                recycle_count += 1
        points, method = _route_one(edge, source_port, target_port, layout["width"], layout["height"], obstacles, bus_y)
        label = str(edge.get("label", edge.get("medium", "")))
        if edge.get("conditions"):
            label = (label + " · " if label else "") + str(edge["conditions"])
        if edge.get("condition"):
            label = (label + " · " if label else "") + str(edge["condition"])
        layout["edges"][edge["id"]] = {
            "points": points, "method": method, "label": label,
            "source_port": source_port, "target_port": target_port,
        }
        if method.startswith("fallback"):
            layout["warnings"].append({"code": "routing_fallback", "element_id": edge["id"], "message": "A* could not find a clear orthogonal path; collision check is not certified"})
    label_obstacles = dict(layout["nodes"])
    if layout.get("steps_panel"):
        label_obstacles["__procedure_panel"] = layout["steps_panel"]
    if layout.get("legend"):
        label_obstacles["__legend_panel"] = layout["legend"]
    for stage_box in layout.get("stages", []):
        label_obstacles[f"__stage_{stage_box['id']}"] = stage_box
    connector_segments = [(a, b) for edge_box in layout["edges"].values() for a, b in zip(edge_box["points"], edge_box["points"][1:])]
    for edge in ir["edges"]:
        edge_box = layout["edges"].get(edge["id"])
        if not edge_box:
            continue
        label_position, label_lines, label_box, label_clean = _place_edge_label(edge_box["label"], edge_box["points"], metrics, label_obstacles, occupied_labels, layout["width"], layout["height"], edge_box["source_port"], edge_box["target_port"], connector_segments)
        if edge_box["label"]:
            occupied_labels.append(label_box)
        if not label_clean:
            layout["warnings"].append({"code": "label_overlap", "element_id": edge["id"], "message": "no collision-free label position found; inspect edge label"})
        edge_box.update({"label_position": label_position, "label_lines": label_lines, "label_box": label_box})
    layout["obstacles"] = obstacles
    return layout


def export_parts(ir: dict[str, Any], layout: dict[str, Any]) -> list[dict[str, Any]]:
    parts = []
    for node in ir["nodes"]:
        box = layout["nodes"].get(node["id"], {})
        parts.append({
            "id": node["id"], "name": node["label"], "type": node["type"],
            "bounds": {key: box.get(key) for key in ("x", "y", "w", "h")},
            "interface": list(box.get("interfaces", {}).values()),
            "certainty": node.get("certainty", "explicit"),
            "standalone": bool(node.get("standalone", False)),
            "sources": node.get("sources", node.get("source", [])),
        })
    return parts
