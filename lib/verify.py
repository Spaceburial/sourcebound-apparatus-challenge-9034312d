#!/usr/bin/env python3
"""Cross-artifact checks; technical checks never claim scientific truth beyond their scope."""
from __future__ import annotations

import json
from itertools import combinations
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .layout import segment_hits_rect


def _check(checks: list[dict[str, Any]], name: str, passed: bool | None, detail: str, severity: str = "required") -> None:
    result = "pass" if passed is True else ("fail" if passed is False else "not_checked")
    checks.append({"check": name, "result": result, "detail": detail, "severity": severity})


def _boxes_overlap(a: dict[str, Any], b: dict[str, Any], gap: float = 0.0) -> bool:
    return not (a["x"] + a["w"] + gap <= b["x"] or b["x"] + b["w"] + gap <= a["x"] or a["y"] + a["h"] + gap <= b["y"] or b["y"] + b["h"] + gap <= a["y"])


def verify_artifacts(ir: dict[str, Any], layout: dict[str, Any], svg_path: str | Path, export_result: dict[str, Any], semantic_issues: list[dict[str, Any]], font: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    semantic_errors = [item for item in semantic_issues if item.get("severity") == "error"]
    semantic_warnings = [item for item in semantic_issues if item.get("severity") == "warning"]
    _check(checks, "IR semantic and evidence validation", not semantic_errors, f"{len(semantic_errors)} errors; {len(semantic_warnings)} warnings")
    svg_ids = set()
    live_text = 0
    raster_images = 0
    metadata_matches = False
    layers = set()
    try:
        root = ET.parse(svg_path).getroot()
        for element in root.iter():
            tag = element.tag.rsplit("}", 1)[-1]
            if element.attrib.get("data-id"):
                svg_ids.add(element.attrib["data-id"])
            if tag == "text":
                live_text += 1
            if tag == "image":
                raster_images += 1
            if element.attrib.get("data-layer"):
                layers.add(element.attrib["data-layer"])
            if element.attrib.get("id") == "source-ir" and element.text:
                metadata_matches = json.loads(element.text) == ir
        _check(checks, "SVG live text and no flattened raster", live_text > 0 and raster_images == 0, f"{live_text} text elements; {raster_images} embedded raster images")
        expected_ids = {item["id"] for item in ir["nodes"] + ir["edges"]}
        _check(checks, "SVG↔IR scientific element IDs", expected_ids.issubset(svg_ids), f"missing IDs: {sorted(expected_ids-svg_ids)}")
        _check(checks, "Embedded source IR round-trip", metadata_matches, "metadata/source-ir equals intermediate.json")
        required_layers = {"background", "edges", "nodes", "legend"}
        _check(checks, "Editable SVG layers", required_layers.issubset(layers), f"layers: {sorted(layers)}")
    except Exception as exc:
        _check(checks, "SVG XML parse", False, f"{type(exc).__name__}: {exc}")
    nodes = layout.get("nodes", {})
    collisions = []
    for first, second in combinations(sorted(nodes), 2):
        if _boxes_overlap(nodes[first], nodes[second]):
            collisions.append([first, second])
    _check(checks, "Node non-overlap", not collisions, f"overlapping node pairs: {collisions}")
    non_orthogonal = []
    dangling = []
    pipe_collisions = []
    out_of_bounds = []
    out_of_bounds_nodes = []
    for node_id, box in nodes.items():
        if box["x"] < -0.01 or box["y"] < -0.01 or box["x"] + box["w"] > layout["width"] + 0.01 or box["y"] + box["h"] > layout["height"] + 0.01:
            out_of_bounds_nodes.append(node_id)
    for edge in ir["edges"]:
        edge_box = layout.get("edges", {}).get(edge["id"])
        if not edge_box:
            dangling.append(edge["id"])
            continue
        points = edge_box["points"]
        if len(points) < 2:
            dangling.append(edge["id"])
            continue
        for a, b in zip(points, points[1:]):
            if abs(a[0] - b[0]) > 0.01 and abs(a[1] - b[1]) > 0.01:
                non_orthogonal.append(edge["id"])
            for x, y in (a, b):
                if x < -0.01 or y < -0.01 or x > layout["width"] + 0.01 or y > layout["height"] + 0.01:
                    out_of_bounds.append(edge["id"])
        source_node, target_node = edge["from"].get("node"), edge["to"].get("node")
        source_box = nodes.get(source_node, {})
        target_box = nodes.get(target_node, {})
        if not points or not source_box or not target_box:
            continue
        source_port = source_box.get("interfaces", {}).get(edge["from"].get("interface"), edge_box["source_port"])
        target_port = target_box.get("interfaces", {}).get(edge["to"].get("interface"), edge_box["target_port"])
        if abs(points[0][0] - source_port["x"]) > 0.02 or abs(points[0][1] - source_port["y"]) > 0.02 or abs(points[-1][0] - target_port["x"]) > 0.02 or abs(points[-1][1] - target_port["y"]) > 0.02:
            dangling.append(edge["id"])
        for segment_index, (a, b) in enumerate(zip(points, points[1:])):
            for node_id, node_box in nodes.items():
                if node_id == source_node and segment_index == 0:
                    continue
                if node_id == target_node and segment_index == len(points) - 2:
                    continue
                rect = {key: node_box[key] for key in ("x", "y", "w", "h")}
                if segment_hits_rect(a, b, rect):
                    pipe_collisions.append({"edge": edge["id"], "node": node_id, "segment": segment_index})
    _check(checks, "Orthogonal pipe geometry", not non_orthogonal, f"non-orthogonal edges: {sorted(set(non_orthogonal))}")
    _check(checks, "Pipe endpoint closure", not dangling, f"dangling or disconnected edges: {sorted(set(dangling))}; closure={100*(len(ir['edges'])-len(set(dangling)))/max(1,len(ir['edges'])):.1f}%")
    _check(checks, "Pipes do not cross component interiors", not pipe_collisions, json.dumps(pipe_collisions, ensure_ascii=False))
    _check(checks, "Canvas bounds", not out_of_bounds and not out_of_bounds_nodes, f"out-of-bounds edges: {sorted(set(out_of_bounds))}; out-of-bounds nodes: {out_of_bounds_nodes}")
    label_collisions = []
    for edge_id, label_box in layout.get("edge_label_boxes", {}).items():
        for node_id, node_box in nodes.items():
            if _boxes_overlap(label_box, node_box):
                label_collisions.append({"label": edge_id, "node": node_id})
    _check(checks, "Edge labels avoid nodes", not label_collisions, json.dumps(label_collisions, ensure_ascii=False), severity="warning")
    serious_layout_codes = {"canvas_overflow", "lane_overflow", "text_truncated", "step_text_truncated", "routing_fallback", "unroutable_endpoint"}
    layout_errors = [item for item in layout.get("warnings", []) if item.get("code") in serious_layout_codes]
    _check(checks, "Layout overflow and routing status", not layout_errors, json.dumps(layout_errors, ensure_ascii=False))
    steps = ir.get("steps", [])
    continuous = all(step.get("no") == index for index, step in enumerate(steps, start=1))
    _check(checks, "Continuous procedure numbering", continuous, f"{len(steps)} steps generated from one steps.json source")
    scientific = list(ir["nodes"]) + list(ir["edges"]) + list(steps)
    sourced = sum(1 for item in scientific if item.get("sources", item.get("source")))
    _check(checks, "Scientific element evidence coverage", sourced == len(scientific), f"{sourced}/{len(scientific)} nodes/edges/steps have source mappings")
    omissions_valid = all(str(item.get("reason", "")).strip() for item in ir.get("omissions", []))
    _check(checks, "Documented omissions", omissions_valid, f"{len(ir.get('omissions', []))} omissions registered")
    _check(checks, "PDF export", export_result.get("pdf_check", {}).get("valid") is True, json.dumps(export_result.get("pdf_check", {}), ensure_ascii=False))
    _check(checks, "Rendered PNG non-blank", export_result.get("preview_check", {}).get("status") == "pass", json.dumps(export_result.get("preview_check", {}), ensure_ascii=False))
    font_check = export_result.get("font_check", {})
    _check(checks, "PDF font embedding", font_check.get("status") == "pass", font_check.get("detail", "") + ("; " + "; ".join(font.get("notes", [])) if font.get("notes") else ""))
    consistency = {
        "status": "pass" if not any(item["result"] == "fail" and item.get("severity") == "required" for item in checks) else "fail",
        "semantic_issues": semantic_issues,
        "layout_warnings": layout.get("warnings", []),
        "node_collisions": collisions,
        "pipe_collisions": pipe_collisions,
        "dangling_edges": sorted(set(dangling)),
        "out_of_bounds_nodes": out_of_bounds_nodes,
        "source_coverage": {"mapped": sourced, "total": len(scientific)},
        "note": "Passing technical checks does not replace native scientific judgement of source interpretation.",
    }
    return checks, consistency
