#!/usr/bin/env python3
"""Generate one source-bound editable figure and its evidence/verification record."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
sys.dont_write_bytecode = True
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
GENERATED_FILENAMES = ("result.json", "probe.json", "materials.json", "brief.json", "graph.json", "graph.draft.json", "render_info.json", "entities.json", "relations.json", "edges.json", "aliases.json", "legend_encoding.json", "evidence.json", "data_map.json", "verification.json", "sources.json", "source_index.json", "change_log.json", "export_report.json", "annotation_check.json", "review_checklist.json", "parts.json", "pipes.json", "steps.json", "stages.json", "figure.svg", "figure.pdf", "figure.png", "figure.eps", "figure.tiff", "figure.tif")
_ACTIVE: dict[str, Any] = {}
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.caseio import dump_json, load_case, materials_manifest, read_json
from lib.edits import apply_source_edit
from lib.encoding import build_legend_encoding
from lib.evidence import normalize_text, resolve_evidence
from lib.export import export_figure
from lib.fonts import FontManager, needs_cjk
from lib.graph import _cell, _find_record, _same_value, build_graph, raw_graph_from_case
from lib.apparatus import APPARATUS_KINDS, build_apparatus_graph, is_apparatus, raw_apparatus_from_case
from lib.apparatus_svg import render_apparatus
from lib.apparatus_verify import verify_apparatus
from lib.svg import render_figure
from lib.verify import annotation_checks, critical_pass, verify_exports, verify_svg
from probe import probe_environment


def missing(field: str, reason: str) -> dict[str, str]:
    return {"field": field, "reason": reason}


def _review_record(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    canonical_before = json.dumps(before, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    diff: dict[str, Any] = {"added": {}, "removed": {}, "modified": {}, "root_fields": []}
    for collection in ("nodes", "edges", "zones", "series", "annotations", "parts", "pipes", "steps", "stages"):
        before_items = {str(item.get("id")): item for item in before.get(collection, []) if isinstance(item, dict) and item.get("id") is not None}
        after_items = {str(item.get("id")): item for item in after.get(collection, []) if isinstance(item, dict) and item.get("id") is not None}
        added = sorted(set(after_items) - set(before_items))
        removed = sorted(set(before_items) - set(after_items))
        modified = sorted(key for key in set(before_items) & set(after_items) if json.dumps(before_items[key], sort_keys=True, ensure_ascii=False) != json.dumps(after_items[key], sort_keys=True, ensure_ascii=False))
        if added:
            diff["added"][collection] = added
        if removed:
            diff["removed"][collection] = removed
        if modified:
            diff["modified"][collection] = modified
    for field in ("title", "extraction", "canvas", "export", "font_family", "encodings", "axes", "contract_values"):
        if before.get(field) != after.get(field):
            diff["root_fields"].append(field)
    return {"baseline_sha256": hashlib.sha256(canonical_before.encode("utf-8")).hexdigest(), "diff": diff}


def base_result(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": bundle["case_id"],
        "parse": bundle["parse"],
        "case_status": "blocked" if bundle["parse"]["status"] == "failed" else "incomplete",
        "artifact": {"editable_source": missing("artifact.editable_source", "figure has not been generated"), "exports": [], "preview": missing("artifact.preview", "rendered preview has not been generated")},
        "evidence": [],
        "sources": [],
        "verification": [],
        "change_log": [],
        "missing_information": list(bundle["missing_information"]),
        "uncertainty": [],
        "summary": "Input parsed; source-valid figure generation is pending.",
    }


def source_manifest(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"id": source.get("id"), "name": source.get("name"), "kind": source.get("kind"), "version": source.get("version"), "sha256": source.get("sha256"), "origin": source.get("origin"), "page_count": len(source.get("pages", []))} for source in bundle.get("sources", [])]


def requested_font(bundle: dict[str, Any], raw: dict[str, Any] | None) -> str:
    case = bundle.get("case", {})
    export = case.get("export") if isinstance(case.get("export"), dict) else {}
    constraints = case.get("constraints") if isinstance(case.get("constraints"), dict) else {}
    for container in (raw or {}, export, constraints, case):
        for key in ("font_family", "font", "typeface"):
            if isinstance(container.get(key), str) and container[key].strip():
                return container[key].strip()
    return "DejaVu Sans"


def requested_exports(bundle: dict[str, Any], raw: dict[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, str]]]:
    graph = raw or {}
    case = bundle.get("case", {})
    output = case.get("output") if isinstance(case.get("output"), dict) else {}
    contract = bundle.get("contract") if isinstance(bundle.get("contract"), dict) else None
    contract_exports = None
    if contract:
        candidate = contract.get("export", contract.get("constraints"))
        if isinstance(candidate, dict):
            contract_exports = candidate
        else:
            literal_keys = {"png_dpi", "raster_dpi", "resolution_dpi", "formats", "file_formats", "required_formats", "color_space", "colour_space", "color_mode", "colour_mode"}
            contract_exports = {key: contract[key] for key in literal_keys if key in contract and not isinstance(contract[key], dict)} or None
    containers = [graph.get("export"), graph.get("constraints"), case.get("constraints"), case.get("export"), output.get("export"), contract_exports]
    dpi_values: list[Any] = []
    format_values: list[Any] = []
    color_values: list[Any] = []

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 6 or not isinstance(value, dict):
            return
        schema_keys = {"properties", "$schema", "items", "required", "enum", "minimum", "maximum", "minItems", "maxItems", "fields"}
        if schema_keys & set(value) or value.get("type") in {"object", "array", "string", "integer", "number", "boolean", "null"}:
            return
        for key, item in value.items():
            normalized = str(key).casefold().replace("-", "_")
            if normalized == "properties":
                continue
            if normalized in ("dpi", "png_dpi", "raster_dpi", "resolution_dpi"):
                dpi_values.append(item)
            elif normalized in ("format", "formats", "export_format", "export_formats", "file_formats", "required_formats", "exports", "extensions"):
                format_values.append(item)
            elif normalized in ("color_space", "colour_space", "color_mode", "colour_mode"):
                color_values.append(item)
            if isinstance(item, dict):
                visit(item, depth + 1)
            elif isinstance(item, list):
                for child in item:
                    visit(child, depth + 1)

    for container in containers:
        visit(container)
    issues: list[dict[str, str]] = []
    png_dpi = 200
    if dpi_values:
        raw_dpi = dpi_values[-1]
        try:
            matched = re.search(r"[+-]?\d+(?:\.\d+)?", str(raw_dpi))
            numeric = float(matched.group()) if matched else float("nan")
            if not numeric.is_integer() or not 72 <= numeric <= 1200:
                raise ValueError
            png_dpi = int(numeric)
        except (ValueError, TypeError):
            issues.append({"field": "export.png_dpi", "reason": f"Requested DPI must be an integer from 72 to 1200; received {raw_dpi!r}"})
    required_formats = {"svg", "pdf", "png"}
    for value in format_values:
        for leaf in value if isinstance(value, list) else [value]:
            text = str(leaf)
            pattern = r"(?i)(?<![a-z])(svg|pdf|png|eps|tiff|tif)(?![a-z])"
            found = re.findall(pattern, text)
            remainder = re.sub(pattern, " ", text)
            wrappers = {"dpi", "rgb", "cmyk", "gray", "grey", "grayscale", "greyscale", "at", "and", "or", "with", "file", "files", "figure", "format", "formats", "export", "exports", "output", "outputs", "resolution", "preview", "image", "application", "raster", "vector"}
            unsupported = sorted({word for word in re.findall(r"[A-Za-z][A-Za-z0-9_.-]*", remainder) if word.casefold() not in wrappers})
            if unsupported or (not found and text.strip()):
                issues.append({"field": "export.formats", "reason": f"Unsupported requested export format in {text[:200]!r}: {', '.join(unsupported) or 'no supported target'}"})
            for item in found:
                required_formats.add("tiff" if item.casefold() == "tif" else item.casefold())
    color_space = "rgb"
    if color_values:
        requested = str(color_values[-1]).strip().casefold()
        aliases = {"rgb": "rgb", "srgb": "rgb", "devicergb": "rgb", "cmyk": "cmyk", "devicecmyk": "cmyk", "gray": "grayscale", "grey": "grayscale", "greyscale": "grayscale", "grayscale": "grayscale", "devicegray": "grayscale", "devicegrey": "grayscale"}
        if requested not in aliases:
            issues.append({"field": "export.color_space", "reason": f"Unsupported color space {requested!r}; supported targets are rgb, grayscale and cmyk"})
            color_space = requested or "unknown"
        else:
            color_space = aliases[requested]
    return {"png_dpi": png_dpi, "formats": sorted(required_formats), "color_space": color_space}, issues


def _schema_violations(value: Any, schema: Any, path: str, root_schema: dict[str, Any], depth: int = 0) -> list[str]:
    if depth > 8 or not isinstance(schema, dict):
        return []
    reference = schema.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/"):
        target: Any = root_schema
        for token in reference[2:].split("/"):
            if not isinstance(target, dict):
                return []
            target = target.get(token.replace("~1", "/").replace("~0", "~"))
        return _schema_violations(value, target, path, root_schema, depth + 1)
    expected = schema.get("type")
    types = expected if isinstance(expected, list) else [expected] if isinstance(expected, str) else []
    python_types = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool, "null": type(None)}
    if types and not any(kind in python_types and isinstance(value, python_types[kind]) and (kind not in ("integer", "number") or not isinstance(value, bool)) for kind in types):
        return [f"{path}: expected {expected!r}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: value is outside the declared enum"]
    for constraint in ("allOf",):
        for branch in schema.get(constraint, []):
            failure = _schema_violations(value, branch, path, root_schema, depth + 1)
            if failure:
                return failure
    for constraint in ("anyOf", "oneOf"):
        branches = schema.get(constraint, [])
        if branches and not any(not _schema_violations(value, branch, path, root_schema, depth + 1) for branch in branches):
            return [f"{path}: no {constraint} branch matches"]
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"] or "maxLength" in schema and len(value) > schema["maxLength"]:
            return [f"{path}: string length is outside declared bounds"]
        if schema.get("pattern") and not re.search(schema["pattern"], value):
            return [f"{path}: string does not match the declared pattern"]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"] or "maximum" in schema and value > schema["maximum"]:
            return [f"{path}: number is outside declared bounds"]
    if isinstance(value, dict):
        for field in schema.get("required", []):
            if field not in value:
                return [f"{path}: required property {field!r} is missing"]
        for key, subschema in (schema.get("properties") or {}).items():
            if key in value:
                violations = _schema_violations(value[key], subschema, f"{path}.{key}", root_schema, depth + 1)
                if violations:
                    return violations
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"] or "maxItems" in schema and len(value) > schema["maxItems"]:
            return [f"{path}: array length is outside declared bounds"]
        if schema.get("items"):
            for index, item in enumerate(value):
                violations = _schema_violations(item, schema["items"], f"{path}[{index}]", root_schema, depth + 1)
                if violations:
                    return violations
    return []


def validate_result_contract(result: dict[str, Any], bundle: dict[str, Any], out: Path) -> list[dict[str, str]]:
    contract = bundle.get("contract")
    problems: list[str] = []
    if isinstance(contract, dict):
        if "properties" in contract:
            schema = contract
        elif "fields" in contract and isinstance(contract["fields"], (dict, list)):
            fields = contract["fields"]
            if isinstance(fields, dict):
                schema = {"type": "object", "required": list(fields), "properties": fields}
            else:
                properties = {str(item["name"]): {key: value for key, value in item.items() if key != "name"} for item in fields if isinstance(item, dict) and item.get("name")}
                required = [str(item.get("name")) if isinstance(item, dict) else str(item) for item in fields if isinstance(item, str) or isinstance(item, dict) and item.get("name")]
                schema = {"type": "object", "required": required, "properties": properties}
        else:
            schema = {"type": "object", "required": list(contract), "properties": contract}
        problems.extend(_schema_violations(result, schema, "output_contract", schema))
    file_fields = {"editable_source", "editable_file", "source_file", "source_svg", "svg", "eps", "tiff", "tif", "exports", "export_files", "rendered_exports", "pdf", "png", "preview", "rendered_preview", "preview_png", "source_map", "data_map", "graph", "editable_graph", "render_info", "entities", "entity_table", "relations", "relation_table", "edges", "edge_table", "aliases", "alias_table", "legend_encoding", "encoding", "encoding_registry", "brief", "materials", "annotation_check", "probe", "result", "result_file", "svg_file", "pdf_file", "png_file", "edge_list", "interaction_table", "interactions", "entity_list", "biological_entities", "verification", "verification_file", "verification_report", "validation_report", "export_report", "source_index", "source_manifest", "sources_file", "sources", "evidence", "evidence_file", "change_log", "change_log_file", "changes_file", "export", "provenance", "source_records", "validation", "checks", "changes", "modifications", "change_records", "parts", "part_list", "components", "pipes", "pipe_list", "connections", "flows", "steps", "step_list", "procedure", "stages", "stage_list", "technical_route", "route"}
    structured_file_candidates = {"entities", "entity_table", "relations", "relation_table", "edges", "edge_table", "aliases", "alias_table", "legend_encoding", "encoding", "encoding_registry", "graph", "editable_graph", "render_info", "data_map", "source_map", "verification", "verification_report", "validation_report", "export_report", "source_manifest", "sources", "evidence", "change_log", "changes_file", "provenance", "source_records", "validation", "checks", "changes", "modifications", "change_records", "biological_entities", "entity_list", "interactions", "artifact", "artifacts", "parts", "part_list", "components", "pipes", "pipe_list", "connections", "flows", "steps", "step_list", "procedure", "stages", "stage_list", "technical_route", "route"}
    for field in bundle.get("contract_fields", []):
        key = field.strip().casefold().replace("-", "_").replace(" ", "_")
        declared_types = _contract_declared_types(bundle, field)
        if key in structured_file_candidates and isinstance(result.get(field), (dict, list)):
            # Validate the actual structured representation; a union type must not force arrays into filenames.
            continue
        if key not in file_fields and "export" not in key:
            continue
        values = result.get(field) if isinstance(result.get(field), list) else [result.get(field)]
        for value in values:
            if not isinstance(value, str):
                problems.append(f"output_contract.{field}: missing nonempty file reference")
                continue
            path = Path(value)
            if path.is_absolute() or path.name != value or not (out / value).is_file() or (out / value).stat().st_size == 0:
                problems.append(f"output_contract.{field}: referenced file is absent, empty or outside the output directory: {value}")
    return [{"field": "output_contract.content", "reason": problem} for problem in problems]


def normalize_workorder(value: str | None) -> str | None:
    mapping = {"schematic": "concept", "concept": "concept", "chart": "chart", "pathway": "pathway", "edit": "edit", "source_value_chart": "chart", "biological_mechanism_pathway": "pathway", "apparatus_and_technical_route": "apparatus", "apparatus_and_route": "apparatus", "experimental_apparatus": "apparatus", "experimental_setup": "apparatus", "technical_route": "route", "technical-route": "route", "technical_roadmap": "route", "technology_route": "route", "procedure": "process", "experimental_procedure": "process", "editable_relationship_schematic": None}
    normalized = mapping.get(value, value) if value else None
    key = normalize_text(value)
    if normalized not in {"chart", "pathway", "concept", "edit"}:
        if "apparatus" in key or "experimental_setup" in key:
            return "apparatus"
        if "technical" in key and ("route" in key or "roadmap" in key):
            return "route"
        if "procedure" in key and normalized not in APPARATUS_KINDS:
            return "process"
    return normalized


def infer_apparatus_workorder(bundle: dict[str, Any], declared: str | None) -> str | None:
    """Honor explicit non-apparatus modes; recover apparatus intent from actual task/contract otherwise."""
    normalized = normalize_workorder(declared)
    if normalized in {"chart", "pathway", "concept", "edit"}:
        return normalized
    if declared and normalized not in APPARATUS_KINDS:
        return normalized
    if normalized in APPARATUS_KINDS:
        return normalized
    task = normalize_text(bundle.get("task"))
    if any(term in task for term in ("实验装置", "装置图", "技术路线", "仪器连接", "管路连接", "experimental apparatus", "apparatus diagram", "experimental setup", "technical route", "tubing diagram")):
        return "apparatus"
    fields = {normalize_text(field) for field in bundle.get("contract_fields", [])}
    if fields & {"parts", "pipes", "interfaces", "stages", "apparatus", "technical_route"}:
        return "apparatus"
    if "steps" in fields and fields & {"connections", "flow_paths", "procedure", "route"}:
        return "apparatus"
    return normalized


def raw_case_graph(bundle: dict[str, Any]) -> dict[str, Any] | None:
    return raw_graph_from_case(bundle) or raw_apparatus_from_case(bundle)


def supplied_graph_path(path_value: str, bundle: dict[str, Any]) -> Path:
    path = Path(path_value)
    if path.is_absolute():
        return path
    existing = path.resolve()
    return existing if existing.is_file() else (Path(bundle["case_dir"]) / path).resolve()


def read_supplied_graph(path_value: str | None, bundle: dict[str, Any], reviewed: bool = False) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    if not path_value:
        return None, []
    path = supplied_graph_path(path_value, bundle)
    try:
        value = read_json(path)
        if not isinstance(value, dict):
            raise ValueError("graph root must be a JSON object")
        if value.get("case_id") is not None and str(value["case_id"]) != str(bundle.get("case_id")):
            raise ValueError(f"graph case_id {value['case_id']!r} does not match active case {bundle.get('case_id')!r}")
        if reviewed:
            value = dict(value)
            value["extraction"] = "agent_reviewed"
            metadata = dict(value.get("metadata") or {})
            metadata["extraction"] = "agent_reviewed"
            value["metadata"] = metadata
        try:
            import jsonschema  # type: ignore
            schema = read_json(ROOT / "schema" / "graph.schema.json")
            errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(value), key=lambda error: list(error.absolute_path))
            if errors:
                details = "; ".join(f"{'/'.join(str(part) for part in error.absolute_path) or 'root'}: {error.message[:240]}" for error in errors[:8])
                return None, [missing("graph.schema", f"Supplied graph violates schema/graph.schema.json: {details}")]
        except ImportError:
            # Normalizers still enforce required evidence, enums and endpoint closure without optional jsonschema.
            pass
        return value, []
    except Exception as exc:
        return None, [missing("graph", f"Cannot read supplied graph {path}: {type(exc).__name__}: {exc}")]


def _contract_key(field: str) -> str:
    return field.strip().casefold().replace("-", "_").replace(" ", "_")


def _contract_field_schema(bundle: dict[str, Any], field: str) -> dict[str, Any]:
    contract = bundle.get("contract")
    if not isinstance(contract, dict):
        return {}
    if isinstance(contract.get("properties"), dict) and isinstance(contract["properties"].get(field), dict):
        return contract["properties"][field]
    fields = contract.get("fields")
    if isinstance(fields, dict) and isinstance(fields.get(field), dict):
        return fields[field]
    if isinstance(fields, list):
        match = next((item for item in fields if isinstance(item, dict) and item.get("name") == field), None)
        if match:
            return {key: value for key, value in match.items() if key != "name"}
    value = contract.get(field)
    return value if isinstance(value, dict) else {}


def _contract_declared_types(bundle: dict[str, Any], field: str) -> set[str]:
    declared = _contract_field_schema(bundle, field).get("type")
    return set(declared) if isinstance(declared, list) else {declared} if isinstance(declared, str) else set()


def _specific_task_text(bundle: dict[str, Any]) -> str:
    """Use the case-specific request, not the generic downloaded task.md, for mode arbitration."""
    case = bundle.get("case", {})
    value = next((case.get(key) for key in ("task", "instruction", "prompt", "description") if case.get(key) is not None), "")
    if isinstance(value, dict):
        value = " ".join(str(value.get(key, "")) for key in ("instruction", "task", "prompt", "description", "text"))
    return str(value)


def _supplied_kind(path_value: str | None) -> str | None:
    if not path_value:
        return None
    try:
        value = read_json(Path(path_value).expanduser().resolve())
        return normalize_text(value.get("kind") or value.get("workorder")) if isinstance(value, dict) else None
    except Exception:
        return None


def _isolated_chart_requested(bundle: dict[str, Any], args: argparse.Namespace) -> bool:
    """Route real chart/source-edit work to the validated chart engine despite a generic workorder."""
    explicit = normalize_text(args.workorder)
    supplied_kind = _supplied_kind(args.graph)
    case_graph = raw_case_graph(bundle)
    kinds = [supplied_kind, normalize_text((case_graph or {}).get("kind") or (case_graph or {}).get("workorder"))]
    if any(kind in {"chart", "edit"} for kind in kinds):
        return True
    if explicit in {"chart", "edit"}:
        return True
    if any(kind in APPARATUS_KINDS | {"pathway", "concept", "schematic"} for kind in kinds) or explicit in APPARATUS_KINDS | {"pathway", "concept", "schematic", "route", "process"}:
        return False
    task = _specific_task_text(bundle)
    contract_keys = {_contract_key(field) for field in bundle.get("contract_fields", [])}
    chart_contract = bool(contract_keys & {"series", "panels", "data_map", "annotation_check", "source_observations", "rendered_marks"})
    chart_request = bool(re.search(r"\b(?:bar|line|scatter|box(?:plot)?|heatmap|chart|plot)\b|柱状图|折线图|散点图|箱线图|热图|数据图表|图表编辑", task, re.I))
    edit_request = bool(re.search(r"\b(?:edit|modify|revise|recolou?r)\b.*\b(?:svg|figure|chart)\b|来源保留|编辑.*(?:SVG|图)", task, re.I))
    has_svg = any(str(source.get("origin") or source.get("name") or "").lower().endswith(".svg") for source in bundle.get("sources", []))
    if edit_request and (has_svg or case_graph is not None):
        return True
    if chart_request and (bundle.get("tables") or chart_contract or not re.search(r"装置|apparatus|技术路线|technical route", task, re.I)):
        return True
    return chart_contract and bool(bundle.get("tables"))


def _derived_contract_kind(key: str) -> str | None:
    if key == "parse_status":
        return "parse_status"
    if key in {"status", "case_status", "task_status", "run_status", "result_status"}:
        return "case_status"
    if key in {"summary", "result_summary"}:
        return "summary"
    if key in {"uncertainty", "uncertainties"}:
        return "uncertainty"
    if key in {"missing", "missing_information"}:
        return "missing_information"
    return None


def refresh_derived_contract(result: dict[str, Any], bundle: dict[str, Any], graph: dict[str, Any]) -> None:
    supplied_values = graph.get("contract_values", {}) if isinstance(graph.get("contract_values"), dict) else {}
    for field in bundle.get("contract_fields", []):
        kind = _derived_contract_kind(_contract_key(field))
        if kind is None or (field in supplied_values and kind not in {"parse_status", "case_status"}):
            continue
        value = result[kind]
        if kind == "summary" and "string" in _contract_declared_types(bundle, field) and not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        result[field] = value


def mirror_contract(result: dict[str, Any], bundle: dict[str, Any], graph: dict[str, Any], render_info: dict[str, Any], refresh: bool = False) -> None:
    artifact = result["artifact"]
    aliases = {
        "editable_source": artifact.get("editable_source"), "editable_file": artifact.get("editable_source"), "source_file": artifact.get("editable_source"), "source_svg": artifact.get("editable_source"), "svg": artifact.get("editable_source"),
        "exports": artifact.get("exports"), "export_files": artifact.get("exports"), "rendered_exports": artifact.get("exports"), "pdf": "figure.pdf" if "figure.pdf" in artifact.get("exports", []) else None, "png": "figure.png" if "figure.png" in artifact.get("exports", []) else None,
        "preview": artifact.get("preview"), "rendered_preview": artifact.get("preview"), "preview_png": "figure.png" if "figure.png" in artifact.get("exports", []) else None,
        "eps": "figure.eps" if "figure.eps" in artifact.get("exports", []) else None, "tiff": "figure.tiff" if "figure.tiff" in artifact.get("exports", []) else None, "tif": "figure.tiff" if "figure.tiff" in artifact.get("exports", []) else None,
        "png_dpi": (artifact.get("export_requirements") or {}).get("png_dpi"), "color_space": artifact.get("pdf_color_space"),
        "artifacts": artifact, "artifact_files": artifact, "figure": artifact,
        "entities": "entities.json", "entity_table": "entities.json", "relations": "relations.json", "relation_table": "relations.json", "edges": "edges.json", "edge_table": "edges.json", "aliases": "aliases.json", "alias_table": "aliases.json", "legend_encoding": "legend_encoding.json", "encoding": "legend_encoding.json", "encoding_registry": "legend_encoding.json", "graph": "graph.json", "editable_graph": "graph.json", "brief": "brief.json", "materials": "materials.json",
        "parts": "parts.json", "part_list": "parts.json", "components": "parts.json", "pipes": "pipes.json", "pipe_list": "pipes.json", "connections": "pipes.json", "flows": "pipes.json", "steps": "steps.json", "step_list": "steps.json", "procedure": "steps.json", "stages": "stages.json", "stage_list": "stages.json", "technical_route": "stages.json", "route": "stages.json",
        "render_info": "render_info.json", "data_map": "data_map.json" if graph.get("kind") in ("chart", "pathway") or is_apparatus(graph) else "evidence.json", "source_map": "data_map.json" if graph.get("kind") == "chart" or is_apparatus(graph) else "evidence.json", "annotation_check": "annotation_check.json", "probe": "probe.json",
        "result": "result.json", "result_file": "result.json", "verification_file": "verification.json", "verification_report": "verification.json", "validation_report": "verification.json", "export_report": "export_report.json", "source_index": "source_index.json", "source_manifest": "sources.json", "sources_file": "sources.json", "evidence_file": "evidence.json", "change_log_file": "change_log.json", "changes_file": "change_log.json",
    }
    core_fields = {"case_id", "parse", "case_status", "artifact", "evidence", "sources", "verification", "change_log", "missing_information", "uncertainty", "summary"}
    for field in bundle.get("contract_fields", []):
        if field in result:
            if not refresh:
                continue
            if field in core_fields:
                declared = _contract_declared_types(bundle, field)
                current = result[field]
                python_types = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool, "null": type(None)}
                matches = not declared or any(kind in python_types and isinstance(current, python_types[kind]) for kind in declared)
                if matches:
                    continue
        key = _contract_key(field)
        if key == "parse_status":
            result[field] = result["parse"]["status"]
            continue
        supplied_values = graph.get("contract_values", {}) if isinstance(graph.get("contract_values"), dict) else {}
        value = supplied_values.get(field) if field in supplied_values else aliases.get(key)
        declared_types = _contract_declared_types(bundle, field)
        if field not in supplied_values and "string" in declared_types:
            file_value = {"verification": "verification.json", "evidence": "evidence.json", "sources": "sources.json", "change_log": "change_log.json", "changes": "change_log.json"}.get(key)
            if file_value:
                value = file_value
        if field not in supplied_values and "array" in declared_types:
            array_values = {
                "entities": graph.get("nodes", []), "entity_table": graph.get("nodes", []), "biological_entities": graph.get("nodes", []), "entity_list": graph.get("nodes", []),
                "edges": graph.get("edges", []), "relations": graph.get("edges", []), "edge_table": graph.get("edges", []), "interactions": graph.get("edges", []),
                "aliases": [{"id": node.get("id"), "label": node.get("label"), "aliases": node.get("aliases", [])} for node in graph.get("nodes", [])],
                "legend_encoding": build_legend_encoding(graph).get("encodings", []), "data_map": render_info.get("data_map", []),
                "source_map": render_info.get("data_map", []) if graph.get("kind") == "chart" else result["evidence"],
                "evidence": result["evidence"], "verification": result["verification"], "verification_report": result["verification"], "validation_report": result["verification"],
                "parts": graph.get("parts", []), "part_list": graph.get("parts", []), "components": graph.get("parts", []),
                "pipes": graph.get("pipes", []), "pipe_list": graph.get("pipes", []), "connections": graph.get("pipes", []), "flows": graph.get("pipes", []),
                "steps": graph.get("steps", []), "step_list": graph.get("steps", []), "procedure": graph.get("steps", []),
                "stages": graph.get("stages", []), "stage_list": graph.get("stages", []), "technical_route": graph.get("stages", []), "route": graph.get("stages", []),
                "sources": result["sources"], "source_manifest": result["sources"], "change_log": result["change_log"], "changes": result["change_log"],
            }
            if key in array_values:
                value = array_values[key]
        if field not in supplied_values and "object" in declared_types:
            object_values = {"graph": graph, "editable_graph": graph, "legend_encoding": build_legend_encoding(graph), "encoding": build_legend_encoding(graph), "encoding_registry": build_legend_encoding(graph), "render_info": render_info, "export_report": artifact, "artifact": artifact, "artifacts": artifact}
            if key in object_values:
                value = object_values[key]
        if value is None and (any(token in key for token in ("editable", "source_file", "source_svg")) or key.endswith("_svg") or key == "svg_file"):
            value = artifact.get("editable_source")
        if value is None and (any(token in key for token in ("preview", "rendered_image", "rendered_png")) or key.endswith("_png") or key == "png_file"):
            value = artifact.get("preview")
        if value is None and (key.endswith("_pdf") or key == "pdf_file"):
            value = "figure.pdf" if "figure.pdf" in artifact.get("exports", []) else None
        if value is None and key in {"edge_list", "interaction_table", "interactions"}:
            value = "edges.json"
        if value is None and key in {"entity_list", "biological_entities"}:
            value = "entities.json"
        if value is None and "export" in key:
            value = "export_report.json" if "string" in declared_types else artifact.get("exports")
        if value is None and any(token in key for token in ("provenance", "sources", "source_records")):
            value = "sources.json" if "string" in declared_types else result["sources"]
        if value is None and any(token in key for token in ("verification", "validation", "checks")):
            value = "verification.json" if "string" in declared_types else result["verification"]
        if value is None and any(token in key for token in ("changes", "modifications", "change_records")):
            value = "change_log.json" if "string" in declared_types else result["change_log"]
        if value is None and "evidence" in key:
            value = "evidence.json" if "string" in declared_types else result["evidence"]
        if value is None and _derived_contract_kind(key) == "uncertainty":
            value = result["uncertainty"]
        if value is None and _derived_contract_kind(key) == "case_status":
            value = result["case_status"]
        if value is None and _derived_contract_kind(key) == "summary":
            value = result["summary"]
        if value is None and _derived_contract_kind(key) == "missing_information":
            value = result["missing_information"]
        if value is None:
            reason = f"No source-derived runtime value corresponds to contract field {field!r}"
            value = {"missing_information": missing(field, reason)}
            result["missing_information"].append(missing(field, reason))
        result[field] = value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="one case.json; never a multi-case batch")
    parser.add_argument("--out", required=True, help="case output directory, normally /app/output")
    parser.add_argument("--graph", help="optional agent-reviewed graph JSON conforming to schema/graph.schema.json")
    parser.add_argument("--reviewed", action="store_true", help="declare that native source coverage review is complete; requires --graph or a matching /app/work/graph.json")
    parser.add_argument("--workorder", choices=("schematic", "chart", "pathway", "apparatus", "route", "process", "edit"), help="override workorder inference")
    args = parser.parse_args(argv)
    started = time.monotonic()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    _ACTIVE.clear()
    bundle = load_case(args.case)
    if _isolated_chart_requested(bundle, args):
        from chart_run import main as chart_main
        return chart_main(argv)
    _ACTIVE.update({"out": out, "bundle": bundle})
    previous_draft = None
    previous_draft_path = out / "graph.draft.json"
    if previous_draft_path.is_file():
        try:
            candidate_draft = read_json(previous_draft_path)
            if isinstance(candidate_draft, dict) and str(candidate_draft.get("case_id")) == str(bundle.get("case_id")):
                previous_draft = candidate_draft
        except Exception:
            previous_draft = None
    graph_argument = args.graph
    default_reviewed = Path("/app/work/graph.json")
    if graph_argument is None and default_reviewed.is_file():
        try:
            default_value = read_json(default_reviewed)
            if isinstance(default_value, dict) and str(default_value.get("case_id")) == str(bundle.get("case_id")):
                graph_argument = str(default_reviewed)
        except Exception:
            graph_argument = None
    if args.reviewed and not graph_argument:
        raw_graph, supplied_errors = None, [missing("graph", "--reviewed requires --graph or a case-matching /app/work/graph.json after native source review")]
    else:
        raw_graph, supplied_errors = read_supplied_graph(graph_argument, bundle, reviewed=args.reviewed)

    # Resolve and read every declared input before touching any known old output.
    protected_paths = {Path(args.case).resolve()}
    if previous_draft is not None:
        protected_paths.add(previous_draft_path.resolve())
    if graph_argument:
        protected_paths.add(supplied_graph_path(graph_argument, bundle))
    for source in bundle.get("sources", []):
        if source.get("origin") and Path(str(source["origin"])).is_absolute():
            protected_paths.add(Path(str(source["origin"])).resolve())
    for filename in GENERATED_FILENAMES:
        stale = out / filename
        if stale.is_file() and not stale.is_symlink() and stale.resolve() not in protected_paths:
            stale.unlink()

    probe_environment(out)
    result = base_result(bundle)
    _ACTIVE.update({"out": out, "bundle": bundle, "result": result})
    mirror_contract(result, bundle, {}, {}, refresh=False)
    dump_json(out / "result.json", result)
    dump_json(out / "materials.json", materials_manifest(bundle))
    dump_json(out / "sources.json", source_manifest(bundle))
    dump_json(out / "source_index.json", materials_manifest(bundle))
    result["missing_information"].extend(supplied_errors)
    workorder = infer_apparatus_workorder(bundle, args.workorder or bundle.get("case", {}).get("workorder"))
    export_requirements, export_issues = requested_exports(bundle, raw_graph or raw_case_graph(bundle))
    result["missing_information"].extend(export_issues)
    brief = {
        "case_id": bundle["case_id"],
        "task": bundle["task"],
        "workorder": workorder or "inferred_from_actual_materials",
        "output_contract_fields": bundle["contract_fields"],
        "source_versions": source_manifest(bundle),
        "requested_font": requested_font(bundle, raw_graph or raw_case_graph(bundle)),
        "exports": export_requirements,
        "single_case": True,
    }
    dump_json(out / "brief.json", brief)

    case_graph = raw_case_graph(bundle) if raw_graph is None else None
    raw_for_build = dict(raw_graph or case_graph) if (raw_graph or case_graph) else None
    if raw_for_build is not None and workorder and not raw_for_build.get("kind"):
        raw_for_build["kind"] = workorder
    raw_kind = normalize_text((raw_for_build or {}).get("kind") or (raw_for_build or {}).get("workorder"))
    specific_task = _specific_task_text(bundle)
    if raw_for_build is None and re.search(r"\b(?:pathway|mechanism|signaling|signalling)\b|机制图|信号通路|生物机制", specific_task, re.I) and not re.search(r"装置|apparatus|技术路线|technical route", specific_task, re.I):
        workorder = "pathway"
    apparatus_mode = raw_kind in APPARATUS_KINDS | {"apparatus_and_technical_route", "technical_route"} or (workorder in APPARATUS_KINDS and raw_kind not in {"chart", "pathway", "concept", "edit"})
    if apparatus_mode:
        graph, graph_issues, uncertainty, evidence_rows = build_apparatus_graph(bundle, raw_for_build, workorder if workorder in APPARATUS_KINDS else None)
    else:
        graph, graph_issues, uncertainty, evidence_rows = build_graph(bundle, raw_for_build, workorder)
    graph["export"] = dict(brief["exports"])
    graph["font_family"] = brief["requested_font"]
    extraction = graph.get("extraction") or graph.get("metadata", {}).get("extraction")
    if raw_graph is not None and previous_draft is not None and extraction == "agent_reviewed":
        review_record = _review_record(previous_draft, graph)
        graph.setdefault("metadata", {})["review"] = review_record
        result["change_log"].append({"file": "graph.json", "change": "reviewed draft diff", "reason": "deterministic comparison with the preserved first-pass draft", **review_record})
    if raw_for_build is not None and graph.get("kind") == "edit":
        for key in ("source_svg", "editable_source", "operations"):
            if key in raw_for_build:
                graph[key] = raw_for_build[key]
        if raw_for_build.get("base_svg") and not graph.get("source_svg"):
            graph["source_svg"] = raw_for_build["base_svg"]
        if raw_for_build.get("edits") and not graph.get("operations"):
            graph["operations"] = raw_for_build["edits"]
    result["missing_information"].extend(graph_issues)
    result["uncertainty"].extend(uncertainty)
    brief["resolved_workorder"] = graph.get("kind")
    dump_json(out / "brief.json", brief)
    dump_json(out / "graph.json", graph)
    dump_json(out / "graph.draft.json", previous_draft if raw_graph is not None and previous_draft is not None else graph)
    dump_json(out / "entities.json", graph.get("nodes", []))
    dump_json(out / "relations.json", graph.get("edges", []))
    dump_json(out / "edges.json", graph.get("edges", []))
    dump_json(out / "aliases.json", [{key: node.get(key) for key in ("id", "label", "canonical_name", "species", "aliases", "database_ids") if node.get(key) is not None} for node in graph.get("nodes", [])])
    dump_json(out / "parts.json", graph.get("parts", []))
    dump_json(out / "pipes.json", graph.get("pipes", []))
    dump_json(out / "steps.json", graph.get("steps", []))
    dump_json(out / "stages.json", graph.get("stages", []))
    dump_json(out / "legend_encoding.json", build_legend_encoding(graph))
    dump_json(out / "evidence.json", evidence_rows)
    _ACTIVE.update({"graph": graph, "render_info": render_info if "render_info" in locals() else {}})

    render_info: dict[str, Any] = {"width": graph.get("width", 1200), "height": graph.get("height", 800), "layout": [], "data_map": [], "warnings": []}
    _ACTIVE["render_info"] = render_info
    font = FontManager(brief["requested_font"], needs_cjk(graph, bundle["task"]))
    edit_checks: list[dict[str, Any]] = []
    has_content = bool(graph.get("series")) if graph.get("kind") == "chart" else bool(graph.get("parts") or graph.get("steps") or graph.get("stages")) if is_apparatus(graph) else bool(graph.get("nodes")) or graph.get("kind") == "edit"
    if has_content and not supplied_errors:
        if graph.get("kind") == "edit":
            render_info, changes, edit_evidence, edit_checks, edit_issues, edit_uncertainty = apply_source_edit(graph, bundle, out)
            result["change_log"].extend(changes)
            evidence_rows.extend(edit_evidence)
            result["missing_information"].extend(edit_issues)
            result["uncertainty"].extend(edit_uncertainty)
        elif is_apparatus(graph):
            render_info, _ = render_apparatus(graph, out, font)
            graph["layout"] = render_info.get("layout", [])
            result["change_log"].append({"file": "figure.svg", "change": "generated apparatus/procedure/route from normalized source-bound IR", "reason": "explicit interfaces, deterministic orthogonal routing and swimlane layout"})
            dump_json(out / "data_map.json", render_info.get("data_map", []))
        else:
            render_info, _ = render_figure(graph, out, font, ROOT / "templates")
            graph["layout"] = render_info.get("layout", [])
            result["change_log"].append({"file": "figure.svg", "change": "generated from normalized source-bound graph", "reason": "deterministic layout and data/relationship mapping"})
            if graph["kind"] in ("chart", "pathway"):
                dump_json(out / "data_map.json", render_info.get("data_map", []))
            if graph["kind"] == "chart":
                dump_json(out / "annotation_check.json", annotation_checks(graph, render_info))
    else:
        result["uncertainty"].append("No scientifically valid figure was drawn because no source-valid graph content was available.")

    dump_json(out / "graph.json", graph)
    dump_json(out / "entities.json", graph.get("nodes", []))
    dump_json(out / "relations.json", graph.get("edges", []))
    dump_json(out / "edges.json", graph.get("edges", []))
    dump_json(out / "aliases.json", [{key: node.get(key) for key in ("id", "label", "canonical_name", "species", "aliases", "database_ids") if node.get(key) is not None} for node in graph.get("nodes", [])])
    dump_json(out / "parts.json", graph.get("parts", []))
    dump_json(out / "pipes.json", graph.get("pipes", []))
    dump_json(out / "steps.json", graph.get("steps", []))
    dump_json(out / "stages.json", graph.get("stages", []))
    dump_json(out / "legend_encoding.json", build_legend_encoding(graph))
    dump_json(out / "evidence.json", evidence_rows)
    if graph.get("kind") == "chart" and not (out / "data_map.json").exists():
        dump_json(out / "data_map.json", [])
        dump_json(out / "annotation_check.json", annotation_checks(graph, render_info))

    if (out / "figure.svg").is_file():
        artifact, export_checks = export_figure(out / "figure.svg", out, brief["exports"])
        verification = []
        verification.extend(edit_checks)
        verification.extend(export_checks)
        verification.extend(verify_apparatus(out, graph, render_info, font) if is_apparatus(graph) else verify_svg(out, graph, render_info, font))
        verification.extend(verify_exports(out, render_info, brief["exports"]))
        if graph.get("kind") == "chart":
            if render_info.get("palette_check"):
                verification.append(render_info["palette_check"])
            for check in annotation_checks(graph, render_info):
                verification.append({"check": f"chart annotation: {check['check']}", **{key: value for key, value in check.items() if key != "check"}})
        if render_info.get("unrendered_error_points"):
            result["missing_information"].append(missing("series.error_label", "Error values lacking explicit meanings were not rendered as error bars"))
        if not result["change_log"]:
            result["change_log"].append({"file": "figure.svg", "change": "opened for verification", "reason": "no source edit was applied"})
    else:
        artifact = {"editable_source": missing("artifact.editable_source", "no source-valid figure generated"), "exports": [], "preview": missing("artifact.preview", "no rendered figure generated"), "pdf_method": None, "png_method": None, "png_dpi": None}
        verification = [{"check": "editable SVG exists", "result": "fail", "detail": "no source-valid graph content or readable edit source"}, {"check": "PDF opens and has a page", "result": "fail", "detail": "not generated"}, {"check": "PNG is non-blank", "result": "fail", "detail": "not generated"}]

    evidence_failures = []
    exact_count = 0
    for item in evidence_rows:
        checked = resolve_evidence(item, bundle)
        if graph.get("kind") == "edit" and item.get("source") == "task" and str(item.get("quote") or "") in str(bundle.get("task") or ""):
            checked.update({"valid": True, "exact": True})
        if not checked.get("valid"):
            evidence_failures.append(item.get("element_id"))
        exact_count += int(bool(checked.get("exact")))
    generic_axis_labels = {"value", "values", "x", "y", "category", "categories", "数值", "类别"}
    sourced_axes = [axis for axis in graph.get("axes", {}).values() if str(axis.get("label", "")).casefold() not in generic_axis_labels and axis.get("evidence")]
    points = [point for series in graph.get("series", []) for point in series.get("rows", [])]
    error_points = [point for point in points if point.get("err") is not None]
    error_series = [series for series in graph.get("series", []) if any(point.get("err") is not None for point in series.get("rows", []))]
    zoned_nodes = [node for node in graph.get("nodes", []) if node.get("zone")]
    n_points = [point for point in points if point.get("n") is not None]
    expected_evidence = len(graph.get("nodes", [])) + len(graph.get("edges", [])) + len(graph.get("zones", [])) + len(zoned_nodes) + len(graph.get("series", [])) + len(points) + len(error_points) + len(error_series) + len(n_points) + len(graph.get("annotations", [])) + len(sourced_axes)
    if graph.get("kind") == "edit":
        expected_evidence = len([change for change in result["change_log"] if change.get("evidence")])
    graph_point_ids = {point["id"] for point in points}
    evidence_point_ids = {item.get("element_id") for item in evidence_rows if item.get("element_type") == "data"}
    ids_aligned = graph_point_ids == evidence_point_ids
    if is_apparatus(graph):
        required_pairs = ([('part', item['id']) for item in graph.get('parts', [])] + [('pipe', item['id']) for item in graph.get('pipes', [])] + [('step', item['id']) for item in graph.get('steps', [])] + [('stage', item['id']) for item in graph.get('stages', [])] + [('stage_field', f"{item['id']}.{field}") for item in graph.get('stages', []) for field in ('objective', 'methods', 'outputs', 'milestone') if item.get(field)] + [('step_transition', f"{item['id']}.{field}.{target}") for item in graph.get('steps', []) for field in ('next', 'depends_on') for target in item.get(field, [])] + [('stage_dependency', f"{item['id']}.depends_on.{source}") for item in graph.get('stages', []) for source in item.get('depends_on', [])])
        observed_pairs = {(item.get('element_type'), item.get('element_id')) for item in evidence_rows}
        ids_aligned = all(pair in observed_pairs for pair in required_pairs)
        expected_evidence = len(required_pairs)
    evidence_ok = not evidence_failures and ids_aligned and len(evidence_rows) >= expected_evidence and (expected_evidence > 0 or graph.get("kind") == "edit")
    verification.append({"check": "every scientific element has source-located verbatim evidence", "result": "pass" if evidence_ok else "fail", "expected": expected_evidence, "evidence_items": len(evidence_rows), "exact_quote_hits": exact_count, "failures": evidence_failures, "graph_data_ids": sorted(graph_point_ids), "evidence_data_ids": sorted(evidence_point_ids)})
    if graph.get("kind") == "chart":
        mapped = render_info.get("data_map", [])
        mapping_failures = []
        by_id: dict[str, list[dict[str, Any]]] = {}
        for row in mapped:
            by_id.setdefault(str(row.get("mark")), []).append(row)
        for point in points:
            candidates = by_id.get(point["id"], [])
            if len(candidates) != 1:
                mapping_failures.append(f"{point['id']}: mapped {len(candidates)} times")
                continue
            row = candidates[0]
            table, record = _find_record(point["evidence"], bundle)
            if table is None or record is None:
                mapping_failures.append(f"{point['id']}: source record missing")
                continue
            actual_y = _cell(record, point["column"])
            actual_x = _cell(record, point["x_column"])
            if row.get("table") != table["id"] or str(row.get("row")) != str(record["row"]) or row.get("column") != point["column"] or row.get("x_column") != point["x_column"] or not _same_value(row.get("value"), actual_y) or not _same_value(row.get("x"), actual_x):
                mapping_failures.append(f"{point['id']}: table/row/column/x/y mismatch")
            if point.get("err") is not None:
                actual_error = _cell(record, point["error_column"])
                if row.get("error_column") != point["error_column"] or not _same_value(row.get("error"), actual_error):
                    mapping_failures.append(f"{point['id']}: error mapping mismatch")
        if len(mapped) != len(points):
            mapping_failures.append(f"mapped count {len(mapped)} != point count {len(points)}")
        mapping_ok = not mapping_failures
        verification.append({"check": "every rendered data mark maps to table/column/row/value", "result": "pass" if mapping_ok else "fail", "mapped": len(mapped), "failures": mapping_failures[:30]})
    if graph.get("kind") == "pathway":
        mapped = render_info.get("data_map", [])
        expected_mappings = sum(1 for encoding in graph.get("encodings", []) for element in (graph.get("nodes", []) if encoding.get("target") == "node" else graph.get("edges", [])))
        mapping_failures = []
        for row in mapped:
            if row.get("status") != "mapped":
                mapping_failures.append(f"{row.get('element_id')}: visual value not reported")
                continue
            ev = row.get("evidence") or {}
            table, record = _find_record(ev, bundle)
            actual = _cell(record, ev.get("column")) if record is not None else None
            if table is None or record is None or not _same_value(row.get("value"), actual) or not resolve_evidence(ev, bundle).get("valid"):
                mapping_failures.append(f"{row.get('element_id')}: table/row/column/value or quote mismatch")
        if len(mapped) != expected_mappings:
            mapping_failures.append(f"mapped count {len(mapped)} != expected encoding-element count {expected_mappings}")
        verification.append({"check": "every pathway visual encoding maps to table/column/row/value", "result": "pass" if not mapping_failures else "fail", "mapped": len(mapped), "expected": expected_mappings, "failures": mapping_failures[:30]})

    result["artifact"] = artifact
    dump_json(out / "render_info.json", render_info)
    result["evidence"] = evidence_rows
    result["sources"] = source_manifest(bundle)
    result["verification"] = verification
    result["uncertainty"].extend(render_info.get("warnings", []))
    result["uncertainty"] = list(dict.fromkeys(str(item) for item in result["uncertainty"]))
    result["summary"] = {"workorder": graph.get("kind"), "entities": len(graph.get("nodes", [])), "relations": len(graph.get("edges", [])), "parts": len(graph.get("parts", [])), "pipes": len(graph.get("pipes", [])), "steps": len(graph.get("steps", [])), "stages": len(graph.get("stages", [])), "pipe_endpoint_closure": 1.0 if graph.get("pipes") and all((out / "figure.svg").is_file() for _ in [0]) and not any(check["check"] == "pipe endpoints close over declared parts and named interfaces" and check["result"] != "pass" for check in verification) else 0.0 if graph.get("pipes") else None, "series": len(graph.get("series", [])), "data_points": sum(len(item.get("rows", [])) for item in graph.get("series", [])), "editable_svg": (out / "figure.svg").is_file(), "pdf": (out / "figure.pdf").is_file(), "png": (out / "figure.png").is_file(), "visual_encodings": len(graph.get("encodings", [])), "transmembrane_entities": sum(bool(node.get("transmembrane")) for node in graph.get("nodes", [])), "elapsed_seconds": round(time.monotonic() - started, 3)}
    review_pending = extraction in {"conservative_patterns", "automatic"}
    checklist_elements = []
    for element_type, key, label_key in (("part", "parts", "label"), ("pipe", "pipes", "medium"), ("step", "steps", "text"), ("stage", "stages", "label"), ("node", "nodes", "label"), ("edge", "edges", "label")):
        for item in graph.get(key, []):
            label = item.get(label_key) or item.get("name") or item.get("relation") or item.get("kind") or item.get("id")
            checklist_elements.append({"element_type": element_type, "id": item.get("id"), "label": label, "evidence": item.get("evidence"), "source_supported": bool((item.get("evidence") or {}).get("valid"))})
    dump_json(out / "review_checklist.json", {"case_id": bundle["case_id"], "review_status": "pending_native_review" if review_pending else "native_review_declared_or_structured", "instruction": "Compare every element and every requested output_contract field with the original sources; correct graph.json, then rerun with --reviewed." if review_pending else "Review declared; inspect the deterministic draft diff and final verification.", "second_pass": "python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --graph /app/work/graph.json --reviewed" if review_pending else None, "elements": checklist_elements, "output_contract_fields": bundle.get("contract_fields", []), "missing_information": result["missing_information"], "uncertainty": result["uncertainty"]})
    dump_json(out / "verification.json", verification)
    dump_json(out / "sources.json", result["sources"])
    dump_json(out / "change_log.json", result["change_log"])
    dump_json(out / "export_report.json", {"requirements": brief["exports"], "artifact": artifact})

    mirror_contract(result, bundle, graph, render_info, refresh=True)
    # Early partial mirroring may have encountered the same unresolved field already.
    result["missing_information"] = list({(item.get("field"), item.get("reason")): item for item in result["missing_information"] if isinstance(item, dict)}.values())
    retained_missing = []
    for item in result["missing_information"]:
        field = item.get("field")
        early_contract_gap = field in bundle.get("contract_fields", []) and str(item.get("reason", "")).startswith("No source-derived runtime value corresponds to contract field")
        current_value = result.get(field)
        now_resolved = not (isinstance(current_value, dict) and "missing_information" in current_value) and current_value is not None
        if early_contract_gap and now_resolved:
            continue
        retained_missing.append(item)
    result["missing_information"] = retained_missing
    initial_contract_issues = validate_result_contract(result, bundle, out)
    deferred_prefixes = tuple(f"output_contract.{field}:" for field in bundle.get("contract_fields", []) if _derived_contract_kind(_contract_key(field)) is not None)
    result["missing_information"].extend(item for item in initial_contract_issues if not str(item.get("reason", "")).startswith(deferred_prefixes))
    required_input_failure = any(item["field"] in ("case", "case_id", "output_contract", "materials", "graph") for item in result["missing_information"])
    has_figure = (out / "figure.svg").is_file()
    has_exports = (out / "figure.pdf").is_file() and (out / "figure.png").is_file()
    if bundle["parse"]["status"] == "failed" or not has_figure or required_input_failure:
        result["case_status"] = "blocked"
    elif required_input_failure or bundle["parse"]["status"] != "ok" or graph_issues or result["missing_information"] or result["uncertainty"] or not has_exports or not critical_pass(verification) or not evidence_ok:
        result["case_status"] = "incomplete"
    else:
        result["case_status"] = "complete"
    # Status and other derived aliases can affect their own declared schema. Iterate
    # monotonically (never upgrade) until values, diagnostics and validation agree.
    contract_issues = initial_contract_issues
    for _ in range(4):
        refresh_derived_contract(result, bundle, graph)
        contract_issues = validate_result_contract(result, bundle, out)
        base_missing = [item for item in result["missing_information"] if item.get("field") != "output_contract.content"]
        updated_missing = base_missing + contract_issues
        changed = updated_missing != result["missing_information"]
        result["missing_information"] = updated_missing
        if contract_issues and result["case_status"] == "complete":
            result["case_status"] = "incomplete"
            changed = True
        if not changed:
            break
    refresh_derived_contract(result, bundle, graph)
    contract_issues = validate_result_contract(result, bundle, out)
    if contract_issues and result["case_status"] == "complete":
        result["case_status"] = "incomplete"
        refresh_derived_contract(result, bundle, graph)
        contract_issues = validate_result_contract(result, bundle, out)
    verification.append({"check": "declared output_contract field types and file references", "result": "pass" if not contract_issues else "fail", "issues": contract_issues})
    dump_json(out / "verification.json", verification)
    dump_json(out / "result.json", result)
    print(json.dumps({"case_id": result["case_id"], "case_status": result["case_status"], "parse_status": result["parse"]["status"], "artifact": result["artifact"], "elapsed_seconds": round(time.monotonic() - started, 3)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        # Last-resort controlled failure: preserve actual case identity, IR and dynamic contract.
        output = Path("unknown")
        try:
            output = _ACTIVE.get("out") or (Path(sys.argv[sys.argv.index("--out") + 1]).resolve() if "--out" in sys.argv else Path("/app/output"))
            output = Path(output)
            output.mkdir(parents=True, exist_ok=True)
            bundle = _ACTIVE.get("bundle")
            failure = _ACTIVE.get("result") or {"case_id": bundle["case_id"] if bundle else "unresolved_case_id", "parse": {"status": "failed", "notes": []}, "artifact": {"editable_source": missing("artifact.editable_source", "runtime stopped"), "exports": [], "preview": missing("artifact.preview", "runtime stopped")}, "evidence": [], "sources": [], "change_log": [], "missing_information": [], "uncertainty": []}
            failure["case_status"] = "failed"
            failure.setdefault("verification", []).append({"check": "runtime", "result": "fail", "detail": f"{type(exc).__name__}: {exc}"})
            failure.setdefault("missing_information", []).append(missing("runtime", f"{type(exc).__name__}: {exc}"))
            failure.setdefault("uncertainty", []).append("Execution stopped before completion; retained artifacts may be partial.")
            failure["summary"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            graph = _ACTIVE.get("graph")
            if graph is not None:
                dump_json(output / "graph.json", graph)
                dump_json(output / "entities.json", graph.get("nodes", []))
                dump_json(output / "relations.json", graph.get("edges", []))
                dump_json(output / "edges.json", graph.get("edges", []))
                dump_json(output / "aliases.json", [{key: node.get(key) for key in ("id", "label", "canonical_name", "species", "aliases", "database_ids") if node.get(key) is not None} for node in graph.get("nodes", [])])
                for filename, field in (("parts.json", "parts"), ("pipes.json", "pipes"), ("steps.json", "steps"), ("stages.json", "stages")):
                    dump_json(output / filename, graph.get(field, []))
                dump_json(output / "legend_encoding.json", build_legend_encoding(graph))
            if bundle is not None:
                mirror_contract(failure, bundle, graph or {}, _ACTIVE.get("render_info") or {}, refresh=True)
            dump_json(output / "result.json", failure)
            print(json.dumps({"case_id": failure.get("case_id"), "case_status": "failed", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        except Exception:
            print(f"Controlled failure before result.json could be written: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(0)
