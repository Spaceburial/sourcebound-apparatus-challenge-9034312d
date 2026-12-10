#!/usr/bin/env python3
"""Create or edit one source-bound scientific chart; never process a case batch."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chartlib.caseio import dump_json, load_case, materials_manifest, read_json
from chartlib.edits import apply_source_edit
from chartlib.evidence import make_evidence, resolve_evidence
from lib.export import export_figure
from chartlib.fonts import FontManager
from chartlib.graph import GENERIC_AXES, auto_chart, build_data_map, build_graph
from chartlib.svg import render_figure
from chartlib.verify import annotation_checks, critical_pass, verify_data_map, verify_exports, verify_svg
from probe import probe_environment

GENERATED = ("result.json", "probe.json", "materials.json", "brief.json", "graph.json", "graph.draft.json", "review_checklist.json", "series.json", "evidence.json", "data_map.json", "annotation_check.json", "render_info.json", "reproduce.json", "figure.svg", "figure.pdf", "figure.png", "figure.eps", "figure.tiff", "figure.tif")
_ACTIVE: dict[str, Any] = {}


def missing(field: str, reason: str) -> dict[str, str]:
    return {"field": field, "reason": reason}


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
        "summary": "Input parsed; source-valid chart generation is pending.",
    }


def source_manifest(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    return [{key: source.get(key) for key in ("id", "name", "kind", "version", "sha256", "origin", "row_count", "extraction_method") if source.get(key) is not None} for source in bundle.get("sources", [])]


def requested_font(bundle: dict[str, Any], raw: dict[str, Any] | None) -> str:
    case = bundle.get("case", {})
    containers = [raw or {}, case.get("export") if isinstance(case.get("export"), dict) else {}, case.get("constraints") if isinstance(case.get("constraints"), dict) else {}, case]
    for container in containers:
        for key in ("font_family", "font", "typeface"):
            if isinstance(container.get(key), str) and container[key].strip():
                return container[key].strip()
    return "DejaVu Sans"


def requested_exports(bundle: dict[str, Any], raw: dict[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, str]]]:
    case = bundle.get("case", {})
    containers = [raw or {}, case.get("constraints"), case.get("export"), case.get("output"), bundle.get("contract")]
    dpi_values, format_values, color_values = [], [], []

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 7 or not isinstance(value, dict):
            return
        if {"$schema", "properties", "items", "required", "enum"} & set(value):
            return
        for key, item in value.items():
            normalized = str(key).casefold().replace("-", "_")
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
                    if isinstance(child, dict):
                        visit(child, depth + 1)

    for container in containers:
        visit(container)
    issues = []
    dpi = 200
    if dpi_values:
        try:
            match = re.search(r"\d+", str(dpi_values[-1]))
            dpi = int(match.group()) if match else 0
            if not 72 <= dpi <= 1200:
                raise ValueError
        except (ValueError, TypeError):
            issues.append(missing("export.png_dpi", f"Requested DPI must be an integer from 72 to 1200; received {dpi_values[-1]!r}"))
            dpi = 200
    formats = {"svg", "pdf", "png"}
    for value in format_values:
        leaves = value if isinstance(value, list) else [value]
        for leaf in leaves:
            found = re.findall(r"(?i)(?<![a-z])(svg|pdf|png|eps|tiff|tif)(?![a-z])", str(leaf))
            if not found and str(leaf).strip():
                issues.append(missing("export.formats", f"Unsupported requested export format {leaf!r}"))
            for item in found:
                formats.add("tiff" if item.casefold() == "tif" else item.casefold())
    aliases = {"rgb": "rgb", "srgb": "rgb", "devicergb": "rgb", "cmyk": "cmyk", "devicecmyk": "cmyk", "gray": "grayscale", "grey": "grayscale", "grayscale": "grayscale", "greyscale": "grayscale"}
    color = "rgb"
    if color_values:
        requested = str(color_values[-1]).strip().casefold()
        if requested not in aliases:
            issues.append(missing("export.color_space", f"Unsupported color space {requested!r}"))
        else:
            color = aliases[requested]
    return {"png_dpi": dpi, "formats": sorted(formats), "color_space": color}, issues


def mirror_contract(result: dict[str, Any], bundle: dict[str, Any]) -> None:
    artifact = result.get("artifact", {})
    aliases = {
        "editable_source": artifact.get("editable_source"), "editable_file": artifact.get("editable_source"), "source_file": artifact.get("editable_source"), "source_svg": artifact.get("editable_source"), "figure_svg": artifact.get("editable_source"), "svg": artifact.get("editable_source"),
        "exports": artifact.get("exports"), "export_files": artifact.get("exports"), "rendered_exports": artifact.get("exports"), "pdf": "figure.pdf" if "figure.pdf" in artifact.get("exports", []) else None, "figure_pdf": "figure.pdf" if "figure.pdf" in artifact.get("exports", []) else None,
        "png": "figure.png" if "figure.png" in artifact.get("exports", []) else None, "preview": artifact.get("preview"), "rendered_preview": artifact.get("preview"), "preview_png": artifact.get("preview"), "figure_png": "figure.png" if "figure.png" in artifact.get("exports", []) else None,
        "eps": "figure.eps" if "figure.eps" in artifact.get("exports", []) else None, "tiff": "figure.tiff" if "figure.tiff" in artifact.get("exports", []) else None, "tif": "figure.tiff" if "figure.tiff" in artifact.get("exports", []) else None,
        "artifact": artifact, "artifacts": artifact, "artifact_files": artifact, "figure": artifact, "main_result": artifact,
        "graph": "graph.json", "editable_graph": "graph.json", "series": "series.json", "series_file": "series.json", "data_map": "data_map.json", "source_map": "data_map.json", "source_data_map": "data_map.json", "annotation_check": "annotation_check.json", "annotation_checks": "annotation_check.json",
        "brief": "brief.json", "materials": "materials.json", "render_info": "render_info.json", "probe": "probe.json", "reproduce": "reproduce.json", "reproducibility": "reproduce.json", "result": "result.json", "result_file": "result.json",
        "evidence": result.get("evidence"), "sources": result.get("sources"), "source_versions": result.get("sources"), "verification": result.get("verification"), "change_log": result.get("change_log"), "changes": result.get("change_log"), "missing_information": result.get("missing_information"), "uncertainty": result.get("uncertainty"), "summary": result.get("summary"), "case_status": result.get("case_status"), "status": result.get("case_status"), "parse_status": result.get("parse", {}).get("status"),
    }
    for field in bundle.get("contract_fields", []):
        if field == "case_id":
            result[field] = result["case_id"]
            continue
        key = field.strip().casefold().replace("-", "_").replace(" ", "_")
        value = aliases.get(key)
        if value is None and "svg" in key:
            value = artifact.get("editable_source")
        if value is None and any(token in key for token in ("preview", "rendered_image", "rendered_png")):
            value = artifact.get("preview")
        if value is None and "export" in key:
            value = artifact.get("exports")
        if value is None and "data_map" in key:
            value = "data_map.json"
        if value is None and "annotation" in key:
            value = "annotation_check.json"
        if value is None and "evidence" in key:
            value = result.get("evidence")
        if value is None and any(token in key for token in ("provenance", "source_records")):
            value = result.get("sources")
        if value is None and any(token in key for token in ("verification", "validation", "checks")):
            value = result.get("verification")
        if value is None and "status" in key:
            value = result.get("case_status")
        if value is None and "summary" in key:
            value = result.get("summary")
        if value is None:
            result.setdefault("missing_information", []).append(missing(field, f"No source-derived runtime value corresponds to contract field {field!r}"))
            value = {"missing_information": missing(field, f"No source-derived runtime value corresponds to contract field {field!r}")}
        result[field] = value


def _schema_problem(value: Any, schema: Any, path: str, root: dict[str, Any], depth: int = 0) -> str | None:
    if depth > 10 or not isinstance(schema, dict):
        return None
    reference = schema.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/"):
        target: Any = root
        for token in reference[2:].split("/"):
            if not isinstance(target, dict):
                return None
            target = target.get(token.replace("~1", "/").replace("~0", "~"))
        return _schema_problem(value, target, path, root, depth + 1)
    expected = schema.get("type")
    types = expected if isinstance(expected, list) else [expected] if isinstance(expected, str) else []
    python_types = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool, "null": type(None)}
    if types and not any(kind in python_types and isinstance(value, python_types[kind]) and (kind not in ("integer", "number") or not isinstance(value, bool)) for kind in types):
        return f"{path}: expected {expected!r}, got {type(value).__name__}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{path}: outside declared enum"
    if isinstance(value, dict):
        for field in schema.get("required", []):
            if field not in value:
                return f"{path}: required property {field!r} missing"
        for field, subschema in (schema.get("properties") or {}).items():
            if field in value:
                problem = _schema_problem(value[field], subschema, f"{path}.{field}", root, depth + 1)
                if problem:
                    return problem
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            return f"{path}: fewer than minItems"
        if schema.get("items"):
            for index, item in enumerate(value):
                problem = _schema_problem(item, schema["items"], f"{path}[{index}]", root, depth + 1)
                if problem:
                    return problem
    if isinstance(value, str) and schema.get("minLength") and len(value) < schema["minLength"]:
        return f"{path}: shorter than minLength"
    return None


def validate_contract(result: dict[str, Any], bundle: dict[str, Any], out: Path) -> list[dict[str, str]]:
    contract = bundle.get("contract")
    problems = []
    if isinstance(contract, dict):
        if "properties" in contract:
            schema = contract
        elif isinstance(contract.get("fields"), dict):
            schema = {"type": "object", "required": list(contract["fields"]), "properties": contract["fields"]}
        else:
            schema = {"type": "object", "required": list(contract), "properties": contract}
        problem = _schema_problem(result, schema, "output_contract", schema)
        if problem:
            problems.append(problem)
    file_tokens = ("editable_source", "source_svg", "figure_svg", "svg", "pdf", "png", "preview", "data_map", "source_map", "annotation_check", "graph", "series", "brief", "materials", "render_info", "probe", "reproduce", "result_file", "eps", "tiff", "tif")
    for field in bundle.get("contract_fields", []):
        key = field.casefold().replace("-", "_")
        if key not in file_tokens and not any(key.endswith("_" + token) for token in ("svg", "pdf", "png", "file")):
            continue
        values = result.get(field) if isinstance(result.get(field), list) else [result.get(field)]
        for value in values:
            if not isinstance(value, str) or Path(value).name != value or not (out / value).is_file() or (out / value).stat().st_size == 0:
                problems.append(f"output_contract.{field}: missing or invalid file reference {value!r}")
    return [missing("output_contract.content", problem) for problem in problems]


def implementation_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted(ROOT.rglob("*")):
        if path.is_file() and path.suffix in (".py", ".json", ".md") and ".git" not in path.parts:
            digest.update(str(path.relative_to(ROOT)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="one case.json, normally /input/case.json")
    parser.add_argument("--out", required=True, help="one-case output directory, normally /app/output")
    parser.add_argument("--graph", help="agent-reviewed graph JSON conforming to schema/graph.schema.json")
    parser.add_argument("--reviewed", action="store_true", help="declare native source/mapping review; synchronize graph provenance")
    parser.add_argument("--workorder", help="accepted for the unified entrypoint; explicit chart/edit graph semantics take precedence")
    args = parser.parse_args(argv)
    started = time.monotonic()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    _ACTIVE.clear()
    bundle = load_case(args.case)
    supplied_errors = []
    raw_graph = None
    graph_path = None
    if args.graph:
        graph_path = Path(args.graph).expanduser().resolve()
        try:
            raw_graph = read_json(graph_path)
            if not isinstance(raw_graph, dict):
                raise ValueError("graph root must be an object")
        except Exception as exc:
            supplied_errors.append(missing("graph", f"Cannot read supplied graph {graph_path}: {type(exc).__name__}: {exc}"))
    if args.reviewed:
        raw_graph = dict(raw_graph or auto_chart(bundle))
        raw_graph["extraction"] = "agent_reviewed"
        if isinstance(raw_graph.get("metadata"), dict):
            raw_graph["metadata"] = {**raw_graph["metadata"], "extraction": "agent_reviewed"}
    previous_draft_path = out / "graph.draft.json"
    previous_draft = None
    if previous_draft_path.is_file():
        try:
            candidate = read_json(previous_draft_path)
            if isinstance(candidate, dict) and str(candidate.get("case_id")) == str(bundle.get("case_id")):
                previous_draft = candidate
        except Exception:
            previous_draft = None
    protected = {Path(args.case).resolve()}
    if previous_draft is not None:
        protected.add(previous_draft_path.resolve())
    if graph_path:
        protected.add(graph_path)
    for source in bundle.get("sources", []):
        if source.get("origin") and Path(str(source["origin"])).is_absolute():
            protected.add(Path(str(source["origin"])).resolve())
    for filename in GENERATED:
        stale = out / filename
        if stale.is_file() and not stale.is_symlink() and stale.resolve() not in protected:
            stale.unlink()
    probe_environment(out)
    result = base_result(bundle)
    result["missing_information"].extend(supplied_errors)
    _ACTIVE.update({"out": out, "bundle": bundle, "result": result})
    mirror_contract(result, bundle)
    dump_json(out / "result.json", result)
    dump_json(out / "materials.json", materials_manifest(bundle))
    export_requirements, export_issues = requested_exports(bundle, raw_graph)
    result["missing_information"].extend(export_issues)
    brief = {"case_id": bundle["case_id"], "task": bundle["task"], "workorder": "source_value_chart", "output_contract_fields": bundle["contract_fields"], "source_versions": source_manifest(bundle), "requested_font": requested_font(bundle, raw_graph), "exports": export_requirements, "single_case": True, "reviewed_graph_supplied": raw_graph is not None}
    dump_json(out / "brief.json", brief)
    graph, graph_issues, uncertainty, evidence_rows = build_graph(bundle, raw_graph)
    result["missing_information"].extend(graph_issues)
    result["uncertainty"].extend(uncertainty)
    brief["resolved_workorder"] = graph["kind"]
    dump_json(out / "brief.json", brief)
    dump_json(out / "graph.json", graph)
    dump_json(out / "graph.draft.json", previous_draft if previous_draft is not None and raw_graph is not None else graph)
    review_pending = graph.get("extraction") != "agent_reviewed"
    review_elements = [{"element_type": "series", "id": item.get("id"), "label": item.get("name"), "evidence": item.get("evidence"), "source_supported": bool((item.get("evidence") or {}).get("valid"))} for panel in graph.get("panels", []) for item in panel.get("series", [])]
    dump_json(out / "review_checklist.json", {"case_id": bundle["case_id"], "review_status": "pending_native_review" if review_pending else "native_review_declared", "instruction": "Check table/column mappings, units, errors, n, annotations and source edits against original materials, then rerun with --reviewed." if review_pending else "Native review declared; inspect final data mappings and exports.", "elements": review_elements, "output_contract_fields": bundle.get("contract_fields", []), "missing_information": result["missing_information"], "uncertainty": result["uncertainty"]})
    if previous_draft is not None and raw_graph is not None and not review_pending:
        result["change_log"].append({"file": "graph.json", "change": "reviewed draft diff", "baseline_sha256": hashlib.sha256(json.dumps(previous_draft, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest(), "reviewed_sha256": hashlib.sha256(json.dumps(graph, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()})
    dump_json(out / "series.json", {"case_id": graph["case_id"], "panels": graph.get("panels", [])})
    dump_json(out / "evidence.json", evidence_rows)
    render_info: dict[str, Any] = {"width": graph.get("width", 1400), "height": graph.get("height", 900), "layout": [], "warnings": [], "output_dir": str(out)}
    data_map: dict[str, Any] = {"case_id": graph["case_id"], "marks": [], "reverse_index": [], "summary": {"rendered_marks": 0, "coverage": 0.0}}
    _ACTIVE.update({"graph": graph, "render_info": render_info, "data_map": data_map})
    edit_checks = []
    has_content = any(panel.get("series") for panel in graph.get("panels", [])) if graph["kind"] == "chart" else bool(graph.get("operations")) and bool(graph.get("source_svg"))
    if has_content and not supplied_errors:
        if graph["kind"] == "edit":
            render_info, changes, edit_evidence, edit_checks, edit_issues, edit_uncertainty = apply_source_edit(graph, bundle, out)
            render_info["output_dir"] = str(out)
            result["change_log"].extend(changes)
            evidence_rows.extend(edit_evidence)
            result["missing_information"].extend(edit_issues)
            result["uncertainty"].extend(edit_uncertainty)
            data_map = {"case_id": graph["case_id"], "mapping_version": "source-edit-v1", "marks": [], "reverse_index": [], "summary": {"rendered_marks": 0, "coverage": 0.0}, "missing_information": [{"field": "source_svg.data_map", "reason": "The original SVG does not supply a machine-readable mark-to-cell mapping; no values were invented during a style-only edit."}]}
            annotations = {"case_id": graph["case_id"], "checks": [{"check": name, "result": "not_verified", "reason": "A source-preserving style edit does not establish a new full scientific audit of the original chart."} for name in ("axis labels and units", "tick scale and magnitude", "legend and series one-to-one", "error bars and meaning", "significance annotations supported", "sample size mapping and caption")], "summary": {"all_applicable_pass": False}}
        else:
            data_map = build_data_map(graph)
            font = FontManager(brief["requested_font"], any(ord(char) > 0x2E7F for char in json.dumps(graph, ensure_ascii=False) + bundle["task"]))
            render_info, _ = render_figure(graph, data_map, out, font, ROOT / "chart_templates")
            render_info["output_dir"] = str(out)
            annotations = annotation_checks(graph, data_map, render_info)
            result["change_log"].append({"file": "figure.svg", "change": "generated from the reviewed source-bound graph", "reason": "all mark geometry and displayed values derive from data_map.json"})
    else:
        font = FontManager(brief["requested_font"], any(ord(char) > 0x2E7F for char in bundle["task"]))
        annotations = {"case_id": graph["case_id"], "checks": [{"check": name, "result": "fail", "reason": "no source-valid chart content"} for name in ("axis labels and units", "tick scale and magnitude", "legend and series one-to-one")], "summary": {"all_applicable_pass": False}}
        result["uncertainty"].append("No scientifically valid chart was drawn because no source-valid graph content was available.")
    dump_json(out / "data_map.json", data_map)
    dump_json(out / "annotation_check.json", annotations)
    dump_json(out / "render_info.json", render_info)
    dump_json(out / "evidence.json", evidence_rows)

    if (out / "figure.svg").is_file():
        artifact, export_checks = export_figure(out / "figure.svg", out, export_requirements)
        verification = edit_checks + export_checks
        if graph["kind"] == "chart":
            verification.extend(verify_svg(out, graph, data_map, render_info, font))
            verification.extend(verify_data_map(graph, data_map, bundle))
            verification.extend({"check": "chart annotation: " + item["check"], **{key: value for key, value in item.items() if key != "check"}} for item in annotations.get("checks", []))
        verification.extend(verify_exports(out, render_info, export_requirements))
    else:
        artifact = {"editable_source": missing("artifact.editable_source", "no source-valid chart generated"), "exports": [], "preview": missing("artifact.preview", "no rendered chart generated"), "pdf_method": None, "png_method": None, "png_dpi": None}
        verification = [{"check": "editable SVG exists", "result": "fail", "detail": "no source-valid content or readable edit source"}, {"check": "PDF opens and has a page", "result": "fail", "detail": "not generated"}, {"check": "PNG is non-blank", "result": "fail", "detail": "not generated"}]

    evidence_failures = []
    exact_count = 0
    for item in evidence_rows:
        if item.get("element_type") == "derived_box" and item.get("valid"):
            continue
        checked = resolve_evidence(item, bundle)
        if not checked.get("valid"):
            evidence_failures.append(item.get("element_id"))
        exact_count += int(bool(checked.get("exact")))
    graph_point_ids = {point["id"] for panel in graph.get("panels", []) for item in panel.get("series", []) for point in item.get("rows", [])}
    evidence_point_ids = {item.get("element_id") for item in evidence_rows if item.get("element_type") in ("data", "aggregate_input")}
    evidence_ok = not evidence_failures and graph_point_ids <= evidence_point_ids and bool(evidence_rows)
    if graph["kind"] == "edit":
        evidence_ok = not evidence_failures
    verification.append({"check": "scientific elements have source-located verbatim evidence", "result": "pass" if evidence_ok else "fail", "evidence_items": len(evidence_rows), "exact_quote_hits": exact_count, "failures": evidence_failures, "unmapped_graph_points": sorted(graph_point_ids - evidence_point_ids)})
    result["artifact"] = artifact
    result["evidence"] = evidence_rows
    result["sources"] = source_manifest(bundle)
    result["verification"] = verification
    result["uncertainty"].extend(render_info.get("warnings", []))
    result["uncertainty"] = list(dict.fromkeys(str(item) for item in result["uncertainty"]))
    result["summary"] = {"workorder": graph["kind"], "panels": len(graph.get("panels", [])), "series": sum(len(panel.get("series", [])) for panel in graph.get("panels", [])), "source_observations": sum(len(item.get("rows", [])) for panel in graph.get("panels", []) for item in panel.get("series", [])), "rendered_marks": len(data_map.get("marks", [])), "editable_svg": (out / "figure.svg").is_file(), "pdf": (out / "figure.pdf").is_file(), "png": (out / "figure.png").is_file(), "elapsed_seconds": round(time.monotonic() - started, 3)}
    reproduce = {"case_id": graph["case_id"], "single_case_command": f"python3 run.py --case {args.case} --out {args.out}" + (f" --graph {args.graph}" if args.graph else ""), "implementation_sha256": implementation_hash(), "source_versions": result["sources"], "export": export_requirements, "pipeline": ["case.json + original materials", "brief.json", "reviewed graph.json", "data_map.json", "figure.svg", "figure.pdf + figure.png", "independent verification", "result.json"], "elapsed_seconds": result["summary"]["elapsed_seconds"]}
    dump_json(out / "reproduce.json", reproduce)
    mirror_contract(result, bundle)
    contract_issues = validate_contract(result, bundle, out)
    result["missing_information"].extend(contract_issues)
    result["missing_information"] = [dict(item) for item in {json.dumps(item, ensure_ascii=False, sort_keys=True): item for item in result["missing_information"]}.values()]
    verification.append({"check": "declared output_contract types and file references", "result": "pass" if not contract_issues else "fail", "issues": contract_issues})
    required_failure = any(item["field"] in ("case", "case_id", "output_contract", "materials", "graph") for item in result["missing_information"])
    has_figure = (out / "figure.svg").is_file()
    has_exports = (out / "figure.pdf").is_file() and (out / "figure.png").is_file()
    if bundle["parse"]["status"] == "failed" or required_failure or not has_figure:
        result["case_status"] = "blocked"
    elif required_failure or bundle["parse"]["status"] != "ok" or graph_issues or result["missing_information"] or result["uncertainty"] or not has_exports or not critical_pass(verification) or not evidence_ok:
        result["case_status"] = "incomplete"
    else:
        result["case_status"] = "complete"
    mirror_contract(result, bundle)
    dump_json(out / "result.json", result)
    print(json.dumps({"case_id": result["case_id"], "case_status": result["case_status"], "parse_status": result["parse"]["status"], "artifact": artifact, "elapsed_seconds": result["summary"]["elapsed_seconds"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        try:
            out_value = _ACTIVE.get("out") or (Path(sys.argv[sys.argv.index("--out") + 1]).resolve() if "--out" in sys.argv else Path("/app/output"))
            output = Path(out_value)
            output.mkdir(parents=True, exist_ok=True)
            bundle = _ACTIVE.get("bundle")
            failure = _ACTIVE.get("result") or {"case_id": bundle["case_id"] if bundle else "unresolved_case_id", "parse": {"status": "failed", "notes": []}, "artifact": {"editable_source": None, "exports": [], "preview": None}, "evidence": [], "sources": [], "verification": [], "change_log": [], "missing_information": [], "uncertainty": []}
            failure["case_status"] = "failed"
            failure.setdefault("verification", []).append({"check": "runtime", "result": "fail", "detail": f"{type(exc).__name__}: {exc}"})
            failure.setdefault("missing_information", []).append(missing("runtime", f"{type(exc).__name__}: {exc}"))
            failure.setdefault("uncertainty", []).append("Execution stopped before completion; retained artifacts may be partial.")
            failure["summary"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            if bundle is not None:
                mirror_contract(failure, bundle)
            dump_json(output / "result.json", failure)
            print(json.dumps({"case_id": failure.get("case_id"), "case_status": "failed", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        except Exception:
            print(f"Controlled failure before result.json could be written: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(0)
