#!/usr/bin/env python3
"""Font discovery and real font metrics for SVG layout."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

try:
    from PIL import ImageFont
except Exception:  # pragma: no cover - runtime fallback
    ImageFont = None


def discover_font(language: str = "zh-CN", requested: str | None = None) -> dict[str, Any]:
    notes = []
    candidates = []
    if requested:
        requested_path = Path(requested)
        if requested_path.is_file():
            candidates.append(requested_path)
        else:
            notes.append(f"requested font not found: {requested}; metric-compatible fallback selected")
    zh = language.lower().startswith("zh")
    known = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ] if zh else [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    candidates.extend(Path(item) for item in known)
    executable = shutil.which("fc-list")
    if executable:
        command = [executable, ":lang=zh", "file"] if zh else [executable, "file"]
        try:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12, check=False)
            if result.returncode == 0:
                for line in result.stdout.decode("utf-8", errors="replace").splitlines():
                    file_part = line.split(":", 1)[0].strip()
                    if file_part:
                        candidates.append(Path(file_part))
        except Exception as exc:
            notes.append(f"fc-list failed: {type(exc).__name__}: {exc}")
    for candidate in candidates:
        if candidate.is_file():
            family = "Noto Sans CJK SC" if "NotoSansCJK" in candidate.name else ("DejaVu Sans" if "DejaVu" in candidate.name else candidate.stem)
            if zh and not any(token in candidate.name for token in ("CJK", "Droid", "wqy", "Sung", "Song", "Hei")):
                notes.append(f"no dedicated CJK font found; using {candidate.name}; CJK glyph coverage must be checked")
            return {"path": str(candidate), "family": family, "status": "substituted" if notes else "ok", "notes": notes}
    notes.append("no usable font file found; SVG uses generic sans-serif and widths are estimated")
    return {"path": None, "family": "sans-serif", "status": "missing", "notes": notes}


class FontMetrics:
    def __init__(self, font: dict[str, Any], size: int = 24):
        self.font = font
        self.size = size
        self._cache: dict[int, Any] = {}
        self.pil_available = ImageFont is not None and bool(font.get("path"))

    def _font(self, size: int) -> Any:
        if size not in self._cache:
            try:
                self._cache[size] = ImageFont.truetype(font=self.font["path"], size=size)
            except Exception:
                self._cache[size] = ImageFont.load_default() if ImageFont else None
        return self._cache[size]

    def width(self, text: str, size: int | None = None) -> float:
        actual_size = int(size or self.size)
        if self.pil_available:
            font = self._font(actual_size)
            try:
                return float(font.getlength(text))
            except Exception:
                pass
        return sum(actual_size * (1.0 if ord(char) > 0x2E7F else 0.56) for char in text)

    def wrap(self, text: str, max_width: float, size: int | None = None, max_lines: int = 4) -> tuple[list[str], bool]:
        actual_size = int(size or self.size)
        paragraphs = str(text).splitlines() or [""]
        lines: list[str] = []
        for paragraph in paragraphs:
            if not paragraph:
                lines.append("")
                continue
            tokens = re.findall(r"[A-Za-z0-9_./+%−–—-]+|\s+|.", paragraph, flags=re.UNICODE)
            current = ""
            for token in tokens:
                if token.isspace() and not current:
                    continue
                candidate = current + token
                if current and self.width(candidate, actual_size) > max_width:
                    lines.append(current.rstrip())
                    current = token.lstrip()
                else:
                    current = candidate
            if current or not lines:
                lines.append(current.rstrip())
        truncated = len(lines) > max_lines
        if truncated:
            lines = lines[:max_lines]
            last = lines[-1]
            while last and self.width(last + "…", actual_size) > max_width:
                last = last[:-1]
            lines[-1] = last + "…"
        return lines, truncated

    def line_height(self, size: int | None = None) -> float:
        return (size or self.size) * 1.28
