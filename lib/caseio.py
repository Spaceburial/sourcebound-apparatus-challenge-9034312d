"""Input discovery and source-preserving material extraction (standard library first)."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import subprocess
from pathlib import Path
from typing import Any

SOURCE_KEYS = ("materials", "material", "source_materials", "source_material", "sources", "source_files", "files", "documents", "inputs", "artifacts", "data", "tables", "papers", "references")
PATH_KEYS = ("path", "file", "file_path", "filename", "local_path")
TEXT_KEYS = ("text", "content", "markdown", "raw_text")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def dump_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def contract_fields(contract: Any) -> list[str]:
    if isinstance(contract, dict):
        if isinstance(contract.get("fields"), dict):
            return list(contract["fields"])
        if isinstance(contract.get("fields"), list):
            return [str(item.get("name")) if isinstance(item, dict) and item.get("name") else str(item) for item in contract["fields"] if isinstance(item, (str, dict))]
        if isinstance(contract.get("required"), list) and not contract.get("properties"):
            return [str(x) for x in contract["required"]]
        if isinstance(contract.get("properties"), dict):
            return list(contract["properties"])
        return [str(k) for k in contract if not str(k).startswith("$")]
    if isinstance(contract, list):
        fields = []
        for item in contract:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]))
        return fields
    return []


def get_contract(case: dict[str, Any]) -> Any:
    for key in ("output_contract", "contract", "contracts"):
        if case.get(key) is not None:
            return case[key]
    output = case.get("output")
    if isinstance(output, dict):
        for key in ("output_contract", "contract", "fields", "properties"):
            if output.get(key) is not None:
                return output[key]
    spec = case.get("spec")
    if isinstance(spec, dict):
        for key in ("output_contract", "outputs", "fields"):
            if spec.get(key) is not None:
                return spec[key]
        return spec
    return None


def _locate(raw_path: str, case_dir: Path) -> Path | None:
    candidate = Path(raw_path).expanduser()
    attempts = [candidate] if candidate.is_absolute() else [case_dir / candidate, Path("/input") / candidate, Path.cwd() / candidate]
    for path in attempts:
        try:
            if path.is_file():
                return path.resolve()
        except OSError:
            continue
    return None


def _paragraphs(text: str, source_id: str, page: int = 1) -> list[dict[str, Any]]:
    chunks = re.split(r"(?:\r?\n){2,}", text.replace("\r\n", "\n").replace("\r", "\n"))
    result = []
    for index, chunk in enumerate(chunks, 1):
        value = chunk.strip()
        if value:
            result.append({"source": source_id, "page": page, "para_id": f"p{index}", "text": value})
    return result


def _table_from_text(text: str, source_id: str, suffix: str = ".csv") -> dict[str, Any] | None:
    delimiter = "\t" if suffix.lower() in (".tsv", ".tab") else ","
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error:
        return None
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if len(rows) < 2 or len(rows[0]) < 2:
        return None
    headers = [cell.strip() for cell in rows[0]]
    raw_lines = [line for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
    records = []
    for index, values in enumerate(rows[1:], 2):
        padded = list(values) + [""] * max(0, len(headers) - len(values))
        record = {headers[i]: padded[i].strip() for i in range(len(headers))}
        records.append({"row": index, "values": record, "quote": raw_lines[index - 1] if index - 1 < len(raw_lines) else delimiter.join(values)})
    return {"id": source_id, "table": source_id, "columns": headers, "records": records, "delimiter": delimiter}


def _table_from_rows(rows: list[Any], source_id: str, columns: list[str] | None = None) -> dict[str, Any] | None:
    if not rows:
        return None
    if isinstance(rows[0], dict):
        headers = columns or list(dict.fromkeys(str(k) for row in rows if isinstance(row, dict) for k in row))
        records = []
        for index, row in enumerate(rows, 1):
            values = {key: row.get(key, "") for key in headers}
            quote = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            records.append({"row": index, "values": values, "quote": quote})
        return {"id": source_id, "table": source_id, "columns": headers, "records": records, "delimiter": "json"}
    if isinstance(rows[0], list):
        headers = columns or [f"column_{i + 1}" for i in range(len(rows[0]))]
        records = [{"row": i, "values": dict(zip(headers, row)), "quote": json.dumps(row, ensure_ascii=False)} for i, row in enumerate(rows, 1)]
        return {"id": source_id, "table": source_id, "columns": headers, "records": records, "delimiter": "json"}
    return None


def _pdf_pages(path: Path) -> tuple[list[str], str | None]:
    try:
        proc = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, timeout=90, check=False)
        if proc.returncode == 0:
            text = proc.stdout.decode("utf-8", errors="replace")
            pages = text.split("\f")
            if pages and not pages[-1].strip():
                pages.pop()
            if any(page.strip() for page in pages):
                return pages, "pdftotext"
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        return [(page.extract_text() or "") for page in reader.pages], "pypdf"
    except Exception as exc:
        return [], f"PDF text extraction unavailable: {type(exc).__name__}"


def load_case(case_path: str | Path) -> dict[str, Any]:
    path = Path(case_path).expanduser().resolve()
    missing: list[dict[str, str]] = []
    notes: list[str] = []
    if not path.is_file():
        return {"case": {}, "case_path": str(path), "case_dir": str(path.parent), "case_id": "missing_case_id", "task": "", "contract": None, "contract_fields": [], "sources": [], "segments": [], "tables": [], "missing_information": [{"field": "case", "reason": f"Input file not found: {path}"}], "parse": {"status": "failed", "notes": ["case.json not found"]}}
    try:
        case = read_json(path)
        if not isinstance(case, dict):
            raise ValueError("case root must be an object")
    except Exception as exc:
        return {"case": {}, "case_path": str(path), "case_dir": str(path.parent), "case_id": "missing_case_id", "task": "", "contract": None, "contract_fields": [], "sources": [], "segments": [], "tables": [], "missing_information": [{"field": "case", "reason": f"Invalid case JSON: {type(exc).__name__}: {exc}"}], "parse": {"status": "failed", "notes": ["case.json could not be parsed"]}}

    case_dir = path.parent
    case_id = case.get("case_id") or case.get("caseId") or case.get("id")
    if not case_id:
        case_id = "missing_case_id"
        missing.append({"field": "case_id", "reason": "case.json has neither case_id, caseId, nor id"})
    task = case.get("task") or case.get("instruction") or case.get("prompt") or case.get("description") or ""
    if isinstance(task, dict):
        task = next((task[key] for key in ("instruction", "task", "prompt", "description", "text") if isinstance(task.get(key), str)), json.dumps(task, ensure_ascii=False))
    task_path = case_dir / "task.md"
    if task_path.is_file():
        task = str(task) + ("\n" if task else "") + task_path.read_text(encoding="utf-8-sig", errors="replace")
    if not str(task).strip():
        notes.append("No task text found; structured graph input can still be rendered")

    contract = get_contract(case)
    fields = contract_fields(contract)
    if contract is None:
        missing.append({"field": "output_contract", "reason": "No output_contract, contract, contracts, or spec object found"})

    sources: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    seen_objects: set[int] = set()
    seen_paths: set[str] = set()

    def fresh_source_id(value: str) -> str:
        base = value or f"source_{len(sources) + 1}"
        existing = {source["id"] for source in sources}
        if base not in existing:
            return base
        index = 2
        while f"{base}_{index}" in existing:
            index += 1
        return f"{base}_{index}"

    def add_text(text: str, source_id: str, name: str, page: int | None = None, version: str | None = None, origin: str = "inline") -> None:
        source_id = fresh_source_id(source_id)
        pages = []
        chunks = text.split("\f") if page is None else [text]
        for offset, chunk in enumerate(chunks):
            page_no = page if page is not None else offset + 1
            pages.append({"page": page_no, "text": chunk})
            segments.extend(_paragraphs(chunk, source_id, int(page_no) if str(page_no).isdigit() else 1))
        source = {"id": source_id, "name": name, "kind": "text", "origin": origin, "version": version or sha256_bytes(text.encode("utf-8"))[:16], "sha256": sha256_bytes(text.encode("utf-8")), "pages": pages}
        sources.append(source)
        suffix = Path(name).suffix.lower()
        table = _table_from_text(text, source_id, suffix or ".csv")
        if table and suffix in (".csv", ".tsv", ".tab"):
            tables.append(table)
            source["kind"] = "table"
            source["table"] = source_id
        elif suffix == ".json":
            try:
                value = json.loads(text)
                rows = value if isinstance(value, list) else next((value[key] for key in ("rows", "records", "data") if isinstance(value.get(key), list)), None) if isinstance(value, dict) else None
                table = _table_from_rows(rows, source_id, value.get("columns") if isinstance(value, dict) else None) if isinstance(rows, list) else None
                if table:
                    tables.append(table)
                    source["kind"] = "table"
                    source["table"] = source_id
            except (json.JSONDecodeError, AttributeError):
                notes.append(f"JSON material is retained as text but has no row table: {name}")

    def add_file(file_path: Path, source_id: str | None = None, version: str | None = None) -> None:
        resolved = str(file_path.resolve())
        if resolved in seen_paths:
            return
        seen_paths.add(resolved)
        suffix = file_path.suffix.lower()
        sid = source_id or file_path.stem or f"source_{len(sources) + 1}"
        raw = file_path.read_bytes()
        digest = sha256_bytes(raw)
        if suffix in (".txt", ".md", ".csv", ".tsv", ".tab", ".json"):
            text = raw.decode("utf-8-sig", errors="replace")
            add_text(text, sid, file_path.name, version=version, origin=resolved)
        elif suffix == ".pdf":
            pages, method = _pdf_pages(file_path)
            sid = fresh_source_id(sid)
            source = {"id": sid, "name": file_path.name, "kind": "pdf", "origin": resolved, "version": version or digest[:16], "sha256": digest, "pages": []}
            sources.append(source)
            for page_no, text in enumerate(pages, 1):
                source["pages"].append({"page": page_no, "text": text})
                segments.extend(_paragraphs(text, sid, page_no))
            if not pages or not any(p["text"].strip() for p in source["pages"]):
                missing.append({"field": f"material:{file_path.name}", "reason": method or "PDF has no extractable text; OCR or native-agent visual review is required"})
        else:
            sid = fresh_source_id(sid)
            sources.append({"id": sid, "name": file_path.name, "kind": suffix.lstrip(".") or "binary", "origin": resolved, "version": version or digest[:16], "sha256": digest, "pages": []})
            if suffix == ".svg":
                notes.append(f"Editable SVG source registered for source-preserving edit: {file_path.name}")
            elif suffix in (".png", ".jpg", ".jpeg", ".tif", ".tiff"):
                missing.append({"field": f"material:{file_path.name}", "reason": "Image material requires native-agent visual reading or OCR; no content was inferred from its filename"})

    def collect(value: Any, hint: str = "source") -> None:
        if value is None or isinstance(value, (int, float, bool)):
            return
        if isinstance(value, (list, tuple)):
            sequence = list(value)
            is_record_table = bool(sequence) and all(isinstance(item, dict) and all(not isinstance(cell, (dict, list)) for cell in item.values()) for item in sequence)
            if is_record_table and not any(any(key in item for key in PATH_KEYS + TEXT_KEYS + ("rows", "records")) for item in sequence):
                table = _table_from_rows(sequence, hint)
                if table:
                    text = json.dumps(sequence, ensure_ascii=False, separators=(",", ":"))
                    add_text(text, hint, f"{hint}.json", origin="inline-table")
                    # add_text parses and registers this same JSON row array exactly once.
                    return
            for item in sequence:
                collect(item, hint)
            return
        marker = id(value)
        if isinstance(value, dict):
            if marker in seen_objects:
                return
            seen_objects.add(marker)
            name = str(value.get("name") or value.get("id") or hint)
            raw_path = next((value[k] for k in PATH_KEYS if isinstance(value.get(k), str) and not (k == "filename" and any(isinstance(value.get(text_key), str) for text_key in TEXT_KEYS))), None)
            if raw_path:
                located = _locate(raw_path, case_dir)
                if located:
                    add_file(located, name, str(value.get("version")) if value.get("version") else None)
                else:
                    missing.append({"field": f"material:{name}", "reason": f"Referenced file not found: {raw_path}"})
                return
            text_value = next((value[k] for k in TEXT_KEYS if isinstance(value.get(k), str)), None)
            if text_value is not None:
                add_text(text_value, name, str(value.get("filename") or name), value.get("page"), str(value.get("version")) if value.get("version") else None)
                return
            rows = value.get("rows") if isinstance(value.get("rows"), list) else value.get("records") if isinstance(value.get("records"), list) else None
            if rows is not None:
                table = _table_from_rows(rows, name, value.get("columns"))
                if table:
                    tables.append(table)
                    text = "\n\n".join(record["quote"] for record in table["records"])
                    add_text(text, name, str(value.get("filename") or f"{name}.json"), origin="inline-table")
                    table["id"] = sources[-1]["id"]
                    table["table"] = sources[-1]["id"]
                    sources[-1]["kind"] = "table"
                return
            # Nested input dictionaries are common in harness cases.
            for key in SOURCE_KEYS:
                if key in value:
                    collect(value[key], f"{name}_{key}")
            return
        if isinstance(value, str):
            located = _locate(value, case_dir) if len(value) < 4096 and "\n" not in value else None
            if located:
                add_file(located)
            elif re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
                missing.append({"field": f"material:{hint}", "reason": "Remote material URI cannot be fetched by the offline runtime; provide a local source file"})
            elif value.strip():
                add_text(value, hint, hint)

    for key in SOURCE_KEYS:
        if key in case:
            collect(case[key], key)
    structured_apparatus = any(key in case for key in ("parts", "components", "pipes", "connections", "flows", "steps", "stages", "phases", "technical_route", "apparatus", "setup")) or isinstance(case.get("graph"), dict) and any(key in case["graph"] for key in ("parts", "pipes", "steps", "stages"))
    if not sources and structured_apparatus:
        # Preserve the actual structured case as evidence text; no answer layer is introduced.
        add_text(json.dumps(case, ensure_ascii=False, separators=(",", ":")), "case_input", "case.json", origin=str(path))
        notes.append("Structured case.json registered as original evidence because no separate text material was supplied")
    # Deduplicate source IDs while preserving stable references.
    used: dict[str, int] = {}
    id_map: dict[str, str] = {}
    for source in sources:
        old = source["id"]
        used[old] = used.get(old, 0) + 1
        new = old if used[old] == 1 else f"{old}_{used[old]}"
        source["id"] = new
        id_map[old] = new
        for segment in segments:
            if segment["source"] == old:
                segment["source"] = new
        for table in tables:
            if table["id"] == old:
                table["id"] = new
                table["table"] = new

    if not sources and not any(k in case for k in ("graph", "graph_json", "figure_spec", "entities", "nodes", "series")):
        missing.append({"field": "materials", "reason": "No readable source material or structured graph input found"})
    parse_status = "failed" if not case else "partial" if any(m["field"].startswith("material:") for m in missing) else "ok"
    return {"case": case, "case_path": str(path), "case_dir": str(case_dir), "case_id": str(case_id), "task": str(task), "contract": contract, "contract_fields": fields, "sources": sources, "segments": segments, "tables": tables, "missing_information": missing, "parse": {"status": parse_status, "notes": notes}}


def materials_manifest(bundle: dict[str, Any]) -> dict[str, Any]:
    return {"case_id": bundle["case_id"], "sources": bundle["sources"], "segments": bundle["segments"], "tables": bundle["tables"], "parse": bundle["parse"], "missing_information": bundle["missing_information"]}
