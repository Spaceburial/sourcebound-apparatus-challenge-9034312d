"""Deterministic, layered SVG renderer for source-mapped scientific charts."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from .fonts import FontManager


def esc(value: Any) -> str:
    return str(value if value is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def xid(value: Any) -> str:
    result = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value)).strip("-") or "item"
    return result if result[0].isalpha() or result[0] == "_" else f"x-{result}"


def evidence_desc(evidence: dict[str, Any]) -> str:
    if not evidence:
        return "No direct source locator; see data_map.json derivation and missing_information."
    fields = [f"source={evidence.get('source', evidence.get('table', ''))}", f"table={evidence.get('table', '')}", f"row={evidence.get('row', evidence.get('rows', ''))}", f"column={evidence.get('column', evidence.get('field', ''))}", f"page={evidence.get('page', '')}", f"region={evidence.get('region', '')}", f"reading={evidence.get('reading', '')}", f"quote={evidence.get('quote', '')}"]
    return "\n".join(field for field in fields if not field.endswith("="))


def svg_header(graph: dict[str, Any], font: FontManager) -> list[str]:
    width, height = graph["width"], graph["height"]
    metadata = json.dumps({"case_id": graph.get("case_id"), "editable_ir": "graph.json", "mark_mapping": "data_map.json", "font": font.family}, ensure_ascii=False)
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="figure-title figure-desc">', f'<title id="figure-title">{esc(graph.get("title"))}</title>', '<desc id="figure-desc">Editable scientific chart. Every data mark has a stable id and source locator in data_map.json.</desc>', f'<metadata id="figure-provenance">{esc(metadata)}</metadata>']


def relative_luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return 0.5
    channels = [int(value[index:index + 2], 16) / 255 for index in (0, 2, 4)]
    linear = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4 for channel in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _rgb(color: str) -> tuple[int, int, int]:
    value = color.lstrip("#")
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))


def _mix(first: str, second: str, fraction: float) -> str:
    fraction = max(0.0, min(1.0, fraction))
    a, b = _rgb(first), _rgb(second)
    return "#" + "".join(f"{round(a[index] + (b[index] - a[index]) * fraction):02X}" for index in range(3))


def nice_ticks(vmin: float, vmax: float, include_zero: bool = False) -> tuple[float, float, list[float]]:
    if include_zero:
        vmin, vmax = min(0.0, vmin), max(0.0, vmax)
    if not math.isfinite(vmin) or not math.isfinite(vmax):
        return 0.0, 1.0, [0.0, 0.5, 1.0]
    if math.isclose(vmin, vmax):
        padding = max(1.0, abs(vmin) * 0.1)
        vmin, vmax = vmin - padding, vmax + padding
    raw = (vmax - vmin) / 5
    magnitude = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    residual = raw / magnitude
    step = (1 if residual <= 1 else 2 if residual <= 2 else 5 if residual <= 5 else 10) * magnitude
    low, high = math.floor(vmin / step) * step, math.ceil(vmax / step) * step
    count = int(round((high - low) / step)) + 1
    if count > 12:
        step *= math.ceil(count / 10)
        low, high = math.floor(vmin / step) * step, math.ceil(vmax / step) * step
        count = int(round((high - low) / step)) + 1
    return low, high, [low + index * step for index in range(max(2, count))]


def number_text(value: float) -> str:
    if math.isclose(value, 0, abs_tol=1e-12):
        return "0"
    if abs(value) >= 10000 or abs(value) < 0.001:
        return f"{value:.2e}"
    return f"{value:.6g}"


def display_value(raw: Any, format_string: str = "") -> str:
    if not format_string:
        return str(raw)
    try:
        return format(float(raw), format_string)
    except (ValueError, TypeError):
        return str(raw)


def axis_text(settings: dict[str, Any], fallback: str) -> str:
    label = str(settings.get("label") or fallback)
    unit = str(settings.get("unit") or "")
    return f"{label} [{unit}]" if unit and unit not in label else label


def palette_assign(series: list[dict[str, Any]], palette: list[str]) -> tuple[dict[str, str], dict[str, Any]]:
    mapping, luminances = {}, []
    for index, item in enumerate(series):
        color = str(item.get("color") or palette[index % len(palette)])
        if index and not item.get("color"):
            alternatives = [candidate for candidate in palette if candidate not in mapping.values() and all(abs(relative_luminance(candidate) - old) >= 0.06 for old in luminances)]
            if alternatives and abs(relative_luminance(color) - luminances[-1]) < 0.06:
                color = alternatives[0]
        mapping[item["id"]] = color
        luminances.append(relative_luminance(color))
    differences = [abs(luminances[index] - luminances[index - 1]) for index in range(1, len(luminances))]
    return mapping, {"check": "series palette grayscale separation", "result": "pass" if all(value >= 0.05 for value in differences) else "warning", "minimum_adjacent_luminance_difference": min(differences) if differences else None, "mapping": mapping}


def _mapped_number(row: dict[str, Any], key: str = "value") -> float:
    value = row.get(key)
    return float(value)


def render_figure(graph: dict[str, Any], data_map: dict[str, Any], out: str | Path, font: FontManager, template_dir: str | Path) -> tuple[dict[str, Any], str]:
    template = json.loads((Path(template_dir) / "chart.json").read_text(encoding="utf-8"))
    width, height = graph["width"], graph["height"]
    typo = template["typography"]
    palette = template["palette"]
    map_by_id = {row["mark"]: row for row in data_map.get("marks", [])}
    parts = svg_header(graph, font)
    parts.extend(['<g id="layer-background">', f'<rect id="background" x="0" y="0" width="{width}" height="{height}" fill="#FFFFFF"/>', '</g>'])
    title_lines = font.wrap(graph.get("title", ""), width - 100, typo["title_size"])
    parts.append('<g id="layer-title">')
    for index, line in enumerate(title_lines[:3]):
        parts.append(f'<text id="title-line-{index + 1}" x="{width / 2:.2f}" y="{44 + index * (typo["title_size"] + 6)}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["title_size"]}" font-weight="600" fill="#172033">{esc(line)}</text>')
    parts.append('</g>')

    panels = graph.get("panels", [])
    panel_count = max(1, len(panels))
    columns = 1 if panel_count == 1 else 2
    rows = math.ceil(panel_count / columns)
    outer = template["layout"]
    grid_top = max(outer["top"], 65 + len(title_lines[:3]) * (typo["title_size"] + 6))
    grid_bottom = height - outer["bottom"]
    cell_width = (width - outer["left"] - outer["right"] - outer["panel_gap_x"] * (columns - 1)) / columns
    cell_height = (grid_bottom - grid_top - outer["panel_gap_y"] * (rows - 1)) / rows
    info: dict[str, Any] = {"width": width, "height": height, "renderer": "source_value_svg_chart_v2", "layout": [], "warnings": [], "panels": [], "palette_checks": [], "mark_count": len(map_by_id), "error_bars_expected": 0, "error_bars_rendered": 0, "unrendered_error_points": []}

    for panel_index, panel in enumerate(panels):
        column, row = panel_index % columns, panel_index // columns
        cell_x = outer["left"] + column * (cell_width + outer["panel_gap_x"])
        cell_y = grid_top + row * (cell_height + outer["panel_gap_y"])
        series = panel.get("series", [])
        colors, palette_check = palette_assign(series, palette)
        info["palette_checks"].append(palette_check)
        annotation_count = sum(annotation["type"] == "significance" for annotation in panel.get("annotations", []))
        legend_reserve = 130 if panel["chart_type"] == "heatmap" else outer["legend_width"] if series else 35
        left = cell_x + outer["axis_left"]
        right = cell_x + cell_width - outer["panel_right"] - legend_reserve
        top = cell_y + outer["panel_title"] + annotation_count * 48
        bottom = cell_y + cell_height - outer["axis_bottom"]
        if right - left < 150 or bottom - top < 120:
            info["warnings"].append(f"Panel {panel['id']} has limited plot area; increase canvas for publication use.")
        bounds = {"left": left, "right": right, "top": top, "bottom": bottom}
        panel_info = {"id": panel["id"], "bounds": bounds, "chart_type": panel["chart_type"], "series_colors": colors}
        info["panels"].append(panel_info)
        parts.append(f'<g id="panel-{xid(panel["id"])}" data-chart-type="{panel["chart_type"]}">')
        parts.append(f'<rect id="panel-bg-{xid(panel["id"])}" x="{cell_x:.2f}" y="{cell_y:.2f}" width="{cell_width:.2f}" height="{cell_height:.2f}" fill="#FFFFFF" stroke="#E3E8EF" stroke-width="0.8"/>')
        panel_title = f"{panel.get('label', '')}. {panel.get('title', '')}".strip(". ")
        parts.append(f'<text id="panel-title-{xid(panel["id"])}" x="{cell_x + 12:.2f}" y="{cell_y + 28:.2f}" font-family="{esc(font.family)}" font-size="{typo["panel_title_size"]}" font-weight="600" fill="#172033">{esc(panel_title)}</text>')
        if not series:
            parts.append(f'<text id="empty-{xid(panel["id"])}" x="{(left + right) / 2:.2f}" y="{(top + bottom) / 2:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="18" fill="#8A3440">No source-valid data series</text>')
            parts.append('</g>')
            continue
        if panel["chart_type"] == "heatmap":
            _render_heatmap(parts, panel, map_by_id, bounds, colors, font, typo, panel_info)
        else:
            _render_cartesian(parts, panel, map_by_id, bounds, colors, font, typo, panel_info, info)
        _render_legend(parts, panel, bounds, right, colors, font, typo, outer["legend_width"])
        parts.append('</g>')
    parts.append('</svg>')
    content = "\n".join(parts) + "\n"
    output = Path(out)
    output.mkdir(parents=True, exist_ok=True)
    (output / "figure.svg").write_text(content, encoding="utf-8", newline="\n")
    return info, content


def _scale_value(value: float, scale: str) -> float:
    return math.log10(value) if scale == "log10" and value > 0 else value


def _render_cartesian(parts: list[str], panel: dict[str, Any], map_by_id: dict[str, dict[str, Any]], bounds: dict[str, float], colors: dict[str, str], font: FontManager, typo: dict[str, int], panel_info: dict[str, Any], info: dict[str, Any]) -> None:
    left, right, top, bottom = (bounds[key] for key in ("left", "right", "top", "bottom"))
    plot_width, plot_height = right - left, bottom - top
    series, chart_type = panel["series"], panel["chart_type"]
    categories: list[str] = []
    numeric_x = chart_type in ("line", "scatter") and all(isinstance(point["x"], (int, float)) for item in series for point in item["rows"])
    for item in series:
        for point in item["rows"]:
            category = point["x_raw"]
            if category not in categories:
                categories.append(category)
    if chart_type == "box":
        categories = []
        for item in series:
            for box in item.get("boxes", []):
                if box["x_raw"] not in categories:
                    categories.append(box["x_raw"])
    y_values: list[float] = []
    if chart_type == "box":
        for item in series:
            for box in item.get("boxes", []):
                y_values.extend([box[key] for key in ("whisker_low", "whisker_high")])
                y_values.extend(box.get("outliers", []))
    else:
        for item in series:
            for point in item["rows"]:
                mapped = map_by_id[point["id"]]
                value = _mapped_number(mapped)
                error = float(mapped.get("error_value") or 0)
                y_values.extend([value - error, value + error])
    if not y_values:
        return
    y_scale = panel["axes"].get("y", {}).get("scale", "linear")
    if y_scale == "log10" and any(value <= 0 for value in y_values):
        info["warnings"].append(f"Panel {panel['id']}: log10 y scale requires strictly positive data and error bounds; nonpositive values are not representable.")
        y_scale = "linear"
    transformed = [_scale_value(value, y_scale) for value in y_values]
    y_min, y_max, y_ticks = nice_ticks(min(transformed), max(transformed), include_zero=chart_type == "bar" and y_scale == "linear")
    y_settings = panel["axes"].get("y", {})
    if y_settings.get("min") is not None:
        y_min = _scale_value(float(y_settings["min"]), y_scale)
    if y_settings.get("max") is not None:
        y_max = _scale_value(float(y_settings["max"]), y_scale)
    if y_max <= y_min:
        y_min, y_max, y_ticks = nice_ticks(min(transformed), max(transformed), include_zero=False)
        info["warnings"].append(f"Panel {panel['id']}: invalid explicit y limits ignored.")
    else:
        y_ticks = [tick for tick in y_ticks if y_min <= tick <= y_max]
        if len(y_ticks) < 2:
            y_ticks = [y_min, y_max]
    x_min = x_max = 0.0
    x_ticks: list[float] = []
    x_scale = panel["axes"].get("x", {}).get("scale", "linear")
    numeric_values = [float(point["x"]) for item in series for point in item["rows"] if isinstance(point["x"], (int, float))]
    if numeric_x:
        if x_scale == "log10" and any(value <= 0 for value in numeric_values):
            info["warnings"].append(f"Panel {panel['id']}: log10 x scale requires positive values; linear scale used.")
            x_scale = "linear"
        transformed_x = [_scale_value(value, x_scale) for value in numeric_values]
        x_min, x_max, x_ticks = nice_ticks(min(transformed_x), max(transformed_x))
    inset = min(22, plot_width * 0.035) if numeric_x else 0
    y_inset = 8.0 if chart_type in ("line", "scatter", "box") else 0.0

    def x_pos(value: Any) -> float:
        if numeric_x:
            transformed_x = _scale_value(float(value), x_scale)
            return left + inset + (transformed_x - x_min) / max(1e-15, x_max - x_min) * (plot_width - 2 * inset)
        return left + (categories.index(str(value)) + 0.5) * plot_width / max(1, len(categories))

    def y_pos(value: float) -> float:
        transformed_y = _scale_value(value, y_scale)
        return bottom - y_inset - (transformed_y - y_min) / max(1e-15, y_max - y_min) * (plot_height - 2 * y_inset)

    panel_info["axis_scale"] = {"x": {"type": "numeric" if numeric_x else "category", "scale": x_scale, "range": [x_min, x_max] if numeric_x else categories}, "y": {"scale": y_scale, "range": [y_min, y_max], "ticks": y_ticks}}
    panel_info["plot_bounds"] = bounds
    parts.append(f'<g id="layer-axes-{xid(panel["id"])}" fill="none">')
    parts.append(f'<path id="axis-lines-{xid(panel["id"])}" d="M {left:.2f} {top:.2f} V {bottom:.2f} H {right:.2f}" stroke="#4B5870" stroke-width="1.3"/>')
    for tick_index, tick in enumerate(y_ticks):
        y = bottom - y_inset - (tick - y_min) / max(1e-15, y_max - y_min) * (plot_height - 2 * y_inset)
        parts.append(f'<path id="y-grid-{xid(panel["id"])}-{tick_index}" d="M {left:.2f} {y:.2f} H {right:.2f}" stroke="#E1E6EC" stroke-width="0.9"/>')
        parts.append(f'<path id="y-tick-{xid(panel["id"])}-{tick_index}" d="M {left - 6:.2f} {y:.2f} H {left:.2f}" stroke="#4B5870"/>')
    if numeric_x:
        for tick_index, tick in enumerate(x_ticks):
            x = left + inset + (tick - x_min) / max(1e-15, x_max - x_min) * (plot_width - 2 * inset)
            parts.append(f'<path id="x-grid-{xid(panel["id"])}-{tick_index}" d="M {x:.2f} {top:.2f} V {bottom:.2f}" stroke="#EEF1F5" stroke-width="0.8"/>')
    parts.append('</g>')
    parts.append(f'<g id="layer-tick-labels-{xid(panel["id"])}">')
    for tick_index, tick in enumerate(y_ticks):
        y = bottom - y_inset - (tick - y_min) / max(1e-15, y_max - y_min) * (plot_height - 2 * y_inset)
        raw_tick = 10 ** tick if y_scale == "log10" else tick
        parts.append(f'<text id="y-tick-label-{xid(panel["id"])}-{tick_index}" x="{left - 10:.2f}" y="{y + 4:.2f}" text-anchor="end" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{number_text(raw_tick)}</text>')
    rotate_categories = len(categories) > 8 or any(font.measure(str(category), typo["tick_size"]) > plot_width / max(1, len(categories)) - 6 for category in categories)
    if numeric_x:
        for tick_index, tick in enumerate(x_ticks):
            x = left + inset + (tick - x_min) / max(1e-15, x_max - x_min) * (plot_width - 2 * inset)
            raw_tick = 10 ** tick if x_scale == "log10" else tick
            parts.append(f'<text id="x-tick-label-{xid(panel["id"])}-{tick_index}" x="{x:.2f}" y="{bottom + 23:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{number_text(raw_tick)}</text>')
    else:
        for index, category in enumerate(categories):
            x = left + (index + 0.5) * plot_width / max(1, len(categories))
            if rotate_categories:
                parts.append(f'<text id="x-category-{xid(panel["id"])}-{index}" x="{x:.2f}" y="{bottom + 19:.2f}" text-anchor="end" transform="rotate(-38 {x:.2f} {bottom + 19:.2f})" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{esc(category)}</text>')
            else:
                lines = font.wrap(str(category), plot_width / max(1, len(categories)) - 6, typo["tick_size"])[:3]
                spans = "".join(f'<tspan x="{x:.2f}" y="{bottom + 21 + line * (typo["tick_size"] + 2):.2f}">{esc(value)}</tspan>' for line, value in enumerate(lines))
                parts.append(f'<text id="x-category-{xid(panel["id"])}-{index}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{spans}</text>')
    parts.append('</g>')

    parts.append(f'<g id="layer-data-marks-{xid(panel["id"])}" data-panel="{xid(panel["id"])}">')
    value_labels: list[str] = []
    category_items: dict[str, list[tuple[int, dict[str, Any], dict[str, Any] | None]]] = {category: [] for category in categories}
    if chart_type == "box":
        for series_index, item in enumerate(series):
            for box in item.get("boxes", []):
                category_items[box["x_raw"]].append((series_index, box, None))
    else:
        for series_index, item in enumerate(series):
            for point in item["rows"]:
                category_items[point["x_raw"]].append((series_index, point, None))

    def slot(category: str, target: dict[str, Any]) -> tuple[float, float]:
        entries = category_items.get(category) or [(0, target, None)]
        index = next((position for position, (_, entry, _) in enumerate(entries) if entry is target), 0)
        group_width = plot_width / max(1, len(categories)) * 0.76
        if chart_type == "box":
            group_width = min(140.0, group_width)
        elif chart_type == "bar":
            group_width = min(240.0, group_width)
        width = group_width / max(1, len(entries))
        center = x_pos(category)
        return center - group_width / 2 + index * width + 1, max(2.0, width - 2)

    def error_geometry(point: dict[str, Any], x: float, color: str) -> str:
        mapped = map_by_id[point["id"]]
        if mapped.get("error_value") is None:
            return ""
        value = _mapped_number(mapped)
        error = float(mapped["error_value"])
        upper, lower = y_pos(value + error), y_pos(value - error)
        path = f"M {x:.2f} {upper:.2f} V {lower:.2f} M {x - 5:.2f} {upper:.2f} H {x + 5:.2f} M {x - 5:.2f} {lower:.2f} H {x + 5:.2f}"
        info["error_bars_expected"] += 1
        info["error_bars_rendered"] += 1
        description = evidence_desc(point.get("error_evidence", {})) + f"\nError meaning: {mapped.get('error_label')}"
        return f'<g id="error-group-{xid(point["id"])}"><desc>{esc(description)}</desc><path id="error-{xid(point["id"])}" d="{path}" fill="none" stroke="{color}" stroke-width="1.4"/></g>'

    for series_index, item in enumerate(series):
        color = colors[item["id"]]
        if chart_type in ("line", "scatter"):
            ordered = sorted(item["rows"], key=lambda point: x_pos(point["x"]))
            if chart_type == "line" and len(ordered) > 1:
                coordinates = []
                for point in ordered:
                    mapped = map_by_id[point["id"]]
                    coordinates.append(f"{x_pos(point['x']):.2f},{y_pos(_mapped_number(mapped)):.2f}")
                parts.append(f'<polyline id="series-line-{xid(item["id"])}" points="{" ".join(coordinates)}" fill="none" stroke="{color}" stroke-width="2.3" stroke-linejoin="round"/>')
            for point in ordered:
                mapped = map_by_id[point["id"]]
                x, y = x_pos(point["x"]), y_pos(_mapped_number(mapped))
                parts.append(error_geometry(point, x, color))
                parts.append(f'<g id="mark-{xid(point["id"])}" data-series="{xid(item["id"])}" data-source-row="{esc(point["evidence"].get("row"))}"><desc>{esc(evidence_desc(point["evidence"]))}</desc><circle id="point-{xid(point["id"])}" cx="{x:.2f}" cy="{y:.2f}" r="4.8" fill="{color}" stroke="#FFFFFF" stroke-width="1.1"/></g>')
                if panel.get("show_values"):
                    value_labels.append(f'<text id="value-{xid(point["id"])}" x="{x:.2f}" y="{y - 9:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["value_size"]}" fill="#26364D">{esc(display_value(mapped["value_text"], panel.get("value_format", "")))}</text>')
        elif chart_type == "bar":
            for point in item["rows"]:
                mapped = map_by_id[point["id"]]
                x, bar_width = slot(point["x_raw"], point)
                center = x + bar_width / 2
                value = _mapped_number(mapped)
                y_value, y_zero = y_pos(value), y_pos(0 if y_min <= 0 <= y_max else (10 ** y_min if y_scale == "log10" else y_min))
                y, bar_height = min(y_value, y_zero), max(0.8, abs(y_zero - y_value))
                parts.append(error_geometry(point, center, color))
                parts.append(f'<g id="mark-{xid(point["id"])}" data-series="{xid(item["id"])}" data-source-row="{esc(point["evidence"].get("row"))}"><desc>{esc(evidence_desc(point["evidence"]))}</desc><rect id="bar-{xid(point["id"])}" x="{x:.2f}" y="{y:.2f}" width="{bar_width:.2f}" height="{bar_height:.2f}" fill="{color}" fill-opacity="0.88"/></g>')
                if panel.get("show_values"):
                    mapped_error = float(mapped.get("error_value") or 0)
                    label_y = y_pos(value + mapped_error) - 7 if value >= 0 else y_pos(value - mapped_error) + 15
                    value_labels.append(f'<text id="value-{xid(point["id"])}" x="{center:.2f}" y="{label_y:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["value_size"]}" fill="#26364D">{esc(display_value(mapped["value_text"], panel.get("value_format", "")))}</text>')
        elif chart_type == "box":
            for box in item.get("boxes", []):
                x, box_width = slot(box["x_raw"], box)
                center = x + box_width / 2
                q1_y, q3_y = y_pos(box["q1"]), y_pos(box["q3"])
                low_y, high_y, median_y = y_pos(box["whisker_low"]), y_pos(box["whisker_high"]), y_pos(box["median"])
                source_description = f"Derived box: {box.get('method', 'source-supplied statistics')}\nsource rows={box.get('source_rows')}"
                parts.append(f'<g id="mark-{xid(box["point_id"])}" data-series="{xid(item["id"])}"><desc>{esc(source_description)}</desc><path id="whisker-{xid(box["point_id"])}" d="M {center:.2f} {high_y:.2f} V {low_y:.2f} M {center - box_width * 0.25:.2f} {high_y:.2f} H {center + box_width * 0.25:.2f} M {center - box_width * 0.25:.2f} {low_y:.2f} H {center + box_width * 0.25:.2f}" fill="none" stroke="{color}" stroke-width="1.5"/><rect id="box-{xid(box["point_id"])}" x="{x:.2f}" y="{min(q1_y, q3_y):.2f}" width="{box_width:.2f}" height="{max(1.0, abs(q3_y - q1_y)):.2f}" fill="{color}" fill-opacity="0.28" stroke="{color}" stroke-width="1.6"/><path id="median-{xid(box["point_id"])}" d="M {x:.2f} {median_y:.2f} H {x + box_width:.2f}" stroke="{color}" stroke-width="2.2"/></g>')
                for outlier_index, outlier in enumerate(box.get("outliers", []), 1):
                    parts.append(f'<circle id="outlier-{xid(box["point_id"])}-{outlier_index}" cx="{center:.2f}" cy="{y_pos(outlier):.2f}" r="3.4" fill="#FFFFFF" stroke="{color}" stroke-width="1.3"/>')
    parts.append('</g>')
    parts.append(f'<g id="layer-data-labels-{xid(panel["id"])}">')
    parts.extend(value_labels)
    parts.append('</g>')

    parts.append(f'<g id="layer-axis-labels-{xid(panel["id"])}">')
    x_label = axis_text(panel["axes"].get("x", {}), "X" if numeric_x else "Category")
    y_label = axis_text(panel["axes"].get("y", {}), "Value")
    parts.append(f'<text id="x-axis-title-{xid(panel["id"])}" x="{(left + right) / 2:.2f}" y="{bottom + (72 if rotate_categories else 62):.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["axis_size"]}" fill="#172033">{esc(x_label)}</text>')
    parts.append(f'<text id="y-axis-title-{xid(panel["id"])}" x="{left - 72:.2f}" y="{(top + bottom) / 2:.2f}" text-anchor="middle" transform="rotate(-90 {left - 72:.2f} {(top + bottom) / 2:.2f})" font-family="{esc(font.family)}" font-size="{typo["axis_size"]}" fill="#172033">{esc(y_label)}</text>')
    parts.append('</g>')
    _render_annotations(parts, panel, categories, x_pos, top, left, right, bottom, font, typo)


def _render_heatmap(parts: list[str], panel: dict[str, Any], map_by_id: dict[str, dict[str, Any]], bounds: dict[str, float], colors: dict[str, str], font: FontManager, typo: dict[str, int], panel_info: dict[str, Any]) -> None:
    left, right, top, bottom = (bounds[key] for key in ("left", "right", "top", "bottom"))
    series = panel["series"]
    categories = []
    values = []
    for item in series:
        for point in item["rows"]:
            if point["x_raw"] not in categories:
                categories.append(point["x_raw"])
            values.append(_mapped_number(map_by_id[point["id"]]))
    if not categories or not values:
        return
    vmin, vmax = min(values), max(values)
    diverging = vmin < 0 < vmax
    if math.isclose(vmin, vmax):
        vmax = vmin + max(1.0, abs(vmin) * 0.1)
    cell_width = (right - left) / len(categories)
    cell_height = (bottom - top) / len(series)
    parts.append(f'<g id="layer-data-marks-{xid(panel["id"])}" data-panel="{xid(panel["id"])}">')
    for row_index, item in enumerate(series):
        lookup = {point["x_raw"]: point for point in item["rows"]}
        for column_index, category in enumerate(categories):
            point = lookup.get(category)
            if point is None:
                continue
            mapped = map_by_id[point["id"]]
            value = _mapped_number(mapped)
            if diverging:
                fraction = 0.5 + value / (2 * max(abs(vmin), abs(vmax)))
                color = _mix("#3B6FB6", "#FFFFFF", fraction * 2) if fraction <= 0.5 else _mix("#FFFFFF", "#C44E52", (fraction - 0.5) * 2)
            else:
                fraction = (value - vmin) / (vmax - vmin)
                color = _mix("#F4F7FB", "#286A8E", fraction)
            x, y = left + column_index * cell_width, top + row_index * cell_height
            parts.append(f'<g id="mark-{xid(point["id"])}" data-series="{xid(item["id"])}"><desc>{esc(evidence_desc(point["evidence"]))}</desc><rect id="cell-{xid(point["id"])}" x="{x:.2f}" y="{y:.2f}" width="{cell_width + 0.2:.2f}" height="{cell_height + 0.2:.2f}" fill="{color}" stroke="#FFFFFF" stroke-width="0.7"/>')
            if len(series) * len(categories) <= 150 and cell_width >= 34 and cell_height >= 22:
                text_color = "#FFFFFF" if relative_luminance(color) < 0.42 else "#172033"
                parts.append(f'<text id="value-{xid(point["id"])}" x="{x + cell_width / 2:.2f}" y="{y + cell_height / 2 + 4:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["value_size"]}" fill="{text_color}">{esc(display_value(mapped["value_text"], panel.get("value_format", "")))}</text>')
            parts.append('</g>')
    parts.append('</g>')
    parts.append(f'<g id="layer-axes-{xid(panel["id"])}">')
    for index, category in enumerate(categories):
        x = left + (index + 0.5) * cell_width
        parts.append(f'<text id="x-category-{xid(panel["id"])}-{index}" x="{x:.2f}" y="{bottom + 21:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{esc(category)}</text>')
    for index, item in enumerate(series):
        y = top + (index + 0.5) * cell_height + 4
        label = item["name"] if font.measure(item["name"], typo["tick_size"]) < left - 12 else item["name"][:24] + "…"
        parts.append(f'<text id="y-category-{xid(panel["id"])}-{index}" x="{left - 9:.2f}" y="{y:.2f}" text-anchor="end" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{esc(label)}</text>')
    parts.append('</g>')
    color_x = right + 32
    color_width = 18
    gradient_id = f"color-gradient-{xid(panel['id'])}"
    # The colorbar uses discrete editable rectangles rather than a raster image.
    parts.append(f'<g id="layer-colorbar-{xid(panel["id"])}">')
    for index in range(40):
        fraction = index / 39
        value = vmax - fraction * (vmax - vmin)
        if diverging:
            position = 0.5 + value / (2 * max(abs(vmin), abs(vmax)))
            color = _mix("#3B6FB6", "#FFFFFF", position * 2) if position <= 0.5 else _mix("#FFFFFF", "#C44E52", (position - 0.5) * 2)
        else:
            color = _mix("#F4F7FB", "#286A8E", 1 - fraction)
        parts.append(f'<rect id="{gradient_id}-{index}" x="{color_x:.2f}" y="{top + index * (bottom - top) / 40:.2f}" width="{color_width}" height="{(bottom - top) / 40 + 0.4:.2f}" fill="{color}"/>')
    for index, value in enumerate((vmax, (vmax + vmin) / 2, vmin)):
        y = top + index * (bottom - top) / 2
        parts.append(f'<text id="colorbar-label-{xid(panel["id"])}-{index}" x="{color_x + color_width + 7:.2f}" y="{y + 4:.2f}" font-family="{esc(font.family)}" font-size="{typo["tick_size"]}" fill="#34445C">{number_text(value)}</text>')
    parts.append(f'<text id="colorbar-title-{xid(panel["id"])}" x="{color_x:.2f}" y="{top - 12:.2f}" font-family="{esc(font.family)}" font-size="{typo["legend_size"]}" fill="#172033">{esc(axis_text(panel["axes"].get("y", {}), "Value"))}</text>')
    parts.append('</g>')
    x_label = axis_text(panel["axes"].get("x", {}), "Column")
    parts.append(f'<text id="x-axis-title-{xid(panel["id"])}" x="{(left + right) / 2:.2f}" y="{bottom + 58:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["axis_size"]}" fill="#172033">{esc(x_label)}</text>')
    panel_info["axis_scale"] = {"color": {"range": [vmin, vmax], "diverging": diverging, "zero_centered": diverging}, "x": categories, "y": [item["name"] for item in series]}


def _render_annotations(parts: list[str], panel: dict[str, Any], categories: list[str], x_pos: Any, top: float, left: float, right: float, bottom: float, font: FontManager, typo: dict[str, int]) -> None:
    if not panel.get("annotations"):
        return
    parts.append(f'<g id="layer-annotations-{xid(panel["id"])}">')
    significance_index = 0
    note_index = 0
    for annotation in panel["annotations"]:
        if annotation["type"] == "significance":
            try:
                positions = [x_pos(str(target)) for target in annotation["targets"]]
            except (ValueError, KeyError):
                # Series/point targets use their raw x category when available.
                positions = []
                for target in annotation["targets"]:
                    for item in panel["series"]:
                        if target in (item["id"], item["name"]):
                            positions.extend(x_pos(point["x_raw"]) for point in item["rows"])
                        for point in item["rows"]:
                            if target == point["id"]:
                                positions.append(x_pos(point["x_raw"]))
            if positions:
                x1, x2 = min(positions), max(positions)
                y = top - 22 - (annotation_count := significance_index) * 48
                significance_index += 1
                parts.append(f'<g id="annotation-{xid(annotation["id"])}"><desc>{esc(evidence_desc(annotation["evidence"]))}</desc><path id="significance-bracket-{xid(annotation["id"])}" d="M {x1:.2f} {y + 10:.2f} V {y:.2f} H {x2:.2f} V {y + 10:.2f}" fill="none" stroke="#4B4557" stroke-width="1.1"/><text id="annotation-text-{xid(annotation["id"])}" x="{(x1 + x2) / 2:.2f}" y="{y - 5:.2f}" text-anchor="middle" font-family="{esc(font.family)}" font-size="{typo["annotation_size"]}" fill="#302A3B">{esc(annotation["text"])}</text></g>')
        else:
            x = left + (float(annotation.get("x", 0.02)) * (right - left) if 0 <= float(annotation.get("x", 0.02)) <= 1 else float(annotation.get("x", 0)))
            y = top + float(annotation.get("y", 0.05)) * (bottom - top) + note_index * 28
            note_index += 1
            parts.append(f'<g id="annotation-{xid(annotation["id"])}"><desc>{esc(evidence_desc(annotation["evidence"]))}</desc><rect id="annotation-bg-{xid(annotation["id"])}" x="{x - 6:.2f}" y="{y - 18:.2f}" width="{font.measure(annotation["text"], typo["annotation_size"]) + 12:.2f}" height="25" rx="3" fill="#FFFFFF" fill-opacity="0.94" stroke="#D5DCE5"/><text id="annotation-text-{xid(annotation["id"])}" x="{x:.2f}" y="{y:.2f}" font-family="{esc(font.family)}" font-size="{typo["annotation_size"]}" fill="#302A3B">{esc(annotation["text"])}</text></g>')
    parts.append('</g>')


def _render_legend(parts: list[str], panel: dict[str, Any], bounds: dict[str, float], right: float, colors: dict[str, str], font: FontManager, typo: dict[str, int], legend_width: int) -> None:
    series = panel["series"]
    parts.append(f'<g id="layer-legend-{xid(panel["id"])}">')
    if panel["chart_type"] == "heatmap":
        parts.append('</g>')
        return
    x = right + 24
    y = bounds["top"] + 18
    for item in series:
        color = colors[item["id"]]
        lines = font.wrap(item["name"], max(70, legend_width - 55), typo["legend_size"])
        error_labels = sorted({point["error_label"] for point in item["rows"] if point.get("error_label") and point.get("err") is not None})
        if error_labels:
            lines.extend(font.wrap("Error: " + ", ".join(error_labels), max(70, legend_width - 55), typo["legend_size"] - 1))
        n_values = [str(point["n"]) for point in item["rows"] if point.get("n") is not None]
        if item.get("chart_type") == "box" and item.get("boxes"):
            n_values = [str(box["n"]) for box in item["boxes"] if box.get("n") is not None]
        if panel.get("show_sample_size") and n_values:
            if len(set(n_values)) == 1:
                n_text = f"n={n_values[0]}"
            else:
                ordered_n = sorted(n_values, key=lambda value: float(value) if re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", value) else float("inf"))
                n_text = f"n varies ({ordered_n[0]}–{ordered_n[-1]})"
            lines.append(n_text)
        if item["chart_type"] in ("line", "scatter"):
            parts.append(f'<path id="legend-line-{xid(item["id"])}" d="M {x:.2f} {y - 4:.2f} H {x + 20:.2f}" stroke="{color}" stroke-width="2.3"/><circle id="legend-point-{xid(item["id"])}" cx="{x + 10:.2f}" cy="{y - 4:.2f}" r="4" fill="{color}"/>')
        else:
            parts.append(f'<rect id="legend-swatch-{xid(item["id"])}" x="{x:.2f}" y="{y - 15:.2f}" width="19" height="18" rx="2" fill="{color}" fill-opacity="0.75"/>')
        spans = "".join(f'<tspan x="{x + 28:.2f}" y="{y + line_index * (typo["legend_size"] + 3):.2f}">{esc(line)}</tspan>' for line_index, line in enumerate(lines))
        parts.append(f'<g id="legend-series-{xid(item["id"])}"><desc>{esc(evidence_desc(item.get("evidence", {})))}</desc><text id="legend-label-{xid(item["id"])}" font-family="{esc(font.family)}" font-size="{typo["legend_size"]}" fill="#172033">{spans}</text></g>')
        y += max(42, len(lines) * (typo["legend_size"] + 3) + 15)
    parts.append('</g>')
