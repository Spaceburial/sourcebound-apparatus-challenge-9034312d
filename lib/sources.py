#!/usr/bin/env python3
"""Material inventory and source-text extraction with page-level provenance."""
from __future__ import annotations

import hashlib
import importlib.util
import csv
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .caseio import write_json

TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".svg", ".yaml", ".yml"}
DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".pptx"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
SKIP_NAMES = {"case.json", "figure.ir.json", "diagram.ir.json", "graph.json", "contract_values.json", "result.json"}


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _case_path_values(value: Any, key: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for child_key, child in value.items():
            found.extend(_case_path_values(child, child_key.lower()))
    elif isinstance(value, list):
        for child in value:
            found.extend(_case_path_values(child, key))
    elif isinstance(value, str) and any(token in key for token in ("path", "file", "material", "resource", "source", "artifact")):
        if len(value) < 4096 and not value.startswith(("http://", "https://", "data:")):
            found.append(value)
    return found


def discover_materials(case: dict[str, Any], case_path: str | Path, excluded_roots: list[str | Path] | None = None) -> tuple[list[Path], list[str]]:
    source = Path(case_path)
    base = source.parent
    excluded = [Path(item).resolve() for item in (excluded_roots or [])]
    notes: list[str] = []
    candidates: list[Path] = []
    for raw in _case_path_values(case):
        path = Path(raw)
        if not path.is_absolute():
            path = base / path
        if path.is_file():
            candidates.append(path)
        elif path.is_dir():
            candidates.extend(item for item in path.rglob("*") if item.is_file())
    if base.is_dir():
        candidates.extend(item for item in base.rglob("*") if item.is_file())
    allowed = TEXT_EXTENSIONS | DOCUMENT_EXTENSIONS | IMAGE_EXTENSIONS
    unique: dict[str, Path] = {}
    for path in candidates:
        try:
            if path.is_symlink() or not path.is_file():
                continue
            resolved = path.resolve()
            if any(resolved == root or root in resolved.parents for root in excluded):
                continue
            if resolved.name in SKIP_NAMES or resolved.name.endswith(".ir.json"):
                continue
            if resolved.suffix.lower() not in allowed:
                continue
            if resolved == source.resolve():
                continue
            unique[str(resolved)] = resolved
        except OSError as exc:
            notes.append(f"material skipped: {path}: {exc}")
    materials = sorted(unique.values(), key=lambda item: str(item))
    if not materials:
        notes.append("no readable material files discovered")
    return materials, notes


def _run(command: list[str], timeout: int = 60) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)


def _extract_pdf(path: Path) -> tuple[list[str], str, str]:
    executable = shutil.which("pdftotext")
    if executable:
        try:
            result = _run([executable, "-layout", str(path), "-"], timeout=75)
            if result.returncode == 0:
                text = result.stdout.decode("utf-8", errors="replace")
                pages = text.split("\f")
                if pages and not pages[-1].strip():
                    pages.pop()
                if any(page.strip() for page in pages):
                    return pages, "pdftotext -layout", ""
                return pages, "pdftotext -layout", "PDF text layer is empty; OCR may be required"
            error = result.stderr.decode("utf-8", errors="replace").strip()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    else:
        error = "pdftotext unavailable"
    if importlib.util.find_spec("pypdf"):
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            pages = [(page.extract_text() or "") for page in reader.pages]
            return pages, "pypdf", error
        except Exception as exc:
            error += f"; pypdf failed: {type(exc).__name__}: {exc}"
    return [], "unavailable", error


def _office_pages(path: Path) -> tuple[list[str], str, str]:
    pages: list[str] = []
    try:
        with zipfile.ZipFile(path) as archive:
            if path.suffix.lower() == ".docx":
                names = ["word/document.xml"]
            else:
                names = sorted(
                    (name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
                    key=lambda name: int(re.search(r"(\d+)", Path(name).stem).group(1)),
                )
            for name in names:
                root = ET.fromstring(archive.read(name))
                paragraphs = []
                for element in root.iter():
                    if element.tag.endswith("}t") and element.text:
                        paragraphs.append(element.text)
                pages.append("\n".join(paragraphs))
        return pages, "OOXML text extraction", ""
    except Exception as exc:
        return [], "OOXML text extraction", f"{type(exc).__name__}: {exc}"


def _extract_image(path: Path) -> tuple[list[str], str, str]:
    executable = shutil.which("tesseract")
    if not executable:
        return [], "unavailable", "image has no text layer and tesseract is unavailable"
    for languages in ("eng+chi_sim", "eng"):
        try:
            result = _run([executable, str(path), "stdout", "-l", languages], timeout=75)
            if result.returncode == 0:
                text = result.stdout.decode("utf-8", errors="replace")
                note = "OCR text requires visual confirmation" if text.strip() else "OCR returned no text"
                return [text], f"tesseract {languages}", note
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        else:
            error = result.stderr.decode("utf-8", errors="replace").strip()
    return [], "tesseract", error


def extract_material(path: Path, source_id: str, extracted_dir: Path) -> tuple[dict[str, Any], str]:
    suffix = path.suffix.lower()
    record: dict[str, Any] = {
        "source_id": source_id,
        "file": path.name,
        "path": str(path),
        "extension": suffix,
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "status": "ok",
        "notes": [],
    }
    note = ""
    try:
        if suffix in TEXT_EXTENSIONS:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            pages, method = [text], "UTF-8 text"
        elif suffix == ".pdf":
            pages, method, note = _extract_pdf(path)
        elif suffix in {".docx", ".pptx"}:
            pages, method, note = _office_pages(path)
        elif suffix in IMAGE_EXTENSIONS:
            pages, method, note = _extract_image(path)
        else:
            pages, method, note = [], "unsupported", "unsupported material type"
        record["method"] = method
        record["page_count"] = len(pages)
        if note:
            record["notes"].append(note)
            if not any(page.strip() for page in pages):
                record["status"] = "partial"
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", path.name)
        extraction_path = extracted_dir / f"{source_id}_{safe_name}.txt"
        blocks = []
        for page_number, page in enumerate(pages or [""], start=1):
            blocks.append(f"[[SOURCE:{source_id} FILE:{path.name} PAGE:{page_number}]]\n{page.rstrip()}\n[[/SOURCE:{source_id}]]")
        extraction_path.parent.mkdir(parents=True, exist_ok=True)
        extraction_path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8", newline="\n")
        record["extracted_text"] = str(extraction_path)
        record["characters"] = sum(len(page) for page in pages)
        if record["characters"] == 0:
            record["status"] = "partial"
            record["notes"].append("no text extracted; do not infer missing content")
        return record, "\n\n".join(blocks)
    except Exception as exc:
        record["status"] = "failed"
        record["method"] = "failed"
        record["notes"].append(f"{type(exc).__name__}: {exc}")
        return record, ""


def prepare_sources(case: dict[str, Any], case_path: str | Path, work_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    work = Path(work_dir)
    out = Path(out_dir)
    materials, discovery_notes = discover_materials(case, case_path, excluded_roots=[work, out])
    extracted_dir = work / "extracted"
    records: list[dict[str, Any]] = []
    fulltext_blocks: list[str] = []
    for index, path in enumerate(materials, start=1):
        source_id = f"src{index:03d}"
        record, block = extract_material(path, source_id, extracted_dir)
        records.append(record)
        if block:
            fulltext_blocks.append(block)
    index = {
        "case_path": str(case_path),
        "materials": records,
        "discovery_notes": discovery_notes,
        "quote_rule": "Copy quote from extracted text; source_id + page + quote are required for every scientific element.",
    }
    write_json(work / "materials_index.json", index)
    write_json(out / "source_manifest.json", index)
    fulltext = "\n\n".join(fulltext_blocks) + ("\n" if fulltext_blocks else "")
    (work / "materials_fulltext.txt").write_text(fulltext, encoding="utf-8", newline="\n")
    return index


def normalized_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _page_blocks(text: str, source_id: str, filename: str) -> dict[int, str]:
    blocks = {}
    pattern = re.compile(r"\[\[SOURCE:" + re.escape(source_id) + r" FILE:" + re.escape(filename) + r" PAGE:(\d+)\]\]\n(.*?)\[\[/SOURCE:" + re.escape(source_id) + r"\]\]", re.DOTALL)
    for match in pattern.finditer(text):
        blocks[int(match.group(1))] = match.group(2)
    return blocks


def _quote_match(text: str, quote: str) -> re.Match[str] | None:
    parts = str(quote).strip().split()
    if not parts:
        return None
    return re.search(r"\s+".join(re.escape(part) for part in parts), text, flags=re.DOTALL)


def _verify_line(source: dict[str, Any], blocks: dict[int, str], quote: str) -> tuple[bool, str]:
    raw = str(source.get("line", "")).strip()
    match = re.fullmatch(r"(\d+)(?:\s*[-–]\s*(\d+))?", raw)
    if not match:
        return False, f"invalid line locator {raw!r}"
    page = source.get("page")
    if page is None and len(blocks) != 1:
        return False, "line locator on a multipage source requires page"
    page_number = int(page) if page is not None else next(iter(blocks))
    if page_number not in blocks:
        return False, f"page {page_number} unavailable for line locator"
    lines = blocks[page_number].splitlines()
    first, last = int(match.group(1)), int(match.group(2) or match.group(1))
    if first < 1 or last < first or last > len(lines):
        return False, f"line locator {raw} outside 1-{len(lines)} on page {page_number}"
    selected = "\n".join(lines[first - 1:last])
    if normalized_text(quote) not in normalized_text(selected):
        return False, f"quote not found at line {raw} on page {page_number}"
    return True, f"line {raw} verified on page {page_number}"


def _verify_section(source: dict[str, Any], blocks: dict[int, str], quote: str) -> tuple[bool, str]:
    section = normalized_text(str(source.get("section", "")))
    if not section:
        return False, "empty section locator"
    page = source.get("page")
    if page is not None and int(page) not in blocks:
        return False, f"page {page} unavailable for section locator"
    text = blocks[int(page)] if page is not None else "\n".join(blocks.values())
    quote_match = _quote_match(text, quote)
    if not quote_match:
        return False, "quote not found in section search scope"
    headings = []
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        markdown = re.fullmatch(r"(#{1,6})\s+(.+?)", stripped)
        numbered = re.fullmatch(r"(\d+(?:\.\d+)*)\s+(.+?)", stripped)
        if markdown:
            headings.append({"start": offset, "end": offset + len(line), "level": len(markdown.group(1)), "title": markdown.group(2).strip().removesuffix("#").strip(), "raw": stripped})
        elif numbered:
            headings.append({"start": offset, "end": offset + len(line), "level": numbered.group(1).count(".") + 1, "title": numbered.group(2).strip(), "raw": stripped})
        offset += len(line)
    matching = [heading for heading in headings if heading["title"].casefold() == section.casefold()]
    for heading in matching:
        section_end = len(text)
        following = [item for item in headings if item["start"] >= heading["end"] and item["level"] <= heading["level"]]
        if following:
            section_end = min(item["start"] for item in following)
        if heading["end"] <= quote_match.start() < section_end:
            return True, f"quote verified within section {heading['raw']!r}"
    if matching:
        return False, f"quote lies outside the bounded section {section!r}"
    return False, f"no supported Markdown/numbered section heading {section!r}; use page/line for unnumbered headings"


def _verify_field(source: dict[str, Any], record: dict[str, Any], quote: str) -> tuple[bool, str]:
    field = str(source.get("field", "")).strip()
    if not field:
        return False, "empty field locator"
    path = Path(record.get("path", ""))
    if not path.is_file():
        return False, f"original structured source unavailable: {record['file']}"
    suffix = path.suffix.lower()
    target = normalized_text(quote)
    try:
        if suffix == ".json":
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            def walk(value: Any, trail: str = "") -> bool:
                if isinstance(value, dict):
                    for key, child in value.items():
                        child_trail = f"{trail}.{key}" if trail else str(key)
                        if (key == field or child_trail == field or child_trail.endswith("." + field)) and target in normalized_text(json.dumps(child, ensure_ascii=False)):
                            return True
                        if walk(child, child_trail):
                            return True
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        if walk(child, f"{trail}.{index}"):
                            return True
                return False
            if not walk(data):
                return False, f"quote not associated with JSON field {field!r}"
        elif suffix in {".csv", ".tsv"}:
            delimiter = "\t" if suffix == ".tsv" else ","
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle, delimiter=delimiter))
            if not rows or field not in rows[0]:
                return False, f"CSV field {field!r} absent"
            if not any(target in normalized_text(row.get(field, "")) for row in rows):
                return False, f"quote not associated with CSV field {field!r}"
        else:
            return False, f"field locator unsupported for {suffix or 'this source type'}; use page/line/section"
    except Exception as exc:
        return False, f"field verification failed: {type(exc).__name__}: {exc}"
    return True, f"field {field!r} verified in original structured source"


def verify_quote(source: dict[str, Any], materials_index: dict[str, Any]) -> tuple[bool, str]:
    quote = str(source.get("quote", ""))
    if not normalized_text(quote):
        return False, "empty quote"
    source_id = str(source.get("source_id", source.get("source", "")))
    matches = [item for item in materials_index.get("materials", []) if item["source_id"] == source_id]
    if not matches:
        return False, f"unknown source_id {source_id!r}"
    record = matches[0]
    extraction = record.get("extracted_text")
    if not extraction or not Path(extraction).is_file():
        return False, f"extracted text unavailable for {source_id}"
    text = Path(extraction).read_text(encoding="utf-8", errors="replace")
    if normalized_text(quote) not in normalized_text(text):
        return False, f"quote not found in {source_id}"
    blocks = _page_blocks(text, source_id, record["file"])
    page = source.get("page")
    if page is not None:
        try:
            page_number = int(page)
        except (TypeError, ValueError):
            return False, f"invalid page locator {page!r}"
        if page_number not in blocks or normalized_text(quote) not in normalized_text(blocks[page_number]):
            return False, f"quote not found on page {page_number} of {source_id}"
    details = []
    for locator, verifier in (("line", _verify_line), ("section", _verify_section)):
        if source.get(locator) is not None:
            valid, detail = verifier(source, blocks, quote)
            if not valid:
                return False, detail
            details.append(detail)
    if source.get("field") is not None:
        valid, detail = _verify_field(source, record, quote)
        if not valid:
            return False, detail
        details.append(detail)
    return True, f"verbatim quote verified in {source_id}" + (f" page {page}" if page is not None else "") + ("; " + "; ".join(details) if details else "")
