#!/usr/bin/env python3
"""Source-preserving IR and SVG edit operations with explicit change records."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


def _collection(ir: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    mapping = {"node": "nodes", "edge": "edges", "step": "steps", "stage": "stages", "lane": "lanes", "zone": "zones"}
    return ir.setdefault(mapping[kind], [])


def apply_ir_edits(original: dict[str, Any], edits: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ir = copy.deepcopy(original)
    change_log = []
    for index, operation in enumerate(edits.get("operations", []), start=1):
        op = str(operation.get("op", "")).lower()
        reason = str(operation.get("reason", "user-requested edit"))
        record = {"sequence": index, "operation": op, "reason": reason}
        if operation.get("source"):
            record["source"] = operation["source"]
        if op in {"set_canvas", "update_canvas"}:
            before = copy.deepcopy(ir.get("canvas", {}))
            ir.setdefault("canvas", {}).update(operation.get("set", {}))
            record.update({"target": "canvas", "before": before, "after": ir["canvas"]})
        elif op in {"add_uncertainty", "add_note"}:
            item = operation.get("value", operation.get("uncertainty", {}))
            ir.setdefault("uncertainty", []).append(item)
            record.update({"target": "uncertainty", "after": item})
        else:
            pieces = op.split("_", 1)
            if len(pieces) != 2 or pieces[0] not in {"add", "update", "remove"}:
                raise ValueError(f"unsupported edit operation: {op}")
            action, kind = pieces
            if kind not in {"node", "edge", "step", "stage", "lane", "zone"}:
                raise ValueError(f"unsupported edit target: {kind}")
            collection = _collection(ir, kind)
            target_id = str(operation.get("id", operation.get("target", "")))
            position = next((idx for idx, item in enumerate(collection) if str(item.get("id")) == target_id), None)
            if action == "add":
                value = copy.deepcopy(operation.get(kind, operation.get("value")))
                if not isinstance(value, dict) or not value.get("id"):
                    raise ValueError(f"add_{kind} requires an object with id")
                if any(str(item.get("id")) == str(value["id"]) for item in collection):
                    raise ValueError(f"cannot add duplicate {kind} id {value['id']}")
                collection.append(value)
                record.update({"target": value["id"], "after": value})
            elif position is None:
                raise ValueError(f"{op}: target {target_id!r} not found")
            elif action == "update":
                before = copy.deepcopy(collection[position])
                changes = operation.get("set", operation.get("changes", {}))
                if not isinstance(changes, dict) or not changes:
                    raise ValueError(f"update_{kind} requires non-empty set/changes object")
                collection[position].update(copy.deepcopy(changes))
                record.update({"target": target_id, "before": before, "after": collection[position]})
            else:
                before = collection[position]
                if kind == "node":
                    connected = [edge["id"] for edge in ir.get("edges", []) if before["id"] in {edge.get("from", {}).get("node") if isinstance(edge.get("from"), dict) else edge.get("from"), edge.get("to", {}).get("node") if isinstance(edge.get("to"), dict) else edge.get("to")}]
                    if connected and not operation.get("cascade", False):
                        raise ValueError(f"remove_node {target_id} has connected edges {connected}; use cascade=true explicitly")
                    if connected:
                        ir["edges"] = [edge for edge in ir.get("edges", []) if edge["id"] not in connected]
                        record["cascaded_edges"] = connected
                collection.pop(position)
                record.update({"target": target_id, "before": before})
        change_log.append(record)
    return ir, change_log


def _parent_map(root: ET.Element) -> dict[ET.Element, ET.Element]:
    return {child: parent for parent in root.iter() for child in parent}


def _target(root: ET.Element, target_id: str) -> ET.Element:
    matches = [element for element in root.iter() if element.attrib.get("id") == target_id]
    if len(matches) != 1:
        raise ValueError(f"SVG target id {target_id!r} occurs {len(matches)} times; exactly one required")
    return matches[0]


def _set_text(element: ET.Element, value: str, text_id: str | None = None) -> None:
    target = element
    if element.tag.rsplit("}", 1)[-1] != "text":
        texts = [child for child in element.iter() if child.tag.rsplit("}", 1)[-1] == "text"]
        if text_id:
            texts = [child for child in texts if child.attrib.get("id") == text_id]
        if len(texts) != 1:
            raise ValueError("set_text on a group requires exactly one descendant text or an unambiguous text_id")
        target = texts[0]
    tspans = [child for child in target if child.tag.rsplit("}", 1)[-1] == "tspan"]
    children = list(target)
    if children and any(child.tag.rsplit("}", 1)[-1] != "tspan" for child in children):
        raise ValueError("set_text supports plain text or tspan-only text; use a more specific edit for complex text")
    if tspans:
        tspans[0].text = value
        tspans[0].tail = None
        target.text = None
        for extra in tspans[1:]:
            extra.text = None
            extra.tail = None
    else:
        target.text = value
    if "".join(target.itertext()) != value:
        raise ValueError("set_text verification failed: residual descendant text")


def apply_svg_edits(source_path: str | Path, edits: dict[str, Any], output_path: str | Path) -> dict[str, Any]:
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(source_path)
    root = tree.getroot()
    original = copy.deepcopy(root)
    original_parents = _parent_map(original)
    change_log = []
    targeted = set()
    for index, operation in enumerate(edits.get("operations", []), start=1):
        op = operation.get("op")
        target_id = str(operation.get("id", operation.get("target", "")))
        element = _target(root, target_id)
        original_element = _target(original, target_id)
        targeted.add(original_element)
        parents = _parent_map(root)
        ancestor = parents.get(element)
        original_ancestor = original_parents.get(original_element)
        while ancestor is not None:
            targeted.add(original_ancestor)
            ancestor = parents.get(ancestor)
            original_ancestor = original_parents.get(original_ancestor)
        record = {"sequence": index, "operation": op, "target": target_id, "reason": operation.get("reason", "user-requested SVG edit")}
        if operation.get("source"):
            record["source"] = operation["source"]
        if op == "set_text":
            before = "".join(element.itertext())
            _set_text(element, str(operation.get("text", "")), operation.get("text_id"))
            record.update({"before": before, "after": str(operation.get("text", ""))})
        elif op == "set_attribute":
            name = str(operation.get("name", ""))
            if not name or name == "id":
                raise ValueError("set_attribute requires a non-empty name; id edits are not allowed")
            record["before"] = element.attrib.get(name)
            value = operation.get("value")
            if value is None:
                element.attrib.pop(name, None)
            else:
                element.attrib[name] = str(value)
            record["after"] = value
        elif op == "set_style":
            name = str(operation.get("name", ""))
            styles = {}
            for declaration in element.attrib.get("style", "").split(";"):
                if ":" in declaration:
                    key, value = declaration.split(":", 1)
                    styles[key.strip()] = value.strip()
            record["before"] = styles.get(name)
            styles[name] = str(operation.get("value", ""))
            element.attrib["style"] = ";".join(f"{key}:{value}" for key, value in styles.items() if value != "")
            record["after"] = styles[name]
        elif op == "remove_element":
            parent = parents.get(element)
            if parent is None:
                raise ValueError("cannot remove SVG root")
            parent.remove(element)
            record["after"] = None
        else:
            raise ValueError(f"unsupported SVG edit operation {op!r}")
        change_log.append(record)
    current_parents = _parent_map(root)
    lost_ids = []
    for element in original.iter():
        element_id = element.attrib.get("id")
        if element_id and not any(candidate is element for candidate in targeted):
            if not any(candidate.attrib.get("id") == element_id for candidate in root.iter()):
                lost_ids.append(element_id)
    untouched_checked = 0
    untouched_mismatches = []
    current_by_id = {element.attrib.get("id"): element for element in root.iter() if element.attrib.get("id")}
    for before in original.iter():
        element_id = before.attrib.get("id")
        if not element_id or any(before is targeted_element for targeted_element in targeted):
            continue
        after = current_by_id.get(element_id)
        if after is None:
            continue
        untouched_checked += 1
        if ET.tostring(before, encoding="unicode") != ET.tostring(after, encoding="unicode"):
            untouched_mismatches.append(element_id)
    output = Path(output_path)
    tree.write(output, encoding="utf-8", xml_declaration=True)
    return {
        "source": str(source_path), "output": str(output), "change_log": change_log,
        "preservation": {
            "status": "pass" if not lost_ids and not untouched_mismatches else "fail",
            "untouched_elements_checked": untouched_checked,
            "lost_non_target_ids": lost_ids,
            "changed_non_target_ids": untouched_mismatches,
        },
    }
