#!/usr/bin/env python3
"""Layered, live-text SVG renderer for apparatus, routes, and mechanism-like graphs."""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .fonts import FontMetrics

PALETTE = {
    "ink": "#183B56", "muted": "#5B6B7A", "border": "#A9B8C4", "paper": "#FFFFFF",
    "material": "#007C91", "energy": "#D97706", "signal": "#2F6BFF", "waste": "#795548",
    "recycle": "#7C3AED", "sequence": "#41627D", "dependency": "#41627D", "branch": "#7C3AED",
    "loop": "#7C3AED", "activate": "#18864B", "inhibit": "#B42318", "bind": "#007C91",
    "modify": "#B45309", "transport": "#007C91", "inferred": "#7A8793",
}
STAGE_COLORS = ["#1B6CA8", "#0F766E", "#7C3AED", "#B45309", "#BE3455", "#466A8D"]
KIND_LABELS = {
    "material": "Material flow / 物料", "energy": "Energy / 能量", "signal": "Signal / 信息",
    "waste": "Waste outlet / 排废", "recycle": "Recycle / 回流", "sequence": "Sequence / 顺序",
    "dependency": "Dependency / 依赖", "branch": "Conditional branch / 条件分支", "loop": "Loop / 回环",
    "activate": "Activation / 激活", "inhibit": "Inhibition / 抑制", "bind": "Binding / 结合",
    "modify": "Modification / 修饰", "transport": "Transport / 转运",
}


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _source_text(element: dict[str, Any]) -> str:
    sources = element.get("sources", element.get("source", []))
    if isinstance(sources, dict):
        sources = [sources]
    blocks = []
    for source in sources if isinstance(sources, list) else []:
        locator = source.get("source_id", source.get("source", "unknown"))
        if source.get("page") is not None:
            locator += f" page {source['page']}"
        blocks.append(f"{locator}: {source.get('quote', '')}")
    return "\n".join(blocks)


def _marker_definitions() -> str:
    markers = []
    for kind, color in PALETTE.items():
        if kind not in KIND_LABELS:
            continue
        if kind == "inhibit":
            markers.append(f'<marker id="arrow-inhibit" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="10" markerHeight="10" orient="auto"><path d="M10 1 L10 11" stroke="{color}" stroke-width="2.4"/></marker>')
        else:
            markers.append(f'<marker id="arrow-{kind}" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="9" markerHeight="9" orient="auto"><path d="M1 1 L11 6 L1 11 Z" fill="{color}"/></marker>')
    return "\n".join(markers)


def _node_icon(node_type: str, x: float, y: float, color: str) -> str:
    common = f'stroke="{color}" stroke-width="1.8" fill="#F5FAFC" stroke-linecap="round" stroke-linejoin="round"'
    cx, cy = x + 22, y + 20
    if any(token in node_type for token in ("cylinder", "gas", "supply")):
        return f'<path d="M{x+13} {y+8} Q{cx} {y+2} {x+31} {y+8} L{x+31} {y+36} Q{cx} {y+42} {x+13} {y+36} Z M{x+18} {y+4} L{x+18} {y} L{x+27} {y} L{x+27} {y+4}" {common}/>'
    if any(token in node_type for token in ("pump", "blower", "compressor")):
        return f'<circle cx="{cx}" cy="{cy}" r="17" {common}/><path d="M{x+13} {y+12} L{x+32} {y+20} L{x+13} {y+29} Z" fill="{color}" opacity="0.75"/>'
    if "valve" in node_type:
        return f'<path d="M{x+4} {y+8} L{x+22} {y+20} L{x+4} {y+32} Z M{x+40} {y+8} L{x+22} {y+20} L{x+40} {y+32} Z M{x+22} {y+3} L{x+22} {y+20}" {common}/>'
    if any(token in node_type for token in ("reactor", "vessel", "tank", "reservoir", "receiver", "scrubber", "waste")):
        return f'<path d="M{x+9} {y+5} L{x+9} {y+32} Q{x+9} {y+40} {cx} {y+40} Q{x+35} {y+40} {x+35} {y+32} L{x+35} {y+5} Z M{x+10} {y+25} Q{x+17} {y+21} {x+23} {y+25} T{x+34} {y+25}" {common}/>'
    if any(token in node_type for token in ("condenser", "heat_exchanger", "cooler", "heater", "furnace")):
        return f'<rect x="{x+5}" y="{y+5}" width="34" height="31" rx="5" {common}/><path d="M{x+10} {y+28} L{x+16} {y+13} L{x+23} {y+28} L{x+30} {y+13} L{x+35} {y+25}" fill="none" stroke="{color}" stroke-width="1.8"/>'
    if any(token in node_type for token in ("sensor", "detector", "meter", "monitor")):
        return f'<circle cx="{cx}" cy="{cy}" r="18" {common}/><path d="M{cx} {cy} L{x+31} {y+10} M{x+11} {y+29} Q{cx} {y+37} {x+33} {y+29}" fill="none" stroke="{color}" stroke-width="1.8"/>'
    if any(token in node_type for token in ("filter", "separator", "funnel")):
        return f'<path d="M{x+5} {y+6} L{x+39} {y+6} L{x+27} {y+23} L{x+27} {y+37} L{x+17} {y+37} L{x+17} {y+23} Z" {common}/>'
    if any(token in node_type for token in ("column", "chromatograph")):
        return f'<rect x="{x+12}" y="{y+2}" width="20" height="38" rx="8" {common}/><path d="M{x+14} {y+13} L{x+30} {y+13} M{x+14} {y+23} L{x+30} {y+23} M{x+14} {y+32} L{x+30} {y+32}" stroke="{color}" stroke-width="1.3"/>'
    if any(token in node_type for token in ("sample", "tube", "vial")):
        return f'<path d="M{x+13} {y+4} L{x+31} {y+4} M{x+16} {y+5} L{x+16} {y+31} Q{x+16} {y+40} {cx} {y+40} Q{x+28} {y+40} {x+28} {y+31} L{x+28} {y+5} M{x+17} {y+25} L{x+27} {y+25}" {common}/>'
    return f'<rect x="{x+5}" y="{y+5}" width="34" height="31" rx="7" {common}/><circle cx="{cx}" cy="{cy}" r="5" fill="{color}" opacity="0.7"/>'


def _node_svg(node: dict[str, Any], box: dict[str, Any], color: str, route: bool) -> str:
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    node_type = node.get("type", "generic")
    inferred = node.get("certainty") == "inferred"
    border = PALETTE["inferred"] if inferred else color
    dash = ' stroke-dasharray="7 5"' if inferred else ""
    fill = "#FAFCFD" if route else "#FFFFFF"
    parts = [f'<g id="node-{esc(node["id"])}" data-id="{esc(node["id"])}" data-element-type="node" data-certainty="{esc(node.get("certainty", "explicit"))}">']
    parts.append(f'<title>{esc(node["label"])}</title><desc>{esc(_source_text(node))}</desc>')
    if node_type == "decision" and route:
        points = f'{x+w/2},{y} {x+w},{y+h/2} {x+w/2},{y+h} {x},{y+h/2}'
        parts.append(f'<polygon points="{points}" fill="#FFF9EB" stroke="{border}" stroke-width="1.8"{dash}/>')
    elif node_type == "milestone" and route:
        points = f'{x+14},{y} {x+w-14},{y} {x+w},{y+h/2} {x+w-14},{y+h} {x+14},{y+h} {x},{y+h/2}'
        parts.append(f'<polygon points="{points}" fill="#F2F8F6" stroke="{border}" stroke-width="1.8"{dash}/>')
    else:
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="{border}" stroke-width="1.7"{dash}/>')
        parts.append(f'<path d="M{x+12} {y} L{x+w-12} {y}" stroke="{color}" stroke-width="4" stroke-linecap="round"/>')
    if not route:
        parts.append(_node_icon(node_type, x + w / 2 - 22, y + 8, color))
        label_y = y + 60
    else:
        total_text = len(box.get("label_lines", [])) * 29 + len(box.get("spec_lines", [])) * 20
        label_y = y + max(25, (h - total_text) / 2 + 20)
    for line in box.get("label_lines", []):
        parts.append(f'<text x="{x+w/2}" y="{label_y}" text-anchor="middle" class="node-label">{esc(line)}</text>')
        label_y += 29
    for line in box.get("spec_lines", []):
        parts.append(f'<text x="{x+w/2}" y="{label_y}" text-anchor="middle" class="node-spec">{esc(line)}</text>')
        label_y += 20
    if node.get("step_no") is not None:
        parts.append(f'<circle cx="{x+18}" cy="{y+18}" r="13" fill="{color}"/><text x="{x+18}" y="{y+24}" text-anchor="middle" class="step-badge">{esc(node["step_no"])}</text>')
    if node.get("certainty") == "unspecified_spec":
        parts.append(f'<path d="M{x+w-23} {y+10} L{x+w-14} {y+27} L{x+w-32} {y+27} Z" fill="#B45309"><title>Specification not provided</title></path>')
    for port in box.get("interfaces", {}).values():
        parts.append(f'<circle cx="{port["x"]}" cy="{port["y"]}" r="2.6" fill="#FFFFFF" stroke="{border}" stroke-width="1.2" data-interface="{esc(port["id"])}"/>')
    parts.append("</g>")
    return "\n".join(parts)


def _edge_svg(edge: dict[str, Any], box: dict[str, Any], metrics: FontMetrics) -> tuple[str, dict[str, Any] | None]:
    kind = edge.get("kind", "material")
    color = PALETTE["inferred"] if edge.get("certainty") == "inferred" else PALETTE.get(kind, PALETTE["material"])
    points = " ".join(f"{x},{y}" for x, y in box["points"])
    dashed = kind in {"signal", "recycle", "loop", "dependency"} or edge.get("certainty") == "inferred"
    dash = ' stroke-dasharray="8 6"' if dashed else ""
    width = 3.0 if kind in {"material", "transport", "recycle", "waste"} else 2.3
    marker_end = f' marker-end="url(#arrow-{kind if kind in KIND_LABELS else "material"})"'
    marker_start = f' marker-start="url(#arrow-{kind if kind in KIND_LABELS else "material"})"' if edge.get("direction") == "bidirectional" or kind == "bind" else ""
    source_id, target_id = edge["from"].get("node"), edge["to"].get("node")
    lines = [f'<g id="edge-{esc(edge["id"])}" data-id="{esc(edge["id"])}" data-element-type="edge" data-from="{esc(source_id)}" data-to="{esc(target_id)}" data-kind="{esc(kind)}">', f'<title>{esc(edge.get("label", edge.get("medium", kind)))}</title><desc>{esc(_source_text(edge))}</desc>', f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"{dash}{marker_end}{marker_start}/>']
    label_box = None
    if box.get("label"):
        wrapped = box.get("label_lines") or metrics.wrap(box["label"], 250, 16, 2)[0]
        position = box["label_position"]
        label_box = box.get("label_box")
        if not label_box:
            widths = [metrics.width(line, 16) for line in wrapped]
            rect_w = max(widths, default=0) + 14
            rect_h = len(wrapped) * 20 + 6
            label_box = {"x": position["x"] - rect_w / 2, "y": position["y"] - 16, "w": rect_w, "h": rect_h}
        rect_x, rect_y, rect_w, rect_h = (label_box[key] for key in ("x", "y", "w", "h"))
        anchor = "middle"
        lines.append(f'<rect x="{rect_x}" y="{rect_y}" width="{rect_w}" height="{rect_h}" rx="5" fill="#FFFFFF" opacity="0.96"/>')
        for index, line in enumerate(wrapped):
            font_size = position.get("font_size", 16)
            line_height = 18 if font_size == 14 else 20
            lines.append(f'<text x="{position["x"]}" y="{position["y"] + index * line_height}" text-anchor="{anchor}" class="edge-label" font-size="{font_size}" fill="{color}">{esc(line)}</text>')
    lines.append("</g>")
    return "\n".join(lines), label_box


def render_svg(ir: dict[str, Any], layout: dict[str, Any], font: dict[str, Any], output_path: str | Path) -> dict[str, Any]:
    metrics = FontMetrics(font, 23)
    width, height = layout["width"], layout["height"]
    route = ir["figure_type"] in {"route", "workflow"} or bool(ir.get("stages") or ir.get("lanes"))
    stage_color = {stage["id"]: STAGE_COLORS[index % len(STAGE_COLORS)] for index, stage in enumerate(ir.get("stages", []))}
    output = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="figure-title figure-desc">',
        f'<title id="figure-title">{esc(ir.get("title"))}</title>',
        f'<desc id="figure-desc">Source-bound editable {esc(ir["figure_type"])} diagram. Scientific element evidence is stored in desc elements and element_sources.json.</desc>',
        f'<metadata id="source-ir" encoding="json">{esc(json.dumps(ir, ensure_ascii=False))}</metadata>',
        "<defs>", _marker_definitions(), "</defs>",
        "<style>",
        f"text{{font-family:'{esc(font['family'])}','Noto Sans CJK SC','DejaVu Sans',sans-serif;fill:{PALETTE['ink']}}}",
        ".node-label{font-size:23px;font-weight:600}.node-spec{font-size:16px;fill:#5B6B7A}.edge-label{font-size:16px;font-weight:500}.step-badge{font-size:15px;font-weight:700;fill:#FFFFFF}.small{font-size:15px;fill:#5B6B7A}.panel-title{font-size:18px;font-weight:650}",
        "</style>",
        '<g id="layer-background" data-layer="background">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="{esc(ir["canvas"].get("background", "#FFFFFF"))}"/>',
        f'<text x="{layout["margin"]}" y="52" font-size="32" font-weight="700">{esc(ir.get("title"))}</text>',
    ]
    if ir.get("subtitle"):
        output.append(f'<text x="{layout["margin"]}" y="80" font-size="17" fill="#5B6B7A">{esc(ir["subtitle"])}</text>')
    output.append(f'<text x="{width-layout["margin"]}" y="48" text-anchor="end" class="small">Editable source · evidence-linked · not to engineering scale</text></g>')
    output.append('<g id="layer-zones" data-layer="zones">')
    for zone in layout.get("zones", {}).values():
        output.append(f'<rect id="zone-{esc(zone["id"])}" x="{zone["x"]}" y="{zone["y"]}" width="{zone["w"]}" height="{zone["h"]}" rx="14" fill="#F3F7FA" stroke="#B7C7D3" stroke-width="1.3" stroke-dasharray="6 4"/>')
        output.append(f'<text x="{zone["x"]+12}" y="{zone["y"]+23}" class="panel-title">{esc(zone["label"])}</text>')
    output.append("</g>")
    if route:
        output.append('<g id="layer-swimlanes" data-layer="swimlanes">')
        for index, lane in enumerate(layout.get("lanes", {}).values()):
            fill = "#F7FAFC" if index % 2 == 0 else "#FFFFFF"
            output.append(f'<rect x="{lane["x"]}" y="{lane["y"]}" width="{lane["w"]}" height="{lane["h"]}" fill="{fill}" stroke="#D3DEE6" stroke-width="1"/>')
            for line_index, line in enumerate(lane.get("label_lines", [ir.get("lanes", [])[index].get("label", "Lane")])):
                output.append(f'<text x="{lane["label_x"]}" y="{lane["label_y"] + line_index * 23}" class="panel-title">{esc(line)}</text>')
        for index, stage in enumerate(layout.get("stages", [])):
            color = stage_color.get(stage["id"], STAGE_COLORS[index % len(STAGE_COLORS)])
            output.append(f'<rect x="{stage["x"]}" y="{stage["y"]}" width="{stage["w"]}" height="{stage["h"]}" fill="#F3F7FA" stroke="{color}" stroke-width="1.1"/>')
            output.append(f'<text x="{stage["x"]+stage["w"]/2}" y="{stage["y"]+24}" text-anchor="middle" font-size="20" font-weight="650" fill="{color}">{esc(stage["label"])}</text>')
            if stage.get("milestone"):
                output.append(f'<text x="{stage["x"]+stage["w"]/2}" y="{stage["y"]+46}" text-anchor="middle" class="small">Milestone: {esc(stage["milestone"])}</text>')
        output.append("</g>")
    output.append('<g id="layer-edges" data-layer="edges">')
    edge_label_boxes = {}
    node_map = {node["id"]: node for node in ir["nodes"]}
    for edge in ir["edges"]:
        if edge["id"] not in layout.get("edges", {}):
            continue
        svg, label_box = _edge_svg(edge, layout["edges"][edge["id"]], metrics)
        output.append(svg)
        if label_box:
            edge_label_boxes[edge["id"]] = label_box
    output.append("</g>")
    output.append('<g id="layer-nodes" data-layer="nodes">')
    for node in ir["nodes"]:
        color = stage_color.get(node.get("stage"), PALETTE["material"] if not route else STAGE_COLORS[0])
        output.append(_node_svg(node, layout["nodes"][node["id"]], color, route))
    output.append("</g>")
    if layout.get("steps_panel"):
        panel = layout["steps_panel"]
        output.append('<g id="layer-procedure" data-layer="procedure">')
        output.append(f'<rect x="{panel["x"]}" y="{panel["y"]}" width="{panel["w"]}" height="{panel["h"]}" rx="10" fill="#F7FAFC" stroke="#CBD8E2"/>')
        output.append(f'<text x="{panel["x"]+18}" y="{panel["y"]+27}" class="panel-title">Numbered procedure / 编号步骤（steps.json 同源生成）</text>')
        for entry in panel["entries"]:
            lines, truncated = metrics.wrap(entry["text"], entry["max_width"], 16, 1)
            if truncated:
                layout["warnings"].append({"code": "step_text_truncated", "element_id": entry["id"], "message": "step text was truncated in figure; full text remains in steps.json"})
            output.append(f'<g id="procedure-{esc(entry["id"])}" data-id="{esc(entry["id"])}"><text x="{entry["x"]}" y="{entry["y"]}" font-size="16" font-weight="700" fill="{PALETTE["material"]}">{entry["no"]}.</text><text x="{entry["x"]+34}" y="{entry["y"]}" font-size="16">{esc(lines[0] if lines else "")}</text></g>')
        output.append("</g>")
    used_kinds = []
    for edge in ir["edges"]:
        if edge["kind"] not in used_kinds:
            used_kinds.append(edge["kind"])
    legend = layout["legend"]
    output.append('<g id="layer-legend" data-layer="legend">')
    output.append(f'<rect x="{legend["x"]}" y="{legend["y"]}" width="{legend["w"]}" height="{legend["h"]}" rx="10" fill="#FFFFFF" stroke="#CBD8E2"/>')
    output.append(f'<text x="{legend["x"]+16}" y="{legend["y"]+25}" class="panel-title">Legend / 图例</text>')
    items = used_kinds + (["inferred"] if any(item.get("certainty") == "inferred" for item in ir["nodes"] + ir["edges"]) else [])
    columns = min(4, max(1, len(items)))
    for index, kind in enumerate(items):
        col, row = index % columns, index // columns
        item_x = legend["x"] + 18 + col * (legend["w"] - 36) / columns
        item_y = legend["y"] + 51 + row * 25
        color = PALETTE.get(kind, PALETTE["material"])
        dash = ' stroke-dasharray="7 5"' if kind in {"signal", "recycle", "loop", "dependency", "inferred"} else ""
        marker = "" if kind == "inferred" else f' marker-end="url(#arrow-{kind})"'
        output.append(f'<line x1="{item_x}" y1="{item_y-5}" x2="{item_x+38}" y2="{item_y-5}" stroke="{color}" stroke-width="2.5"{dash}{marker}/><text x="{item_x+49}" y="{item_y}" font-size="15">{esc(KIND_LABELS.get(kind, "Inferred / 推断（灰虚线）"))}</text>')
    output.append(f'<text x="{legend["x"]+16}" y="{legend["y"]+legend["h"]-9}" class="small">Sources: element_sources.json · Geometry: figure.geometry.json · Re-render from intermediate.json</text></g>')
    output.append("</svg>")
    Path(output_path).write_text("\n".join(output) + "\n", encoding="utf-8", newline="\n")
    layout["edge_label_boxes"] = edge_label_boxes
    return {"bytes": Path(output_path).stat().st_size, "live_text": True, "embedded_raster": False, "node_count": len(ir["nodes"]), "edge_count": len(ir["edges"])}
