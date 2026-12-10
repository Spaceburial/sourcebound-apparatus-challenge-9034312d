"""Independent structural, evidence, layout, and export verification."""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .encoding import ENTITY_ENCODING, RELATION_ENCODING, build_legend_encoding, interpolate
from .evidence import label_supported, normalize_text


def _orthogonal_box_cross(first: tuple[float, float], second: tuple[float, float], box: dict[str, float], margin: float = 3.0) -> bool:
    x1, y1 = first
    x2, y2 = second
    left, right = box['x'] - margin, box['x'] + box['w'] + margin
    top, bottom = box['y'] - margin, box['y'] + box['h'] + margin
    if abs(y1 - y2) < 0.02:
        return top <= y1 <= bottom and max(left, min(x1, x2)) < min(right, max(x1, x2))
    if abs(x1 - x2) < 0.02:
        return left <= x1 <= right and max(top, min(y1, y2)) < min(bottom, max(y1, y2))
    return False


def _distance_to_box(point: tuple[float, float], box: dict[str, float]) -> float:
    x, y = point
    dx = max(box['x'] - x, 0.0, x - box['x'] - box['w'])
    dy = max(box['y'] - y, 0.0, y - box['y'] - box['h'])
    return math.hypot(dx, dy)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _run(command: list[str], timeout: int = 45) -> tuple[int, str]:
    try:
        proc = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
        return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, f"{type(exc).__name__}: {exc}"


def verify_svg(out: str | Path, graph: dict[str, Any], render_info: dict[str, Any], fonts: Any) -> list[dict[str, Any]]:
    output = Path(out)
    path = output / "figure.svg"
    checks: list[dict[str, Any]] = []
    if not path.is_file():
        return [{"check": "editable SVG exists", "result": "fail", "detail": "figure.svg missing"}]
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        return [{"check": "editable SVG XML parses", "result": "fail", "detail": str(exc)}]
    elements = list(root.iter())
    texts = [element for element in elements if _local(element.tag) == "text"]
    groups = {element.attrib.get("id") for element in elements if _local(element.tag) == "g"}
    id_values = [element.attrib.get("id") for element in elements if element.attrib.get("id")]
    ids = set(id_values)
    duplicate_ids = sorted({value for value in id_values if id_values.count(value) > 1})
    checks.append({"check": "SVG element ids are unique", "result": "pass" if not duplicate_ids else "fail", "duplicates": duplicate_ids})
    expected_layers = {"layer-data-marks", "layer-axes", "layer-legend"} if graph.get("kind") == "chart" else {"layer-edges", "layer-nodes", "layer-labels"}
    if graph.get("kind") != "edit" and graph.get("annotations"):
        expected_layers.add("layer-annotations")
    if graph.get("kind") != "edit":
        checks.append({"check": "SVG required editable layers", "result": "pass" if expected_layers <= groups else "fail", "missing": sorted(expected_layers - groups)})
    expected_text = len(graph.get("nodes", [])) + len(graph.get("edges", [])) + len(graph.get("series", [])) + len(graph.get("annotations", []))
    checks.extend([
        {"check": "editable SVG XML parses", "result": "pass"},
        {"check": "scientific labels remain SVG text not paths", "result": "pass" if len(texts) >= expected_text else "fail", "text_elements": len(texts), "minimum_expected": expected_text},
    ])
    if graph.get("kind") != "edit":
        missing_nodes = [f"node-{node['id']}" for node in graph.get("nodes", []) if f"node-{node['id']}" not in ids]
        missing_edges = [f"edge-{edge['id']}" for edge in graph.get("edges", []) if f"edge-{edge['id']}" not in ids]
        # Renderer sanitizes XML IDs; check sanitized equivalents as a fallback.
        if missing_nodes or missing_edges:
            from .svg import xid
            missing_nodes = [f"node-{node['id']}" for node in graph.get("nodes", []) if f"node-{xid(node['id'])}" not in ids]
            missing_edges = [f"edge-{edge['id']}" for edge in graph.get("edges", []) if f"edge-{xid(edge['id'])}" not in ids]
        checks.append({"check": "every retained entity and relation has an SVG id", "result": "pass" if not missing_nodes and not missing_edges else "fail", "missing_entities": missing_nodes, "missing_edges": missing_edges})
        endpoint_errors = [edge["id"] for edge in graph.get("edges", []) if edge["src"] not in {node["id"] for node in graph.get("nodes", [])} or edge["dst"] not in {node["id"] for node in graph.get("nodes", [])} or edge["kind"] not in {"activate", "inhibit", "bind", "modify", "transport", "contain", "sequence"}]
        checks.append({"check": "relation endpoint closure and allowed semantics", "result": "pass" if not endpoint_errors else "fail", "closure": 1.0 if not endpoint_errors else 0.0, "errors": endpoint_errors})
        semantic_errors = []
        legend_errors = []
        from .svg import xid
        for edge in graph.get("edges", []):
            group = next((element for element in elements if element.attrib.get("id") == f"relation-{xid(edge['id'])}"), None)
            path = next((element for element in group.iter() if _local(element.tag) == "path"), None) if group is not None else None
            expected = RELATION_ENCODING[edge["kind"]]
            if path is None or group is None or group.attrib.get("data-kind") != edge["kind"]:
                semantic_errors.append(edge["id"])
                continue
            for marker_name, attribute in (("marker_start", "marker-start"), ("marker_end", "marker-end")):
                wanted = f'url(#{expected[marker_name]})' if expected.get(marker_name) else None
                if path.attrib.get(attribute) != wanted:
                    semantic_errors.append(edge["id"])
            if path.attrib.get("stroke-dasharray") != expected.get("dash") or path.attrib.get("data-geometry") != expected.get("geometry"):
                semantic_errors.append(edge["id"])
            legend_path = next((element for element in elements if element.attrib.get("id") == f"legend-edge-{edge['kind']}"), None)
            if legend_path is None:
                legend_errors.append(edge["kind"])
                continue
            for attribute in ("marker-start", "marker-end", "stroke-dasharray", "data-geometry"):
                if legend_path.attrib.get(attribute) != path.attrib.get(attribute) and not (attribute == "stroke-width" and edge.get("data_values")):
                    legend_errors.append(edge["kind"])
            try:
                if not any(encoding.get("target") == "edge" and encoding.get("channel") == "stroke_width" for encoding in graph.get("encodings", [])) and not math.isclose(float(legend_path.attrib.get("stroke-width", "nan")), float(path.attrib.get("stroke-width", "nan")), abs_tol=0.001):
                    legend_errors.append(edge["kind"])
            except (TypeError, ValueError):
                legend_errors.append(edge["kind"])
        checks.append({"check": "edge visual semantics match relation kinds", "result": "pass" if not semantic_errors else "fail", "errors": sorted(set(semantic_errors))})
        checks.append({"check": "relationship legend exactly matches edge endpoints dash and geometry", "result": "pass" if not legend_errors else "fail", "errors": sorted(set(legend_errors))})

    if graph.get("kind") == "pathway":
        from .svg import xid
        by_id = {element.attrib.get("id"): element for element in elements if element.attrib.get("id")}
        layout_by_id = {item["id"]: item for item in render_info.get("layout", [])}
        shape_errors, typography_errors, entity_legend_errors = [], [], []
        expected_tags = {"hexagon": "polygon", "octagon": "polygon", "diamond": "polygon", "ellipse": "ellipse", "rounded_rect": "rect", "dashed_rect": "rect"}
        for node in graph.get("nodes", []):
            kind = str(node.get("type") or "entity").casefold()
            expected = ENTITY_ENCODING.get(kind, ENTITY_ENCODING["entity"])
            group = by_id.get("node-" + xid(node["id"]))
            shape = by_id.get("shape-" + xid(node["id"]))
            label = by_id.get("label-" + xid(node["id"]))
            if group is None or shape is None or group.attrib.get("data-shape") != expected["shape"] or _local(shape.tag) != expected_tags[expected["shape"]]:
                shape_errors.append(node["id"])
            if label is None or label.attrib.get("font-style") != expected["font_style"]:
                typography_errors.append(node["id"])
            legend_group = by_id.get("legend-entity-" + xid(kind))
            legend_label = by_id.get("legend-entity-label-" + xid(kind))
            if legend_group is None or legend_group.attrib.get("data-shape") != expected["shape"] or legend_label is None or legend_label.attrib.get("font-style") != expected["font_style"]:
                entity_legend_errors.append(kind)
        checks.append({"check": "biological entity types have distinct non-color shapes", "result": "pass" if not shape_errors else "fail", "errors": shape_errors})
        checks.append({"check": "gene italics and non-gene typography follow entity registry", "result": "pass" if not typography_errors else "fail", "errors": typography_errors})
        checks.append({"check": "entity legend shapes and typography match nodes", "result": "pass" if not entity_legend_errors else "fail", "errors": sorted(set(entity_legend_errors))})

        zone_errors, transmembrane_errors, terminus_errors = [], [], []
        zone_bounds = render_info.get("zone_bounds") or {}
        for node in graph.get("nodes", []):
            layout = layout_by_id.get(node["id"])
            if not layout:
                zone_errors.append(node["id"])
                continue
            if node.get("zone"):
                bounds = zone_bounds.get(layout.get("zone_key"))
                if not bounds:
                    zone_errors.append(node["id"])
                else:
                    zx, zy, zw, zh = bounds
                    if layout["x"] < zx - 0.5 or layout["y"] < zy - 0.5 or layout["x"] + layout["w"] > zx + zw + 0.5 or layout["y"] + layout["h"] > zy + zh + 0.5:
                        zone_errors.append(node["id"])
            group = by_id.get("node-" + xid(node["id"]))
            if node.get("transmembrane"):
                leaflets = layout.get("transmembrane_leaflets")
                if not leaflets or len(leaflets) != 2 or not (layout["y"] < leaflets[0] < leaflets[1] < layout["y"] + layout["h"]) or group is None or group.attrib.get("data-transmembrane") != "true":
                    transmembrane_errors.append(node["id"])
            for terminus in ("N", "C"):
                expected_id = "terminus-" + terminus + "-" + xid(node["id"])
                element = by_id.get(expected_id)
                zone_name = node.get("termini", {}).get(terminus)
                present = element is not None
                if present != bool(zone_name):
                    terminus_errors.append(node["id"] + ":" + terminus)
                    continue
                if not present:
                    continue
                record = next((item for item in render_info.get("termini", []) if item.get("node_id") == node["id"] and item.get("terminus") == terminus), None)
                matching_zones = [zone for zone in graph.get("zones", []) if normalize_text(zone.get("label")) == normalize_text(zone_name)]
                leaflets = layout.get("transmembrane_leaflets")
                if record is None or len(matching_zones) != 1 or not leaflets or element.attrib.get("data-terminus-zone") != str(zone_name):
                    terminus_errors.append(node["id"] + ":" + terminus)
                    continue
                bounds = zone_bounds.get(matching_zones[0]["id"])
                if not bounds:
                    terminus_errors.append(node["id"] + ":" + terminus)
                    continue
                center = bounds[1] + bounds[3] / 2
                expected_side = "outer" if center < leaflets[0] - 1 else "inner" if center > leaflets[1] + 1 else "membrane"
                expected_y = layout["y"] + 16 if expected_side == "outer" else layout["y"] + layout["h"] - 7 if expected_side == "inner" else layout["cy"] + 20
                try:
                    geometry_ok = abs(float(element.attrib["x"]) - float(record["x"])) <= 0.02 and abs(float(element.attrib["y"]) - float(record["y"])) <= 0.02 and abs(float(element.attrib["y"]) - expected_y) <= 0.02
                except (KeyError, TypeError, ValueError):
                    geometry_ok = False
                if not geometry_ok or element.attrib.get("data-side") != expected_side or record.get("side") != expected_side:
                    terminus_errors.append(node["id"] + ":" + terminus)
        zone_order = []
        for key in ("0", "1", "2", "3"):
            if key in zone_bounds:
                zone_order.append((key, zone_bounds[key][1]))
        if any(zone_order[index][1] >= zone_order[index + 1][1] for index in range(len(zone_order) - 1)):
            zone_errors.append("zone_order")
        checks.append({"check": "assigned entities lie inside actual compartment bands in pathway order", "result": "pass" if not zone_errors else "fail", "errors": sorted(set(zone_errors))})
        checks.append({"check": "transmembrane entities span both membrane leaflets", "result": "pass" if not transmembrane_errors else "fail", "errors": transmembrane_errors})
        checks.append({"check": "only source-supported N/C terminus orientation is rendered", "result": "pass" if not terminus_errors else "fail", "errors": terminus_errors})

        registry = build_legend_encoding(graph)
        data_errors, legend_data_errors = [], []
        for mapping in registry.get("element_mappings", []):
            if mapping.get("status") != "mapped":
                data_errors.append(mapping.get("element_id"))
                continue
            target, element_id, mapped = mapping["target"], mapping["element_id"], mapping["mapped"]
            if target == "node":
                encoding = next(item for item in graph.get("encodings", []) if item["id"] == mapping["encoding_id"])
                layout = layout_by_id.get(element_id, {})
                shape = by_id.get("shape-" + xid(element_id))
                if encoding["channel"] == "fill" and (shape is None or str(shape.attrib.get("fill", "")).upper() != str(mapped).upper()):
                    data_errors.append(element_id)
                if encoding["channel"] == "scale" and (layout.get("data_scale") is None or not math.isclose(float(layout["data_scale"]), float(mapped), abs_tol=0.0001)):
                    data_errors.append(element_id)
            else:
                route = next((item for item in render_info.get("edge_routes", []) if item["id"] == element_id), {})
                path = by_id.get("edge-" + xid(element_id))
                try:
                    if path is None or not math.isclose(float(path.attrib["stroke-width"]), float(mapped), abs_tol=0.001) or not math.isclose(float(route.get("stroke_width")), float(mapped), abs_tol=0.001):
                        data_errors.append(element_id)
                except (KeyError, TypeError, ValueError):
                    data_errors.append(element_id)
        for encoding in graph.get("encodings", []):
            low, high = encoding["domain"]
            for tick_index, value in enumerate((low, (low + high) / 2, high)):
                expected, _ = interpolate(encoding, value)
                swatch = by_id.get(f"legend-data-swatch-{xid(encoding['id'])}-{tick_index}")
                tick = by_id.get(f"legend-data-tick-{xid(encoding['id'])}-{tick_index}")
                if swatch is None or tick is None or not math.isclose(float(tick.text), float(value), abs_tol=0.0001):
                    legend_data_errors.append(encoding["id"])
                    continue
                observed = swatch.attrib.get("fill") if encoding["channel"] == "fill" else swatch.attrib.get("stroke-width") if encoding["channel"] == "stroke_width" else swatch.attrib.get("data-mapped")
                try:
                    matches = str(observed).upper() == str(expected).upper() if isinstance(expected, str) else math.isclose(float(observed), float(expected), abs_tol=0.001)
                except (TypeError, ValueError):
                    matches = False
                if not matches or not math.isclose(float(swatch.attrib.get("data-value", "nan")), float(value), abs_tol=0.0001):
                    legend_data_errors.append(encoding["id"])
        checks.append({"check": "pathway data values drive actual fill size and stroke width", "result": "pass" if not data_errors else "fail", "errors": sorted(set(str(item) for item in data_errors))})
        checks.append({"check": "data legend ticks and swatches match source encoding scales", "result": "pass" if not legend_data_errors else "fail", "errors": sorted(set(legend_data_errors))})
        checks.append({"check": "legend_encoding registry is synchronized with normalized graph", "result": "pass" if render_info.get("legend_encoding") == registry else "fail"})

    if graph.get("kind") == "chart":
        expected_error_ids = {f"error-{point['id']}" for series in graph.get("series", []) for point in series.get("rows", []) if point.get("err") is not None}
        actual_error_ids = {element.attrib["id"] for element in root.iter() if _local(element.tag) == "path" and element.attrib.get("id", "").startswith("error-")}
        missing_errors = sorted(expected_error_ids - actual_error_ids)
        unexpected_errors = sorted(actual_error_ids - expected_error_ids)
        render_info["error_bars_expected"] = len(expected_error_ids)
        render_info["error_bars_rendered"] = len(actual_error_ids & expected_error_ids)
        checks.append({"check": "source error bars have distinct rendered SVG geometry", "result": "pass" if not missing_errors and not unexpected_errors else "fail", "expected_ids": sorted(expected_error_ids), "rendered_ids": sorted(actual_error_ids), "missing": missing_errors, "unexpected": unexpected_errors})
        expected_error_labels = sorted({str(point["error_label"]) for series in graph.get("series", []) for point in series.get("rows", []) if point.get("err") is not None and point.get("error_label")})
        svg_text_values = [" ".join("".join(element.itertext()).split()) for element in texts]
        missing_error_legend = [label for label in expected_error_labels if not any(f"Error: {label}" in value for value in svg_text_values)]
        checks.append({"check": "error-bar meaning is visible in the legend", "result": "not_applicable" if not expected_error_labels else "pass" if not missing_error_legend else "fail", "expected": expected_error_labels, "missing": missing_error_legend})
        bounds = render_info.get("plot_bounds") or {}
        mark_outside = []
        bar_boxes = []
        data_layer = next((element for element in elements if element.attrib.get("id") == "layer-data-marks"), None)
        if data_layer is not None:
            for element in data_layer.iter():
                tag = _local(element.tag)
                try:
                    if tag == "rect" and str(element.attrib.get("id", "")).startswith("bar-"):
                        x, y = float(element.attrib["x"]), float(element.attrib["y"])
                        w, h = float(element.attrib["width"]), float(element.attrib["height"])
                        bar_boxes.append((element.attrib.get("id", ""), x, y, w, h))
                        inside = x >= bounds.get("left", 0) - 1 and y >= bounds.get("top", 0) - 1 and x + w <= bounds.get("right", 10**9) + 1 and y + h <= bounds.get("bottom", 10**9) + 1
                        if not inside:
                            mark_outside.append(element.attrib.get("id"))
                    elif tag == "circle":
                        x, y, radius = float(element.attrib["cx"]), float(element.attrib["cy"]), float(element.attrib["r"])
                        inside = x - radius >= bounds.get("left", 0) - 1 and y - radius >= bounds.get("top", 0) - 1 and x + radius <= bounds.get("right", 10**9) + 1 and y + radius <= bounds.get("bottom", 10**9) + 1
                        if not inside:
                            mark_outside.append(element.attrib.get("id"))
                except (KeyError, ValueError, TypeError):
                    mark_outside.append(element.attrib.get("id", tag))
        bar_overlaps = []
        for index, first in enumerate(bar_boxes):
            first_id, first_x, first_y, first_w, first_h = first
            for second in bar_boxes[index + 1:]:
                second_id, second_x, second_y, second_w, second_h = second
                overlap_x = min(first_x + first_w, second_x + second_w) - max(first_x, second_x)
                overlap_y = min(first_y + first_h, second_y + second_h) - max(first_y, second_y)
                if overlap_x > 1 and overlap_y > 1:
                    bar_overlaps.append([first_id, second_id, {"width": overlap_x, "height": overlap_y}])
        checks.append({"check": "bar marks do not occlude other bars", "result": "pass" if not bar_overlaps else "fail", "overlaps": bar_overlaps})
        checks.append({"check": "chart data marks remain within plot bounds", "result": "pass" if not mark_outside else "fail", "outside": mark_outside, "plot_bounds": bounds})

    boxes = render_info.get("layout") or []
    width, height = render_info.get("width", graph.get("width", 0)), render_info.get("height", graph.get("height", 0))
    outside = [box["id"] for box in boxes if box["x"] < -0.5 or box["y"] < -0.5 or box["x"] + box["w"] > width + 0.5 or box["y"] + box["h"] > height + 0.5]
    overlaps = []
    for index, first in enumerate(boxes):
        for second in boxes[index + 1:]:
            overlap_x = min(first["x"] + first["w"], second["x"] + second["w"]) - max(first["x"], second["x"])
            overlap_y = min(first["y"] + first["h"], second["y"] + second["h"]) - max(first["y"], second["y"])
            if overlap_x > 1 and overlap_y > 1:
                overlaps.append([first["id"], second["id"]])
    if graph.get("kind") != "chart":
        checks.extend([
            {"check": "node boxes remain inside canvas", "result": "pass" if not outside else "fail", "outside": outside},
            {"check": "node boxes do not overlap", "result": "pass" if not overlaps else "fail", "overlaps": overlaps},
        ])
    if render_info.get('edge_routes') or graph.get('kind') in ('concept', 'pathway') and graph.get('annotations'):
        from .svg import xid
        id_to_element = {element.attrib.get('id'): element for element in elements if element.attrib.get('id')}
        node_boxes: dict[str, dict[str, float]] = {}
        for element in elements:
            if _local(element.tag) != 'g' or not element.attrib.get('id', '').startswith('node-'):
                continue
            try:
                node_boxes[element.attrib.get('data-entity-id', element.attrib['id'][5:])] = {'x': float(element.attrib['data-x']), 'y': float(element.attrib['data-y']), 'w': float(element.attrib['data-width']), 'h': float(element.attrib['data-height'])}
            except (KeyError, ValueError, TypeError):
                # Backward compatibility for reviewed source SVGs without bound metadata.
                rectangle = next((child for child in element.iter() if _local(child.tag) == 'rect'), None)
                if rectangle is not None:
                    try:
                        node_boxes[element.attrib.get('data-entity-id', element.attrib['id'][5:])] = {'x': float(rectangle.attrib['x']), 'y': float(rectangle.attrib['y']), 'w': float(rectangle.attrib['width']), 'h': float(rectangle.attrib['height'])}
                    except (KeyError, ValueError, TypeError):
                        pass
        actual_paths: dict[str, list[tuple[float, float]]] = {}
        endpoint_errors = []
        coordinate_errors = []
        canvas_errors = []
        crossing_errors = []
        for group in elements:
            if _local(group.tag) != 'g' or not group.attrib.get('id', '').startswith('relation-'):
                continue
            edge_path = next((child for child in group.iter() if _local(child.tag) == 'path' and child.attrib.get('id', '').startswith('edge-')), None)
            if edge_path is None:
                continue
            tokens = re.findall(r'([ML])\s+([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s+([+-]?(?:\d+(?:\.\d*)?|\.\d+))', edge_path.attrib.get('d', ''))
            points = [(float(token[1]), float(token[2])) for token in tokens]
            actual_paths[group.attrib['id'][9:]] = points
        for route in render_info.get('edge_routes') or []:
            edge_id, src_id, dst_id = xid(route['id']), xid(route['src']), xid(route['dst'])
            points = actual_paths.get(edge_id, [])
            recorded = [(float(x), float(y)) for x, y in (route.get('geometry_points') or route['points'])]
            if len(points) != len(recorded) or any(abs(observed[0] - expected[0]) > 0.02 or abs(observed[1] - expected[1]) > 0.02 for observed, expected in zip(points, recorded)):
                coordinate_errors.append(route['id'])
            relation = next((element for element in elements if element.attrib.get('id') == f'relation-{edge_id}'), None)
            if relation is None or relation.attrib.get('data-src') != src_id or relation.attrib.get('data-dst') != dst_id:
                endpoint_errors.append(route['id'])
            if not points or src_id not in node_boxes or dst_id not in node_boxes or _distance_to_box(points[0], node_boxes[src_id]) > 16 or _distance_to_box(points[-1], node_boxes[dst_id]) > 16:
                endpoint_errors.append(route['id'])
            if any(x < -0.5 or y < -0.5 or x > width + 0.5 or y > height + 0.5 for x, y in points):
                canvas_errors.append(route['id'])
            collision_points = [(float(x), float(y)) for x, y in route['points']]
            for index in range(max(0, len(collision_points) - 1)):
                for node_id, box in node_boxes.items():
                    if node_id not in (src_id, dst_id) and _orthogonal_box_cross(collision_points[index], collision_points[index + 1], box):
                        crossing_errors.append([route['id'], node_id])
        checks.append({'check': 'actual SVG edge coordinates and semantic endpoints match', 'result': 'pass' if not coordinate_errors and not endpoint_errors and not canvas_errors else 'fail', 'coordinate_errors': coordinate_errors, 'endpoint_errors': sorted(set(endpoint_errors)), 'outside_canvas': canvas_errors})
        checks.append({'check': 'actual SVG edges avoid non-endpoint node boxes', 'result': 'pass' if not crossing_errors else 'fail', 'crossings': crossing_errors})
        actual_label_boxes: dict[str, dict[str, float]] = {}
        label_errors = []
        for route in render_info.get('edge_routes') or []:
            expected_box = route.get('label_box')
            element = id_to_element.get('relation-label-bg-' + xid(route['id']))
            if expected_box is None or element is None:
                if expected_box is not None:
                    label_errors.append(route['id'])
                continue
            try:
                actual_box = {name: float(element.attrib[attribute]) for name, attribute in [('x', 'x'), ('y', 'y'), ('w', 'width'), ('h', 'height')]}
            except (KeyError, ValueError, TypeError):
                label_errors.append(route['id'])
                continue
            actual_label_boxes[route['id']] = actual_box
            if any(abs(actual_box[name] - float(expected_box[name])) > 0.02 for name in ('x', 'y', 'w', 'h')):
                label_errors.append(route['id'])
            if any(min(actual_box['x'] + actual_box['w'], node['x'] + node['w']) - max(actual_box['x'], node['x']) > 0.2 and min(actual_box['y'] + actual_box['h'], node['y'] + node['h']) - max(actual_box['y'], node['y']) > 0.2 for node in node_boxes.values()):
                label_errors.append(route['id'])
        for index, (edge_id, box) in enumerate(actual_label_boxes.items()):
            if any(min(box['x'] + box['w'], other['x'] + other['w']) - max(box['x'], other['x']) > 0.2 and min(box['y'] + box['h'], other['y'] + other['h']) - max(box['y'], other['y']) > 0.2 for other in list(actual_label_boxes.values())[index + 1:]):
                label_errors.append(edge_id)
        if render_info.get('edge_routes'):
            checks.append({'check': 'actual SVG edge labels avoid nodes and other labels', 'result': 'pass' if not label_errors else 'fail', 'errors': sorted(set(label_errors))})
        if graph.get('kind') in ('concept', 'pathway') and graph.get('annotations'):
            missing_annotations = [annotation['id'] for annotation in graph['annotations'] if id_to_element.get('annotation-' + xid(annotation['id'])) is None or id_to_element.get('annotation-text-' + xid(annotation['id'])) is None]
            annotation_errors = []
            for annotation in render_info.get('annotations') or []:
                box = annotation.get('box')
                if not box:
                    continue
                if box['x'] < 0 or box['y'] < 0 or box['x'] + box['w'] > width or box['y'] + box['h'] > height:
                    annotation_errors.append(annotation['id'])
                if any(min(box['x'] + box['w'], node['x'] + node['w']) - max(box['x'], node['x']) > 0.2 and min(box['y'] + box['h'], node['y'] + node['h']) - max(box['y'], node['y']) > 0.2 for node in node_boxes.values()):
                    annotation_errors.append(annotation['id'])
            checks.append({'check': 'accepted concept/pathway annotations are rendered without node overlap', 'result': 'pass' if not missing_annotations and not annotation_errors else 'fail', 'missing': missing_annotations, 'geometry_errors': sorted(set(annotation_errors))})
    overflow = []
    for box in boxes:
        from .svg import xid
        label_element = next((element for element in texts if element.attrib.get('id') == 'label-' + xid(box['id'])), None)
        try:
            font_size = float(label_element.attrib['font-size'].removesuffix('px')) if label_element is not None else 20.0
        except (ValueError, TypeError):
            font_size = 20.0
        for line in box.get("lines", []):
            if fonts.measure(line, font_size) > box["w"] - 12:
                overflow.append(box["id"])
    if boxes:
        checks.append({"check": "node label text fits measured boxes", "result": "pass" if not overflow else "fail", "overflow": sorted(set(overflow))})
    if graph.get("kind") == "edit":
        families = sorted({attribute for element in elements for key, attribute in element.attrib.items() if key == "font-family"})
        contains_cjk = any(any(ord(char) > 0x2E7F for char in "".join(element.itertext())) for element in texts)
        source_font_reports = []
        for family in families:
            probe = fonts.__class__(family, contains_cjk)
            source_font_reports.append(probe.report())
        checks.append({"check": "edited SVG source fonts covered", "result": "warning" if any(report["warnings"] for report in source_font_reports) else "pass", "families": families, "reports": source_font_reports})
    checks.append({"check": "font selection and substitution recorded", "result": "warning" if fonts.warnings else "pass", **fonts.report()})
    return checks


def _pdf_stream_data(reference: Any) -> bytes:
    if reference is None:
        return b""
    value = reference.get_object() if hasattr(reference, "get_object") else reference
    if isinstance(value, (list, tuple)):
        return b"\n".join(_pdf_stream_data(item) for item in value)
    if hasattr(value, "get_data"):
        try:
            return value.get_data()
        except Exception:
            return b""
    return b""


def _pdf_content_tokens(data: bytes):
    delimiters = b"()<>[]{}/% \t\r\n\f\x00"
    index = 0
    inline_image = False
    while index < len(data):
        char = data[index:index + 1]
        if char.isspace():
            index += 1
            continue
        if char == b"%":
            end = data.find(b"\n", index + 1)
            index = len(data) if end < 0 else end + 1
            continue
        if char == b"(":
            depth = 1
            index += 1
            while index < len(data) and depth:
                if data[index:index + 1] == b"\\":
                    index += 2
                elif data[index:index + 1] == b"(":
                    depth += 1
                    index += 1
                elif data[index:index + 1] == b")":
                    depth -= 1
                    index += 1
                else:
                    index += 1
            continue
        if char == b"<" and data[index:index + 2] != b"<<":
            end = data.find(b">", index + 1)
            index = len(data) if end < 0 else end + 1
            continue
        if char == b"/":
            index += 1
            start = index
            while index < len(data) and data[index] not in delimiters:
                index += 1
            yield b"/" + data[start:index]
            continue
        if char in b"[]{}" or data[index:index + 2] in (b"<<", b">>"):
            width = 2 if data[index:index + 2] in (b"<<", b">>") else 1
            yield data[index:index + width]
            index += width
            continue
        start = index
        while index < len(data) and data[index] not in delimiters:
            index += 1
        token = data[start:index]
        if not token:
            index += 1
            continue
        if token == b"BI":
            inline_image = True
        elif token == b"ID" and inline_image:
            image_end = re.search(rb"(?:\s|^)EI(?=\s|$)", data[index:])
            if image_end:
                index += image_end.end()
            inline_image = False
        yield token


def _count_pdf_color_tokens(data: bytes, counts: dict[str, int]) -> None:
    named_spaces = {b"/DeviceRGB": "rgb_named", b"/DeviceCMYK": "cmyk_named", b"/DeviceGray": "gray_named"}
    fill_space = stroke_space = None
    stack: list[tuple[str | None, str | None]] = []
    previous = None
    for token in _pdf_content_tokens(data):
        if token == b"q":
            stack.append((fill_space, stroke_space))
        elif token == b"Q" and stack:
            fill_space, stroke_space = stack.pop()
        elif token in (b"cs", b"CS"):
            space = named_spaces.get(previous)
            if space is None:
                counts["unknown_cs"] += 1
            if token == b"cs":
                fill_space = space
            else:
                stroke_space = space
        elif token in (b"sc", b"scn", b"SC", b"SCN"):
            space = fill_space if token in (b"sc", b"scn") else stroke_space
            if space:
                counts[space] += 1
        elif token in (b"rg", b"RG"):
            counts[token.decode()] += 1
            if token == b"rg":
                fill_space = "rgb_named"
            else:
                stroke_space = "rgb_named"
        elif token in (b"k", b"K"):
            counts[token.decode()] += 1
            if token == b"k":
                fill_space = "cmyk_named"
            else:
                stroke_space = "cmyk_named"
        elif token in (b"g", b"G"):
            counts[token.decode()] += 1
            if token == b"g":
                fill_space = "gray_named"
            else:
                stroke_space = "gray_named"
        if token not in (b"cs", b"CS"):
            previous = token


def _pdf_vector_color_counts(reader: Any) -> dict[str, int]:
    counts = {operator: 0 for operator in ("rg", "RG", "k", "K", "g", "G", "rgb_named", "cmyk_named", "gray_named", "unknown_cs")}
    scanned: set[tuple[int, int]] = set()

    def scan_stream(reference: Any, depth: int = 0) -> None:
        if depth > 8:
            return
        value = reference.get_object() if hasattr(reference, "get_object") else reference
        indirect = getattr(value, "indirect_reference", None)
        marker = (getattr(indirect, "idnum", -1), getattr(indirect, "generation", -1))
        if indirect is not None and marker in scanned:
            return
        if indirect is not None:
            scanned.add(marker)
        data = _pdf_stream_data(value)
        _count_pdf_color_tokens(data, counts)
        resources = value.get("/Resources") if hasattr(value, "get") else None
        resources = resources.get_object() if hasattr(resources, "get_object") else resources
        xobjects = resources.get("/XObject") if hasattr(resources, "get") else None
        if xobjects:
            for child in xobjects.get_object().values():
                obj = child.get_object()
                if obj.get("/Subtype") == "/Form":
                    scan_stream(child, depth + 1)

    for page in reader.pages:
        scan_stream(page.get("/Contents"))
        resources = page.get("/Resources")
        resources = resources.get_object() if hasattr(resources, "get_object") else resources
        xobjects = resources.get("/XObject") if hasattr(resources, "get") else None
        if xobjects:
            for child in xobjects.get_object().values():
                obj = child.get_object()
                if obj.get("/Subtype") == "/Form":
                    scan_stream(child)
    return counts


def _eps_color_counts(data: bytes) -> dict[str, int]:
    counts = {"rgb": 0, "cmyk": 0, "gray": 0, "pages": 0}
    names = {b"/DeviceRGB": "rgb", b"/RGB": "rgb", b"/DeviceCMYK": "cmyk", b"/CMYK": "cmyk", b"/DeviceGray": "gray", b"/DeviceGrey": "gray", b"/G": "gray"}
    operators = {b"setrgbcolor": "rgb", b"setcmykcolor": "cmyk", b"setgray": "gray", b"setgrey": "gray"}
    pages = list(re.finditer(rb"(?m)^%%Page:\s*\d+", data))
    for index, page in enumerate(pages):
        end = pages[index + 1].start() if index + 1 < len(pages) else len(data)
        content = data[page.end():end]
        counts["pages"] += 1
        previous = None
        in_image_parameters = False
        for token in _pdf_content_tokens(content):
            if token == b"BI":
                in_image_parameters = True
            if token in (b"ID", b"image", b"imagemask"):
                in_image_parameters = False
            if token in operators:
                counts[operators[token]] += 1
            elif token == b"setcolorspace" and previous in names:
                counts[names[previous]] += 1
            elif in_image_parameters and previous == b"/CS" and token in names:
                counts[names[token]] += 1
            if token not in (b"CS", b"cs"):
                previous = token
    return counts


def verify_exports(out: str | Path, render_info: dict[str, Any], requirements: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    output = Path(out)
    pdf, png = output / "figure.pdf", output / "figure.png"
    req = requirements or {}
    expected_dpi = int(req.get("png_dpi", 200))
    color_space = str(req.get("color_space", "rgb")).casefold()
    png_dimensions: tuple[int, int] | None = None
    checks = []
    if pdf.is_file() and pdf.stat().st_size > 500:
        detail = {"bytes": pdf.stat().st_size}
        reader = None
        try:
            from pypdf import PdfReader  # type: ignore
            reader = PdfReader(str(pdf))
            detail["pages"] = len(reader.pages)
            ok = len(reader.pages) >= 1
        except Exception as exc:
            ok, detail["parser"] = False, f"{type(exc).__name__}: {exc}"
        checks.append({"check": "PDF opens and has a page", "result": "pass" if ok else "fail", **detail})
        if shutil.which("pdffonts"):
            code, text = _run(["pdffonts", str(pdf)])
            rows = [line for line in text.splitlines() if re.search(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", line)]
            not_embedded = [line for line in rows if not re.search(r"\s+yes\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$", line)]
            checks.append({"check": "PDF font embedding", "result": "pass" if rows and not not_embedded else "warning" if not rows else "fail", "font_rows": rows, "not_embedded": not_embedded})
        else:
            checks.append({"check": "PDF font embedding", "result": "unavailable", "detail": "pdffonts command not installed"})
        if reader is not None and color_space in ("cmyk", "grayscale"):
            color_counts = _pdf_vector_color_counts(reader)
            rgb_ops = color_counts["rg"] + color_counts["RG"] + color_counts["rgb_named"]
            cmyk_ops = color_counts["k"] + color_counts["K"] + color_counts["cmyk_named"]
            gray_ops = color_counts["g"] + color_counts["G"] + color_counts["gray_named"]
            unknown_spaces = color_counts["unknown_cs"]
            image_colors = []
            if shutil.which("pdfimages"):
                code, text = _run(["pdfimages", "-list", str(pdf)])
                if code == 0:
                    for line in text.splitlines():
                        match = re.match(r"^\s*\d+\s+\d+\s+\w+\s+\d+\s+\d+\s+(\w+)\s+", line)
                        if match:
                            image_colors.append(match.group(1).casefold())
            allowed_images = {"cmyk", "gray", "mono"} if color_space == "cmyk" else {"gray", "mono"}
            image_ok = all(color in allowed_images for color in image_colors)
            vector_ok = rgb_ops == 0 and cmyk_ops > 0 and unknown_spaces == 0 if color_space == "cmyk" else rgb_ops == 0 and cmyk_ops == 0 and gray_ops > 0 and unknown_spaces == 0
            checks.append({"check": "PDF vector and raster colors match requested color space", "result": "pass" if vector_ok and image_ok else "fail", "target": color_space, "operators": color_counts, "image_colors": image_colors, "allowed_image_colors": sorted(allowed_images)})
    else:
        checks.append({"check": "PDF opens and has a page", "result": "fail", "detail": "figure.pdf missing or empty"})
    if png.is_file() and png.stat().st_size >= 1024:
        try:
            from PIL import Image, ImageStat  # type: ignore
            with Image.open(png) as image:
                converted = image.convert("L")
                extrema = converted.getextrema()
                stat = ImageStat.Stat(converted)
                aspect = image.width / image.height
                expected = render_info.get("width", 1) / render_info.get("height", 1)
                nonblank = extrema[1] - extrema[0] > 25 and stat.stddev[0] > 2
                aspect_ok = abs(aspect - expected) / expected < 0.03
                png_dimensions = (image.width, image.height)
                dpi_values = image.info.get("dpi", ())
                observed_dpi = float(sum(dpi_values) / len(dpi_values)) if isinstance(dpi_values, (tuple, list)) and dpi_values else 0.0
                dpi_ok = abs(observed_dpi - expected_dpi) <= 0.1
                expected_png_mode = "L" if color_space == "grayscale" else None
                mode_ok = image.mode == "L" if expected_png_mode else image.mode in ("RGB", "RGBA", "P")
                checks.extend([
                    {"check": "PNG is non-blank", "result": "pass" if nonblank else "fail", "bytes": png.stat().st_size, "dimensions": [image.width, image.height], "grayscale_extrema": list(extrema), "stddev": stat.stddev[0]},
                    {"check": "PNG aspect ratio matches editable source", "result": "pass" if aspect_ok else "warning", "actual": aspect, "expected": expected},
                    {"check": "PNG resolution matches requested DPI", "result": "pass" if dpi_ok else "fail", "actual": observed_dpi, "expected": expected_dpi, "metadata_dpi": list(dpi_values) if isinstance(dpi_values, (tuple, list)) else str(dpi_values)},
                    {"check": "PNG color mode matches export target", "result": "pass" if mode_ok else "fail", "actual": image.mode, "expected": expected_png_mode or "RGB-compatible preview"},
                ])
        except Exception as exc:
            checks.append({"check": "PNG is non-blank", "result": "warning", "detail": f"PIL inspection unavailable: {type(exc).__name__}: {exc}", "bytes": png.stat().st_size})
    else:
        checks.append({"check": "PNG is non-blank", "result": "fail", "detail": "figure.png missing or smaller than 1 KiB"})

    required_formats = {str(value).casefold() for value in req.get("formats", ["svg", "pdf", "png"])}
    expected_files = {"svg": output / "figure.svg", "pdf": pdf, "png": png, "eps": output / "figure.eps", "tiff": output / "figure.tiff", "tif": output / "figure.tiff"}
    missing_exports = sorted(name for name in required_formats if name not in expected_files or not expected_files[name].is_file())
    checks.append({"check": "requested export format files present", "result": "pass" if not missing_exports else "fail", "required": sorted(required_formats), "missing": missing_exports})
    if "eps" in required_formats:
        eps = output / "figure.eps"
        eps_data = eps.read_bytes() if eps.is_file() else b""
        eps_colors = _eps_color_counts(eps_data)
        eps_syntax = bool(re.match(rb"^%!PS-Adobe[^\r\n]*EPSF-", eps_data)) and bool(re.search(rb"(?m)^%%BoundingBox:\s*[-+\d.]+\s*[-+\d.]+\s*[-+\d.]+\s*[-+\d.]+", eps_data[:4096])) and eps_colors["pages"] > 0
        if color_space == "grayscale":
            eps_color_ok = eps_colors["gray"] > 0 and eps_colors["rgb"] == eps_colors["cmyk"] == 0
        else:
            eps_color_ok = (eps_colors["cmyk"] > 0 and eps_colors["rgb"] == 0) if color_space == "cmyk" else (eps_colors["rgb"] > 0 and eps_colors["cmyk"] == 0)
        eps_ok = eps_syntax and eps_color_ok
        checks.append({"check": "EPS contains valid content in the requested color space", "result": "pass" if eps_ok else "fail", "bytes": len(eps_data), "epsf_structure": eps_syntax, "target": color_space, "page_colors": eps_colors})
    if "tiff" in required_formats or "tif" in required_formats:
        tiff = output / "figure.tiff"
        try:
            from PIL import Image  # type: ignore
            with Image.open(tiff) as image:
                image_format = image.format
                target_mode = "CMYK" if color_space == "cmyk" else "L" if color_space == "grayscale" else "RGB"
                dpi_values = image.info.get("dpi", ())
                observed_dpi = float(sum(dpi_values) / len(dpi_values)) if isinstance(dpi_values, (tuple, list)) and dpi_values else 0.0
                dimensions_ok = png_dimensions is None or (image.width, image.height) == png_dimensions
                tiff_ok = image_format == "TIFF" and image.mode == target_mode and abs(observed_dpi - expected_dpi) <= 0.1 and dimensions_ok
                checks.append({"check": "TIFF format, color mode, dimensions and DPI match target", "result": "pass" if tiff_ok else "fail", "format": image_format, "mode": image.mode, "expected_mode": target_mode, "dimensions": [image.width, image.height], "expected_dimensions": list(png_dimensions) if png_dimensions else None, "dpi": observed_dpi, "expected_dpi": expected_dpi})
        except Exception as exc:
            checks.append({"check": "TIFF format, color mode, dimensions and DPI match target", "result": "fail", "detail": f"{type(exc).__name__}: {exc}"})
    return checks


def annotation_checks(graph: dict[str, Any], render_info: dict[str, Any]) -> list[dict[str, Any]]:
    if graph.get("kind") != "chart":
        return []
    series = graph.get("series", [])
    mapped = render_info.get("data_map", [])
    errors = render_info.get("unrendered_error_points", [])
    has_n = any(point.get("n") is not None for item in series for point in item["rows"])
    annotations = graph.get("annotations", [])
    generic = {"value", "values", "x", "y", "category", "categories", "数值", "类别"}
    axes_ok = bool(graph.get("axes")) and all(str(axis.get("label", "")).casefold() in generic or (axis.get("evidence", {}).get("valid") and label_supported(axis.get("label"), axis["evidence"]) and (not axis.get("unit") or label_supported(axis["unit"], axis["evidence"]))) for axis in graph.get("axes", {}).values())
    error_expected = render_info.get("error_bars_expected", 0)
    error_rendered = render_info.get("error_bars_rendered", 0)
    significance = [item for item in annotations if re.search(r"(?:significan|p\s*[<>=]|\*+|显著)", str(item.get("text")), re.I)]
    n_map_ok = all(row.get("n") is not None and row.get("n_column") for row in mapped if any(point.get("n") is not None and point["id"] == row.get("mark") for item in series for point in item["rows"]))
    return [
        {"check": "axis labels and units derive from graph/source mapping", "result": "pass" if axes_ok else "fail", "axes": graph.get("axes")},
        {"check": "tick scale finite and data-bounded", "result": "pass" if render_info.get("axis_scale") else "fail", "scale": render_info.get("axis_scale")},
        {"check": "legend and series one-to-one", "result": "pass" if len(series) == len({item["name"] for item in series}) else "fail", "series_count": len(series)},
        {"check": "every rendered data mark maps to table/column/row/value", "result": "pass" if len(mapped) == sum(len(item["rows"]) for item in series) and all(item.get("table") and item.get("column") and item.get("row") is not None for item in mapped) else "fail", "mapped": len(mapped)},
        {"check": "error bars and meaning", "result": "not_applicable" if error_expected == 0 else "pass" if not errors and error_expected == error_rendered else "fail", "expected": error_expected, "rendered": error_rendered, "unrendered": errors},
        {"check": "significance annotations supported", "result": "not_applicable" if not significance else "pass" if all(item.get("evidence", {}).get("valid") for item in significance) else "fail", "annotation_count": len(significance)},
        {"check": "sample size mapping and annotation policy", "result": "not_applicable" if not has_n else "pass" if n_map_ok else "fail", "detail": "Validated n values remain in data_map; no unrequested statistical annotation was inferred"},
    ]


def critical_pass(checks: list[dict[str, Any]]) -> bool:
    optional_export_attempts = ("export PDF via", "render PNG via", "render PNG directly via")
    for check in checks:
        name = str(check.get("check", ""))
        result = check.get("result")
        if result == "fail" and any(name.startswith(prefix) for prefix in optional_export_attempts):
            continue
        if result in ("fail", "warning"):
            return False
    return True
