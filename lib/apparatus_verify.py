"""Independent read-back verification for apparatus/route SVG geometry and semantics."""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .evidence import normalize_text
from .svg import xid
from .apparatus_svg import TEXT_EXPORT_SCALE


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _points(path: str) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for command, x, y in re.findall(r"([ML])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s+([+-]?(?:\d+(?:\.\d*)?|\.\d+))", path or "")]


def _crosses(first: tuple[float, float], second: tuple[float, float], box: dict[str, Any]) -> bool:
    x1, y1 = first
    x2, y2 = second
    left, right = float(box["x"]), float(box["x"] + box["w"])
    top, bottom = float(box["y"]), float(box["y"] + box["h"])
    if abs(y1 - y2) <= 0.02:
        return top + 0.05 < y1 < bottom - 0.05 and max(left, min(x1, x2)) + 0.05 < min(right, max(x1, x2))
    if abs(x1 - x2) <= 0.02:
        return left + 0.05 < x1 < right - 0.05 and max(top, min(y1, y2)) + 0.05 < min(bottom, max(y1, y2))
    return True


def _overlap(first: dict[str, Any], second: dict[str, Any]) -> bool:
    return min(first["x"] + first["w"], second["x"] + second["w"]) - max(first["x"], second["x"]) > 1 and min(first["y"] + first["h"], second["y"] + second["h"]) - max(first["y"], second["y"]) > 1


def verify_apparatus(out: str | Path, graph: dict[str, Any], render_info: dict[str, Any], fonts: Any) -> list[dict[str, Any]]:
    path = Path(out) / "figure.svg"
    if not path.is_file():
        return [{"check": "apparatus editable SVG exists", "result": "fail", "detail": "figure.svg missing"}]
    try:
        root = ET.parse(path).getroot()
    except Exception as exc:
        return [{"check": "apparatus SVG XML parses", "result": "fail", "detail": f"{type(exc).__name__}: {exc}"}]
    elements = list(root.iter())
    by_id = {element.attrib.get("id"): element for element in elements if element.attrib.get("id")}
    id_values = [element.attrib["id"] for element in elements if element.attrib.get("id")]
    duplicates = sorted({value for value in id_values if id_values.count(value) > 1})
    groups = {element.attrib.get("id") for element in elements if _local(element.tag) == "g"}
    texts = [element for element in elements if _local(element.tag) == "text"]
    text_content = {element.attrib.get("id"): " ".join(" ".join(element.itertext()).split()) for element in texts}
    checks: list[dict[str, Any]] = [
        {"check": "apparatus SVG XML parses", "result": "pass"},
        {"check": "apparatus SVG element ids are unique", "result": "pass" if not duplicates else "fail", "duplicates": duplicates},
    ]
    expected_layers = {"layer-background", "layer-title", "layer-legend"}
    if graph.get("parts"):
        expected_layers.update({"layer-apparatus-parts", "layer-apparatus-pipes"})
    if graph.get("steps"):
        expected_layers.add("layer-steps")
    if graph.get("stages"):
        expected_layers.update({"layer-route-grid", "layer-route-stages"})
    checks.append({"check": "apparatus/route semantic SVG layers", "result": "pass" if expected_layers <= groups else "fail", "missing": sorted(expected_layers - groups)})

    parts = graph.get("parts", [])
    pipes = graph.get("pipes", [])
    steps = graph.get("steps", [])
    stages = graph.get("stages", [])
    part_by_id = {part["id"]: part for part in parts}
    part_boxes = {box["id"]: box for box in render_info.get("layout", [])}
    missing_parts = [part["id"] for part in parts if f"part-{xid(part['id'])}" not in by_id or f"part-label-{xid(part['id'])}" not in by_id]
    wrong_labels = [part["id"] for part in parts if normalize_text(part["label"]) not in normalize_text(text_content.get(f"part-label-{xid(part['id'])}"))]
    checks.append({"check": "every source-backed part has an editable SVG group and exact label", "result": "pass" if not missing_parts and not wrong_labels else "fail", "missing": missing_parts, "wrong_labels": wrong_labels})
    outside = [part_id for part_id, box in part_boxes.items() if box["x"] < 0 or box["y"] < 0 or box["x"] + box["w"] > render_info.get("width", 0) + 0.5 or box["y"] + box["h"] > render_info.get("height", 0) + 0.5]
    overlaps = []
    box_items = list(part_boxes.items())
    for index, (first_id, first) in enumerate(box_items):
        for second_id, second in box_items[index + 1:]:
            if _overlap(first, second):
                overlaps.append([first_id, second_id])
    text_overflow = [part_id for part_id, box in part_boxes.items() if any(fonts.measure(line, 18) > box["w"] - 25 for line in box.get("lines", []))]
    checks.extend([
        {"check": "apparatus parts remain within canvas without overlap", "result": "pass" if not outside and not overlaps and len(part_boxes) == len(parts) else "fail", "outside": outside, "overlaps": overlaps, "layout_count": len(part_boxes), "part_count": len(parts)},
        {"check": "part labels fit measured boxes", "result": "pass" if not text_overflow else "fail", "overflow": text_overflow},
    ])

    interface_errors = []
    interface_coordinates: dict[tuple[str, str], tuple[float, float]] = {}
    for part in parts:
        interfaces = part.get("interfaces", [])
        default = part.get("interface") or {}
        if not interfaces or not isinstance(default.get("x"), (int, float)) or not isinstance(default.get("y"), (int, float)):
            interface_errors.append(f"{part['id']}.interface")
        for interface in interfaces:
            key = (part["id"], interface["id"])
            if not isinstance(interface.get("x"), (int, float)) or not isinstance(interface.get("y"), (int, float)):
                interface_errors.append(f"{part['id']}.{interface['id']}:coordinates")
                continue
            interface_coordinates[key] = (float(interface["x"]), float(interface["y"]))
            group_id = f"interface-{xid(part['id'])}-{xid(interface['id'])}"
            group = by_id.get(group_id)
            circle = next((item for item in group.iter() if _local(item.tag) == "circle"), None) if group is not None else None
            if circle is None:
                interface_errors.append(f"{part['id']}.{interface['id']}:missing_svg")
            else:
                try:
                    if math.dist((float(circle.attrib["cx"]), float(circle.attrib["cy"])), interface_coordinates[key]) > 0.03:
                        interface_errors.append(f"{part['id']}.{interface['id']}:coordinate_mismatch")
                except (KeyError, ValueError):
                    interface_errors.append(f"{part['id']}.{interface['id']}:invalid_svg_coordinate")
    checks.append({"check": "all part interfaces have explicit coordinates matching SVG ports", "result": "pass" if not interface_errors else "fail", "errors": interface_errors, "interface_count": len(interface_coordinates)})

    connected = {endpoint for pipe in pipes for endpoint in (pipe.get("from"), pipe.get("to"))}
    unconnected = [part["id"] for part in parts if part["id"] not in connected and not part.get("independent")]
    checks.append({"check": "every part is connected or explicitly independent", "result": "pass" if not unconnected else "fail", "unconnected": unconnected})

    routes = {route["id"]: route for route in render_info.get("pipe_routes", [])}
    endpoint_errors = []
    coordinate_errors = []
    nonorthogonal = []
    short_segments = []
    crossings = []
    direction_errors = []
    missing_pipes = []
    missing_medium_labels = []
    for pipe in pipes:
        pipe_id = pipe["id"]
        element = by_id.get(f"pipe-{xid(pipe_id)}")
        group = by_id.get(f"flow-{xid(pipe_id)}")
        if element is None or group is None or pipe_id not in routes:
            missing_pipes.append(pipe_id)
            continue
        actual = _points(element.attrib.get("d", ""))
        expected = [(float(x), float(y)) for x, y in routes[pipe_id].get("points", [])]
        if len(actual) != len(expected) or len(actual) < 2 or any(math.dist(a, b) > 0.03 for a, b in zip(actual, expected)):
            coordinate_errors.append(pipe_id)
        source_key, target_key = (pipe["from"], pipe["from_interface"]), (pipe["to"], pipe["to_interface"])
        if source_key not in interface_coordinates or target_key not in interface_coordinates:
            endpoint_errors.append(pipe_id)
        elif actual and (math.dist(actual[0], interface_coordinates[source_key]) > 0.03 or math.dist(actual[-1], interface_coordinates[target_key]) > 0.03):
            endpoint_errors.append(pipe_id)
        if group.attrib.get("data-from") != xid(pipe["from"]) or group.attrib.get("data-to") != xid(pipe["to"]) or group.attrib.get("data-from-interface") != xid(pipe["from_interface"]) or group.attrib.get("data-to-interface") != xid(pipe["to_interface"]):
            endpoint_errors.append(pipe_id)
        for first, second in zip(actual, actual[1:]):
            if abs(first[0] - second[0]) > 0.03 and abs(first[1] - second[1]) > 0.03:
                nonorthogonal.append(pipe_id)
            if math.dist(first, second) < 7.99:
                short_segments.append(pipe_id)
            for part_id, box in part_boxes.items():
                if _crosses(first, second, box):
                    crossings.append([pipe_id, part_id])
        has_end = "marker-end" in element.attrib
        has_start = "marker-start" in element.attrib
        wanted = pipe.get("direction", "forward")
        if (wanted in {"forward", "both"} and not has_end) or (wanted == "both" and not has_start) or (wanted == "none" and (has_end or has_start)):
            direction_errors.append(pipe_id)
        if wanted in {"forward", "both"} and f"url(#app-arrow-{pipe['kind']})" != element.attrib.get("marker-end"):
            direction_errors.append(pipe_id)
        marker = by_id.get(f"app-arrow-{pipe['kind']}")
        if wanted == "both" and (marker is None or marker.attrib.get("orient") != "auto-start-reverse"):
            direction_errors.append(pipe_id)
        if pipe.get("medium") and f"pipe-label-{xid(pipe_id)}" not in by_id:
            missing_medium_labels.append(pipe_id)
    label_bounds_errors = []
    for element in elements:
        if not str(element.attrib.get("id", "")).startswith("flow-label-bg-"):
            continue
        try:
            box = {"x": float(element.attrib["x"]), "y": float(element.attrib["y"]), "w": float(element.attrib["width"]), "h": float(element.attrib["height"])}
            if box["x"] < 0 or box["y"] < 0 or box["x"] + box["w"] > render_info.get("width", 0) or box["y"] + box["h"] > render_info.get("height", 0) or any(_overlap(box, part_box) for part_box in part_boxes.values()):
                label_bounds_errors.append(element.attrib.get("id"))
        except (KeyError, ValueError, TypeError):
            label_bounds_errors.append(element.attrib.get("id"))
    checks.extend([
        {"check": "pipe endpoints close over declared parts and named interfaces", "result": "pass" if not missing_pipes and not endpoint_errors else "fail", "closure": 0.0 if pipes and (missing_pipes or endpoint_errors) else 1.0, "missing": missing_pipes, "errors": sorted(set(endpoint_errors))},
        {"check": "actual SVG pipe paths match recorded coordinates", "result": "pass" if not coordinate_errors else "fail", "errors": coordinate_errors},
        {"check": "all pipes are orthogonal with corners at least 8 px", "result": "pass" if not nonorthogonal and not short_segments else "fail", "nonorthogonal": sorted(set(nonorthogonal)), "short_segments": sorted(set(short_segments))},
        {"check": "no pipe crosses any apparatus part interior", "result": "pass" if not crossings else "fail", "crossings": crossings},
        {"check": "arrow endpoints and flow-type markers match declared direction", "result": "pass" if not direction_errors else "fail", "errors": sorted(set(direction_errors))},
        {"check": "every declared medium has a visible editable pipe label", "result": "pass" if not missing_medium_labels else "fail", "missing": missing_medium_labels},
        {"check": "pipe labels stay on canvas and avoid part boxes", "result": "pass" if not label_bounds_errors else "fail", "errors": label_bounds_errors},
    ])

    step_number_errors = [step["id"] for index, step in enumerate(steps, 1) if step.get("no") != index]
    missing_steps = [step["id"] for step in steps if f"step-{xid(step['id'])}" not in by_id or f"step-text-{xid(step['id'])}" not in by_id]
    wrong_steps = [step["id"] for step in steps if normalize_text(step["text"]) not in normalize_text(text_content.get(f"step-text-{xid(step['id'])}"))]
    step_ids = {step["id"] for step in steps}
    invalid_step_refs = [[step["id"], field, target] for step in steps for field in ("next", "depends_on") for target in step.get(field, []) if target not in step_ids or target == step["id"]]
    step_indices = {step["id"]: index for index, step in enumerate(steps)}
    missing_transition_ids = []
    for step in steps:
        for field in ("next", "depends_on"):
            for target in step.get(field, []):
                if target not in step_ids or target == step["id"]:
                    continue
                transition_id = f"step-transition-{field}-{xid(step['id'])}-{xid(target)}"
                shared_sequence_id = f"step-sequence-{step['id']}-{target}"
                adjacent_next = field == "next" and step_indices[target] == step_indices[step["id"]] + 1
                if transition_id not in by_id and not (adjacent_next and shared_sequence_id in by_id):
                    missing_transition_ids.append([step["id"], field, target])
    missing_transition_evidence = [[step["id"], field, target] for step in steps for field in ("next", "depends_on") for target in step.get(field, []) if not step.get("transition_evidence", {}).get(f"{field}:{target}", {}).get("valid")]
    sequence_missing = []
    for index in range(1, len(steps)):
        expected_id = f"step-sequence-{steps[index - 1]['id']}-{steps[index]['id']}"
        if expected_id not in by_id:
            sequence_missing.append(expected_id)
    checks.extend([
        {"check": "procedure numbering is continuous and text matches steps.json", "result": "pass" if not step_number_errors and not missing_steps and not wrong_steps else "fail", "number_errors": step_number_errors, "missing": missing_steps, "text_mismatch": wrong_steps},
        {"check": "procedure transitions and main sequence are closed, evidenced and rendered", "result": "pass" if not invalid_step_refs and not sequence_missing and not missing_transition_ids and not missing_transition_evidence else "fail", "invalid_references": invalid_step_refs, "missing_sequence": sequence_missing, "missing_transitions": missing_transition_ids, "missing_transition_evidence": missing_transition_evidence},
    ])

    stage_number_errors = [stage["id"] for index, stage in enumerate(stages, 1) if stage.get("no") != index]
    stage_ids = {stage["id"] for stage in stages}
    missing_stages = [stage["id"] for stage in stages if f"stage-{xid(stage['id'])}" not in by_id]
    missing_cells = [f"{stage['id']}.{field}" for stage in stages for field in ("objective", "methods", "outputs") if not stage.get(field) or f"stage-{field}-{xid(stage['id'])}" not in by_id]
    bad_dependencies = [[source, stage["id"]] for stage in stages for source in stage.get("depends_on", []) if source not in stage_ids or source == stage["id"] or f"stage-dependency-{xid(source)}-{xid(stage['id'])}" not in by_id]
    missing_dependency_evidence = [[source, stage["id"]] for stage in stages for source in stage.get("depends_on", []) if not stage.get("dependency_evidence", {}).get(source, {}).get("valid")]
    lane_missing = [field for field in ("objective", "methods", "outputs") if stages and f"route-lane-{field}" not in by_id]
    wrong_stage_labels = [stage["id"] for stage in stages if normalize_text(stage["label"]) not in normalize_text(text_content.get(f"stage-label-{xid(stage['id'])}"))]
    wrong_stage_fields = []
    for stage in stages:
        for field in ("objective", "methods", "outputs", "milestone"):
            values = stage.get(field, [])
            values = values if isinstance(values, list) else [values] if values else []
            actual = normalize_text(text_content.get(f"stage-text-{field}-{xid(stage['id'])}") if field != "milestone" else text_content.get(f"stage-milestone-{xid(stage['id'])}"))
            if any(normalize_text(value) not in actual for value in values):
                wrong_stage_fields.append(f"{stage['id']}.{field}")
    missing_stage_sequence = []
    for index in range(1, len(stages)):
        source, target = stages[index - 1]["id"], stages[index]["id"]
        sequence_id = f"stage-sequence-{xid(source)}-{xid(target)}"
        dependency_id = f"stage-dependency-{xid(source)}-{xid(target)}"
        if sequence_id not in by_id and dependency_id not in by_id:
            missing_stage_sequence.append([source, target])
    checks.extend([
        {"check": "technical-route stages are continuously numbered in source order", "result": "pass" if not stage_number_errors and not missing_stages and not wrong_stage_labels and not missing_stage_sequence else "fail", "number_errors": stage_number_errors, "missing": missing_stages, "wrong_labels": wrong_stage_labels, "missing_sequence": missing_stage_sequence},
        {"check": "technical route uses populated objective/method/output swimlane cells with exact text", "result": "pass" if not missing_cells and not lane_missing and not wrong_stage_fields else "fail", "missing_cells": missing_cells, "missing_lanes": lane_missing, "wrong_text": wrong_stage_fields},
        {"check": "stage dependencies are valid, evidenced and rendered as directional connectors", "result": "pass" if not bad_dependencies and not missing_dependency_evidence else "fail", "errors": bad_dependencies, "missing_evidence": missing_dependency_evidence},
    ])

    canvas_width, canvas_height = render_info.get("width", 0), render_info.get("height", 0)
    horizontal_text_errors = []
    if any(fonts.measure(line, 25) * TEXT_EXPORT_SCALE > canvas_width - 100 + 0.1 for line in render_info.get("title_lines", [])):
        horizontal_text_errors.append("title-text")
    for element in elements:
        element_id = element.attrib.get("id", "")
        if not (element_id.startswith("legend-flow-label-") or element_id in {"legend-physical-connection-label", "legend-route-dependency"}):
            continue
        try:
            x = float(element.attrib.get("x", "nan"))
            measured = fonts.measure(normalize_text(" ".join(element.itertext())), 12) * TEXT_EXPORT_SCALE
            if not math.isfinite(x) or x < 0 or x + measured > canvas_width + 0.1:
                horizontal_text_errors.append(element_id)
        except (ValueError, TypeError):
            horizontal_text_errors.append(element_id)
    step_outside = [box["id"] for box in render_info.get("step_layout", []) if box["x"] < 0 or box["y"] < 0 or box["x"] + box["w"] > canvas_width or box["y"] + box["h"] > canvas_height]
    stage_outside = [box["id"] for box in render_info.get("stage_layout", []) if box["x"] < 0 or box["y"] < 0 or box["x"] + box["w"] > canvas_width or box["y"] + box["h"] > canvas_height]
    route_bounds = render_info.get("route_bounds")
    route_outside = bool(route_bounds and (route_bounds["left"] < 0 or route_bounds["top"] < 0 or route_bounds["right"] > canvas_width or route_bounds["bottom"] > canvas_height))
    connector_outside = [route["id"] for route in render_info.get("route_paths", []) if any(x < 0 or y < 0 or x > canvas_width or y > canvas_height for x, y in route.get("points", []))]
    legend_collision = render_info.get("content_bottom", 0) > render_info.get("legend_top", canvas_height) + 0.5
    checks.append({"check": "all titles, steps, route cells, dependencies and legends remain within non-overlapping canvas regions", "result": "pass" if not horizontal_text_errors and not step_outside and not stage_outside and not route_outside and not connector_outside and not legend_collision else "fail", "horizontal_text_errors": horizontal_text_errors, "steps_outside": step_outside, "stages_outside": stage_outside, "route_outside": route_outside, "connectors_outside": connector_outside, "legend_collision": legend_collision, "content_bottom": render_info.get("content_bottom"), "legend_top": render_info.get("legend_top")})

    expected_map = ([('part', part['id']) for part in parts] + [('pipe', pipe['id']) for pipe in pipes] + [('step', step['id']) for step in steps] + [('stage', stage['id']) for stage in stages] + [('stage_field', f"{stage['id']}.{field}") for stage in stages for field in ('objective', 'methods', 'outputs', 'milestone') if stage.get(field)] + [('step_transition', f"{step['id']}.{field}.{target}") for step in steps for field in ('next', 'depends_on') for target in step.get(field, [])] + [('stage_dependency', f"{stage['id']}.depends_on.{source}") for stage in stages for source in stage.get('depends_on', [])])
    mapping = render_info.get("data_map", [])
    map_counts = {(item.get("element_type"), item.get("element_id")): 0 for item in mapping}
    for item in mapping:
        key = (item.get("element_type"), item.get("element_id"))
        map_counts[key] = map_counts.get(key, 0) + 1
    mapping_errors = [f"{kind}:{element_id}" for kind, element_id in expected_map if map_counts.get((kind, element_id)) != 1]
    missing_svg_targets = [item.get("svg_id") for item in mapping if item.get("element_type") != "interface" and item.get("svg_id") not in by_id]
    checks.append({"check": "data_map covers every scientific element and resolves to an SVG id", "result": "pass" if not mapping_errors and not missing_svg_targets else "fail", "errors": mapping_errors, "missing_svg_targets": missing_svg_targets, "expected": len(expected_map), "mapped_scientific": sum(1 for item in mapping if item.get('element_type') != 'interface')})
    checks.append({"check": "font selection and substitution recorded", "result": "warning" if fonts.warnings else "pass", **fonts.report()})
    return checks
