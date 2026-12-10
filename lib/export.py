"""SVG/PDF export and source-specified raster/EPS/TIFF adaptation with honest checks."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path
from typing import Any


def _run(command: list[str], timeout: int = 120) -> tuple[bool, str]:
    try:
        proc = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
        detail = (proc.stderr or proc.stdout).decode("utf-8", errors="replace").strip()
        return proc.returncode == 0, detail[:1000]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _ensure_png_dpi(png: Path, png_dpi: int) -> tuple[bool, str]:
    try:
        from PIL import Image  # type: ignore
        with Image.open(png) as image:
            old_dpi = image.info.get("dpi")
            if old_dpi and len(old_dpi) == 2 and all(abs(float(value) - png_dpi) < 0.1 for value in old_dpi):
                return True, f"PNG metadata already records {png_dpi} dpi"
            pixels = image.copy()
            pixels.save(png, dpi=(png_dpi, png_dpi))
        return True, f"PNG resolution metadata normalized from {old_dpi!r} to {png_dpi} dpi without changing pixels"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def export_figure(svg_path: str | Path, out: str | Path, requirements: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    req = requirements or {}
    svg = Path(svg_path).resolve()
    output = Path(out).resolve()
    pdf, png = output / "figure.pdf", output / "figure.png"
    eps, tiff = output / "figure.eps", output / "figure.tiff"
    for stale in (pdf, png, eps, tiff, output / "figure.tif", output / ".figure-color.pdf"):
        if stale.is_file():
            stale.unlink()
    png_dpi = int(req.get("png_dpi", 200))
    required_formats = {str(value).casefold() for value in req.get("formats", ["svg", "pdf", "png"])}
    color_space = str(req.get("color_space", "rgb")).casefold()
    checks: list[dict[str, Any]] = []
    pdf_method = None

    if importlib.util.find_spec("cairosvg"):
        try:
            import cairosvg  # type: ignore
            cairosvg.svg2pdf(url=str(svg), write_to=str(pdf), dpi=96)
            ok = pdf.is_file() and pdf.stat().st_size > 500
            detail = "CairoSVG PDF export completed" if ok else "CairoSVG returned without a valid PDF"
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        checks.append({"check": "export PDF via cairosvg", "result": "pass" if ok else "fail", "detail": detail})
        if ok:
            pdf_method = "cairosvg"
    else:
        checks.append({"check": "export PDF via cairosvg", "result": "unavailable", "detail": "Python module cairosvg not installed"})

    if not pdf_method and shutil.which("rsvg-convert"):
        ok, detail = _run(["rsvg-convert", "-f", "pdf", "-o", str(pdf), str(svg)])
        ok = ok and pdf.is_file() and pdf.stat().st_size > 500
        checks.append({"check": "export PDF via rsvg-convert", "result": "pass" if ok else "fail", "detail": detail})
        if ok:
            pdf_method = "rsvg-convert"
    else:
        checks.append({"check": "export PDF via rsvg-convert", "result": "unavailable", "detail": "command not found or earlier export succeeded"})

    if not pdf_method:
        office = shutil.which("libreoffice") or shutil.which("soffice")
        if office:
            ok, detail = _run([office, "--headless", "--convert-to", "pdf", "--outdir", str(output), str(svg)], 150)
            ok = ok and pdf.is_file() and pdf.stat().st_size > 500
            checks.append({"check": "export PDF via libreoffice", "result": "pass" if ok else "fail", "detail": detail})
            if ok:
                pdf_method = "libreoffice"
        else:
            checks.append({"check": "export PDF via libreoffice", "result": "unavailable", "detail": "libreoffice/soffice not installed"})

    if not pdf_method and importlib.util.find_spec("fitz"):
        try:
            import fitz  # type: ignore
            document = fitz.open(str(svg))
            converted = document.convert_to_pdf()
            pdf.write_bytes(converted)
            document.close()
            ok = pdf.is_file() and pdf.stat().st_size > 500
            detail = "PyMuPDF SVG to PDF conversion completed"
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        checks.append({"check": "export PDF via pymupdf", "result": "pass" if ok else "fail", "detail": detail})
        if ok:
            pdf_method = "pymupdf"
    elif not pdf_method:
        checks.append({"check": "export PDF via pymupdf", "result": "unavailable", "detail": "Python module fitz not installed"})

    actual_pdf_color = "rgb"
    if color_space in ("cmyk", "grayscale") and pdf.is_file():
        ghostscript = shutil.which("gs")
        converted_pdf = output / ".figure-color.pdf"
        if ghostscript:
            process_model = "DeviceCMYK" if color_space == "cmyk" else "DeviceGray"
            strategy = "CMYK" if color_space == "cmyk" else "Gray"
            ok, detail = _run([ghostscript, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.6", f"-dProcessColorModel=/{process_model}", f"-sColorConversionStrategy={strategy}", "-dOverrideICC", f"-sOutputFile={converted_pdf}", str(pdf)], 150)
            ok = ok and converted_pdf.is_file() and converted_pdf.stat().st_size > 500
            if ok:
                converted_pdf.replace(pdf)
                actual_pdf_color = color_space
        else:
            ok, detail = False, "gs command not installed"
        checks.append({"check": "required PDF color conversion", "result": "pass" if ok else "fail", "target": color_space, "actual": actual_pdf_color, "method": "ghostscript" if ok else None, "detail": detail})

    png_method = None
    if pdf.is_file() and shutil.which("pdftoppm"):
        stem = output / "figure"
        ok, detail = _run(["pdftoppm", "-f", "1", "-l", "1", "-singlefile", "-r", str(png_dpi), "-png", str(pdf), str(stem)], 150)
        ok = ok and png.is_file() and png.stat().st_size > 1024
        checks.append({"check": "render PNG via pdftoppm", "result": "pass" if ok else "fail", "detail": detail, "dpi": png_dpi})
        if ok:
            png_method = f"pdftoppm@{png_dpi}dpi"
    else:
        checks.append({"check": "render PNG via pdftoppm", "result": "unavailable", "detail": "pdftoppm not installed or PDF unavailable"})

    if not png_method and pdf.is_file() and importlib.util.find_spec("fitz"):
        try:
            import fitz  # type: ignore
            document = fitz.open(str(pdf))
            page = document[0]
            pixmap = page.get_pixmap(matrix=fitz.Matrix(png_dpi / 72, png_dpi / 72), alpha=False)
            pixmap.save(str(png))
            document.close()
            ok = png.is_file() and png.stat().st_size > 1024
            detail = f"PyMuPDF rendered first PDF page at {png_dpi} dpi"
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        checks.append({"check": "render PNG via pymupdf", "result": "pass" if ok else "fail", "detail": detail, "dpi": png_dpi})
        if ok:
            png_method = f"pymupdf@{png_dpi}dpi"
    elif not png_method:
        checks.append({"check": "render PNG via pymupdf", "result": "unavailable", "detail": "fitz not installed or PDF unavailable"})

    if not png_method and importlib.util.find_spec("cairosvg"):
        try:
            import cairosvg  # type: ignore
            cairosvg.svg2png(url=str(svg), write_to=str(png), dpi=png_dpi)
            ok = png.is_file() and png.stat().st_size > 1024
            detail = f"CairoSVG direct PNG fallback at {png_dpi} dpi"
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        checks.append({"check": "render PNG directly via cairosvg", "result": "pass" if ok else "fail", "detail": detail, "dpi": png_dpi})
        if ok:
            png_method = f"cairosvg-direct@{png_dpi}dpi"

    if png.is_file():
        dpi_ok, dpi_detail = _ensure_png_dpi(png, png_dpi)
        checks.append({"check": "PNG resolution metadata normalized or preserved", "result": "pass" if dpi_ok else "fail", "dpi": png_dpi, "detail": dpi_detail})

    if color_space == "grayscale" and png.is_file():
        try:
            from PIL import Image  # type: ignore
            with Image.open(png) as image:
                gray = image.convert("L")
                gray.save(png, dpi=(png_dpi, png_dpi))
            checks.append({"check": "required PNG grayscale conversion", "result": "pass", "actual": "L", "dpi": png_dpi})
        except Exception as exc:
            checks.append({"check": "required PNG grayscale conversion", "result": "fail", "detail": f"{type(exc).__name__}: {exc}"})

    if "eps" in required_formats:
        if pdf.is_file() and shutil.which("gs"):
            eps_args = [shutil.which("gs") or "gs", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=eps2write", "-dEPSCrop"]
            if color_space == "cmyk":
                eps_args.extend(["-dProcessColorModel=/DeviceCMYK", "-sColorConversionStrategy=CMYK", "-dOverrideICC"])
            elif color_space == "grayscale":
                eps_args.extend(["-dProcessColorModel=/DeviceGray", "-sColorConversionStrategy=Gray", "-dOverrideICC"])
            eps_args.extend(["-sOutputFile=" + str(eps), str(pdf)])
            ok, detail = _run(eps_args, 180)
            header = eps.read_bytes()[:512] if eps.is_file() else b""
            ok = ok and eps.stat().st_size > 500 and b"EPSF-" in header
            checks.append({"check": "required EPS export", "result": "pass" if ok else "fail", "method": "ghostscript-eps2write" if ok else None, "epsf_header": b"EPSF-" in header, "detail": detail})
        else:
            checks.append({"check": "required EPS export", "result": "fail", "detail": "Ghostscript or source PDF unavailable"})

    if "tiff" in required_formats or "tif" in required_formats:
        try:
            from PIL import Image  # type: ignore
            if not png.is_file():
                raise RuntimeError("TIFF requires a successfully rendered PNG preview")
            with Image.open(png) as image:
                target_mode = "CMYK" if color_space == "cmyk" else "L" if color_space == "grayscale" else "RGB"
                converted_image = image.convert(target_mode)
                converted_image.save(tiff, compression="tiff_lzw", dpi=(png_dpi, png_dpi))
            checks.append({"check": "required TIFF export", "result": "pass", "method": "PIL-LZW", "mode": target_mode, "dpi": png_dpi, "bytes": tiff.stat().st_size})
        except Exception as exc:
            checks.append({"check": "required TIFF export", "result": "fail", "detail": f"{type(exc).__name__}: {exc}"})

    artifact = {
        "editable_source": svg.name if svg.is_file() else None,
        "exports": [name for name, path in (("figure.pdf", pdf), ("figure.png", png), ("figure.eps", eps), ("figure.tiff", tiff)) if path.is_file()],
        "preview": png.name if png.is_file() else pdf.name if pdf.is_file() else None,
        "pdf_method": pdf_method,
        "png_method": png_method,
        "png_dpi": png_dpi if png_method else None,
        "pdf_color_space": actual_pdf_color,
        "export_requirements": req,
    }
    return artifact, checks
