"""Font discovery, CJK fallback, and real font-metric text measurement."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


class FontManager:
    def __init__(self, requested: str | None = None, needs_cjk: bool = False):
        self.requested = requested or "DejaVu Sans"
        self.substitutions: list[dict[str, str]] = []
        self.warnings: list[str] = []
        self.family, self.path = self._choose(self.requested, needs_cjk)
        self._pil_fonts: dict[tuple[int, str], Any] = {}

    @staticmethod
    def _fc_list(query: str | None = None) -> list[tuple[str, str]]:
        command = shutil.which("fc-list")
        if not command:
            return []
        args = [command]
        if query:
            args.append(query)
        args.extend(["-f", "%{file}\t%{family}\t%{style}\n"])
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=20, check=False)
        except (OSError, subprocess.SubprocessError):
            return []
        rows = []
        for line in proc.stdout.splitlines():
            fields = line.split("\t")
            if len(fields) >= 2 and Path(fields[0]).is_file():
                rows.append((fields[0], fields[1].split(",")[0]))
        return rows

    @staticmethod
    def _fc_match(family: str) -> tuple[str, str] | None:
        command = shutil.which("fc-match")
        if not command:
            return None
        try:
            proc = subprocess.run([command, "-f", "%{file}\t%{family}\n", family], capture_output=True, text=True, timeout=10, check=False)
            fields = proc.stdout.splitlines()[0].split("\t") if proc.stdout.strip() else []
            if len(fields) >= 2 and Path(fields[0]).is_file():
                return fields[1].split(",")[0], fields[0]
        except (OSError, subprocess.SubprocessError, IndexError):
            pass
        return None

    def _choose(self, requested: str, needs_cjk: bool) -> tuple[str, str]:
        all_fonts = self._fc_list()
        requested_hit = next(((path, family) for path, family in all_fonts if requested.casefold() in family.casefold()), None)
        if requested_hit and (not needs_cjk or any(self.requested.casefold() in family.casefold() for _, family in self._fc_list(":lang=zh"))):
            return requested_hit[1], requested_hit[0]
        if requested_hit and not needs_cjk:
            return requested_hit[1], requested_hit[0]
        candidates = self._fc_list(":lang=zh") if needs_cjk else []
        if candidates:
            selected = candidates[0]
            self.substitutions.append({"requested": requested, "selected": selected[1], "reason": "requested family unavailable or lacks required CJK coverage"})
            return selected[1], selected[0]
        match = self._fc_match("DejaVu Sans")
        if match:
            if match[0].casefold() != requested.casefold():
                self.substitutions.append({"requested": requested, "selected": match[0], "reason": "metric-compatible fallback selected by fontconfig"})
            if needs_cjk:
                self.warnings.append("No fontconfig CJK font was found; native-agent review must check for missing glyphs.")
            return match
        for path in (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/dejavu/DejaVuSans.ttf")):
            if path.is_file():
                self.substitutions.append({"requested": requested, "selected": "DejaVu Sans", "reason": "fontconfig unavailable; known font path fallback"})
                return "DejaVu Sans", str(path)
        self.warnings.append("No usable font file discovered; SVG retains editable text with a generic sans-serif family.")
        return "sans-serif", ""

    def _font(self, size: int, variant: str = "normal") -> Any:
        key = (int(size), variant)
        if key in self._pil_fonts:
            return self._pil_fonts[key]
        try:
            from PIL import ImageFont  # type: ignore
            if self.path:
                font = ImageFont.truetype(self.path, int(size))
            else:
                font = ImageFont.load_default()
        except Exception:
            font = None
        self._pil_fonts[key] = font
        return font

    def measure(self, text: str, size: int = 22) -> float:
        font = self._font(size)
        if font is not None:
            try:
                return float(font.getlength(str(text)))
            except (AttributeError, TypeError):
                pass
        return sum(1.0 if ord(char) > 0x2E7F else 0.56 for char in str(text)) * size

    def wrap(self, text: str, max_width: float, size: int = 22) -> list[str]:
        text = str(text).strip()
        if not text:
            return [""]
        if self.measure(text, size) <= max_width:
            return [text]
        if re.search(r"\s", text):
            tokens = re.findall(r"\S+\s*", text)
        else:
            tokens = list(text)
        lines: list[str] = []
        current = ""
        for token in tokens:
            candidate = current + token
            if current and self.measure(candidate.strip(), size) > max_width:
                lines.append(current.strip())
                current = token.lstrip()
            else:
                current = candidate
        if current.strip():
            lines.append(current.strip())
        # Character-level repair for an unbroken token wider than the allowed box.
        repaired: list[str] = []
        for line in lines:
            if self.measure(line, size) <= max_width:
                repaired.append(line)
                continue
            chunk = ""
            for char in line:
                if chunk and self.measure(chunk + char, size) > max_width:
                    repaired.append(chunk)
                    chunk = char
                else:
                    chunk += char
            if chunk:
                repaired.append(chunk)
        return repaired or [text]

    def report(self) -> dict[str, Any]:
        return {"requested": self.requested, "selected_family": self.family, "font_file": self.path or None, "substitutions": self.substitutions, "warnings": self.warnings, "measurement": "PIL real font metrics" if self.path and self._pil_fonts else "font metrics available on demand"}


def needs_cjk(graph: dict[str, Any], task: str = "") -> bool:
    values = [graph.get("title", ""), task]
    values.extend(node.get("label", "") for node in graph.get("nodes", []))
    values.extend(edge.get("label", "") for edge in graph.get("edges", []))
    values.extend(series.get("name", "") for series in graph.get("series", []))
    values.extend(point.get("x", "") for series in graph.get("series", []) for point in series.get("rows", []))
    values.extend(zone.get("label", "") if isinstance(zone, dict) else zone for zone in graph.get("zones", []))
    values.extend(annotation.get("text", "") for annotation in graph.get("annotations", []))
    values.extend(part.get("label", "") for part in graph.get("parts", []))
    values.extend(part.get("type", "") for part in graph.get("parts", []))
    values.extend(interface.get("label", "") for part in graph.get("parts", []) for interface in part.get("interfaces", []))
    values.extend(pipe.get("medium", "") for pipe in graph.get("pipes", []))
    values.extend(step.get("text", "") for step in graph.get("steps", []))
    for stage in graph.get("stages", []):
        values.append(stage.get("label", ""))
        for field in ("objective", "methods", "outputs", "milestone"):
            value = stage.get(field, "")
            values.extend(value if isinstance(value, list) else [value])
    for axis in graph.get("axes", {}).values():
        if isinstance(axis, dict):
            values.extend((axis.get("label", ""), axis.get("unit", "")))
    values.extend(operation.get("value", "") for operation in graph.get("operations", []) if isinstance(operation, dict))
    return any(re.search(r"[\u3400-\u9fff]", str(value)) for value in values)
