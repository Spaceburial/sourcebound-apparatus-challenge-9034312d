"""Independent SVG geometry, data mapping, annotation and export verification."""
from __future__ import annotations

import math
import re
import shutil
import statistics
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .graph import GENERIC_AXES, _box_summary, _cell, _find_record, _find_table, _render_float, _same_value
from .evidence import label_supported, numbers_supported, resolve_evidence
from .svg import xid


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _run(command: list[str], timeout: int = 45) -> tuple[int, str]:
    try:
        proc = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
        return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, f"{type(exc).__name__}: {exc}"


def annotation_checks(graph: dict[str, Any], data_map: dict[str, Any], render_info: dict[str, Any]) -> dict[str, Any]:
    panels = graph.get("panels", [])
    marks = data_map.get("marks", [])
    axes_details = []
    scales_ok = True
    legend_ok = True
    error_failures = []
    significance_failures = []
    n_failures = []
    svg_text = ""
    svg_path = Path(render_info.get("output_dir", "")) / "figure.svg" if render_info.get("output_dir") else None
    if svg_path and svg_path.is_file():
        try:
            root = ET.parse(svg_path).getroot()
            svg_text = "\n".join(" ".join(element.itertext()) for element in root.iter() if _local(element.tag) == "text")
            svg_ids = {element.attrib.get("id") for element in root.iter()}
        except ET.ParseError:
            svg_ids = set()
    else:
        svg_ids = set()
    for panel in panels:
        for axis_name in ("x", "y"):
            axis = panel.get("axes", {}).get(axis_name, {})
            label = str(axis.get("label") or "")
            unit = str(axis.get("unit") or "")
            generic = label.casefold() in GENERIC_AXES
            evidence = axis.get("evidence", {})
            quote = str(evidence.get("quote") or "")
            label_supported = bool(label) and label.casefold() in quote.casefold()
            passed = bool(label) and evidence.get("valid") and label_supported and (not unit or unit in label or unit.casefold() in quote.casefold())
            axes_details.append({"panel": panel["id"], "axis": axis_name, "label": label, "unit": unit, "result": "pass" if passed else "fail", "source": evidence.get("source"), "quote": evidence.get("quote")})
        scale = next((item.get("axis_scale") for item in render_info.get("panels", []) if item.get("id") == panel["id"]), None)
        scales_ok = scales_ok and bool(scale)
        names = [item["name"] for item in panel.get("series", [])]
        legend_ok = legend_ok and len(names) == len(set(names)) and all(f"legend-series-{xid(item['id'])}" in svg_ids or panel["chart_type"] == "heatmap" for item in panel.get("series", []))
        for annotation in panel.get("annotations", []):
            if annotation["type"] == "significance":
                if not annotation.get("evidence", {}).get("valid") or len(annotation.get("targets", [])) != 2 or f"annotation-{xid(annotation['id'])}" not in svg_ids:
                    significance_failures.append(annotation["id"])
        for item in panel.get("series", []):
            for point in item.get("rows", []):
                mapped = next((row for row in marks if row["mark"] == point["id"]), {})
                if point.get("err") is not None:
                    if not point.get("error_label") or not point.get("error_label_evidence", {}).get("valid") or mapped.get("error_svg_id") not in svg_ids:
                        error_failures.append(point["id"])
                if point.get("n") is not None and not point.get("derived"):
                    if not (point.get("n_column") or point.get("n_evidence", {}).get("valid")) or mapped.get("n") is None:
                        n_failures.append(point["id"])
                    if panel.get("show_sample_size") and not re.search(r"(?<![A-Za-z])n\s*(?:=|varies)", svg_text):
                        n_failures.append(point["id"] + ":not-visible")
            for box in item.get("boxes", []):
                if box.get("derived") and (not box.get("source_rows") or box.get("n") != len(box.get("source_rows", []))):
                    n_failures.append(box["point_id"] + ":source-row-count")
                if box.get("n") is not None and panel.get("show_sample_size") and not re.search(r"(?<![A-Za-z])n\s*(?:=|varies)", svg_text):
                    n_failures.append(box["point_id"] + ":not-visible")
    error_expected = sum(point.get("err") is not None for panel in panels for item in panel.get("series", []) for point in item.get("rows", []))
    significance_count = sum(annotation["type"] == "significance" for panel in panels for annotation in panel.get("annotations", []))
    has_n = any(mark.get("n") is not None for mark in marks)
    checks = [
        {"check": "axis labels and units", "result": "pass" if axes_details and all(item["result"] == "pass" for item in axes_details) else "fail", "details": axes_details},
        {"check": "tick scale and magnitude", "result": "pass" if scales_ok else "fail", "details": [{"panel": item["id"], "scale": item.get("axis_scale")} for item in render_info.get("panels", [])]},
        {"check": "legend and series one-to-one", "result": "pass" if legend_ok else "fail", "series_count": sum(len(panel.get("series", [])) for panel in panels)},
        {"check": "error bars and meaning", "result": "not_applicable" if error_expected == 0 else "pass" if not error_failures and render_info.get("error_bars_rendered") == error_expected else "fail", "expected": error_expected, "rendered": render_info.get("error_bars_rendered"), "failures": error_failures},
        {"check": "significance annotations supported", "result": "not_applicable" if significance_count == 0 else "pass" if not significance_failures else "fail", "annotation_count": significance_count, "failures": significance_failures},
        {"check": "sample size mapping and caption", "result": "not_applicable" if not has_n else "pass" if not n_failures else "fail", "failures": sorted(set(n_failures)), "detail": "Direct n requires n_column; derived n equals the source-row count. Visible n is required when show_sample_size is true."},
    ]
    return {"case_id": graph.get("case_id"), "checks": checks, "summary": {"passed": sum(item["result"] == "pass" for item in checks), "failed": sum(item["result"] == "fail" for item in checks), "not_applicable": sum(item["result"] == "not_applicable" for item in checks), "all_applicable_pass": all(item["result"] != "fail" for item in checks)}}


def verify_svg(out: str | Path, graph: dict[str, Any], data_map: dict[str, Any], render_info: dict[str, Any], font: Any) -> list[dict[str, Any]]:
    output = Path(out)
    path = output / "figure.svg"
    if not path.is_file():
        return [{"check": "editable SVG exists", "result": "fail", "detail": "figure.svg missing"}]
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        return [{"check": "editable SVG XML parses", "result": "fail", "detail": str(exc)}]
    elements = list(root.iter())
    ids_list = [element.attrib["id"] for element in elements if element.attrib.get("id")]
    ids = set(ids_list)
    duplicates = sorted({value for value in ids_list if ids_list.count(value) > 1})
    texts = [element for element in elements if _local(element.tag) == "text"]
    groups = {element.attrib.get("id") for element in elements if _local(element.tag) == "g"}
    checks = [
        {"check": "editable SVG XML parses", "result": "pass"},
        {"check": "SVG element ids are unique", "result": "pass" if not duplicates else "fail", "duplicates": duplicates},
        {"check": "scientific labels remain editable SVG text", "result": "pass" if len(texts) >= 2 else "fail", "text_elements": len(texts)},
        {"check": "SVG contains editable semantic layers", "result": "pass" if any(str(value).startswith("layer-data-marks") for value in groups if value) and any(str(value).startswith("layer-axes") for value in groups if value) else "fail"},
        {"check": "font selection and substitution recorded", "result": "warning" if font.warnings else "pass", **font.report()},
    ]
    missing_marks = []
    text_overflow = []
    for text_element in texts:
        if text_element.attrib.get("transform"):
            continue
        try:
            font_size = float(text_element.attrib.get("font-size", "16").removesuffix("px"))
        except (ValueError, TypeError):
            font_size = 16.0
        line_elements = [child for child in list(text_element) if _local(child.tag) == "tspan" and child.attrib.get("x") is not None]
        if not line_elements:
            line_elements = [text_element]
        for line_element in line_elements:
            if line_element.attrib.get("x") is None or line_element.attrib.get("y") is None:
                continue
            content = "".join(line_element.itertext()).strip()
            if not content:
                continue
            try:
                x, y = float(line_element.attrib["x"]), float(line_element.attrib["y"])
                measured = font.measure(content, font_size)
                anchor = line_element.attrib.get("text-anchor", text_element.attrib.get("text-anchor", "start"))
                left = x - measured / 2 if anchor == "middle" else x - measured if anchor == "end" else x
                if left < -0.5 or left + measured > render_info.get("width", 0) + 0.5 or y - font_size < -0.5 or y + font_size * 0.3 > render_info.get("height", 0) + 0.5:
                    text_overflow.append({"id": text_element.attrib.get("id"), "text": content[:100], "left": left, "right": left + measured, "baseline": y})
            except (ValueError, TypeError):
                text_overflow.append({"id": text_element.attrib.get("id"), "reason": "invalid text coordinates"})
    checks.append({"check": "editable text labels remain inside the canvas", "result": "pass" if not text_overflow else "fail", "overflow": text_overflow[:40]})
    for mark in data_map.get("marks", []):
        if mark["mark"] not in {row["mark"] for row in data_map.get("marks", [])} or mark.get("svg_id") not in ids or f"mark-{xid(mark['mark'])}" not in ids:
            missing_marks.append(mark["mark"])
    checks.append({"check": "every mapped mark has a uniquely addressable SVG element", "result": "pass" if not missing_marks else "fail", "mapped": len(data_map.get("marks", [])), "missing": missing_marks})
    panel_lookup = {item["id"]: item for item in render_info.get("panels", [])}
    by_element_id = {element.attrib.get("id"): element for element in elements if element.attrib.get("id")}
    geometry_failures = []
    outside = []
    for mark in data_map.get("marks", []):
        panel_info = panel_lookup.get(mark.get("panel"), {})
        bounds = panel_info.get("plot_bounds") or panel_info.get("bounds") or {}
        element = by_element_id.get(mark.get("svg_id"))
        if element is None:
            continue
        y_inset = 8.0 if panel_info.get("chart_type") in ("line", "scatter", "box") else 0.0
        try:
            if _local(element.tag) == "rect":
                x, y = float(element.attrib["x"]), float(element.attrib["y"])
                w, h = float(element.attrib["width"]), float(element.attrib["height"])
                if x < bounds.get("left", -1) - 1 or y < bounds.get("top", -1) - 1 or x + w > bounds.get("right", 10**9) + 1 or y + h > bounds.get("bottom", 10**9) + 1:
                    outside.append(mark["mark"])
                if str(mark.get("svg_id")).startswith("bar-"):
                    scale = panel_info.get("axis_scale", {}).get("y", {})
                    low, high = scale.get("range", [0, 1])
                    value = float(mark["value"])
                    transform = math.log10 if scale.get("scale") == "log10" else lambda number: number
                    expected_y = bounds["bottom"] - y_inset - (transform(value) - low) / (high - low) * (bounds["bottom"] - bounds["top"] - 2 * y_inset)
                    zero = 0 if low <= 0 <= high and scale.get("scale") == "linear" else 10 ** low if scale.get("scale") == "log10" else low
                    expected_zero = bounds["bottom"] - y_inset - (transform(zero) - low) / (high - low) * (bounds["bottom"] - bounds["top"] - 2 * y_inset)
                    expected_top, expected_height = min(expected_y, expected_zero), abs(expected_zero - expected_y)
                    if abs(y - expected_top) > 0.15 or abs(h - expected_height) > 0.2:
                        geometry_failures.append({"mark": mark["mark"], "actual": [y, h], "expected": [expected_top, expected_height]})
            elif _local(element.tag) == "circle":
                x, y, radius = float(element.attrib["cx"]), float(element.attrib["cy"]), float(element.attrib["r"])
                if x - radius < bounds.get("left", -1) - 1 or x + radius > bounds.get("right", 10**9) + 1 or y - radius < bounds.get("top", -1) - 1 or y + radius > bounds.get("bottom", 10**9) + 1:
                    outside.append(mark["mark"])
                scales = panel_info.get("axis_scale", {})
                y_scale = scales.get("y", {})
                low, high = y_scale.get("range", [0, 1])
                transform_y = math.log10 if y_scale.get("scale") == "log10" else lambda number: number
                expected_y = bounds["bottom"] - y_inset - (transform_y(float(mark["value"])) - low) / (high - low) * (bounds["bottom"] - bounds["top"] - 2 * y_inset)
                x_scale = scales.get("x", {})
                if x_scale.get("type") == "numeric":
                    x_low, x_high = x_scale.get("range", [0, 1])
                    transform_x = math.log10 if x_scale.get("scale") == "log10" else lambda number: number
                    inset = min(22, (bounds["right"] - bounds["left"]) * 0.035)
                    expected_x = bounds["left"] + inset + (transform_x(float(mark["x"])) - x_low) / (x_high - x_low) * (bounds["right"] - bounds["left"] - 2 * inset)
                else:
                    categories = x_scale.get("range", [])
                    expected_x = bounds["left"] + (categories.index(str(mark["x"])) + 0.5) * (bounds["right"] - bounds["left"]) / len(categories)
                if abs(x - expected_x) > 0.15 or abs(y - expected_y) > 0.15:
                    geometry_failures.append({"mark": mark["mark"], "actual": [x, y], "expected": [expected_x, expected_y]})
        except (KeyError, ValueError, TypeError, ZeroDivisionError) as exc:
            geometry_failures.append({"mark": mark["mark"], "error": f"{type(exc).__name__}: {exc}"})
    checks.append({"check": "bar and point geometry independently matches mapped values and axis scales", "result": "pass" if not geometry_failures else "fail", "failures": geometry_failures[:30]})
    checks.append({"check": "data marks remain within panel plot bounds", "result": "pass" if not outside else "fail", "outside": outside})
    for check in render_info.get("palette_checks", []):
        checks.append(check)
    return checks


def verify_data_map(graph: dict[str, Any], data_map: dict[str, Any], bundle: dict[str, Any]) -> list[dict[str, Any]]:
    failures = []
    marks = data_map.get("marks", [])
    ids = [mark.get("mark") for mark in marks]
    if len(ids) != len(set(ids)):
        failures.append("duplicate mark IDs")
    for mark in marks:
        if mark.get("derived"):
            if not mark.get("derivation") or not mark.get("source_rows") or not mark.get("table") or not mark.get("column"):
                failures.append(f"{mark.get('mark')}: derived mark lacks formula/table/source_rows/column")
                continue
            table = _find_table(mark.get("table"), bundle)
            if table is None:
                failures.append(f"{mark.get('mark')}: derived source table missing")
                continue
            records = [record for record in table["records"] if str(record["row"]) in {str(row) for row in mark["source_rows"]}]
            values = [_render_float(_cell(record, mark["column"])) for record in records]
            if len(records) != len(mark["source_rows"]) or any(value is None for value in values):
                failures.append(f"{mark.get('mark')}: derived source rows/cells cannot be reconstructed")
                continue
            numeric = [float(value) for value in values]
            method = mark["derivation"].get("method", "")
            try:
                if method == "arithmetic_mean":
                    expected = statistics.fmean(numeric)
                    if not math.isclose(float(mark["value"]), expected, rel_tol=1e-12, abs_tol=1e-12) or mark.get("n") != len(numeric):
                        failures.append(f"{mark.get('mark')}: arithmetic mean or n differs from independent source-row recomputation")
                    if mark.get("error_label") == "SD":
                        expected_error = statistics.stdev(numeric)
                    elif mark.get("error_label") == "SEM":
                        expected_error = statistics.stdev(numeric) / math.sqrt(len(numeric))
                    else:
                        expected_error = None
                    if expected_error is not None and not math.isclose(float(mark.get("error_value")), expected_error, rel_tol=1e-12, abs_tol=1e-12):
                        failures.append(f"{mark.get('mark')}: derived {mark.get('error_label')} differs from independent recomputation")
                elif "quantiles" in str(mark["derivation"].get("method", "")):
                    expected_box = _box_summary(numeric)
                    for stat, expected_value in expected_box.items():
                        if stat in ("method", "outliers"):
                            continue
                        observed = mark.get("n") if stat == "n" else mark.get("box", {}).get(stat)
                        if not math.isclose(float(observed), float(expected_value), rel_tol=1e-12, abs_tol=1e-12):
                            failures.append(f"{mark.get('mark')}: box statistic {stat} differs from source-row recomputation")
                else:
                    failures.append(f"{mark.get('mark')}: unknown derivation method {method!r}")
            except (ValueError, TypeError, statistics.StatisticsError) as exc:
                failures.append(f"{mark.get('mark')}: derivation check failed: {type(exc).__name__}: {exc}")
            continue
        if mark.get("reading"):
            evidence = {"source": mark.get("source"), "quote": mark.get("quote"), "page": mark.get("page"), "region": mark.get("region"), "reading": mark.get("reading")}
            checked = resolve_evidence(evidence, bundle)
            if mark.get("reading") == "native_text":
                if not checked.get("valid") or not numbers_supported(mark.get("value_text", mark.get("value")), checked)[0] or not label_supported(mark.get("x"), checked):
                    failures.append(f"{mark.get('mark')}: native text observation no longer resolves to verbatim source x/y")
                if mark.get("error_value") is not None and not numbers_supported(mark.get("error"), checked)[0]:
                    failures.append(f"{mark.get('mark')}: native text error value is not present verbatim in the observation quote")
            elif not checked.get("valid") or not checked.get("locator_only") or not mark.get("region"):
                failures.append(f"{mark.get('mark')}: native visual observation lacks a valid source/page/region locator")
            if mark.get("n") is not None:
                n_quote = str(mark.get("n_evidence", {}).get("quote") or "")
                if not re.search(rf"(?i)\bn\s*=\s*{re.escape(str(mark.get('n')))}(?!(?:\d|\.\d))", n_quote):
                    failures.append(f"{mark.get('mark')}: observed n lacks an exact sourced n statement")
            continue
        if mark.get("panel") is None or not mark.get("table") or not mark.get("column") or mark.get("row") is None:
            failures.append(f"{mark.get('mark')}: incomplete table/column/row mapping")
            continue
        table, record = _find_record({"table": mark.get("table"), "row": mark.get("row")}, bundle)
        if table is None or record is None:
            failures.append(f"{mark.get('mark')}: source row not found")
            continue
        actual_y = _cell(record, mark.get("column"))
        if not _same_value(mark.get("value_text", mark.get("value")), actual_y):
            failures.append(f"{mark.get('mark')}: mapped y {mark.get('value')!r} != source {actual_y!r}")
        if not mark.get("x_from_header"):
            actual_x = _cell(record, mark.get("x_column"))
            if not _same_value(mark.get("x"), actual_x):
                failures.append(f"{mark.get('mark')}: mapped x {mark.get('x')!r} != source {actual_x!r}")
        if mark.get("error_column"):
            actual_error = _cell(record, mark.get("error_column"))
            if not _same_value(mark.get("error"), actual_error):
                failures.append(f"{mark.get('mark')}: error mapping mismatch")
        if mark.get("n_column"):
            actual_n = _cell(record, mark.get("n_column"))
            if not _same_value(mark.get("n"), actual_n):
                failures.append(f"{mark.get('mark')}: sample size mapping mismatch")
    reverse_marks = {mark for item in data_map.get("reverse_index", []) for mark in item.get("marks", [])}
    coverage_ok = len(marks) > 0 and set(ids) == reverse_marks and data_map.get("summary", {}).get("rendered_marks") == len(marks)
    return [
        {"check": "every direct data mark matches its source table/column/row/value", "result": "pass" if not failures else "fail", "failures": failures[:50]},
        {"check": "forward and reverse source mapping cover every mark", "result": "pass" if coverage_ok else "fail", "marks": len(marks), "reverse_mapped_marks": len(reverse_marks)},
    ]


def verify_exports(out: str | Path, render_info: dict[str, Any], requirements: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    output = Path(out)
    pdf, png = output / "figure.pdf", output / "figure.png"
    req = requirements or {}
    expected_dpi = int(req.get("png_dpi", 200))
    checks = []
    if pdf.is_file() and pdf.stat().st_size > 500:
        pages = None
        try:
            from pypdf import PdfReader  # type: ignore
            pages = len(PdfReader(str(pdf)).pages)
            ok = pages >= 1
            detail = {"bytes": pdf.stat().st_size, "pages": pages}
        except Exception:
            code, text = _run(["pdfinfo", str(pdf)]) if shutil.which("pdfinfo") else (127, "no PDF parser")
            match = re.search(r"^Pages:\s+(\d+)", text, re.M)
            pages = int(match.group(1)) if match else None
            ok = code == 0 and bool(pages and pages >= 1)
            detail = {"bytes": pdf.stat().st_size, "pages": pages}
        checks.append({"check": "PDF opens and has a page", "result": "pass" if ok else "fail", **detail})
        if shutil.which("pdffonts"):
            code, text = _run(["pdffonts", str(pdf)])
            rows = [line for line in text.splitlines() if re.search(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", line)]
            not_embedded = [line for line in rows if not re.search(r"\s+yes\s+(?:yes|no)\s+(?:yes|no)\s+\d+\s+\d+\s*$", line)]
            checks.append({"check": "PDF font embedding", "result": "pass" if rows and not not_embedded else "warning" if not rows else "fail", "font_rows": rows, "not_embedded": not_embedded})
        else:
            checks.append({"check": "PDF font embedding", "result": "unavailable", "detail": "pdffonts not installed"})
    else:
        checks.append({"check": "PDF opens and has a page", "result": "fail", "detail": "figure.pdf missing or empty"})
    if png.is_file() and png.stat().st_size >= 1024:
        try:
            from PIL import Image, ImageStat  # type: ignore
            with Image.open(png) as image:
                gray = image.convert("L")
                extrema = gray.getextrema()
                deviation = ImageStat.Stat(gray).stddev[0]
                nonblank = extrema[1] - extrema[0] > 25 and deviation > 2
                aspect = image.width / image.height
                expected_aspect = render_info.get("width", 1) / render_info.get("height", 1)
                dpi_values = image.info.get("dpi", ())
                observed_dpi = float(sum(dpi_values) / len(dpi_values)) if isinstance(dpi_values, (tuple, list)) and dpi_values else 0.0
                checks.extend([
                    {"check": "PNG is non-blank", "result": "pass" if nonblank else "fail", "bytes": png.stat().st_size, "dimensions": [image.width, image.height], "grayscale_extrema": list(extrema), "stddev": deviation},
                    {"check": "PNG aspect ratio matches editable source", "result": "pass" if abs(aspect - expected_aspect) / expected_aspect < 0.03 else "fail", "actual": aspect, "expected": expected_aspect},
                    {"check": "PNG resolution matches requested DPI", "result": "pass" if abs(observed_dpi - expected_dpi) <= 0.1 else "fail", "actual": observed_dpi, "expected": expected_dpi},
                ])
        except Exception as exc:
            checks.append({"check": "PNG raster inspection", "result": "warning", "detail": f"{type(exc).__name__}: {exc}"})
    else:
        checks.append({"check": "PNG is non-blank", "result": "fail", "detail": "figure.png missing or smaller than 1 KiB"})
    expected_files = {"svg": output / "figure.svg", "pdf": pdf, "png": png, "eps": output / "figure.eps", "tiff": output / "figure.tiff", "tif": output / "figure.tiff"}
    required = {str(value).casefold() for value in req.get("formats", ["svg", "pdf", "png"])}
    missing = sorted(name for name in required if name not in expected_files or not expected_files[name].is_file())
    checks.append({"check": "requested export format files present", "result": "pass" if not missing else "fail", "required": sorted(required), "missing": missing})
    return checks


def critical_pass(checks: list[dict[str, Any]]) -> bool:
    optional_prefixes = ("export PDF via", "render PNG via", "render PNG directly via")
    for check in checks:
        name, result = str(check.get("check", "")), check.get("result")
        if result == "fail" and any(name.startswith(prefix) for prefix in optional_prefixes):
            continue
        if result in ("fail", "warning"):
            return False
    return True
