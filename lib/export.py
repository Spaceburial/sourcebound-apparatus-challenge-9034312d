#!/usr/bin/env python3
"""Environment probe and real SVG→PDF/PNG export with recorded fallbacks."""
from __future__ import annotations

import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


def probe_environment() -> dict[str, Any]:
    packages = {}
    for name in ("PIL", "cairosvg", "fitz", "pypdf", "fontTools", "yaml", "lxml"):
        packages[name] = bool(importlib.util.find_spec(name))
    commands = {}
    for name in ("pdftotext", "pdftoppm", "pdfinfo", "pdffonts", "rsvg-convert", "convert", "libreoffice", "soffice", "fc-list", "tesseract"):
        commands[name] = shutil.which(name)
    fonts = []
    if commands.get("fc-list"):
        try:
            result = subprocess.run([commands["fc-list"], ":lang=zh", "family", "file"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12, check=False)
            if result.returncode == 0:
                fonts = result.stdout.decode("utf-8", errors="replace").splitlines()[:40]
        except Exception:
            pass
    return {"python": sys.version.split()[0], "platform": platform.platform(), "packages": packages, "commands": commands, "cjk_fonts": fonts}


def _record(records: list[dict[str, Any]], name: str, started: float, ok: bool, detail: str = "") -> None:
    records.append({"step": name, "result": "pass" if ok else "fail", "seconds": round(time.monotonic() - started, 3), "detail": detail[:1600]})


def _run(command: list[str], timeout: int = 55) -> tuple[bool, str]:
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
    detail = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
    return result.returncode == 0, detail


def _svg_dimensions(svg_path: Path) -> tuple[float, float]:
    root = ET.parse(svg_path).getroot()
    view_box = root.attrib.get("viewBox", "").replace(",", " ").split()
    if len(view_box) == 4:
        return float(view_box[2]), float(view_box[3])
    return float(re.sub(r"[^0-9.]", "", root.attrib.get("width", "1600")) or 1600), float(re.sub(r"[^0-9.]", "", root.attrib.get("height", "1000")) or 1000)


def _pdf_info(pdf_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"path": str(pdf_path), "bytes": pdf_path.stat().st_size if pdf_path.is_file() else 0}
    if not pdf_path.is_file() or not pdf_path.read_bytes()[:5] == b"%PDF-":
        info["valid"] = False
        return info
    info["valid"] = True
    executable = shutil.which("pdfinfo")
    if executable:
        try:
            ok, detail = _run([executable, str(pdf_path)], timeout=20)
            if ok:
                match = re.search(r"^Pages:\s+(\d+)", detail, flags=re.MULTILINE)
                if match:
                    info["pages"] = int(match.group(1))
        except Exception as exc:
            info["page_check_error"] = f"{type(exc).__name__}: {exc}"
    if "pages" not in info and importlib.util.find_spec("pypdf"):
        try:
            from pypdf import PdfReader
            info["pages"] = len(PdfReader(str(pdf_path)).pages)
        except Exception as exc:
            info["page_check_error"] = f"{type(exc).__name__}: {exc}"
    return info


def _font_info(pdf_path: Path) -> dict[str, Any]:
    executable = shutil.which("pdffonts")
    if not executable or not pdf_path.is_file():
        return {"status": "not_checked", "detail": "pdffonts or PDF unavailable"}
    try:
        ok, detail = _run([executable, str(pdf_path)], timeout=20)
        if not ok:
            return {"status": "fail", "detail": detail}
        rows = detail.splitlines()[2:]
        fonts = [line for line in rows if line.strip()]
        embedded_flags = []
        for line in fonts:
            match = re.search(r"\s(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", line)
            if match:
                embedded_flags.append(match.group(1) == "yes")
        return {
            "status": "pass" if fonts and embedded_flags and all(embedded_flags) else ("fail" if fonts else "not_checked"),
            "font_count": len(fonts), "all_embedded": bool(fonts and embedded_flags and all(embedded_flags)),
            "fonts": fonts, "detail": "all listed fonts embedded" if fonts and embedded_flags and all(embedded_flags) else "font embedding not certified",
        }
    except Exception as exc:
        return {"status": "fail", "detail": f"{type(exc).__name__}: {exc}"}


def _png_info(png_path: Path) -> dict[str, Any]:
    if not png_path.is_file():
        return {"status": "fail", "detail": "PNG not produced"}
    info = {"path": str(png_path), "bytes": png_path.stat().st_size}
    if info["bytes"] < 1024:
        info.update({"status": "fail", "detail": "PNG smaller than 1 KB"})
        return info
    try:
        from PIL import Image, ImageChops, ImageStat
        with Image.open(png_path) as image:
            image.load()
            rgb = image.convert("RGB")
            white = Image.new("RGB", rgb.size, "white")
            difference = ImageChops.difference(rgb, white)
            bbox = difference.getbbox()
            stat = ImageStat.Stat(rgb)
            info.update({
                "width": rgb.width, "height": rgb.height, "mode": image.mode,
                "nonwhite_bbox": list(bbox) if bbox else None,
                "channel_stddev": [round(value, 3) for value in stat.stddev],
            })
            nonblank = bbox is not None and max(rgb.size) > 20 and max(stat.stddev) > 1.0
            info["status"] = "pass" if nonblank else "fail"
            info["detail"] = "decoded, non-blank preview" if nonblank else "preview appears blank or uniform"
    except Exception as exc:
        info.update({"status": "fail", "detail": f"PNG decode failed: {type(exc).__name__}: {exc}"})
    return info


def _pdf_to_png(pdf_path: Path, png_path: Path, dpi: int, records: list[dict[str, Any]]) -> bool:
    executable = shutil.which("pdftoppm")
    if not executable:
        return False
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="figure-png-", dir=str(png_path.parent)) as temporary:
            prefix = Path(temporary) / "preview"
            ok, detail = _run([executable, "-f", "1", "-singlefile", "-r", str(dpi), "-png", str(pdf_path), str(prefix)], timeout=60)
            generated = prefix.with_suffix(".png")
            if ok and generated.is_file():
                os.replace(generated, png_path)
                _record(records, "pdftoppm PNG preview", started, True, f"{dpi} dpi")
                return True
            _record(records, "pdftoppm PNG preview", started, False, detail)
    except Exception as exc:
        _record(records, "pdftoppm PNG preview", started, False, f"{type(exc).__name__}: {exc}")
    return False


def export_figure(svg_path: str | Path, out_dir: str | Path, stem: str = "figure", dpi: int = 160) -> dict[str, Any]:
    svg = Path(svg_path)
    out = Path(out_dir)
    pdf, png = out / f"{stem}.pdf", out / f"{stem}.png"
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    width, height = _svg_dimensions(svg)
    scale = max(1.0, dpi / 96.0)
    pdf_done = False
    png_done = False
    if importlib.util.find_spec("cairosvg"):
        started = time.monotonic()
        try:
            import cairosvg
            cairosvg.svg2pdf(url=str(svg), write_to=str(pdf))
            pdf_done = pdf.is_file() and pdf.stat().st_size > 500
            _record(records, "cairosvg PDF", started, pdf_done)
        except Exception as exc:
            _record(records, "cairosvg PDF", started, False, f"{type(exc).__name__}: {exc}")
        started = time.monotonic()
        try:
            cairosvg.svg2png(url=str(svg), write_to=str(png), output_width=round(width * scale), output_height=round(height * scale))
            png_done = png.is_file()
            _record(records, "cairosvg PNG", started, png_done)
        except Exception as exc:
            _record(records, "cairosvg PNG", started, False, f"{type(exc).__name__}: {exc}")
    executable = shutil.which("rsvg-convert")
    if executable and not pdf_done:
        started = time.monotonic()
        try:
            ok, detail = _run([executable, "-f", "pdf", "-o", str(pdf), str(svg)], timeout=60)
            pdf_done = ok and pdf.is_file()
            _record(records, "rsvg-convert PDF", started, pdf_done, detail)
        except Exception as exc:
            _record(records, "rsvg-convert PDF", started, False, f"{type(exc).__name__}: {exc}")
    if executable and not png_done:
        started = time.monotonic()
        try:
            ok, detail = _run([executable, "-f", "png", "-z", str(scale), "-o", str(png), str(svg)], timeout=60)
            png_done = ok and png.is_file()
            _record(records, "rsvg-convert PNG", started, png_done, detail)
        except Exception as exc:
            _record(records, "rsvg-convert PNG", started, False, f"{type(exc).__name__}: {exc}")
    office = shutil.which("libreoffice") or shutil.which("soffice")
    if office and not pdf_done:
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="figure-office-", dir=str(out)) as temporary:
                profile = Path(temporary) / "profile"
                converted_dir = Path(temporary) / "converted"
                converted_dir.mkdir()
                ok, detail = _run([office, "--headless", f"-env:UserInstallation={profile.as_uri()}", "--convert-to", "pdf", "--outdir", str(converted_dir), str(svg)], timeout=70)
                generated = converted_dir / f"{svg.stem}.pdf"
                if ok and generated.is_file():
                    os.replace(generated, pdf)
                    pdf_done = True
                _record(records, "LibreOffice PDF", started, pdf_done, detail)
        except Exception as exc:
            _record(records, "LibreOffice PDF", started, False, f"{type(exc).__name__}: {exc}")
    converter = shutil.which("convert")
    if converter and not pdf_done:
        started = time.monotonic()
        try:
            ok, detail = _run([converter, "-background", "white", str(svg), str(pdf)], timeout=60)
            pdf_done = ok and pdf.is_file() and pdf.read_bytes()[:5] == b"%PDF-"
            _record(records, "ImageMagick PDF", started, pdf_done, detail)
        except Exception as exc:
            _record(records, "ImageMagick PDF", started, False, f"{type(exc).__name__}: {exc}")
    if pdf_done and not png_done:
        png_done = _pdf_to_png(pdf, png, dpi, records)
    if converter and not png_done:
        started = time.monotonic()
        try:
            ok, detail = _run([converter, "-background", "white", "-density", str(dpi), str(svg), "-flatten", str(png)], timeout=60)
            png_done = ok and png.is_file()
            _record(records, "ImageMagick PNG", started, png_done, detail)
        except Exception as exc:
            _record(records, "ImageMagick PNG", started, False, f"{type(exc).__name__}: {exc}")
    if not pdf_done:
        errors.append("PDF export unavailable; editable SVG retained")
    if not png_done:
        errors.append("PNG preview unavailable; no placeholder was generated")
    pdf_check = _pdf_info(pdf) if pdf_done else {"status": "fail", "valid": False}
    font_check = _font_info(pdf) if pdf_done else {"status": "not_checked", "detail": "PDF unavailable"}
    preview_check = _png_info(png) if png_done else {"status": "fail", "detail": "PNG unavailable"}
    return {
        "svg": str(svg), "pdf": str(pdf) if pdf_done else None, "png": str(png) if png_done else None,
        "records": records, "errors": errors, "pdf_check": pdf_check, "font_check": font_check,
        "preview_check": preview_check, "requested_dpi": dpi,
    }
