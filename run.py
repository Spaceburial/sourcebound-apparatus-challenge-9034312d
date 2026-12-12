#!/usr/bin/env python3
"""Single entry point for source-bound apparatus and technical-route figures."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.caseio import case_identifier, contract_fields, find_ir, find_output_contract, load_case, read_json, write_json
from lib.editor import apply_ir_edits, apply_svg_edits
from lib.export import export_figure, probe_environment
from lib.fonts import FontMetrics, discover_font
from lib.ir import errors, normalize_ir, validate_ir
from lib.layout import compute_layout, export_parts
from lib.render import render_svg
from lib.result import base_result, build_data_mapping, finalize_result, flatten_evidence
from lib.sources import prepare_sources, sha256_file, verify_quote
from lib.verify import verify_artifacts


def _relative_existing(out: Path, name: str) -> str | None:
    path = out / name
    return name if path.is_file() and path.stat().st_size > 0 else None


def _write_steps(path: Path, steps: list[dict[str, Any]]) -> None:
    lines = ["# Numbered procedure", "", "Generated from `steps.json`; numbering is not independently maintained.", ""]
    for step in steps:
        lines.append(f"{step['no']}. {step['text']}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _source_public_records(index: dict[str, Any]) -> list[dict[str, Any]]:
    records = []
    for item in index.get("materials", []):
        records.append({key: value for key, value in item.items() if key not in {"extracted_text", "path"}} | {"path": item.get("path")})
    return records


def _source_extraction_check(index: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    unreadable = [item for item in index.get("materials", []) if item.get("status") in {"partial", "failed"}]
    for item in unreadable:
        entry = {"field": f"source:{item['source_id']}", "reason": f"{item['file']}: {item['status']} extraction; no completion claim from unreadable material", "notes": item.get("notes", [])}
        if entry not in result["missing_information"]:
            result["missing_information"].append(entry)
    return {"check": "Source material extraction", "result": "fail" if unreadable else "pass", "severity": "required", "detail": {"unreadable": [{"source_id": item["source_id"], "file": item["file"], "status": item["status"]} for item in unreadable]}}


def _save_result(out: Path, result: dict[str, Any]) -> None:
    write_json(out / "result.json", result)


def _export_checks(export_result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"check": "PDF export", "result": "pass" if export_result.get("pdf_check", {}).get("valid") else "fail", "severity": "required", "detail": export_result.get("pdf_check", {})},
        {"check": "Rendered PNG non-blank", "result": "pass" if export_result.get("preview_check", {}).get("status") == "pass" else "fail", "severity": "required", "detail": export_result.get("preview_check", {})},
        {"check": "PDF font embedding", "result": "pass" if export_result.get("font_check", {}).get("status") == "pass" else "fail", "severity": "required", "detail": export_result.get("font_check", {})},
    ]


def _run_svg_edit(args: argparse.Namespace, case: dict[str, Any], contract: Any, result: dict[str, Any], out: Path, source_index: dict[str, Any], started: float, source_extraction_check: dict[str, Any]) -> dict[str, Any]:
    edits = read_json(args.svg_edits)
    edit_result = apply_svg_edits(args.svg_source, edits, out / "figure.svg")
    write_json(out / "edit_operations.json", edits)
    write_json(out / "change_log.json", edit_result["change_log"])
    export_result = export_figure(out / "figure.svg", out, dpi=args.dpi)
    write_json(out / "export.json", export_result)
    preservation = edit_result["preservation"]
    checks = [source_extraction_check, {"check": "Non-target SVG preservation", "result": "pass" if preservation["status"] == "pass" else "fail", "severity": "required", "detail": preservation}] + _export_checks(export_result)
    result["artifact"] = {"editable_source": "figure.svg", "svg": "figure.svg", "exports": [name for name in ("figure.pdf", "figure.png") if _relative_existing(out, name)], "preview": _relative_existing(out, "figure.png")}
    result["change_log"] = edit_result["change_log"]
    evidence = []
    edit_evidence_issues = []
    for operation in edits.get("operations", []):
        source = operation.get("source")
        if operation.get("op") == "set_text" and not isinstance(source, dict):
            edit_evidence_issues.append({"id": operation.get("id"), "issue": "set_text requires evidence"})
        if isinstance(source, dict):
            valid, detail = verify_quote(source, source_index)
            if not valid:
                edit_evidence_issues.append({"id": operation.get("id"), "issue": detail})
            evidence.append({"element_id": operation.get("id", operation.get("target")), "claim": f"{operation.get('op')} applied", **source})
    checks.insert(1, {"check": "SVG edit evidence", "result": "fail" if edit_evidence_issues else "pass", "severity": "required", "detail": edit_evidence_issues or "text edits have verified evidence"})
    for issue in edit_evidence_issues:
        result["missing_information"].append({"field": f"svg_edit.{issue.get('id')}", "reason": issue["issue"]})
    result["evidence"] = evidence
    result["element_sources"] = evidence
    result["sources"] = _source_public_records(source_index)
    result["data_mapping"] = [{"mark": operation.get("id", operation.get("target")), "operation": operation.get("op"), "source": operation.get("source")} for operation in edits.get("operations", [])]
    result["verification"] = checks
    result["uncertainty"] = [{"kind": "edit_scope", "message": "Only requested SVG targets were edited; no full semantic graph was inferred from the pre-existing figure."}]
    result["uncertainty"].extend({"kind": "export", "message": item} for item in export_result.get("errors", []))
    result["provenance"] = {
        "source_svg": str(args.svg_source), "source_sha256": sha256_file(args.svg_source),
        "edited_sha256": sha256_file(out / "figure.svg"), "edit_operations": len(edit_result["change_log"]),
        "runtime_seconds": round(time.monotonic() - started, 3),
    }
    write_json(out / "verification.json", checks)
    context = {"generated": True, "title": "Source-preserving SVG edit", "incomplete": False, "blocked": preservation["status"] != "pass"}
    return finalize_result(result, contract, context, read_json(args.values) if args.values else {})


def run(args: argparse.Namespace) -> dict[str, Any]:
    started = time.monotonic()
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else out.parent / f"{out.name}-work"
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    write_json(out / "probe.json", probe_environment())
    case, parse = load_case(args.case)
    case_id = case_identifier(case, args.case) if case else Path(args.case).stem
    contract, _ = find_output_contract(case)
    result = base_result(case_id, contract, parse)
    _save_result(out, result)
    if not case:
        result["missing_information"].append({"field": "case.json", "reason": "case input could not be parsed"})
        result["verification"] = [{"check": "Input parse", "result": "fail", "severity": "required", "detail": parse["notes"]}]
        return finalize_result(result, contract, {"fatal_error": True}, {})
    source_index = prepare_sources(case, args.case, work, out)
    result["sources"] = _source_public_records(source_index)
    failed_sources = [item for item in source_index["materials"] if item.get("status") == "failed"]
    partial_sources = [item for item in source_index["materials"] if item.get("status") == "partial"]
    if failed_sources or partial_sources:
        result["parse"]["status"] = "partial"
        result["parse"]["notes"].extend(f"{item['source_id']} {item['file']}: {item['status']}" for item in failed_sources + partial_sources)
    result["uncertainty"].extend({"kind": "source_extraction", "source_id": item["source_id"], "message": "; ".join(item.get("notes", []))} for item in partial_sources if item.get("notes"))
    source_extraction_check = _source_extraction_check(source_index, result)
    _save_result(out, result)
    if args.svg_source and args.svg_edits:
        try:
            return _run_svg_edit(args, case, contract, result, out, source_index, started, source_extraction_check)
        except Exception as exc:
            result["missing_information"].append({"field": "svg_edit", "reason": f"{type(exc).__name__}: {exc}"})
            result["verification"] = [{"check": "Source-preserving SVG edit", "result": "fail", "severity": "required", "detail": f"{type(exc).__name__}: {exc}"}]
            (work / "last_error.txt").write_text(traceback.format_exc(), encoding="utf-8", newline="\n")
            return finalize_result(result, contract, {"fatal_error": True}, read_json(args.values) if args.values else {})
    try:
        raw_ir, ir_origin = find_ir(case, args.case, args.ir)
    except Exception as exc:
        raw_ir, ir_origin = None, "invalid"
        result["missing_information"].append({"field": "figure_ir", "reason": f"IR read failed: {type(exc).__name__}: {exc}"})
    if raw_ir is None:
        if not any(item.get("field") == "figure_ir" for item in result["missing_information"]):
            result["missing_information"].append({"field": "figure_ir", "reason": "No explicit structured IR supplied. Agent must read materials_fulltext.txt and create evidence-bound IR; scientific entities are not guessed by the script."})
        result["verification"] = [source_extraction_check, {"check": "Source material inventory", "result": "pass" if source_index["materials"] else "fail", "severity": "required", "detail": f"{len(source_index['materials'])} materials indexed"}, {"check": "Scientific IR available", "result": "fail", "severity": "required", "detail": "awaiting Agent-authored IR"}]
        result["next_action"] = f"Agent: read {work / 'materials_fulltext.txt'} and references/ir_guide.md; write figure.ir.json, then rerun with --ir"
        _save_result(out, result)
        return finalize_result(result, contract, {"generated": False, "preparing": bool(source_index["materials"]), "blocked": not bool(source_index["materials"])}, read_json(args.values) if args.values else {})
    if args.prepare_only:
        result["next_action"] = "IR detected; rerun without --prepare-only to validate and render"
        result["verification"] = [source_extraction_check, {"check": "Rendering deferred", "result": "fail", "severity": "required", "detail": "prepare-only intentionally stopped before rendering"}]
        _save_result(out, result)
        return finalize_result(result, contract, {"generated": False, "preparing": True}, read_json(args.values) if args.values else {})
    change_log = []
    try:
        ir = normalize_ir(raw_ir)
        if args.edits:
            edited, change_log = apply_ir_edits(ir, read_json(args.edits))
            ir = normalize_ir(edited)
        write_json(out / "intermediate.json", ir)
        write_json(work / "intermediate.latest.json", ir)
        brief = {"case_id": case_id, "title": ir.get("title"), "figure_type": ir["figure_type"], "canvas": ir["canvas"], "language": ir.get("language"), "ir_origin": ir_origin}
        write_json(out / "brief.json", brief)
        semantic_issues = validate_ir(ir, source_index, require_evidence=not args.allow_missing_evidence)
        write_json(out / "ir_validation.json", {"issues": semantic_issues})
        font = discover_font("zh-CN", args.font or ir.get("font"))
        metrics = FontMetrics(font, 23)
        layout = compute_layout(ir, metrics)
        svg_stats = render_svg(ir, layout, font, out / "figure.svg")
        geometry = dict(layout)
        geometry["font"] = font
        geometry["svg"] = svg_stats
        write_json(out / "figure.geometry.json", geometry)
        parts = export_parts(ir, layout)
        pipes = []
        for edge in ir["edges"]:
            edge_layout = layout.get("edges", {}).get(edge["id"], {})
            pipes.append({
                "id": edge["id"], "from": edge["from"], "to": edge["to"], "medium": edge.get("medium"),
                "kind": edge.get("kind"), "direction": edge.get("direction"), "certainty": edge.get("certainty"),
                "points": edge_layout.get("points", []), "sources": edge.get("sources", edge.get("source", [])),
            })
        write_json(out / "parts.json", parts)
        write_json(out / "pipes.json", pipes)
        write_json(out / "steps.json", ir.get("steps", []))
        write_json(out / "graph.json", {"nodes": ir["nodes"], "edges": ir["edges"], "stages": ir.get("stages", []), "lanes": ir.get("lanes", []), "zones": ir.get("zones", [])})
        _write_steps(out / "steps.md", ir.get("steps", []))
        export_result = export_figure(out / "figure.svg", out, dpi=args.dpi)
        write_json(out / "export.json", export_result)
        artifact_verification, consistency = verify_artifacts(ir, layout, out / "figure.svg", export_result, semantic_issues, font)
        verification = [source_extraction_check] + artifact_verification
        write_json(out / "verification.json", verification)
        write_json(out / "consistency_report.json", consistency)
        evidence = flatten_evidence(ir)
        write_json(out / "element_sources.json", evidence)
        data_mapping = build_data_mapping(ir)
        write_json(out / "data_map.json", data_mapping)
        generated_changes = [{"file": name, "change": "generated or regenerated from intermediate.json", "reason": "single-source reproducible rendering"} for name in ("figure.svg", "figure.pdf", "figure.png", "parts.json", "pipes.json", "steps.json") if _relative_existing(out, name)]
        result["change_log"] = change_log + generated_changes
        write_json(out / "change_log.json", result["change_log"])
        result["artifact"] = {
            "editable_source": "intermediate.json", "svg": "figure.svg",
            "exports": [name for name in ("figure.pdf", "figure.png") if _relative_existing(out, name)],
            "preview": _relative_existing(out, "figure.png"),
        }
        result["evidence"] = evidence
        result["element_sources"] = evidence
        result["data_mapping"] = data_mapping
        result["verification"] = verification
        result["uncertainty"].extend(ir.get("uncertainty", []))
        result["uncertainty"].extend({"kind": "font", "message": note} for note in font.get("notes", []))
        result["uncertainty"].extend({"kind": "export", "message": item} for item in export_result.get("errors", []))
        for issue in errors(semantic_issues):
            result["missing_information"].append({"field": f"ir.{issue.get('element_id', issue['code'])}", "reason": issue["message"]})
        result["provenance"] = {
            "case_path": str(Path(args.case).resolve()), "ir_origin": ir_origin,
            "ir_sha256": hashlib.sha256(json.dumps(ir, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
            "source_count": len(source_index["materials"]), "font": font,
            "export_records": export_result["records"], "runtime_seconds": round(time.monotonic() - started, 3),
        }
        context = {
            "generated": True, "blocked": bool(errors(semantic_issues)), "incomplete": False,
            "parts": parts, "pipes": pipes, "steps": ir.get("steps", []), "title": ir.get("title"),
        }
        return finalize_result(result, contract, context, read_json(args.values) if args.values else {})
    except Exception as exc:
        result["missing_information"].append({"field": "rendering", "reason": f"{type(exc).__name__}: {exc}"})
        result["verification"] = [{"check": "Rendering pipeline", "result": "fail", "severity": "required", "detail": f"{type(exc).__name__}: {exc}"}]
        result["provenance"] = {"runtime_seconds": round(time.monotonic() - started, 3)}
        (work / "last_error.txt").write_text(traceback.format_exc(), encoding="utf-8", newline="\n")
        return finalize_result(result, contract, {"fatal_error": True}, read_json(args.values) if args.values else {})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="actual case.json")
    parser.add_argument("--out", required=True, help="final output directory")
    parser.add_argument("--work", help="working directory for extracted source text")
    parser.add_argument("--ir", help="Agent-authored figure.ir.json")
    parser.add_argument("--edits", help="IR edit operations JSON")
    parser.add_argument("--values", help="Agent-authored values for otherwise unresolved output_contract fields")
    parser.add_argument("--svg-source", help="existing editable SVG for source-preserving edit")
    parser.add_argument("--svg-edits", help="SVG edit operations JSON")
    parser.add_argument("--font", help="optional existing font file; substitution is recorded")
    parser.add_argument("--dpi", type=int, default=160, help="PNG rasterization resolution")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--allow-missing-evidence", action="store_true", help="development only; result remains scientifically incomplete unless checks pass")
    parser.add_argument("--strict", action="store_true", help="return 1 unless case_status=complete")
    args = parser.parse_args(argv)
    result = run(args)
    _save_result(Path(args.out).resolve(), result)
    print(json.dumps({"case_id": result.get("case_id"), "case_status": result.get("case_status"), "result": str(Path(args.out).resolve() / "result.json")}, ensure_ascii=False))
    return 1 if args.strict and result.get("case_status") != "complete" else 0


if __name__ == "__main__":
    raise SystemExit(main())
