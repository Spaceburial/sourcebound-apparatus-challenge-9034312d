#!/usr/bin/env python3
"""Input and output-contract handling with no hidden-case assumptions."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def read_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temporary, target)


def case_identifier(case: dict[str, Any], case_path: str | Path) -> str:
    for key in ("case_id", "caseId", "id"):
        value = case.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value)
    return Path(case_path).stem


def _field_from_mapping(name: str, spec: Any) -> dict[str, Any]:
    if isinstance(spec, dict):
        field_type = spec.get("type", spec.get("kind", "any"))
        if isinstance(field_type, list):
            field_type = "|".join(str(item) for item in field_type)
        return {
            "name": name,
            "required": bool(spec.get("required", spec.get("mandatory", True))),
            "type": str(field_type),
            "description": str(spec.get("description", spec.get("desc", ""))),
            "default": spec.get("default"),
            "enum": spec.get("enum"),
        }
    if isinstance(spec, str):
        marker = spec.lower() in {"required", "mandatory"}
        return {
            "name": name,
            "required": True,
            "type": "string" if marker else spec,
            "description": "" if marker else spec,
            "default": None,
            "enum": None,
        }
    return {"name": name, "required": True, "type": "any", "description": "", "default": None, "enum": None}


def contract_fields(contract: Any) -> list[dict[str, Any]]:
    """Return field descriptors for dict, JSON-schema, and list contracts."""
    if isinstance(contract, list):
        fields = []
        for index, item in enumerate(contract):
            if isinstance(item, str):
                fields.append(_field_from_mapping(item, "any"))
            elif isinstance(item, dict):
                name = item.get("name", item.get("key", item.get("field", item.get("id"))))
                if name:
                    field = _field_from_mapping(str(name), item)
                    field["required"] = bool(item.get("required", item.get("mandatory", field["required"])))
                    fields.append(field)
                else:
                    raise ValueError(f"output_contract list item {index} lacks name/key/field")
        return fields
    if not isinstance(contract, dict):
        raise ValueError("output_contract must be an object or list of named fields")
    if isinstance(contract.get("properties"), dict):
        required_names = set(contract.get("required", []))
        fields = []
        for name, spec in contract["properties"].items():
            field = _field_from_mapping(str(name), spec)
            field["required"] = str(name) in required_names or (isinstance(spec, dict) and bool(spec.get("required", False)))
            fields.append(field)
        return fields
    for wrapper in ("fields", "outputs", "properties", "result"):
        if isinstance(contract.get(wrapper), (dict, list)):
            return contract_fields(contract[wrapper])
    fields = []
    metadata = {"description", "title", "version", "schema_version", "additionalProperties"}
    for name, spec in contract.items():
        if name in metadata:
            continue
        if name == "required" and isinstance(spec, list):
            continue
        fields.append(_field_from_mapping(str(name), spec))
    return fields


def find_output_contract(case: dict[str, Any]) -> tuple[Any, str]:
    """Locate an explicit output contract; never manufacture fields from prose."""
    direct = ("output_contract", "outputContract", "output-contract")
    for key in direct:
        if key in case:
            return case[key], key
    for parent_key in ("task", "input", "spec", "contract", "contracts", "requirements"):
        parent = case.get(parent_key)
        if isinstance(parent, dict):
            for key in direct:
                if key in parent:
                    return parent[key], f"{parent_key}.{key}"
    if isinstance(case.get("contract"), (dict, list)):
        return case["contract"], "contract"
    if isinstance(case.get("contracts"), (dict, list)) and "output" in case["contracts"]:
        return case["contracts"]["output"], "contracts.output"
    return {}, "missing"


def load_case(path: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    source = Path(path)
    parse = {"status": "ok", "notes": [], "case_path": str(source)}
    try:
        case = read_json(source)
    except Exception as exc:
        return {}, {"status": "failed", "notes": [f"case.json read failed: {type(exc).__name__}: {exc}"], "case_path": str(source)}
    if not isinstance(case, dict):
        return {}, {"status": "failed", "notes": ["case.json root must be an object"], "case_path": str(source)}
    if not any(key in case for key in ("case_id", "caseId", "id")):
        parse["status"] = "partial"
        parse["notes"].append("case_id/id missing; filename stem used as identifier")
    contract, contract_path = find_output_contract(case)
    parse["contract_path"] = contract_path
    if contract_path == "missing":
        parse["notes"].append("output_contract absent; baseline result fields used")
    else:
        try:
            parse["contract_fields"] = [field["name"] for field in contract_fields(contract)]
        except Exception as exc:
            parse["status"] = "partial"
            parse["notes"].append(f"output_contract could not be normalized: {exc}")
    return case, parse


def _resolve_candidate(candidate: Any, base: Path) -> Any:
    if isinstance(candidate, dict):
        return candidate
    if isinstance(candidate, str):
        path = Path(candidate)
        if not path.is_absolute():
            path = base / path
        if path.is_file():
            return read_json(path)
    return None


def find_ir(case: dict[str, Any], case_path: str | Path, explicit: str | Path | None = None) -> tuple[Any, str]:
    """Find only explicitly supplied structured IR, not guessed scientific content."""
    source = Path(case_path)
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(f"IR file not found: {path}")
        return read_json(path), str(path)
    base = source.parent
    for key in ("figure_ir", "figureIr", "diagram_ir", "ir", "graph"):
        if key in case:
            value = _resolve_candidate(case[key], base)
            if isinstance(value, dict):
                return value, f"case.{key}"
    for parent_key in ("input", "task", "drawing", "figure"):
        parent = case.get(parent_key)
        if isinstance(parent, dict):
            for key in ("figure_ir", "diagram_ir", "ir", "graph"):
                if key in parent:
                    value = _resolve_candidate(parent[key], base)
                    if isinstance(value, dict):
                        return value, f"case.{parent_key}.{key}"
    for filename in ("figure.ir.json", "diagram.ir.json", "graph.json"):
        candidate = base / filename
        if candidate.is_file():
            return read_json(candidate), str(candidate)
    return None, "not_supplied"


def resolve_path(value: str | Path, base: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else Path(base) / path
