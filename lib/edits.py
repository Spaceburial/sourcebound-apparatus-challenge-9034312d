"""Targeted source-preserving SVG edits with evidence-gated scientific text changes."""
from __future__ import annotations

import copy
import hashlib
import io
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .evidence import label_supported, make_evidence, resolve_evidence
from .svg import evidence_desc


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _element_text(element: ET.Element) -> str:
    return "".join(element.itertext())


def _find(root: ET.Element, target: str) -> ET.Element | None:
    wanted = target.lstrip("#")
    matches = [element for element in root.iter() if element.attrib.get("id") == wanted]
    if len(matches) > 1:
        raise ValueError(f"target id {wanted!r} is duplicated in the source SVG")
    return matches[0] if matches else None


def _visible_text(element: ET.Element) -> str:
    parts: list[str] = []

    def collect(current: ET.Element, metadata: bool = False) -> None:
        if not isinstance(current.tag, str):
            return
        in_metadata = metadata or _local(current.tag) in {"title", "desc", "metadata"}
        if not in_metadata and current.text:
            parts.append(current.text)
        for child in list(current):
            collect(child, in_metadata)
            if not in_metadata and isinstance(child.tag, str) and child.tail:
                parts.append(child.tail)

    collect(element)
    return "".join(parts)


def _set_text(element: ET.Element, value: str) -> None:
    text_targets = [child for child in element.iter() if _local(child.tag) == "text"]
    if _local(element.tag) == "text":
        text_targets = [element]
    if len(text_targets) != 1:
        raise ValueError("set_text requires exactly one editable SVG text element in the target")
    target = text_targets[0]
    tspans = [child for child in target.iter() if _local(child.tag) == "tspan"]
    positioned = next((child for child in tspans if "x" in child.attrib or "y" in child.attrib), tspans[0] if tspans else None)

    def clear_visible(current: ET.Element, metadata: bool = False) -> None:
        if not isinstance(current.tag, str):
            return
        in_metadata = metadata or _local(current.tag) in {"title", "desc", "metadata"}
        if not in_metadata:
            current.text = None
        for child in list(current):
            clear_visible(child, in_metadata)
            if not in_metadata and isinstance(child.tag, str):
                child.tail = None

    clear_visible(target)
    if positioned is not None:
        # Preserve all nested span IDs/attributes and the first positioned span's x/y/style.
        positioned.text = value
    else:
        target.text = value


def _resolve_path(raw_path: str, case_dir: str) -> Path | None:
    path = Path(raw_path)
    candidates = [path] if path.is_absolute() else [Path(case_dir) / path, Path("/input") / path]
    return next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)


def _svg_canvas_dimensions(root: ET.Element) -> tuple[float, float]:
    dimensions = {}
    for key in ("width", "height"):
        match = re.fullmatch(r"\s*([+]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?:px)?\s*", root.attrib.get(key, ""), re.I)
        if match and float(match.group(1)) > 0:
            dimensions[key] = float(match.group(1))
    if len(dimensions) == 2:
        return dimensions["width"], dimensions["height"]
    view_box = root.attrib.get("viewBox", "")
    numbers = re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", view_box)
    if len(numbers) == 4 and float(numbers[2]) > 0 and float(numbers[3]) > 0:
        return float(numbers[2]), float(numbers[3])
    if view_box.strip():
        raise ValueError("invalid SVG viewBox: cannot establish a reliable source aspect ratio")
    return dimensions.get("width", 1200.0), dimensions.get("height", 800.0)


def apply_source_edit(graph: dict[str, Any], bundle: dict[str, Any], out: str | Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]], list[str]]:
    output = Path(out)
    operations = graph.get("operations") or []
    changes: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    uncertainty: list[str] = []
    source_value = graph.get("source_svg") or graph.get("editable_source")
    source_path = _resolve_path(str(source_value), bundle["case_dir"]) if source_value else None
    if source_path is None:
        issues.append({"field": "graph.source_svg", "reason": "source-preserving edit requires a readable existing SVG file"})
        return {}, changes, evidence_rows, checks, issues, uncertainty
    original_bytes = source_path.read_bytes()
    original_text = original_bytes.decode("utf-8-sig", errors="strict")
    try:
        namespaces = dict(re.findall(r"xmlns:([A-Za-z0-9_.-]+)=[\"']([^\"']+)[\"']", original_text))
        for prefix, uri in namespaces.items():
            ET.register_namespace(prefix, uri)
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        root = ET.fromstring(original_text, parser=parser)
    except (ET.ParseError, ValueError) as exc:
        issues.append({"field": "graph.source_svg", "reason": f"source SVG is not parseable XML: {exc}"})
        return {}, changes, evidence_rows, checks, issues, uncertainty
    if _local(root.tag) != "svg":
        issues.append({"field": "graph.source_svg", "reason": "editable source root is not an SVG element"})
        return {}, changes, evidence_rows, checks, issues, uncertainty
    working = copy.deepcopy(root)
    before_ids = {element.attrib["id"] for element in root.iter() if element.attrib.get("id")}
    before_layers = {element.attrib["id"] for element in root.iter() if _local(element.tag) == "g" and element.attrib.get("id")}
    deleted_ids: set[str] = set()
    applied_ids: set[str] = set()
    allowed_attributes = {"fill", "stroke", "stroke-width", "opacity", "fill-opacity", "font-size", "font-family", "font-style", "class", "rx", "ry"}

    for index, operation in enumerate(operations, 1):
        if not isinstance(operation, dict):
            issues.append({"field": f"graph.operations[{index}]", "reason": "edit operation is not an object; skipped"})
            continue
        op = str(operation.get("op") or operation.get("type") or operation.get("operation") or "").casefold()
        op = {"text": "set_text", "attribute": "set_attribute"}.get(op, op)
        target_id = str(operation.get("target") or operation.get("target_id") or operation.get("id") or "")
        try:
            target = _find(working, target_id)
        except ValueError as exc:
            issues.append({"field": f"graph.operations[{index}].target", "reason": str(exc)})
            continue
        if target is None:
            issues.append({"field": f"graph.operations[{index}].target", "reason": f"target id {target_id!r} not found; operation skipped"})
            continue
        if target_id in applied_ids and op in ("delete", "remove"):
            continue
        reason = str(operation.get("reason") or bundle.get("task", "")[:500])
        old = _visible_text(target) if op in ("set_text", "update_text", "change_label") else target.attrib.get(str(operation.get("attribute")))
        try:
            if op in ("set_text", "update_text", "change_label"):
                value = str(operation.get("value") if operation.get("value") is not None else operation.get("text") or "")
                raw_evidence = operation.get("evidence")
                ev = resolve_evidence(raw_evidence, bundle)
                if isinstance(raw_evidence, dict) and str(raw_evidence.get("source") or "") == "task" and str(raw_evidence.get("quote") or "") in str(bundle.get("task") or ""):
                    ev = dict(raw_evidence)
                    ev.update({"valid": True, "exact": True, "normalized": True, "page": raw_evidence.get("page", "task")})
                if not value or not ev.get("valid") or not label_supported(value, ev):
                    issues.append({"field": f"graph.operations[{index}].evidence", "reason": "scientific text replacement requires a source quote containing the new text; operation skipped"})
                    continue
                _set_text(target, value)
                observed = _visible_text(target)
                if observed != value:
                    raise ValueError(f"visible text verification failed: expected {value!r}, observed {observed!r}")
                checks.append({"check": f"visible text exactly replaced for {target_id}", "result": "pass", "after": observed})
                target.attrib["data-evidence-source"] = str(ev.get("source", ""))
                target.attrib["data-evidence-page"] = str(ev.get("page", ""))
                evidence_rows.append(make_evidence(f"edited text {target_id} to {value}", ev, "edit", target_id))
                changes.append({"file": "figure.svg", "operation": op, "target": target_id, "before": old, "after": value, "reason": reason, "evidence": {k: ev.get(k) for k in ("source", "page", "row", "field", "quote") if ev.get(k) is not None}})
            elif op in ("set_attribute", "style", "set_style"):
                attribute = str(operation.get("attribute") or operation.get("name") or "")
                value = str(operation.get("value") if operation.get("value") is not None else operation.get("style") or "")
                if attribute not in allowed_attributes:
                    issues.append({"field": f"graph.operations[{index}].attribute", "reason": f"attribute {attribute!r} is not in the safe editable whitelist; operation skipped"})
                    continue
                target.attrib[attribute] = value
                changes.append({"file": "figure.svg", "operation": "set_attribute", "target": target_id, "attribute": attribute, "before": old, "after": value, "reason": reason})
            elif op == "move":
                if _local(target.tag) != "g" or operation.get("layout_only") is not True:
                    issues.append({"field": f"graph.operations[{index}].layout_only", "reason": "move is restricted to an entire group explicitly marked layout_only; data marks, paths and scientific geometry must be rebuilt from graph"})
                    continue
                dx, dy = float(operation.get("dx", 0)), float(operation.get("dy", 0))
                previous = target.attrib.get("transform", "")
                target.attrib["transform"] = f"translate({dx:g} {dy:g}) {previous}".strip()
                changes.append({"file": "figure.svg", "operation": "move", "target": target_id, "before": previous, "after": target.attrib["transform"], "reason": reason})
            elif op in ("delete", "remove"):
                parent = next((candidate for candidate in working.iter() if target in list(candidate)), None)
                if parent is None:
                    raise ValueError("cannot delete SVG root")
                parent.remove(target)
                deleted_ids.update(element.attrib["id"] for element in target.iter() if element.attrib.get("id"))
                changes.append({"file": "figure.svg", "operation": "delete", "target": target_id, "before": old, "after": None, "reason": reason})
            else:
                issues.append({"field": f"graph.operations[{index}].op", "reason": f"unsupported edit operation {op!r}; skipped"})
                continue
            applied_ids.add(target_id)
        except (ValueError, TypeError) as exc:
            issues.append({"field": f"graph.operations[{index}]", "reason": f"edit operation failed safely: {exc}"})

    after_ids = {element.attrib["id"] for element in working.iter() if element.attrib.get("id")}
    after_layers = {element.attrib["id"] for element in working.iter() if _local(element.tag) == "g" and element.attrib.get("id")}
    remaining_text = sum(1 for element in working.iter() if _local(element.tag) == "text")
    preserved = before_ids - deleted_ids
    retention = len(preserved & after_ids) / len(preserved) if preserved else 1.0
    checks.extend([
        {"check": "source SVG element id retention", "result": "pass" if retention == 1.0 else "fail", "retention": retention, "deleted_ids": sorted(deleted_ids)},
        {"check": "source SVG layer retention", "result": "pass" if before_layers <= after_layers | deleted_ids else "fail", "before": len(before_layers), "after": len(after_layers)},
        {"check": "edited source retains editable text", "result": "pass" if remaining_text > 0 else "warning", "text_elements": remaining_text},
        {"check": "requested operations applied", "result": "pass" if changes and not issues else "warning" if changes else "fail", "applied": len(changes), "requested": len(operations)},
        {"check": "targeted edit scope recorded", "result": "pass", "detail": "Unchanged content is preserved from the original SVG; checks address requested operations, supplied edit evidence, structure retention and exports, not a new full scientific audit of old content."},
    ])
    content = ET.tostring(working, encoding="unicode", xml_declaration=False)
    content = '<?xml version="1.0" encoding="UTF-8"?>\n' + content + "\n"
    (output / "figure.svg").write_text(content, encoding="utf-8", newline="\n")
    before_hash = hashlib.sha256(original_bytes).hexdigest()
    after_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    canvas_width, canvas_height = _svg_canvas_dimensions(root)
    info = {"width": canvas_width, "height": canvas_height, "layout": [], "data_map": [], "warnings": [], "renderer": "source_preserving_svg_edit", "source_edit": {"path": str(source_path), "sha256_before": before_hash, "sha256_after": after_hash, "ids_before": len(before_ids), "ids_after": len(after_ids), "text_elements_after": remaining_text}}
    return info, changes, evidence_rows, checks, issues, uncertainty
