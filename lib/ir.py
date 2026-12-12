#!/usr/bin/env python3
"""Normalization and semantic validation of the editable figure intermediate representation."""
from __future__ import annotations

import copy
import re
from typing import Any

from .sources import verify_quote

FIGURE_TYPES = {"apparatus", "route", "workflow", "mechanism", "hybrid"}
FLOW_KINDS = {"material", "energy", "signal", "waste", "recycle", "sequence", "dependency", "branch", "loop", "activate", "inhibit", "bind", "modify", "transport"}
SIDES = {"left", "right", "top", "bottom"}
NUMBER_RE = re.compile(r"(?<![A-Za-z_])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def element_sources(element: dict[str, Any]) -> list[dict[str, Any]]:
    values = element.get("sources")
    if values is None:
        values = element.get("source", element.get("evidence", []))
    if isinstance(values, dict):
        return [values]
    if isinstance(values, list):
        return [item for item in values if isinstance(item, dict)]
    return []


def _normalize_end(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        if ":" in value:
            node, interface = value.rsplit(":", 1)
            return {"node": node, "interface": interface}
        return {"node": value}
    if isinstance(value, dict):
        return {
            "node": value.get("node", value.get("part", value.get("id"))),
            "interface": value.get("interface", value.get("port")),
        }
    return {"node": None, "interface": None}


def normalize_ir(raw: dict[str, Any]) -> dict[str, Any]:
    ir = copy.deepcopy(raw)
    ir.setdefault("schema_version", "1.0")
    figure_type = str(ir.get("figure_type", ir.get("type", "apparatus"))).lower()
    if figure_type == "technical_route":
        figure_type = "route"
    ir["figure_type"] = figure_type
    ir.setdefault("title", "Untitled source-bound figure")
    ir.setdefault("language", "zh-CN")
    canvas = ir.setdefault("canvas", {})
    canvas.setdefault("width", 1600)
    canvas.setdefault("height", 1000)
    canvas.setdefault("margin", 48)
    canvas.setdefault("background", "#FFFFFF")
    canvas.setdefault("auto_expand", True)
    nodes = ir.get("nodes", ir.get("parts", []))
    edges = ir.get("edges", ir.get("pipes", ir.get("connections", [])))
    ir["nodes"] = nodes if isinstance(nodes, list) else []
    ir["edges"] = edges if isinstance(edges, list) else []
    ir.pop("parts", None)
    ir.pop("pipes", None)
    ir.pop("connections", None)
    for index, node in enumerate(ir["nodes"]):
        node["id"] = str(node.get("id", f"node_{index + 1}"))
        node["label"] = str(node.get("label", node.get("name", node["id"])))
        node["type"] = str(node.get("type", node.get("kind", "generic"))).lower()
        node.setdefault("specs", [])
        if isinstance(node["specs"], str):
            node["specs"] = [node["specs"]]
        if node.get("stage") is None and node.get("stage_id") is not None:
            node["stage"] = node["stage_id"]
        node.setdefault("order", index)
        interfaces = node.get("interfaces", [])
        if isinstance(interfaces, dict):
            interfaces = [dict(spec, id=key) if isinstance(spec, dict) else {"id": key, "side": spec} for key, spec in interfaces.items()]
        node["interfaces"] = interfaces
        for port_index, port in enumerate(interfaces):
            port["id"] = str(port.get("id", f"port_{port_index + 1}"))
            port.setdefault("side", "right")
            port.setdefault("offset", 0.5)
        node["certainty"] = str(node.get("certainty", "explicit"))
    for index, edge in enumerate(ir["edges"]):
        edge["id"] = str(edge.get("id", f"edge_{index + 1}"))
        edge["from"] = _normalize_end(edge.get("from", edge.get("src")))
        edge["to"] = _normalize_end(edge.get("to", edge.get("dst")))
        edge["kind"] = str(edge.get("kind", "sequence" if figure_type in {"route", "workflow"} else "material")).lower()
        edge.setdefault("direction", "forward")
        edge.setdefault("certainty", "explicit")
        edge.setdefault("route", "auto")
    for collection_name in ("stages", "lanes", "zones"):
        ir.setdefault(collection_name, [])
        for index, item in enumerate(ir[collection_name]):
            item["id"] = str(item.get("id", f"{collection_name[:-1]}_{index + 1}"))
            item["label"] = str(item.get("label", item.get("name", item["id"])))
            item.setdefault("order", index)
    steps = ir.setdefault("steps", [])
    steps.sort(key=lambda item: (float(item.get("order", item.get("no", 0))), str(item.get("id", ""))))
    for index, step in enumerate(steps, start=1):
        if "no" in step:
            step["source_no"] = step["no"]
        step["no"] = index
        step["id"] = str(step.get("id", f"step_{index}"))
        step["text"] = str(step.get("text", step.get("label", "")))
        step.setdefault("part_ids", step.get("node_ids", []))
    ir.setdefault("annotations", [])
    ir.setdefault("omissions", [])
    ir.setdefault("uncertainty", [])
    ir.setdefault("encodings", {})
    inferred = [item for item in ir["nodes"] + ir["edges"] if item.get("certainty") == "inferred"]
    known = {str(item.get("element_id")) for item in ir["uncertainty"] if isinstance(item, dict)}
    for item in inferred:
        if item["id"] not in known:
            ir["uncertainty"].append({
                "element_id": item["id"],
                "kind": "inferred_relation_or_layout",
                "message": "Agent marked this element inferred; dashed grey rendering distinguishes it from explicit source statements.",
            })
    return ir


def _issue(issues: list[dict[str, Any]], severity: str, code: str, message: str, element_id: str | None = None) -> None:
    item = {"severity": severity, "code": code, "message": message}
    if element_id:
        item["element_id"] = element_id
    issues.append(item)


def _numeric_tokens(element: dict[str, Any]) -> list[str]:
    fragments: list[str] = []
    for key in ("label", "medium", "conditions", "condition", "text", "method", "output", "milestone"):
        if isinstance(element.get(key), str):
            fragments.append(element[key])
    specs = element.get("specs", [])
    if isinstance(specs, list):
        fragments.extend(str(item) for item in specs)
    tokens = []
    for fragment in fragments:
        tokens.extend(NUMBER_RE.findall(fragment))
    return tokens


def validate_ir(ir: dict[str, Any], materials_index: dict[str, Any], require_evidence: bool = True) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if ir.get("figure_type") not in FIGURE_TYPES:
        _issue(issues, "error", "figure_type", f"unsupported figure_type {ir.get('figure_type')!r}")
    nodes = ir.get("nodes", [])
    edges = ir.get("edges", [])
    if not nodes:
        _issue(issues, "error", "no_nodes", "IR contains no scientific nodes")
    node_map: dict[str, dict[str, Any]] = {}
    for node in nodes:
        node_id = node.get("id")
        if not node_id or not node.get("label"):
            _issue(issues, "error", "node_identity", "every node needs non-empty id and label", str(node_id))
        if node_id in node_map:
            _issue(issues, "error", "duplicate_node", f"duplicate node id {node_id}", str(node_id))
        else:
            node_map[node_id] = node
        ports = node.get("interfaces", [])
        port_ids = set()
        for port in ports:
            if port.get("id") in port_ids:
                _issue(issues, "error", "duplicate_interface", f"duplicate interface {port.get('id')} on {node_id}", str(node_id))
            port_ids.add(port.get("id"))
            if port.get("side") not in SIDES:
                _issue(issues, "error", "interface_side", f"invalid side on {node_id}:{port.get('id')}", str(node_id))
            try:
                offset = float(port.get("offset", 0.5))
                if not 0 <= offset <= 1:
                    raise ValueError
            except (TypeError, ValueError):
                _issue(issues, "error", "interface_offset", f"offset must be in [0,1] on {node_id}:{port.get('id')}", str(node_id))
    edge_ids = set()
    connected = set()
    for edge in edges:
        edge_id = edge.get("id")
        if edge_id in edge_ids:
            _issue(issues, "error", "duplicate_edge", f"duplicate edge id {edge_id}", str(edge_id))
        edge_ids.add(edge_id)
        if edge.get("kind") not in FLOW_KINDS:
            _issue(issues, "error", "flow_kind", f"unsupported edge kind {edge.get('kind')}", str(edge_id))
        for end_name in ("from", "to"):
            end = edge.get(end_name, {})
            node_id = end.get("node")
            if node_id not in node_map:
                _issue(issues, "error", "missing_endpoint", f"{edge_id}.{end_name} references missing node {node_id}", str(edge_id))
                continue
            connected.add(node_id)
            port_id = end.get("interface")
            needs_port = ir.get("figure_type") in {"apparatus", "hybrid"} and edge.get("kind") in {"material", "energy", "signal", "waste", "recycle", "transport"}
            if needs_port and not port_id:
                _issue(issues, "error", "missing_interface", f"{edge_id}.{end_name} must name an interface for apparatus flow", str(edge_id))
            if port_id:
                port_ids = {port.get("id") for port in node_map[node_id].get("interfaces", [])}
                if port_id not in port_ids:
                    _issue(issues, "error", "unknown_interface", f"{edge_id}.{end_name} references {node_id}:{port_id}, which is not declared", str(edge_id))
        if edge.get("direction") not in {"forward", "bidirectional"}:
            _issue(issues, "error", "direction", f"invalid direction on {edge_id}", str(edge_id))
    for node in nodes:
        if node["id"] not in connected and not node.get("standalone", False):
            _issue(issues, "error", "disconnected_node", f"node {node['id']} is disconnected; set standalone=true only with a documented reason", node["id"])
    stage_ids = {stage["id"] for stage in ir.get("stages", [])}
    lane_ids = {lane["id"] for lane in ir.get("lanes", [])}
    for node in nodes:
        if node.get("stage") is not None and stage_ids and node["stage"] not in stage_ids:
            _issue(issues, "error", "unknown_stage", f"node {node['id']} references unknown stage {node['stage']}", node["id"])
        if node.get("lane") is not None and lane_ids and node["lane"] not in lane_ids:
            _issue(issues, "error", "unknown_lane", f"node {node['id']} references unknown lane {node['lane']}", node["id"])
    for node in nodes:
        if node.get("type") == "decision":
            outgoing = [edge for edge in edges if edge["from"].get("node") == node["id"]]
            if len(outgoing) > 1:
                for edge in outgoing:
                    if not str(edge.get("condition", "")).strip():
                        _issue(issues, "error", "decision_condition", f"decision branch {edge['id']} lacks condition", edge["id"])
    for index, step in enumerate(ir.get("steps", []), start=1):
        if step.get("no") != index:
            _issue(issues, "error", "step_number", f"step numbering is not continuous at {step.get('id')}", step.get("id"))
        for node_id in step.get("part_ids", []):
            if node_id not in node_map:
                _issue(issues, "error", "step_node", f"step {step['id']} references missing node {node_id}", step["id"])
    scientific_elements = list(nodes) + list(edges) + list(ir.get("steps", []))
    for stage in ir.get("stages", []):
        if element_sources(stage) or not stage.get("derived_from"):
            scientific_elements.append(stage)
    for element in scientific_elements:
        element_id = str(element.get("id", "unknown"))
        sources = element_sources(element)
        if require_evidence and not sources:
            _issue(issues, "error", "missing_evidence", f"{element_id} lacks source locator and verbatim quote", element_id)
        quotes = []
        for source in sources:
            if not source.get("source_id") and not source.get("source"):
                _issue(issues, "error", "source_locator", f"{element_id} evidence lacks source_id", element_id)
                continue
            if source.get("page") is None and not source.get("line") and not source.get("section") and not source.get("field"):
                _issue(issues, "warning", "weak_locator", f"{element_id} evidence has no page/line/section/field", element_id)
            valid, detail = verify_quote(source, materials_index)
            if not valid:
                _issue(issues, "error", "quote_mismatch", f"{element_id}: {detail}", element_id)
            else:
                quotes.append(str(source.get("quote", "")))
        for token in _numeric_tokens(element):
            if quotes and not any(token in quote for quote in quotes):
                _issue(issues, "error", "number_not_in_evidence", f"{element_id}: numeric value {token!r} absent from its evidence quote", element_id)
    for omission in ir.get("omissions", []):
        if not str(omission.get("reason", "")).strip():
            _issue(issues, "error", "omission_reason", "every omitted source element needs a reason")
    return issues


def errors(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in issues if item.get("severity") == "error"]
