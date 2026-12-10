"""Normalize chart specifications, verify source cells, and derive explicit statistics."""
from __future__ import annotations

import json
import math
import re
import statistics
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .caseio import cell_text
from .evidence import evidence_dict, label_supported, make_evidence, normalize_text, numbers_supported, resolve_evidence

CHART_TYPES = {"bar", "line", "scatter", "box", "heatmap"}
GENERIC_AXES = {"value", "values", "x", "y", "category", "categories", "数值", "类别"}
STAT_COLUMNS = ("whisker_low", "q1", "median", "q3", "whisker_high")


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        return Decimal(str(value).strip()).is_finite()
    except (InvalidOperation, ValueError, TypeError):
        return False


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value).strip())


def _same_value(first: Any, second: Any) -> bool:
    if _is_number(first) and _is_number(second):
        try:
            return _decimal(first) == _decimal(second)
        except (InvalidOperation, ValueError, TypeError):
            return False
    return bool(normalize_text(first)) and normalize_text(first) == normalize_text(second)


def _render_float(value: Any) -> float | None:
    try:
        decimal = _decimal(value)
        number = float(decimal)
        if not math.isfinite(number) or (decimal != 0 and number == 0):
            return None
        if decimal != 0 and abs((Decimal.from_float(number) - decimal) / decimal) > Decimal("1e-12"):
            return None
        return number
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return None


def safe_id(value: Any, prefix: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or prefix)).strip("-") or prefix
    if not (base[0].isalpha() or base[0] == "_"):
        base = f"{prefix}-{base}"
    candidate, index = base, 2
    while candidate in used:
        candidate = f"{base}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def _find_table(reference: Any, bundle: dict[str, Any]) -> dict[str, Any] | None:
    target = normalize_text(reference)
    stem = normalize_text(Path(str(reference)).stem)
    matches = []
    for table in bundle.get("tables", []):
        identifiers = {normalize_text(table.get("id")), normalize_text(table.get("table")), normalize_text(Path(str(table.get("id"))).stem)}
        source = next((item for item in bundle.get("sources", []) if item.get("id") == table.get("id")), None)
        if source:
            identifiers.update((normalize_text(source.get("name")), normalize_text(Path(str(source.get("name"))).stem)))
        if target in identifiers or stem in identifiers:
            matches.append(table)
    return matches[0] if len(matches) == 1 else None


def _find_record(evidence: Any, bundle: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    ev = evidence_dict(evidence)
    table = _find_table(ev.get("table") or ev.get("source"), bundle)
    if table is None or ev.get("row") is None or isinstance(ev.get("row"), list):
        return None, None
    record = next((item for item in table.get("records", []) if str(item.get("row")) == str(ev.get("row"))), None)
    return (table, record) if record is not None else (None, None)


def _cell(record: dict[str, Any], column: Any) -> Any:
    values = record.get("values", {})
    if column in values:
        return values[column]
    matches = [key for key in values if normalize_text(key) == normalize_text(column)]
    return values[matches[0]] if len(matches) == 1 else None


def _record_evidence(table: dict[str, Any], record: dict[str, Any], column: str, x_column: str | None = None) -> dict[str, Any]:
    result = {"source": table["id"], "table": table["id"], "row": record["row"], "column": column, "field": column, "page": 1, "quote": record["quote"]}
    if x_column:
        result["x_column"] = x_column
    return result


def _header_evidence(table: dict[str, Any], bundle: dict[str, Any], column: str | None = None) -> dict[str, Any]:
    source = next((item for item in bundle.get("sources", []) if item.get("id") == table.get("id")), None)
    if source:
        for page in source.get("pages", []):
            text = str(page.get("text") or "")
            for line in text.splitlines():
                if line.strip() and all(name in line for name in table.get("columns", [])):
                    return {"source": table["id"], "page": page.get("page", 1), "row": table.get("header_row", 1), "quote": line}
            if column:
                for token in (json.dumps(column, ensure_ascii=False), f'"{column}"'):
                    if token in text:
                        return {"source": table["id"], "page": page.get("page", 1), "field": column, "quote": token}
    return {"source": table.get("id"), "page": 1, "row": table.get("header_row", 1), "field": column, "quote": str(column or "")}


def _canvas(raw: dict[str, Any]) -> tuple[int, int]:
    canvas = raw.get("canvas") if isinstance(raw.get("canvas"), dict) else {}
    try:
        width = max(640, min(3200, int(float(raw.get("width", canvas.get("width", 1400))))))
        height = max(480, min(2600, int(float(raw.get("height", canvas.get("height", 900))))))
    except (ValueError, TypeError):
        width, height = 1400, 900
    return width, height


def _series_evidence(item: dict[str, Any], name: str, table: dict[str, Any] | None, bundle: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    if item.get("evidence"):
        ev = resolve_evidence(item["evidence"], bundle)
        if ev.get("valid") and label_supported(name, ev):
            return ev
    if table is not None:
        if name in table.get("columns", []):
            ev = resolve_evidence(_header_evidence(table, bundle, name), bundle)
            if ev.get("valid"):
                return ev
        for record in table.get("records", []):
            if label_supported(name, {"quote": record.get("quote")}):
                ev = resolve_evidence(_record_evidence(table, record, name), bundle)
                if ev.get("valid"):
                    return ev
    for point in rows:
        ev = point.get("evidence", {})
        if label_supported(name, ev):
            return ev
    return resolve_evidence(item.get("evidence"), bundle) if item.get("evidence") else {}


def _quantile(sorted_values: list[float], probability: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    fraction = position - lower
    return sorted_values[lower] * (1 - fraction) + sorted_values[upper] * fraction


def _box_summary(values: list[float]) -> dict[str, Any]:
    ordered = sorted(values)
    q1, median, q3 = (_quantile(ordered, p) for p in (0.25, 0.5, 0.75))
    iqr = q3 - q1
    low_fence, high_fence = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    inliers = [value for value in ordered if low_fence <= value <= high_fence]
    outliers = [value for value in ordered if value < low_fence or value > high_fence]
    return {"whisker_low": min(inliers), "q1": q1, "median": median, "q3": q3, "whisker_high": max(inliers), "n": len(values), "outliers": outliers, "method": "linear quantiles (type 7); Tukey 1.5*IQR fences; whiskers are extreme inliers"}


def _normalize_aggregation(item: dict[str, Any], series_index: int, bundle: dict[str, Any], used_point_ids: set[str]) -> tuple[list[dict[str, Any]], dict[str, Any] | None, list[dict[str, str]], list[dict[str, Any]]]:
    prefix = f"graph.series[{series_index}].aggregation"
    aggregate = item.get("aggregation") or item.get("aggregate") or {}
    issues: list[dict[str, str]] = []
    evidence_rows: list[dict[str, Any]] = []
    table = _find_table(aggregate.get("table") or aggregate.get("source"), bundle)
    x_column = aggregate.get("x_column")
    y_column = aggregate.get("column") or aggregate.get("y_column")
    if table is None or not x_column or not y_column or x_column not in table.get("columns", []) or y_column not in table.get("columns", []):
        return [], table, [{"field": prefix, "reason": "aggregation requires a unique table and exact x_column/column names"}], evidence_rows
    method = normalize_text(aggregate.get("method") or "mean")
    if method not in ("mean", "average"):
        return [], table, [{"field": f"{prefix}.method", "reason": "only an explicitly requested arithmetic mean is supported"}], evidence_rows
    filters = aggregate.get("filter") if isinstance(aggregate.get("filter"), dict) else {}
    if aggregate.get("series_column") and aggregate.get("series_value") is not None:
        filters = {**filters, aggregate["series_column"]: aggregate["series_value"]}
    selected = []
    for record in table["records"]:
        if all(column in record["values"] and _same_value(record["values"].get(column), expected) for column, expected in filters.items()):
            selected.append(record)
    groups: dict[str, list[dict[str, Any]]] = {}
    labels: dict[str, Any] = {}
    for record in selected:
        raw_x = _cell(record, x_column)
        key = normalize_text(raw_x)
        groups.setdefault(key, []).append(record)
        labels.setdefault(key, raw_x)
    points = []
    for group_index, (key, records) in enumerate(groups.items(), 1):
        numeric_records = [(record, _cell(record, y_column)) for record in records if _is_number(_cell(record, y_column))]
        if not numeric_records:
            issues.append({"field": prefix, "reason": f"group {labels[key]!r} has no finite numeric source values; omitted"})
            continue
        values = [_render_float(value) for _, value in numeric_records]
        if any(value is None for value in values):
            issues.append({"field": prefix, "reason": f"group {labels[key]!r} exceeds finite rendering precision; omitted"})
            continue
        numeric = [float(value) for value in values if value is not None]
        mean = statistics.fmean(numeric)
        point_id = safe_id(item.get("id") or f"s{series_index}", "p", used_point_ids) + f"-g{group_index}"
        while point_id in used_point_ids:
            point_id += "-x"
        used_point_ids.add(point_id)
        rows = [record["row"] for record, _ in numeric_records]
        raw_x = labels[key]
        render_x = _render_float(raw_x) if _is_number(raw_x) else str(raw_x)
        point = {"id": point_id, "x": render_x, "x_raw": cell_text(raw_x), "y": mean, "y_raw": format(mean, ".15g"), "column": str(y_column), "x_column": str(x_column), "n": len(numeric), "derived": True, "derivation": {"method": "arithmetic_mean", "formula": "sum(y_i)/n", "source_rows": rows}, "evidence": {"table": table["id"], "source": table["id"], "column": str(y_column), "x_column": str(x_column), "row": rows, "rows": rows, "derived": True}}
        for record, raw_y in numeric_records:
            ev = resolve_evidence(_record_evidence(table, record, str(y_column), str(x_column)), bundle)
            evidence_rows.append(make_evidence(f"aggregate input {point_id}: x={_cell(record, x_column)}, y={raw_y}", ev, "aggregate_input", point_id))
        error_method = normalize_text(aggregate.get("error") or item.get("error") or "")
        if error_method:
            if error_method not in ("sd", "sem", "standard_deviation", "standard_error"):
                issues.append({"field": f"{prefix}.error", "reason": f"unsupported aggregate error {error_method!r}; error bars omitted"})
            elif len(numeric) < 2:
                issues.append({"field": f"{prefix}.error", "reason": f"group {labels[key]!r} has n<2; SD/SEM cannot be calculated"})
            else:
                sd = statistics.stdev(numeric)
                error = sd if error_method in ("sd", "standard_deviation") else sd / math.sqrt(len(numeric))
                label = "SD" if error_method in ("sd", "standard_deviation") else "SEM"
                error_ev = resolve_evidence(aggregate.get("error_evidence") or item.get("error_evidence"), bundle) if (aggregate.get("error_evidence") or item.get("error_evidence")) else {}
                if not error_ev.get("valid") or not label_supported(label, error_ev):
                    issues.append({"field": f"{prefix}.error_evidence", "reason": f"{label} aggregation requires explicit source/instruction evidence containing {label}; error bars omitted"})
                else:
                    point.update({"err": error, "err_raw": format(error, ".15g"), "error_label": label, "error_evidence": error_ev, "error_label_evidence": error_ev})
                    evidence_rows.append(make_evidence(f"derived {label} for {point_id}; formula recorded in data_map", error_ev, "error_meaning", point_id))
        points.append(point)
    return points, table, issues, evidence_rows


def expand_compact_series(item: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any]:
    """Expand ``{table, x_column, column}`` shorthand into fully evidenced point rows.

    The runtime agent can therefore declare a whole series with three field names
    instead of hand-writing one evidence object per observation. Expansion is purely
    mechanical: every value still has to match its source cell verbatim downstream.
    """
    if item.get("rows") or item.get("points") or item.get("data") or item.get("aggregation") or item.get("aggregate"):
        return item
    reference = item.get("table") or item.get("source")
    table = _find_table(reference, bundle) if reference else None
    if table is None:
        return item
    filters = item.get("filter") if isinstance(item.get("filter"), dict) else {}
    records = [record for record in table.get("records", []) if all(column in record.get("values", {}) and _same_value(record["values"].get(column), expected) for column, expected in filters.items())]
    rows: list[dict[str, Any]] = []
    if item.get("x_from_header"):
        selected = records
        if item.get("row") is not None:
            selected = [record for record in records if str(record.get("row")) == str(item.get("row"))]
        for record in selected:
            for column in table.get("columns", []):
                value = _cell(record, column)
                if not _is_number(value):
                    continue
                point: dict[str, Any] = {"x": column, "x_from_header": True, "y": value, "evidence": _record_evidence(table, record, column) | {"x_from_header": True}}
                rows.append(point)
        return {**item, "rows": rows}
    y_column = item.get("column") or item.get("y_column") or item.get("y")
    if isinstance(y_column, list):
        return item
    if not y_column or y_column not in table.get("columns", []):
        return item
    x_column = item.get("x_column") or item.get("x")
    if not isinstance(x_column, str) or x_column not in table.get("columns", []):
        other = [column for column in table.get("columns", []) if column != y_column]
        x_column = next((column for column in other if any(not _is_number(_cell(record, column)) and cell_text(_cell(record, column)).strip() for record in records)), None)
        x_column = x_column or (other[0] if other else None)
    if not x_column:
        return item
    error_column = item.get("error_column")
    n_column = item.get("n_column")
    for record in records:
        value = _cell(record, y_column)
        if not _is_number(value):
            continue
        point = {"x": _cell(record, x_column), "y": value, "evidence": _record_evidence(table, record, str(y_column), str(x_column))}
        if error_column and _is_number(_cell(record, error_column)):
            point["err"] = _cell(record, error_column)
            point["error_column"] = error_column
        if n_column and _is_number(_cell(record, n_column)):
            point["n"] = _cell(record, n_column)
            point["n_column"] = n_column
        rows.append(point)
    return {**item, "name": item.get("name") or item.get("label") or str(y_column), "rows": rows}


def expand_graph_shorthand(raw: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any]:
    """Accept ``{table, x, y:[...]}`` at graph or panel level and emit compact series."""
    if not isinstance(raw, dict) or raw.get("kind") in ("edit", "source_edit"):
        return raw
    panels = raw.get("panels") if isinstance(raw.get("panels"), list) and raw.get("panels") else None
    if panels:
        return {**raw, "panels": [expand_graph_shorthand({**panel, "kind": "chart"}, bundle) for panel in panels if isinstance(panel, dict)]}
    series = raw.get("series")
    if isinstance(series, list) and series:
        return {**raw, "series": [expand_compact_series(item, bundle) if isinstance(item, dict) else item for item in series]}
    y_columns = raw.get("y") if isinstance(raw.get("y"), list) else raw.get("columns") if isinstance(raw.get("columns"), list) else [raw.get("y") or raw.get("column") or raw.get("y_column")]
    y_columns = [column for column in y_columns if isinstance(column, str)]
    table = _find_table(raw.get("table") or raw.get("source"), bundle) if (raw.get("table") or raw.get("source")) else None
    if table is None or not y_columns:
        return raw
    series = []
    for column in y_columns:
        item: dict[str, Any] = {"name": column, "table": table["id"], "x_column": raw.get("x") or raw.get("x_column"), "column": column, "chart_type": raw.get("chart_type") or raw.get("type")}
        for key in ("error_column", "n_column", "error_label", "error_evidence", "filter"):
            value = raw.get(key)
            if isinstance(value, dict) and key in ("error_column", "n_column"):
                value = value.get(column)
            if key in ("filter", "error_evidence"):
                if isinstance(value, dict):
                    item[key] = value
            elif value is not None and not isinstance(value, dict):
                item[key] = value
        if raw.get("aggregation") or raw.get("aggregate"):
            item.pop("column", None)
            item["aggregation"] = {**(raw.get("aggregation") or raw.get("aggregate") or {}), "table": table["id"], "x_column": raw.get("x") or raw.get("x_column"), "column": column}
        series.append(expand_compact_series(item, bundle))
    return {key: value for key, value in {**raw, "series": series}.items() if key not in ("y", "column", "y_column", "columns")}


def _normalize_series(item: dict[str, Any], series_index: int, panel_id: str, chart_type: str, bundle: dict[str, Any], used_series_ids: set[str], used_point_ids: set[str]) -> tuple[dict[str, Any] | None, list[dict[str, str]], list[dict[str, Any]]]:
    prefix = f"graph.panels.{panel_id}.series[{series_index}]"
    issues: list[dict[str, str]] = []
    evidence_rows: list[dict[str, Any]] = []
    name = str(item.get("name") or item.get("label") or "").strip()
    series_id = safe_id(item.get("id") or f"{panel_id}-s{series_index}", "s", used_series_ids)
    rows: list[dict[str, Any]] = []
    table: dict[str, Any] | None = None
    if item.get("aggregation") or item.get("aggregate"):
        rows, table, aggregate_issues, aggregate_evidence = _normalize_aggregation({**item, "id": series_id}, series_index, bundle, used_point_ids)
        issues.extend(aggregate_issues)
        evidence_rows.extend(aggregate_evidence)
    else:
        for row_index, point in enumerate(item.get("rows") or item.get("points") or item.get("data") or [], 1):
            field = f"{prefix}.rows[{row_index}]"
            if not isinstance(point, dict):
                issues.append({"field": field, "reason": "point is not an object; removed"})
                continue
            y_value = point.get("y") if point.get("y") is not None else point.get("value", point.get("median"))
            if not _is_number(y_value):
                issues.append({"field": field, "reason": "point lacks a finite numeric y/value/median; removed"})
                continue
            ev = evidence_dict(point.get("evidence") or point.get("source"))
            reading = normalize_text(point.get("reading") or ev.get("reading"))
            if reading in ("native_text", "printed_text", "native_visual", "visual"):
                x_value = point.get("x") if point.get("x") is not None else point.get("category", point.get("label"))
                if x_value is None or not cell_text(x_value).strip():
                    issues.append({"field": field, "reason": "native observation requires an explicit x/category label; removed"})
                    continue
                ev["reading"] = "native_visual" if reading in ("native_visual", "visual") else "native_text"
                ev = resolve_evidence(ev, bundle)
                if ev["reading"] == "native_text":
                    supported = ev.get("valid") and numbers_supported(str(y_value), ev)[0] and label_supported(x_value, ev)
                else:
                    supported = ev.get("valid") and ev.get("locator_only") and ev.get("region") is not None
                if not supported:
                    issues.append({"field": field, "reason": "native text observation must quote both x and y verbatim; native visual observation requires a valid source/page/region locator; removed"})
                    continue
                y_column = str(point.get("column") or ev.get("column") or ev.get("field") or name)
                x_column = str(point.get("x_column") or ev.get("x_column") or "observed_category")
                ev.update({"column": y_column, "x_column": x_column})
                render_y, render_x = _render_float(y_value), _render_float(x_value) if _is_number(x_value) else None
                if render_y is None or (_is_number(x_value) and render_x is None):
                    issues.append({"field": field, "reason": "observed value exceeds finite rendering range or loses material precision"})
                    continue
                point_id = safe_id(point.get("id") or f"{series_id}-obs{row_index}", "p", used_point_ids)
                normalized = {"id": point_id, "x": render_x if _is_number(x_value) else str(x_value), "x_raw": cell_text(x_value), "y": render_y, "y_raw": cell_text(y_value), "column": y_column, "x_column": x_column, "evidence": ev, "reading": ev["reading"]}
                evidence_rows.append(make_evidence(f"{ev['reading']} data {name}: x={x_value}, y={y_value}", ev, "data", point_id))
                if point.get("err") is not None:
                    error_label = str(item.get("error_label") or point.get("error_label") or "").strip()
                    meaning = resolve_evidence(item.get("error_evidence") or point.get("error_evidence"), bundle)
                    error_ok = _is_number(point.get("err")) and error_label and meaning.get("valid") and label_supported(error_label, meaning)
                    if ev["reading"] == "native_text":
                        error_ok = error_ok and numbers_supported(str(point.get("err")), ev)[0]
                    if not error_ok:
                        issues.append({"field": f"{field}.err", "reason": "observed error requires numeric value, sourced meaning, and (for native text) a verbatim value; error bar omitted"})
                    else:
                        normalized.update({"err": _render_float(point["err"]), "err_raw": cell_text(point["err"]), "error_label": error_label, "error_label_evidence": meaning, "error_evidence": ev})
                        evidence_rows.append(make_evidence(f"{ev['reading']} error {error_label}={point['err']} for {name}", ev, "error_value", point_id))
                if point.get("n") is not None:
                    n_ev = resolve_evidence(point.get("n_evidence") or item.get("n_evidence"), bundle)
                    if not _is_number(point.get("n")) or not n_ev.get("valid") or not re.search(rf"(?i)\bn\s*=\s*{re.escape(str(point['n']))}(?!(?:\d|\.\d))", str(n_ev.get("quote") or "")):
                        issues.append({"field": f"{field}.n", "reason": "observed n requires n_evidence with an exact 'n = <value>' statement; n omitted"})
                    else:
                        normalized.update({"n": point["n"], "n_evidence": n_ev})
                        evidence_rows.append(make_evidence(f"sample size n={point['n']} for {name}", n_ev, "sample_size", point_id))
                rows.append(normalized)
                continue
            table, record = _find_record(ev, bundle)
            y_column = ev.get("column") or ev.get("field") or point.get("column") or name
            if table is None or record is None or not y_column:
                issues.append({"field": field, "reason": "point lacks a unique resolvable table/row/column reference; removed"})
                continue
            actual_y = _cell(record, y_column)
            if not _is_number(actual_y) or not _same_value(y_value, actual_y):
                issues.append({"field": field, "reason": f"declared y {y_value!r} != source {table['id']}!{y_column}[{record['row']}]={actual_y!r}; removed"})
                continue
            ev = _record_evidence(table, record, str(y_column), ev.get("x_column") or point.get("x_column"))
            x_value = point.get("x") if point.get("x") is not None else point.get("category", point.get("label"))
            x_from_header = bool(point.get("x_from_header") or ev.get("x_from_header"))
            if x_from_header:
                actual_x = str(y_column)
                x_column = str(y_column)
                x_ok = _same_value(x_value, actual_x)
                ev["x_from_header"] = True
            else:
                x_column = ev.get("x_column") or point.get("x_column")
                candidates = [x_column] if x_column else [column for column in record["values"] if column != y_column and _same_value(x_value, _cell(record, column))]
                actual_x = _cell(record, candidates[0]) if len(candidates) == 1 and candidates[0] else None
                x_ok = len(candidates) == 1 and actual_x is not None and _same_value(x_value, actual_x)
                x_column = str(candidates[0]) if len(candidates) == 1 and candidates[0] else ""
            if not x_ok:
                issues.append({"field": field, "reason": "x does not resolve uniquely to a source cell; provide x_column (or x_from_header for a matrix)"})
                continue
            ev["x_column"] = x_column
            ev = resolve_evidence(ev, bundle)
            if not ev.get("valid") or not numbers_supported(str(actual_y), ev)[0]:
                issues.append({"field": field, "reason": "raw numeric value cannot be verified verbatim in the cited source row; removed"})
                continue
            render_y = _render_float(actual_y)
            render_x = _render_float(actual_x) if _is_number(actual_x) else None
            if render_y is None or (_is_number(actual_x) and render_x is None):
                issues.append({"field": field, "reason": "source value exceeds finite rendering range or loses material precision; explicit rescaling is required"})
                continue
            point_id = safe_id(point.get("id") or f"{series_id}-r{record['row']}", "p", used_point_ids)
            normalized = {"id": point_id, "x": render_x if _is_number(actual_x) else str(actual_x), "x_raw": cell_text(actual_x), "y": render_y, "y_raw": cell_text(actual_y), "column": str(y_column), "x_column": x_column, "evidence": ev}
            if x_from_header:
                normalized["x_from_header"] = True
            evidence_rows.append(make_evidence(f"data {name}: x={actual_x}, y={actual_y}", ev, "data", point_id))
            if point.get("err") is not None:
                error_column = point.get("error_column") or ev.get("error_column")
                error_label = str(item.get("error_label") or point.get("error_label") or "").strip()
                actual_error = _cell(record, error_column) if error_column else None
                if not error_column or not _is_number(actual_error) or not _same_value(point.get("err"), actual_error):
                    issues.append({"field": f"{field}.err", "reason": "error value lacks an exact matching error_column; error bar omitted"})
                else:
                    error_ev = resolve_evidence(_record_evidence(table, record, str(error_column)), bundle)
                    header_ev = resolve_evidence(_header_evidence(table, bundle, str(error_column)), bundle)
                    supplied_meaning = resolve_evidence(item.get("error_evidence") or point.get("error_evidence"), bundle) if (item.get("error_evidence") or point.get("error_evidence")) else header_ev
                    if not error_label or not error_ev.get("valid") or not supplied_meaning.get("valid") or not label_supported(error_label, supplied_meaning):
                        issues.append({"field": f"{field}.error_label", "reason": "error meaning requires an explicit source/header/instruction quote; error bar omitted"})
                    else:
                        render_error = _render_float(actual_error)
                        if render_error is None:
                            issues.append({"field": f"{field}.err", "reason": "error value exceeds finite rendering precision; error bar omitted"})
                        else:
                            normalized.update({"err": render_error, "err_raw": cell_text(actual_error), "error_column": str(error_column), "error_evidence": error_ev, "error_label": error_label, "error_label_evidence": supplied_meaning})
                            evidence_rows.append(make_evidence(f"error {error_label}={actual_error} for {name}", error_ev, "error_value", point_id))
            if point.get("n") is not None:
                n_column = point.get("n_column") or ev.get("n_column")
                actual_n = _cell(record, n_column) if n_column else None
                if n_column and actual_n is not None and _same_value(point.get("n"), actual_n) and numbers_supported(str(actual_n), ev)[0]:
                    normalized.update({"n": actual_n, "n_column": str(n_column)})
                    evidence_rows.append(make_evidence(f"sample size n={actual_n} for {name}", ev, "sample_size", point_id))
                else:
                    issues.append({"field": f"{field}.n", "reason": "sample size requires an exact matching n_column; n omitted"})
            if chart_type == "box" and any(point.get(key) is not None for key in STAT_COLUMNS):
                columns = point.get("columns") if isinstance(point.get("columns"), dict) else {}
                stats: dict[str, float] = {}
                stats_raw: dict[str, str] = {}
                stats_columns: dict[str, str] = {}
                for stat in STAT_COLUMNS:
                    raw_stat = point.get(stat)
                    stat_column = columns.get(stat) or point.get(f"{stat}_column")
                    actual_stat = _cell(record, stat_column) if stat_column else None
                    if not stat_column or not _is_number(actual_stat) or not _same_value(raw_stat, actual_stat):
                        issues.append({"field": f"{field}.{stat}", "reason": f"box statistic requires an exact source column ({stat}_column or columns.{stat})"})
                        continue
                    stats[stat] = float(_render_float(actual_stat))
                    stats_raw[stat] = cell_text(actual_stat)
                    stats_columns[stat] = str(stat_column)
                if len(stats) == len(STAT_COLUMNS):
                    if not stats["whisker_low"] <= stats["q1"] <= stats["median"] <= stats["q3"] <= stats["whisker_high"]:
                        issues.append({"field": field, "reason": "box statistics are not ordered low <= Q1 <= median <= Q3 <= high"})
                    else:
                        normalized.update({"box": stats, "box_raw": stats_raw, "box_columns": stats_columns})
            rows.append(normalized)
    if not name:
        issues.append({"field": f"{prefix}.name", "reason": "series has no name"})
        return None, issues, []
    if not rows:
        issues.append({"field": prefix, "reason": "series has no source-valid points"})
        return None, issues, []
    series_ev = _series_evidence(item, name, table, bundle, rows)
    if not series_ev.get("valid") or not label_supported(name, series_ev):
        issues.append({"field": f"{prefix}.evidence", "reason": "series/legend name lacks an exact source quote; retained for agent review but case cannot be complete"})
    else:
        evidence_rows.append(make_evidence(f"series/legend {name}", series_ev, "legend", series_id))
    series = {"id": series_id, "name": name, "chart_type": item.get("chart_type") or chart_type, "rows": rows, "evidence": series_ev}
    if item.get("color"):
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(item["color"])):
            series["color"] = str(item["color"]).upper()
        else:
            issues.append({"field": f"{prefix}.color", "reason": "color must be #RRGGBB; palette fallback used"})
    if chart_type == "box":
        if all(point.get("box") for point in rows):
            series["boxes"] = [{"point_id": point["id"], "x": point["x"], "x_raw": point["x_raw"], **point["box"], "box_raw": point["box_raw"], "columns": point["box_columns"], "source_rows": [point["evidence"]["row"]], "derived": False, "n": point.get("n")} for point in rows]
        else:
            groups: dict[str, list[dict[str, Any]]] = {}
            for point in rows:
                groups.setdefault(normalize_text(point["x_raw"]), []).append(point)
            boxes = []
            for group_index, (key, points) in enumerate(groups.items(), 1):
                summary = _box_summary([float(point["y"]) for point in points])
                box_id = safe_id(f"{series_id}-box-{group_index}", "box", used_point_ids)
                boxes.append({"id": box_id, "point_id": box_id, "x": points[0]["x"], "x_raw": points[0]["x_raw"], **summary, "source_rows": [point["evidence"]["row"] for point in points], "input_point_ids": [point["id"] for point in points], "derived": True})
                evidence_rows.append({"claim": f"boxplot {box_id} derived from {len(points)} source observations", "element_type": "derived_box", "element_id": box_id, "table": points[0]["evidence"].get("table"), "rows": summary["n"] and [point["evidence"]["row"] for point in points], "method": summary["method"], "valid": True, "exact": False})
            series["boxes"] = boxes
    return series, issues, evidence_rows


def _normalize_axes(raw_axes: Any, series: list[dict[str, Any]], chart_type: str, bundle: dict[str, Any], prefix: str) -> tuple[dict[str, Any], list[dict[str, str]], list[dict[str, Any]]]:
    issues: list[dict[str, str]] = []
    evidence_rows: list[dict[str, Any]] = []
    raw_axes = raw_axes if isinstance(raw_axes, dict) else {}
    actual = {"x": {normalize_text(point["x_column"]) for item in series for point in item["rows"]}, "y": {normalize_text(point["column"]) for item in series for point in item["rows"]}}
    result = {}
    for axis in ("x", "y"):
        settings = raw_axes.get(axis) if isinstance(raw_axes.get(axis), dict) else {}
        label = str(settings.get("label") or "").strip()
        ev = resolve_evidence(settings.get("evidence"), bundle) if settings.get("evidence") else {}
        if not label:
            candidates = actual[axis]
            if len(candidates) == 1:
                label = next((point["x_column"] if axis == "x" else point["column"] for item in series for point in item["rows"]), "Value" if axis == "y" else "Category")
                ev = next((item["evidence"] for item in series if label_supported(label, item.get("evidence", {}))), {})
            else:
                label = "Value" if axis == "y" else "Category"
        if label.casefold() not in GENERIC_AXES and not ev.get("valid"):
            ev = next((item["evidence"] for item in series if label_supported(label, item.get("evidence", {}))), ev)
        if label.casefold() not in GENERIC_AXES and (not ev.get("valid") or not label_supported(label, ev)):
            issues.append({"field": f"{prefix}.axes.{axis}.label", "reason": f"axis label {label!r} lacks exact source evidence; retained but case cannot be complete"})
        unit = str(settings.get("unit") or "").strip()
        if unit and (not ev.get("valid") or not label_supported(unit, ev)):
            issues.append({"field": f"{prefix}.axes.{axis}.unit", "reason": f"axis unit {unit!r} lacks exact source evidence; unit removed"})
            unit = ""
        axis_value = {"label": label, "evidence": ev, "scale": str(settings.get("scale") or "linear").casefold()}
        if axis_value["scale"] not in ("linear", "log10"):
            issues.append({"field": f"{prefix}.axes.{axis}.scale", "reason": "only linear and log10 scales are supported; linear used"})
            axis_value["scale"] = "linear"
        if unit:
            axis_value["unit"] = unit
        for key in ("min", "max"):
            if settings.get(key) is not None and _is_number(settings[key]):
                axis_value[key] = float(settings[key])
        result[axis] = axis_value
        if label.casefold() not in GENERIC_AXES and ev.get("valid"):
            evidence_rows.append(make_evidence(f"{axis}-axis label {label}", ev, "axis", axis))
    if chart_type == "heatmap":
        result["color"] = dict(result["y"])
    return result, issues, evidence_rows


def _normalize_annotations(raw_annotations: Any, series: list[dict[str, Any]], bundle: dict[str, Any], prefix: str, used_ids: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[dict[str, Any]]]:
    lookup: dict[str, list[str]] = {}
    for item in series:
        lookup.setdefault(normalize_text(item["id"]), []).append(item["name"])
        lookup.setdefault(normalize_text(item["name"]), []).append(item["name"])
        for point in item["rows"]:
            lookup.setdefault(normalize_text(point["id"]), []).append(point["x_raw"])
            lookup.setdefault(normalize_text(point["x_raw"]), []).append(point["x_raw"])
        for box in item.get("boxes", []):
            lookup.setdefault(normalize_text(box["point_id"]), []).append(box["x_raw"])
    annotations, issues, evidence_rows = [], [], []
    for index, item in enumerate(raw_annotations or [], 1):
        if not isinstance(item, dict) or not item.get("text"):
            issues.append({"field": f"{prefix}.annotations[{index}]", "reason": "annotation requires text; removed"})
            continue
        text = str(item["text"])
        ev = resolve_evidence(item.get("evidence"), bundle)
        raw_targets = item.get("targets", item.get("target"))
        targets = [str(value) for value in raw_targets] if isinstance(raw_targets, list) else [str(raw_targets)] if raw_targets is not None else []
        labels = list(dict.fromkeys(label for target in targets for label in lookup.get(normalize_text(target), [])))
        kind = str(item.get("type") or ("significance" if re.search(r"(?:significan|p\s*[<>=]|\*+|显著)", text, re.I) else "note")).casefold()
        target_ok = bool(targets) and all(normalize_text(target) in lookup for target in targets) and (kind != "significance" or len(targets) == 2)
        if not ev.get("valid") or not label_supported(text, ev) or not numbers_supported(text, ev)[0] or not target_ok or not labels or not all(label_supported(label, ev) for label in labels):
            issues.append({"field": f"{prefix}.annotations[{index}]", "reason": "annotation requires exact text/numbers, source-mentioned targets, and exactly two targets for significance; removed"})
            continue
        annotation_id = safe_id(item.get("id") or f"a{index}", "a", used_ids)
        annotation = {"id": annotation_id, "text": text, "targets": targets, "type": kind, "evidence": ev}
        for coordinate in ("x", "y"):
            if item.get(coordinate) is not None:
                annotation[coordinate] = item[coordinate]
        annotations.append(annotation)
        evidence_rows.append(make_evidence(f"annotation {text} for {','.join(targets)}", ev, "annotation", annotation_id))
    return annotations, issues, evidence_rows


def normalize_graph(raw: dict[str, Any], bundle: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]], list[str], list[dict[str, Any]]]:
    raw = dict(raw or {})
    issues = [dict(item) for item in raw.get("extraction_issues", []) if isinstance(item, dict) and item.get("reason")]
    uncertainty: list[str] = []
    evidence_rows: list[dict[str, Any]] = []
    width, height = _canvas(raw)
    graph = {"case_id": bundle["case_id"], "kind": "chart", "title": str(raw.get("title") or "Source-bound scientific chart"), "width": width, "height": height, "language": raw.get("language", "auto"), "legend": raw.get("legend", True), "metadata": {"extraction": raw.get("extraction", "agent_reviewed" if raw else "table_mapping")}, "panels": []}
    raw_panels = raw.get("panels") if isinstance(raw.get("panels"), list) and raw.get("panels") else [raw]
    used_series_ids: set[str] = set()
    used_point_ids: set[str] = set()
    used_annotation_ids: set[str] = set()
    used_panel_ids: set[str] = set()
    for panel_index, raw_panel in enumerate(raw_panels, 1):
        if not isinstance(raw_panel, dict):
            issues.append({"field": f"graph.panels[{panel_index}]", "reason": "panel is not an object; removed"})
            continue
        panel_id = safe_id(raw_panel.get("id") or f"panel-{panel_index}", "panel", used_panel_ids)
        chart_type = normalize_text(raw_panel.get("chart_type") or raw_panel.get("type") or raw.get("chart_type") or "bar")
        aliases = {"column": "bar", "columns": "bar", "柱状图": "bar", "折线图": "line", "散点图": "scatter", "箱线图": "box", "boxplot": "box", "heat_map": "heatmap", "热图": "heatmap"}
        chart_type = aliases.get(chart_type, chart_type)
        if chart_type not in CHART_TYPES:
            issues.append({"field": f"graph.panels.{panel_id}.chart_type", "reason": f"unsupported chart type {chart_type!r}; bar used"})
            chart_type = "bar"
        series = []
        names: set[str] = set()
        for series_index, item in enumerate(raw_panel.get("series") or [], 1):
            if not isinstance(item, dict):
                issues.append({"field": f"graph.panels.{panel_id}.series[{series_index}]", "reason": "series is not an object; removed"})
                continue
            try:
                item = expand_compact_series(item, bundle)
            except Exception as exc:
                issues.append({"field": f"graph.panels.{panel_id}.series[{series_index}]", "reason": f"compact series expansion failed: {type(exc).__name__}: {exc}"})
                continue
            normalized, series_issues, series_evidence = _normalize_series(item, series_index, panel_id, chart_type, bundle, used_series_ids, used_point_ids)
            issues.extend(series_issues)
            evidence_rows.extend(series_evidence)
            if normalized is None:
                continue
            if normalize_text(normalized["name"]) in names:
                issues.append({"field": f"graph.panels.{panel_id}.series[{series_index}].name", "reason": "duplicate series name makes legend mapping ambiguous; series removed"})
                continue
            names.add(normalize_text(normalized["name"]))
            series.append(normalized)
        axes, axis_issues, axis_evidence = _normalize_axes(raw_panel.get("axes"), series, chart_type, bundle, f"graph.panels.{panel_id}")
        annotations, annotation_issues, annotation_evidence = _normalize_annotations(raw_panel.get("annotations"), series, bundle, f"graph.panels.{panel_id}", used_annotation_ids)
        issues.extend(axis_issues + annotation_issues)
        evidence_rows.extend(axis_evidence + annotation_evidence)
        implicit_single = len(raw_panels) == 1 and raw_panels[0] is raw
        default_label = "" if implicit_single else (chr(64 + panel_index) if panel_index <= 26 else str(panel_index))
        default_title = "" if implicit_single else str(raw_panel.get("title") or "")
        panel = {"id": panel_id, "label": str(raw_panel.get("label") or default_label), "title": str(raw_panel.get("title") or default_title) if not implicit_single else "", "chart_type": chart_type, "series": series, "axes": axes, "annotations": annotations, "show_values": bool(raw_panel.get("show_values", raw.get("show_values", False))), "show_sample_size": bool(raw_panel.get("show_sample_size", raw.get("show_sample_size", True))), "value_format": str(raw_panel.get("value_format") or raw.get("value_format") or "")}
        graph["panels"].append(panel)
    if not graph["panels"] or not any(panel["series"] for panel in graph["panels"]):
        issues.append({"field": "graph.series", "reason": "chart has no source-valid data series"})
    if len(graph["panels"]) > 4:
        uncertainty.append("More than four panels are rendered in a multi-row grid; inspect readability at the requested output size.")
    visual_count = sum(point.get("reading") == "native_visual" for panel in graph["panels"] for item in panel.get("series", []) for point in item.get("rows", []))
    text_count = sum(point.get("reading") == "native_text" for panel in graph["panels"] for item in panel.get("series", []) for point in item.get("rows", []))
    if visual_count:
        graph["metadata"]["native_visual_observations"] = visual_count
        uncertainty.append(f"{visual_count} plotted values were read visually by the native agent from source-located figure regions; they are estimates, not machine-verified table cells, and require source-image review before complete status.")
    if text_count:
        graph["metadata"]["native_text_observations"] = text_count
    first = graph["panels"][0] if graph["panels"] else {"series": [], "axes": {}, "annotations": [], "chart_type": "bar"}
    graph.update({"series": first["series"], "axes": first["axes"], "annotations": first["annotations"], "chart_type": first["chart_type"]})
    if graph["metadata"]["extraction"] == "table_mapping":
        graph["metadata"]["mapping_confidence"] = raw.get("mapping_confidence", "heuristic")
        if raw.get("mapping_basis"):
            graph["metadata"]["mapping_basis"] = list(raw["mapping_basis"])
        if raw.get("mapping_confidence") == "deterministic":
            graph["metadata"]["native_review"] = "recommended but not blocking: single-table, task-specified mapping with every mark verified against source cells"
        else:
            graph["metadata"]["native_review"] = "required before complete status"
            uncertainty.append("Automatic table mapping required heuristic choices (table/column selection or ungenerated requested annotations); native scientific review is required before treating this as a final figure.")
    return graph, issues, uncertainty, evidence_rows


def _numeric_columns(table: dict[str, Any]) -> list[str]:
    return [column for column in table.get("columns", []) if any(_is_number(record["values"].get(column)) for record in table.get("records", [])) and all(not cell_text(record["values"].get(column)).strip() or _is_number(record["values"].get(column)) for record in table.get("records", []))]


def _companion(column: str, candidates: list[str], tokens: tuple[str, ...]) -> str | None:
    base = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", normalize_text(column))
    matches = []
    for candidate in candidates:
        normalized = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", normalize_text(candidate))
        if candidate != column and base in normalized and any(token in normalized for token in tokens):
            matches.append(candidate)
    return matches[0] if len(matches) == 1 else None


def _auto_significance(bundle: dict[str, Any], series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract a significance bracket only from a verbatim source p-value sentence.

    Both targets must be labels that are actually plotted, and the p-expression must
    occur verbatim in the cited line. Anything ambiguous is left for native review.
    """
    labels = list(dict.fromkeys(str(point.get("x")) for item in series for point in item.get("rows", []) if point.get("x") is not None))
    p_expression = re.compile(r"(?i)\bp\s*(?:<=|>=|≤|≥|=|<|>)\s*(?:\d+(?:\.\d+)?|\.\d+)(?:\s*(?:[eE][-+]?\d+|×\s*10[-−]\d+))?")
    annotations = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for source in bundle.get("sources", []):
        if source.get("kind") in ("instruction", "table"):
            continue
        for page in source.get("pages", []):
            for line in str(page.get("text") or "").splitlines():
                quote = line.strip()
                match = p_expression.search(quote)
                if not match:
                    continue
                targets = [label for label in labels if label.casefold() in quote.casefold()]
                if len(targets) != 2:
                    continue
                key = (normalize_text(match.group(0)), tuple(sorted(normalize_text(target) for target in targets)))
                if key in seen:
                    continue
                seen.add(key)
                annotations.append({"type": "significance", "text": match.group(0).strip(), "targets": targets, "evidence": {"source": source["id"], "page": page.get("page", 1), "quote": quote}})
    return annotations


def auto_chart(bundle: dict[str, Any]) -> dict[str, Any]:
    candidates = [table for table in bundle.get("tables", []) if table.get("records") and len(table.get("columns", [])) >= 2]
    if not candidates:
        return {"kind": "chart", "title": "Source-bound data chart", "series": [], "extraction": "table_mapping", "extraction_issues": [{"field": "materials.tables", "reason": "no machine-readable table with at least two columns was found; native review or a graph specification is required"}]}
    table = max(candidates, key=lambda item: len(item["records"]) * len(item["columns"]))
    task = normalize_text(bundle.get("task"))
    chart_type = "heatmap" if any(term in task for term in ("heatmap", "heat map", "热图")) else "box" if any(term in task for term in ("boxplot", "box plot", "箱线", "盒须")) else "scatter" if any(term in task for term in ("scatter", "散点")) else "line" if any(term in task for term in ("line chart", "line plot", "折线")) else "bar" if any(term in task for term in ("bar chart", "bar plot", "柱状", "条形")) else ""
    numeric = _numeric_columns(table)
    categorical = [column for column in table["columns"] if column not in numeric]
    x_column = categorical[0] if categorical else next((column for column in table["columns"] if column not in numeric), table["columns"][0])
    if not categorical and numeric:
        x_column = numeric[0]
    error_columns = [column for column in numeric if re.search(r"(?:^|[^a-z])(sem|se|sd|std|standard deviation|standard error|ci)(?:[^a-z]|$)", normalize_text(column))]
    n_columns = [column for column in numeric if re.search(r"(?:^|[^a-z])(n|count|sample size|样本量)(?:[^a-z]|$)", normalize_text(column))]
    y_columns = [column for column in numeric if column != x_column and column not in error_columns + n_columns and not any(token in normalize_text(column) for token in ("q1", "q3", "median", "whisker", "quartile"))]
    if not y_columns:
        return {"kind": "chart", "title": "Source-bound data chart", "series": [], "extraction": "table_mapping", "extraction_issues": [{"field": "materials.tables", "reason": "no plottable numeric response column could be identified without guessing"}]}
    issues: list[dict[str, str]] = []
    series = []
    if chart_type == "heatmap" and categorical:
        label_column = categorical[0]
        for index, record in enumerate(table["records"], 1):
            name = cell_text(_cell(record, label_column))
            points = [{"x": column, "x_from_header": True, "y": _cell(record, column), "evidence": _record_evidence(table, record, column, column) | {"x_from_header": True}} for column in y_columns if _is_number(_cell(record, column))]
            if points:
                series.append({"name": name, "chart_type": "heatmap", "rows": points, "evidence": _record_evidence(table, record, label_column)})
        chart_type = "heatmap"
    elif chart_type == "box" and all(any(_companion(column, numeric, (stat,)) for stat in ("q1", "median", "q3")) for column in y_columns[:1]):
        pass
    else:
        wants_aggregate = any(term in task for term in ("mean", "average", "平均", "均值", "sem", "standard error", "standard deviation", "±sd", "± sd"))
        second_category = next((column for column in categorical if column != x_column), None)
        if wants_aggregate and second_category:
            for value in dict.fromkeys(cell_text(_cell(record, second_category)) for record in table["records"]):
                for column in y_columns:
                    error = "sem" if "sem" in task or "standard error" in task else "sd" if "standard deviation" in task or "±sd" in task or "± sd" in task else None
                    aggregate = {"table": table["id"], "x_column": x_column, "column": column, "series_column": second_category, "series_value": value, "method": "mean"}
                    if error:
                        aggregate["error"] = error
                        aggregate["error_evidence"] = {"source": "task", "quote": "SEM" if error == "sem" else "SD"}
                    series.append({"name": value, "chart_type": chart_type or "bar", "aggregation": aggregate, "evidence": next((_record_evidence(table, record, second_category) for record in table["records"] if _same_value(_cell(record, second_category), value)), {})})
        elif wants_aggregate:
            for column in y_columns:
                error = "sem" if "sem" in task or "standard error" in task else "sd" if "standard deviation" in task or "±sd" in task or "± sd" in task else None
                aggregate = {"table": table["id"], "x_column": x_column, "column": column, "method": "mean"}
                if error:
                    aggregate["error"] = error
                    aggregate["error_evidence"] = {"source": "task", "quote": "SEM" if error == "sem" else "SD"}
                series.append({"name": column, "chart_type": chart_type or "bar", "aggregation": aggregate, "evidence": _header_evidence(table, bundle, column)})
        else:
            for column in y_columns:
                points = []
                error_column = _companion(column, error_columns, ("sem", "se", "sd", "std", "standarddeviation", "standarderror", "ci"))
                n_column = _companion(column, n_columns, ("n", "count", "samplesize", "样本量"))
                for record in table["records"]:
                    if not cell_text(_cell(record, column)).strip():
                        issues.append({"field": f"auto_chart.{column}.row_{record['row']}", "reason": "empty response value was not converted to zero or imputed"})
                        continue
                    if not _is_number(_cell(record, column)):
                        issues.append({"field": f"auto_chart.{column}.row_{record['row']}", "reason": "non-numeric response value was not coerced or imputed"})
                        continue
                    if not cell_text(_cell(record, x_column)).strip():
                        issues.append({"field": f"auto_chart.{x_column}.row_{record['row']}", "reason": "response with an empty x/category value was omitted"})
                        continue
                    point = {"x": _cell(record, x_column), "y": _cell(record, column), "evidence": _record_evidence(table, record, column, x_column)}
                    if error_column and _is_number(_cell(record, error_column)):
                        point["err"] = _cell(record, error_column)
                        point["error_column"] = error_column
                    if n_column and _is_number(_cell(record, n_column)):
                        point["n"] = _cell(record, n_column)
                        point["n_column"] = n_column
                    points.append(point)
                item = {"name": column, "chart_type": chart_type or ("line" if not categorical else "bar"), "rows": points, "evidence": _header_evidence(table, bundle, column)}
                if error_column:
                    match = re.search(r"(?i)(SEM|SD|SE|CI(?:95)?)", error_column)
                    item["error_label"] = match.group(1).upper() if match else ""
                    item["error_evidence"] = _header_evidence(table, bundle, error_column)
                series.append(item)
    basis: list[str] = []
    if len(candidates) == 1:
        basis.append("exactly one machine-readable candidate table")
    else:
        basis.append(f"{len(candidates)} candidate tables; the largest was selected deterministically but the choice needs review")
    named_columns = all(str(column).casefold() in task for column in [x_column, *y_columns] if column)
    if chart_type:
        basis.append("chart type explicitly named in the task")
    elif named_columns:
        basis.append("every plotted column name appears verbatim in the task")
    else:
        basis.append("chart type and/or plotted columns were inferred rather than stated in the task")
    wants_significance = any(term in task for term in ("significance", "significant", "p-value", "p value", "p =", "p<", "p <", "显著"))
    annotations = _auto_significance(bundle, series) if wants_significance else []
    if wants_significance:
        if annotations:
            basis.append(f"{len(annotations)} significance bracket(s) were transcribed verbatim from source lines naming both plotted targets")
        else:
            basis.append("the task requests significance/label content but no unambiguous source p-value line with both plotted targets was found; native review is required")
    deterministic = len(candidates) == 1 and bool(chart_type or named_columns) and not issues and (not wants_significance or bool(annotations))
    if issues:
        basis.append(f"{len(issues)} source cells could not be plotted without imputation")
    return {"kind": "chart", "title": "Source-bound data chart", "chart_type": chart_type or "bar", "series": series, "annotations": annotations, "axes": {"x": {"label": x_column, "evidence": _header_evidence(table, bundle, x_column)}, "y": {"label": y_columns[0] if len(y_columns) == 1 else "Value", "evidence": _header_evidence(table, bundle, y_columns[0])}}, "extraction": "table_mapping", "mapping_confidence": "deterministic" if deterministic else "heuristic", "mapping_basis": basis, "extraction_issues": issues}


def raw_graph_from_case(bundle: dict[str, Any]) -> dict[str, Any] | None:
    case = bundle.get("case", {})
    for key in ("graph", "graph_json", "figure_spec", "chart_spec"):
        value = case.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            candidate = Path(value)
            resolved = candidate if candidate.is_absolute() else Path(bundle["case_dir"]) / candidate
            if resolved.is_file():
                try:
                    return json.loads(resolved.read_text(encoding="utf-8-sig"))
                except (json.JSONDecodeError, OSError):
                    return None
    if case.get("operations") or case.get("kind") in ("edit", "source_edit"):
        return {key: case[key] for key in ("kind", "source_svg", "editable_source", "operations", "title", "export") if key in case}
    if any(key in case for key in ("series", "panels")):
        return {key: case[key] for key in ("kind", "title", "series", "panels", "chart_type", "axes", "annotations", "canvas", "export", "font_family") if key in case}
    return None


def build_graph(bundle: dict[str, Any], supplied: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, str]], list[str], list[dict[str, Any]]]:
    raw = supplied if supplied is not None else raw_graph_from_case(bundle)
    if raw and (raw.get("kind") in ("edit", "source_edit") or raw.get("operations")):
        width, height = _canvas(raw)
        graph = {"case_id": bundle["case_id"], "kind": "edit", "title": str(raw.get("title") or "Source-preserving chart edit"), "width": width, "height": height, "source_svg": raw.get("source_svg") or raw.get("editable_source"), "operations": raw.get("operations") or [], "panels": [], "series": [], "axes": {}, "annotations": [], "export": raw.get("export") or {}}
        return graph, [], [], []
    raw = raw or auto_chart(bundle)
    try:
        raw = expand_graph_shorthand(raw, bundle)
    except Exception as exc:  # defensive: shorthand is a convenience, never a hard failure
        if isinstance(raw, dict):
            raw = {**raw, "extraction_issues": list(raw.get("extraction_issues") or []) + [{"field": "graph.shorthand", "reason": f"compact series expansion failed: {type(exc).__name__}: {exc}"}]}
    return normalize_graph(raw, bundle)


def build_data_map(graph: dict[str, Any]) -> dict[str, Any]:
    marks: list[dict[str, Any]] = []
    reverse: dict[str, list[str]] = {}
    for panel in graph.get("panels", []):
        chart_type = panel["chart_type"]
        for series in panel.get("series", []):
            if chart_type == "box":
                for box in series.get("boxes", []):
                    first_point = next((point for point in series["rows"] if point["id"] in box.get("input_point_ids", [])) or (series["rows"][0] if series["rows"] else {}), {})
                    ev = first_point.get("evidence", {})
                    mark = {"mark": box["point_id"], "svg_id": f"box-{box['point_id']}", "panel": panel["id"], "series": series["name"], "table": ev.get("table"), "column": ev.get("column"), "x_column": ev.get("x_column"), "row": box["source_rows"], "source_rows": box["source_rows"], "x": box["x_raw"], "value": box["median"], "value_text": format(box["median"], ".15g"), "derived": box["derived"], "box": {key: box[key] for key in STAT_COLUMNS}, "n": box.get("n"), "outliers": box.get("outliers", [])}
                    if box["derived"]:
                        mark["derivation"] = {"method": box["method"], "input_point_ids": box.get("input_point_ids", []), "formula": "Q1/median/Q3 by linear interpolation; fences=Q1-1.5*IQR,Q3+1.5*IQR"}
                    else:
                        mark["box_columns"] = box.get("columns", {})
                        mark["box_raw"] = box.get("box_raw", {})
                    marks.append(mark)
                continue
            for point in series.get("rows", []):
                ev = point["evidence"]
                value: Any = point["y"]
                if not point.get("derived"):
                    try:
                        value = int(ev and point["y_raw"]) if re.fullmatch(r"[-+]?\d+", point["y_raw"]) else float(point["y_raw"])
                    except (ValueError, TypeError):
                        value = point["y_raw"]
                mark = {"mark": point["id"], "svg_id": f"cell-{point['id']}" if chart_type == "heatmap" else f"point-{point['id']}" if chart_type in ("line", "scatter") else f"bar-{point['id']}", "panel": panel["id"], "series": series["name"], "table": ev.get("table"), "column": ev.get("column"), "x_column": ev.get("x_column"), "row": ev.get("row"), "source_rows": ev.get("rows", [ev.get("row")]), "x": point["x_raw"], "y": value, "value": value, "value_text": point["y_raw"], "quote": ev.get("quote"), "derived": bool(point.get("derived"))}
                if point.get("reading"):
                    mark.update({"reading": point["reading"], "source": ev.get("source"), "page": ev.get("page"), "region": ev.get("region"), "source_rows": [], "locator_only": bool(ev.get("locator_only"))})
                if point.get("x_from_header"):
                    mark["x_from_header"] = True
                if point.get("derived"):
                    mark["derivation"] = point.get("derivation")
                if point.get("err") is not None:
                    mark.update({"error": point.get("err_raw"), "error_value": point.get("err"), "error_column": point.get("error_column"), "error_label": point.get("error_label"), "error_svg_id": f"error-{point['id']}"})
                    if point.get("derived"):
                        label = point.get("error_label")
                        mark["derivation"] = {**(mark.get("derivation") or {}), "error_method": label, "error_formula": "sample_stdev(y_i)" if label == "SD" else "sample_stdev(y_i)/sqrt(n)"}
                if point.get("n") is not None:
                    mark.update({"n": point.get("n"), "n_column": point.get("n_column")})
                    if point.get("n_evidence"):
                        mark["n_evidence"] = point["n_evidence"]
                marks.append(mark)
    for mark in marks:
        if mark.get("reading"):
            key = f"{mark.get('source')}|page={mark.get('page')}|region={mark.get('region')}|{mark.get('column')}"
            reverse.setdefault(key, []).append(mark["mark"])
            continue
        rows = mark.get("source_rows") if isinstance(mark.get("source_rows"), list) else [mark.get("row")]
        for row in rows:
            if row is None:
                continue
            key = f"{mark.get('table')}|{row}|{mark.get('column')}"
            reverse.setdefault(key, []).append(mark["mark"])
    return {"case_id": graph.get("case_id"), "mapping_version": "source-cell-and-observation-v2", "marks": marks, "reverse_index": [{"table_row_column": key, "source_locator": key, "marks": value} for key, value in sorted(reverse.items())], "summary": {"rendered_marks": len(marks), "direct_marks": sum(not mark["derived"] for mark in marks), "derived_marks": sum(mark["derived"] for mark in marks), "native_text_observations": sum(mark.get("reading") == "native_text" for mark in marks), "native_visual_observations": sum(mark.get("reading") == "native_visual" for mark in marks), "source_cells_reverse_mapped": len(reverse), "coverage": 1.0 if marks else 0.0}}
