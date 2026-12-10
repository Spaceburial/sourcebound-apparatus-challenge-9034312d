"""Read one case and preserve exact source tables, files, hashes and locators."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import subprocess
from pathlib import Path
from typing import Any

SOURCE_KEYS = (
    "materials", "material", "source_materials", "source_material", "sources",
    "source_files", "files", "documents", "inputs", "artifacts", "attachments",
    "data", "datasets", "tables", "table", "papers", "references", "figures",
)
PATH_KEYS = ("path", "file", "file_path", "filename", "local_path")
TEXT_KEYS = ("text", "content", "markdown", "raw_text")
DATA_SUFFIXES = {".csv", ".tsv", ".tab", ".json", ".xlsx", ".xlsm", ".xls", ".txt", ".md", ".pdf", ".svg"}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def dump_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, float):
        return format(value, ".15g")
    return str(value)


def contract_fields(contract: Any) -> list[str]:
    if isinstance(contract, dict):
        if isinstance(contract.get("fields"), dict):
            return list(contract["fields"])
        if isinstance(contract.get("fields"), list):
            return [str(item.get("name")) if isinstance(item, dict) and item.get("name") else str(item) for item in contract["fields"] if isinstance(item, (str, dict))]
        if isinstance(contract.get("properties"), dict):
            return list(contract["properties"])
        if isinstance(contract.get("required"), list):
            return [str(item) for item in contract["required"]]
        return [str(key) for key in contract if not str(key).startswith("$") and key not in {"description", "title"}]
    if isinstance(contract, list):
        return [str(item.get("name")) if isinstance(item, dict) and item.get("name") else str(item) for item in contract if isinstance(item, (str, dict))]
    return []


def get_contract(case: dict[str, Any]) -> Any:
    for key in ("output_contract", "contract", "contracts"):
        if case.get(key) is not None:
            return case[key]
    for container_key in ("output", "spec"):
        container = case.get(container_key)
        if isinstance(container, dict):
            for key in ("output_contract", "contract", "fields", "properties", "outputs"):
                if container.get(key) is not None:
                    return container[key]
            if container_key == "spec":
                return container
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
    return [{"source": source_id, "page": page, "para_id": f"p{index}", "text": chunk.strip()} for index, chunk in enumerate(chunks, 1) if chunk.strip()]


def _row_quote(values: dict[str, Any], delimiter: str = "json") -> str:
    if delimiter == "json":
        return json.dumps(values, ensure_ascii=False, separators=(",", ":"), default=cell_text)
    return delimiter.join(cell_text(values.get(column)) for column in values)


def _table_from_rows(rows: list[Any], source_id: str, columns: list[str] | None = None, row_offset: int = 1) -> dict[str, Any] | None:
    rows = [row for row in rows if row is not None]
    if not rows:
        return None
    records: list[dict[str, Any]] = []
    if all(isinstance(row, dict) for row in rows):
        headers = columns or list(dict.fromkeys(str(key) for row in rows for key in row))
        if not headers:
            return None
        for index, row in enumerate(rows, row_offset):
            values = {key: row.get(key, "") for key in headers}
            records.append({"row": index, "values": values, "quote": _row_quote(values)})
        delimiter = "json"
    elif all(isinstance(row, (list, tuple)) for row in rows):
        width = max((len(row) for row in rows), default=0)
        if width < 1:
            return None
        if columns:
            headers = [str(item) for item in columns]
            data_rows = rows
            offset = row_offset
        else:
            headers = [cell_text(item).strip() or f"column_{index + 1}" for index, item in enumerate(rows[0])]
            headers += [f"column_{index + 1}" for index in range(len(headers), width)]
            data_rows = rows[1:]
            offset = row_offset + 1
        if len(set(headers)) != len(headers):
            headers = [f"{name}_{index + 1}" if headers.count(name) > 1 else name for index, name in enumerate(headers)]
        for index, row in enumerate(data_rows, offset):
            padded = list(row) + [""] * (len(headers) - len(row))
            values = {headers[column]: padded[column] for column in range(len(headers))}
            records.append({"row": index, "values": values, "quote": _row_quote(values, "\t")})
        delimiter = "\t"
    else:
        return None
    if not records:
        return None
    text = "\t".join(headers) + "\n" + "\n".join(record["quote"] if delimiter == "\t" else "\t".join(cell_text(record["values"].get(key)) for key in headers) for record in records)
    return {"id": source_id, "table": source_id, "columns": headers, "records": records, "delimiter": delimiter, "header_row": row_offset, "text": text}


def _table_from_delimited(text: str, source_id: str, suffix: str = ".csv") -> dict[str, Any] | None:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not normalized.strip():
        return None
    if suffix.lower() in (".tsv", ".tab"):
        delimiter = "\t"
    else:
        try:
            delimiter = csv.Sniffer().sniff(normalized[:8192], delimiters=",\t;|").delimiter
        except csv.Error:
            delimiter = ","
    try:
        rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(normalized), delimiter=delimiter)]
    except csv.Error:
        return None
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if len(rows) < 2 or len(rows[0]) < 2:
        return None
    headers = [cell.strip() or f"column_{index + 1}" for index, cell in enumerate(rows[0])]
    if len(set(headers)) != len(headers):
        return None
    raw_lines = [line for line in normalized.split("\n") if line.strip()]
    records = []
    for index, values in enumerate(rows[1:], 2):
        padded = values + [""] * max(0, len(headers) - len(values))
        record = {headers[column]: padded[column] for column in range(len(headers))}
        records.append({"row": index, "values": record, "quote": raw_lines[index - 1] if index - 1 < len(raw_lines) else delimiter.join(values)})
    return {"id": source_id, "table": source_id, "columns": headers, "records": records, "delimiter": delimiter, "header_row": 1, "text": normalized}


def _markdown_tables(text: str, source_id: str) -> list[dict[str, Any]]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tables = []
    index = 0
    while index + 1 < len(lines):
        if "|" not in lines[index] or not re.match(r"^\s*\|?\s*:?-{3,}", lines[index + 1]):
            index += 1
            continue
        headers = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
        rows = []
        row_numbers = []
        cursor = index + 2
        while cursor < len(lines) and "|" in lines[cursor] and lines[cursor].strip():
            values = [cell.strip() for cell in lines[cursor].strip().strip("|").split("|")]
            if len(values) >= len(headers):
                rows.append(values[:len(headers)])
                row_numbers.append(cursor + 1)
            cursor += 1
        if headers and rows:
            table = _table_from_rows([headers] + rows, f"{source_id}_md_{len(tables) + 1}", row_offset=index + 1)
            if table:
                for record, line_number in zip(table["records"], row_numbers):
                    record["row"] = line_number
                    record["quote"] = lines[line_number - 1]
                table["text"] = "\n".join(lines[index:cursor])
                tables.append(table)
        index = max(cursor, index + 2)
    return tables


def _aligned_text_tables(text: str, source_id: str) -> list[dict[str, Any]]:
    """Conservatively recover tables laid out with two or more spaces (pdftotext -layout)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    groups: list[list[tuple[int, list[str]]]] = []
    current: list[tuple[int, list[str]]] = []
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue  # pdftotext -layout commonly inserts blank lines between table rows
        cells = [cell.strip() for cell in re.split(r"(?:\t| {2,})", line.strip())]
        if len(cells) >= 2 and all(cell for cell in cells):
            if current and len(cells) != len(current[-1][1]):
                if len(current) >= 2:
                    groups.append(current)
                current = []
            current.append((line_number, cells))
        else:
            if len(current) >= 2:
                groups.append(current)
            current = []
    if len(current) >= 2:
        groups.append(current)
    tables = []
    for group in groups[:20]:
        header_line, headers = group[0]
        data = group[1:]
        if len(set(headers)) != len(headers) or not any(re.search(r"[A-Za-z\u4e00-\u9fff]", header) for header in headers):
            continue
        numeric_rows = [cells for _, cells in data if any(re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", cell) for cell in cells)]
        if not numeric_rows:
            continue
        table = _table_from_rows([headers] + [cells for _, cells in data], f"{source_id}_aligned_{len(tables) + 1}", row_offset=header_line)
        if table:
            for record, (line_number, _) in zip(table["records"], data):
                record["row"] = line_number
                record["quote"] = lines[line_number - 1]
            table["text"] = "\n".join(lines[header_line - 1:data[-1][0]])
            tables.append(table)
    return tables


def _pdf_pages(path: Path) -> tuple[list[str], str | None]:
    try:
        proc = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, timeout=90, check=False)
        if proc.returncode == 0:
            pages = proc.stdout.decode("utf-8", errors="replace").split("\f")
            if pages and not pages[-1].strip():
                pages.pop()
            if any(page.strip() for page in pages):
                return pages, "pdftotext"
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        from pypdf import PdfReader  # type: ignore
        return [(page.extract_text() or "") for page in PdfReader(str(path)).pages], "pypdf"
    except Exception as exc:
        return [], f"PDF text extraction unavailable: {type(exc).__name__}"


def load_case(case_path: str | Path) -> dict[str, Any]:
    path = Path(case_path).expanduser().resolve()
    base = {"case": {}, "case_path": str(path), "case_dir": str(path.parent), "case_id": "missing_case_id", "task": "", "contract": None, "contract_fields": [], "sources": [], "segments": [], "tables": []}
    if not path.is_file():
        return {**base, "missing_information": [{"field": "case", "reason": f"Input file not found: {path}"}], "parse": {"status": "failed", "notes": ["case.json not found"]}}
    try:
        case = read_json(path)
        if not isinstance(case, dict):
            raise ValueError("case root must be an object")
    except Exception as exc:
        return {**base, "missing_information": [{"field": "case", "reason": f"Invalid case JSON: {type(exc).__name__}: {exc}"}], "parse": {"status": "failed", "notes": ["case.json could not be parsed"]}}

    case_dir = path.parent
    case_id = case.get("case_id") or case.get("caseId") or case.get("id") or "missing_case_id"
    task = case.get("task") or case.get("instruction") or case.get("prompt") or case.get("description") or ""
    if isinstance(task, dict):
        task = next((task[key] for key in ("instruction", "task", "prompt", "description", "text") if isinstance(task.get(key), str)), json.dumps(task, ensure_ascii=False))
    task_path = case_dir / "task.md"
    if task_path.is_file():
        task = str(task) + ("\n" if task else "") + task_path.read_text(encoding="utf-8-sig", errors="replace")
    contract = get_contract(case)
    missing: list[dict[str, str]] = []
    notes: list[str] = []
    if case_id == "missing_case_id":
        missing.append({"field": "case_id", "reason": "case.json has neither case_id, caseId, nor id"})
    if contract is None:
        missing.append({"field": "output_contract", "reason": "No output_contract, contract, contracts, or spec object found"})
    sources: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    seen_objects: set[int] = set()

    def fresh_id(value: str) -> str:
        base = re.sub(r"[^A-Za-z0-9_.-]+", "_", value or "source").strip("_") or "source"
        existing = {source["id"] for source in sources}
        candidate, index = base, 2
        while candidate in existing:
            candidate = f"{base}_{index}"
            index += 1
        return candidate

    def register_text(text: str, source_id: str, name: str, origin: str = "inline", version: str | None = None, kind: str = "text") -> str:
        sid = fresh_id(source_id)
        digest = sha256_bytes(text.encode("utf-8"))
        pages = [{"page": index, "text": page} for index, page in enumerate(text.split("\f"), 1)]
        sources.append({"id": sid, "name": name, "kind": kind, "origin": origin, "version": version or digest[:16], "sha256": digest, "pages": pages})
        for page in pages:
            segments.extend(_paragraphs(page["text"], sid, page["page"]))
        return sid

    def register_table(table: dict[str, Any], name: str, origin: str = "inline", version: str | None = None) -> None:
        sid = fresh_id(str(table["id"]))
        table["id"] = table["table"] = sid
        text = str(table.pop("text", "") or "")
        digest = sha256_bytes((text or json.dumps(table["records"], ensure_ascii=False, default=cell_text)).encode("utf-8"))
        sources.append({"id": sid, "name": name, "kind": "table", "table": sid, "origin": origin, "version": version or digest[:16], "sha256": digest, "pages": [{"page": 1, "text": text}], "columns": table["columns"], "row_count": len(table["records"])})
        segments.extend(_paragraphs(text, sid, 1))
        tables.append(table)

    def add_file(file_path: Path, source_id: str | None = None, version: str | None = None) -> None:
        resolved = str(file_path.resolve())
        if resolved in seen_paths:
            return
        seen_paths.add(resolved)
        suffix = file_path.suffix.lower()
        sid = source_id or file_path.stem
        raw = file_path.read_bytes()
        digest = sha256_bytes(raw)
        if suffix in (".csv", ".tsv", ".tab"):
            text = raw.decode("utf-8-sig", errors="replace")
            table = _table_from_delimited(text, sid, suffix)
            if table:
                register_table(table, file_path.name, resolved, version or digest[:16])
            else:
                register_text(text, sid, file_path.name, resolved, version)
        elif suffix == ".json":
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                value = json.loads(text)
                rows = value if isinstance(value, list) else next((value[key] for key in ("rows", "records", "data") if isinstance(value.get(key), list)), None) if isinstance(value, dict) else None
                table = _table_from_rows(rows, sid, value.get("columns") if isinstance(value, dict) else None) if isinstance(rows, list) else None
            except (json.JSONDecodeError, AttributeError):
                table = None
            if table:
                table["text"] = text
                register_table(table, file_path.name, resolved, version or digest[:16])
            else:
                register_text(text, sid, file_path.name, resolved, version)
        elif suffix in (".xlsx", ".xlsm"):
            try:
                from openpyxl import load_workbook  # type: ignore
                workbook = load_workbook(file_path, read_only=True, data_only=True)
                for sheet in workbook.worksheets:
                    matrix = [list(row) for row in sheet.iter_rows(values_only=True)]
                    first = next((index for index, row in enumerate(matrix) if any(cell is not None and cell_text(cell).strip() for cell in row)), None)
                    if first is None:
                        continue
                    matrix = matrix[first:]
                    table = _table_from_rows(matrix, f"{sid}_{sheet.title}", row_offset=first + 1)
                    if table:
                        register_table(table, f"{file_path.name}#{sheet.title}", resolved, version or digest[:16])
                workbook.close()
            except Exception as exc:
                missing.append({"field": f"material:{file_path.name}", "reason": f"Excel workbook could not be parsed: {type(exc).__name__}: {exc}"})
        elif suffix == ".xls":
            try:
                import pandas as pd  # type: ignore
                sheets = pd.read_excel(file_path, sheet_name=None, header=None)
                for sheet_name, frame in sheets.items():
                    matrix = frame.where(frame.notna(), "").values.tolist()
                    table = _table_from_rows(matrix, f"{sid}_{sheet_name}")
                    if table:
                        register_table(table, f"{file_path.name}#{sheet_name}", resolved, version or digest[:16])
            except Exception as exc:
                missing.append({"field": f"material:{file_path.name}", "reason": f"Legacy Excel workbook requires a working xlrd/pandas reader: {type(exc).__name__}: {exc}"})
        elif suffix == ".pdf":
            pages, method = _pdf_pages(file_path)
            sid = register_text("\f".join(pages), sid, file_path.name, resolved, version, "pdf")
            sources[-1]["pages"] = [{"page": index, "text": page} for index, page in enumerate(pages, 1)]
            sources[-1]["extraction_method"] = method
            if not pages or not any(page.strip() for page in pages):
                missing.append({"field": f"material:{file_path.name}", "reason": method or "PDF has no extractable text; native visual review/OCR is required"})
            elif not tables:
                for table in _aligned_text_tables("\n".join(pages), sid):
                    register_table(table, f"{file_path.name}#aligned{len(tables) + 1}", resolved, version or digest[:16])
        elif suffix in (".txt", ".md"):
            text = raw.decode("utf-8-sig", errors="replace")
            register_text(text, sid, file_path.name, resolved, version)
            markdown_tables = _markdown_tables(text, sid)
            if markdown_tables:
                for table in markdown_tables:
                    register_table(table, f"{file_path.name}#table{len(tables) + 1}", resolved, version or digest[:16])
            elif suffix == ".txt":
                table = _table_from_delimited(text, sid, ".tsv" if "\t" in text else ".csv")
                if table:
                    register_table(table, file_path.name, resolved, version or digest[:16])
                else:
                    for aligned in _aligned_text_tables(text, sid):
                        register_table(aligned, f"{file_path.name}#aligned{len(tables) + 1}", resolved, version or digest[:16])
        else:
            kind = "svg" if suffix == ".svg" else suffix.lstrip(".") or "binary"
            register_text("", sid, file_path.name, resolved, version, kind)
            sources[-1]["sha256"] = digest
            sources[-1]["version"] = version or digest[:16]
            if suffix in (".png", ".jpg", ".jpeg", ".tif", ".tiff"):
                missing.append({"field": f"material:{file_path.name}", "reason": "Image material requires native visual reading or OCR; content was not inferred from its filename"})

    def collect(value: Any, hint: str = "source") -> None:
        if value is None or isinstance(value, (int, float, bool)):
            return
        if isinstance(value, (list, tuple)):
            sequence = list(value)
            is_records = bool(sequence) and all(isinstance(item, dict) and all(not isinstance(cell, (dict, list)) for cell in item.values()) for item in sequence)
            if is_records and not any(any(key in item for key in PATH_KEYS + TEXT_KEYS + ("rows", "records")) for item in sequence):
                table = _table_from_rows(sequence, hint)
                if table:
                    table["text"] = json.dumps(sequence, ensure_ascii=False, separators=(",", ":"))
                    register_table(table, f"{hint}.json", "inline-table")
                return
            for item in sequence:
                collect(item, hint)
            return
        if isinstance(value, dict):
            marker = id(value)
            if marker in seen_objects:
                return
            seen_objects.add(marker)
            name = str(value.get("name") or value.get("id") or hint)
            raw_path = next((value[key] for key in PATH_KEYS if isinstance(value.get(key), str) and not (key == "filename" and any(isinstance(value.get(text_key), str) for text_key in TEXT_KEYS))), None)
            if raw_path:
                located = _locate(raw_path, case_dir)
                if located:
                    add_file(located, name, str(value.get("version")) if value.get("version") else None)
                else:
                    missing.append({"field": f"material:{name}", "reason": f"Referenced file not found: {raw_path}"})
                return
            text_value = next((value[key] for key in TEXT_KEYS if isinstance(value.get(key), str)), None)
            if text_value is not None:
                filename = str(value.get("filename") or name)
                suffix = Path(filename).suffix.lower()
                if suffix in (".csv", ".tsv", ".tab"):
                    table = _table_from_delimited(text_value, name, suffix)
                    if table:
                        register_table(table, filename, "inline", str(value.get("version")) if value.get("version") else None)
                        return
                if suffix == ".json":
                    try:
                        parsed = json.loads(text_value)
                        rows = parsed if isinstance(parsed, list) else next((parsed[key] for key in ("rows", "records", "data") if isinstance(parsed.get(key), list)), None) if isinstance(parsed, dict) else None
                        table = _table_from_rows(rows, name, parsed.get("columns") if isinstance(parsed, dict) else None) if isinstance(rows, list) else None
                        if table:
                            table["text"] = text_value
                            register_table(table, filename, "inline")
                            return
                    except (json.JSONDecodeError, AttributeError):
                        pass
                register_text(text_value, name, filename, "inline", str(value.get("version")) if value.get("version") else None)
                return
            rows = value.get("rows") if isinstance(value.get("rows"), list) else value.get("records") if isinstance(value.get("records"), list) else value.get("data") if isinstance(value.get("data"), list) else None
            if rows is not None:
                table = _table_from_rows(rows, name, value.get("columns"))
                if table:
                    table["text"] = json.dumps(rows, ensure_ascii=False, separators=(",", ":"), default=cell_text)
                    register_table(table, str(value.get("filename") or f"{name}.json"), "inline-table")
                    return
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
                table = _table_from_delimited(value, hint, ".tsv" if "\t" in value else ".csv") if "\n" in value else None
                if table:
                    register_table(table, hint, "inline")
                else:
                    register_text(value, hint, hint)

    for key in SOURCE_KEYS:
        if key in case:
            collect(case[key], key)
    # Discover undeclared local attachments without reading task definitions as evidence.
    candidates = sorted(candidate for candidate in case_dir.rglob("*") if candidate.is_file() and candidate.suffix.lower() in DATA_SUFFIXES | {".png", ".jpg", ".jpeg", ".tif", ".tiff"} and candidate.resolve() != path and candidate.name != "task.md" and not any(part.startswith(".") for part in candidate.relative_to(case_dir).parts))
    for candidate in candidates[:100]:
        add_file(candidate)
    if str(task).strip():
        register_text(str(task), "task", "task.md", str(task_path) if task_path.is_file() else "case-instruction", kind="instruction")
    if not tables and not any(source["kind"] != "instruction" for source in sources) and not any(key in case for key in ("graph", "graph_json", "figure_spec", "series", "panels")):
        missing.append({"field": "materials", "reason": "No readable source table, text, PDF, editable SVG, image, or structured chart input found"})
    parse_status = "failed" if not case else "partial" if any(item["field"].startswith("material:") for item in missing) else "ok"
    return {"case": case, "case_path": str(path), "case_dir": str(case_dir), "case_id": str(case_id), "task": str(task), "contract": contract, "contract_fields": contract_fields(contract), "sources": sources, "segments": segments, "tables": tables, "missing_information": missing, "parse": {"status": parse_status, "notes": notes}}


def materials_manifest(bundle: dict[str, Any]) -> dict[str, Any]:
    return {"case_id": bundle["case_id"], "sources": bundle["sources"], "segments": bundle["segments"], "tables": bundle["tables"], "parse": bundle["parse"], "missing_information": bundle["missing_information"]}
