#!/usr/bin/env python3
"""Honest result-state assembly and dynamic output-contract mirroring."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .caseio import contract_fields


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def base_result(case_id: str, contract: Any, parse: dict[str, Any]) -> dict[str, Any]:
    result = {
        "case_id": case_id,
        "parse": parse,
        "case_status": "incomplete",
        "status": "incomplete",
        "next_action": "read source index, create evidence-bound IR, then rerun with --ir",
        "artifact": {"editable_source": None, "svg": None, "exports": [], "preview": None},
        "evidence": [],
        "element_sources": [],
        "sources": [],
        "data_mapping": [],
        "verification": [],
        "change_log": [],
        "missing_information": [],
        "uncertainty": [],
        "provenance": {},
        "null_reasons": {},
    }
    try:
        fields = contract_fields(contract)
    except Exception:
        fields = []
    for field in fields:
        name = field["name"]
        if name not in result:
            result[name] = None
        result["null_reasons"][name] = "pending case execution or explicit contract_values.json"
    return result


def flatten_evidence(ir: dict[str, Any]) -> list[dict[str, Any]]:
    evidence = []
    collections = (("node", ir.get("nodes", [])), ("edge", ir.get("edges", [])), ("step", ir.get("steps", [])), ("stage", ir.get("stages", [])), ("omission", ir.get("omissions", [])))
    for kind, elements in collections:
        for element in elements:
            sources = element.get("sources", element.get("source", []))
            if isinstance(sources, dict):
                sources = [sources]
            for source in sources if isinstance(sources, list) else []:
                item = {
                    "element_id": element.get("id"), "element_type": kind,
                    "claim": element.get("label", element.get("text", element.get("medium", element.get("name", kind)))),
                    "source_id": source.get("source_id", source.get("source")),
                    "quote": source.get("quote"),
                }
                for locator in ("page", "line", "section", "field", "row", "column"):
                    if source.get(locator) is not None:
                        item[locator] = source[locator]
                evidence.append(item)
    return evidence


def build_data_mapping(ir: dict[str, Any]) -> list[dict[str, Any]]:
    mapping = []
    for index, node in enumerate(ir.get("nodes", [])):
        mapping.append({"mark": f"node-{node['id']}", "element_id": node["id"], "ir_path": f"/nodes/{index}", "encoding": {"label": "live SVG text", "shape": node.get("type"), "certainty": node.get("certainty", "explicit")}})
    for index, edge in enumerate(ir.get("edges", [])):
        mapping.append({"mark": f"edge-{edge['id']}", "element_id": edge["id"], "ir_path": f"/edges/{index}", "encoding": {"stroke_semantics": edge.get("kind"), "direction": edge.get("direction"), "certainty": edge.get("certainty", "explicit"), "route": "orthogonal"}})
    for index, step in enumerate(ir.get("steps", [])):
        mapping.append({"mark": f"procedure-{step['id']}", "element_id": step["id"], "ir_path": f"/steps/{index}", "encoding": {"number": step.get("no"), "text": "same data as steps.json"}})
    return mapping


def _provided(value: Any) -> bool:
    return value is not None and value != ""


def _auto_contract_value(field: dict[str, Any], context: dict[str, Any], result: dict[str, Any]) -> Any:
    name = field["name"]
    lower = name.lower()
    description = str(field.get("description", "")).lower()
    if name in {"case_id", "caseId"}:
        return result["case_id"]
    if lower in {"status", "case_status", "casestatus"}:
        return result["case_status"]
    if lower in {"parse", "parse_status"}:
        return result["parse"]
    if "missing" in lower and ("information" in lower or "reason" in lower):
        return result["missing_information"]
    if "uncertain" in lower or lower == "limitations":
        return result["uncertainty"]
    if "change" in lower or lower in {"modifications", "edit_history"}:
        return result["change_log"]
    if "verif" in lower or lower in {"checks", "validation", "quality_checks"}:
        return result["verification"]
    if "evidence" in lower or lower in {"element_sources", "source_mapping", "citations"}:
        return result["element_sources"]
    if lower in {"sources", "source_files", "source_manifest"}:
        return result["sources"]
    if "data_map" in lower or "encoding" in lower:
        return result["data_mapping"]
    if "provenance" in lower or "version" in lower:
        return result["provenance"]
    if lower in {"artifact", "main_result", "figure", "output"}:
        return result["artifact"]
    if lower in {"artifacts", "exports", "export_files", "deliverables", "files"}:
        return [item for item in [result["artifact"].get("editable_source"), result["artifact"].get("svg"), *result["artifact"].get("exports", [])] if item]
    if "editable" in lower or lower in {"source_file", "diagram_source"}:
        return result["artifact"].get("editable_source")
    if "svg" in lower:
        return result["artifact"].get("svg")
    if "preview" in lower or lower == "png":
        return result["artifact"].get("preview")
    if lower == "pdf" or ("pdf" in lower and "path" in lower):
        return next((item for item in result["artifact"].get("exports", []) if str(item).endswith(".pdf")), None)
    if lower in {"parts", "components", "nodes"}:
        return context.get("parts", [])
    if lower in {"pipes", "connections", "edges"}:
        return context.get("pipes", [])
    if lower in {"steps", "procedure"}:
        return context.get("steps", [])
    if lower in {"title", "figure_title"}:
        return context.get("title")
    if field.get("default") is not None:
        return field["default"]
    if "editable" in description and result["artifact"].get("editable_source"):
        return result["artifact"]["editable_source"]
    return None


def finalize_result(result: dict[str, Any], contract: Any, context: dict[str, Any], contract_values: dict[str, Any] | None = None) -> dict[str, Any]:
    values = contract_values or {}
    if isinstance(values.get("fields"), dict):
        values = values["fields"]
    for key, value in values.items():
        if key in {"case_status", "status", "parse", "verification", "missing_information"}:
            continue
        result[key] = value
        result.get("null_reasons", {}).pop(key, None)
    contract_error = False
    try:
        fields = contract_fields(contract)
    except Exception as exc:
        fields = []
        contract_error = True
        result["missing_information"].append({"field": "output_contract", "reason": f"contract normalization failed: {exc}"})
    missing_required = []
    for field in fields:
        name = field["name"]
        if not _provided(result.get(name)):
            automatic = _auto_contract_value(field, context, result)
            if _provided(automatic):
                result[name] = automatic
                result.get("null_reasons", {}).pop(name, None)
        if field.get("required") and not _provided(result.get(name)):
            reason = f"required contract field {name} was not supplied in contract_values.json and has no unambiguous automatic mapping"
            result["null_reasons"][name] = reason
            missing_required.append({"field": name, "reason": reason})
    existing = {(item.get("field"), item.get("reason")) for item in result["missing_information"] if isinstance(item, dict)}
    for item in missing_required:
        if (item["field"], item["reason"]) not in existing:
            result["missing_information"].append(item)
    required_failures = [item for item in result.get("verification", []) if item.get("result") == "fail" and item.get("severity", "required") == "required"]
    if result.get("parse", {}).get("status") == "failed":
        status = "failed"
    elif context.get("fatal_error"):
        status = "failed"
    elif contract_error:
        status = "blocked"
    elif context.get("preparing"):
        status = "incomplete"
    elif context.get("blocked"):
        status = "blocked"
    elif missing_required:
        status = "blocked"
    elif required_failures or context.get("incomplete"):
        status = "incomplete"
    elif not context.get("generated"):
        status = "incomplete"
    else:
        status = "complete"
    result["case_status"] = status
    result["status"] = status
    result["next_action"] = "none; independently inspect preview and evidence" if status == "complete" else result.get("next_action", "resolve missing_information and failed verification checks, then rerun")
    result["contract_coverage"] = {
        "fields": [field["name"] for field in fields],
        "required_missing": [item["field"] for item in missing_required],
        "all_root_keys_present": not contract_error and all(field["name"] in result for field in fields),
    }
    return result
