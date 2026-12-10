"""Evidence normalization and exact/normalized quote lookup against original materials."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

NUMBER_RE = re.compile(r"(?<![\w.])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


def normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def evidence_dict(value: Any, default_source: str | None = None) -> dict[str, Any]:
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, str):
        result = {"quote": value}
    elif isinstance(value, dict):
        result = dict(value)
        if not result.get("quote"):
            for key in ("text", "excerpt", "source_quote", "sentence"):
                if isinstance(result.get(key), str):
                    result["quote"] = result[key]
                    break
    else:
        result = {}
    if default_source and not result.get("source"):
        result["source"] = default_source
    if result.get("source") is None:
        for key in ("source_id", "file", "document", "table"):
            if result.get(key) is not None:
                result["source"] = result[key]
                break
    return result


def _source_matches(source: dict[str, Any], wanted: str) -> bool:
    target = normalize_text(wanted)
    values = [source.get("id"), source.get("name"), source.get("origin"), source.get("table")]
    for value in values:
        if not value:
            continue
        if normalize_text(value) == target or normalize_text(Path(str(value)).name) == target:
            return True
    return False


def resolve_evidence(evidence: Any, bundle: dict[str, Any]) -> dict[str, Any]:
    ev = evidence_dict(evidence)
    quote = str(ev.get("quote") or "")
    result = dict(ev)
    result.update({"exact": False, "normalized": False, "valid": False})
    candidates = bundle.get("sources", [])
    if ev.get("source"):
        candidates = [source for source in candidates if _source_matches(source, str(ev["source"]))]
        if len(candidates) > 1:
            result["reason"] = "explicit source alias matches multiple parsed sources; use the unique internal source id or full path"
            result["ambiguity"] = result["reason"]
            return result
    if not candidates:
        result["reason"] = "evidence source not found in parsed materials"
        return result
    if normalize_text(ev.get("reading")) in ("native_visual", "visual"):
        source = candidates[0]
        if ev.get("page") is None or not str(ev.get("region") or "").strip():
            result["reason"] = "native visual reading requires an explicit source page and panel/region locator"
            return result
        if source.get("kind") not in ("pdf", "png", "jpg", "jpeg", "tif", "tiff", "svg"):
            result["reason"] = f"native visual reading requires a paginated or image source, not {source.get('kind')!r}"
            return result
        result.update({"valid": True, "locator_only": True, "source": source["id"], "page": ev.get("page")})
        return result
    if not quote.strip():
        result["reason"] = "empty quote"
        return result
    wanted_page = ev.get("page")
    exact_hits = []
    normalized_hits = []
    for source in candidates:
        for page in source.get("pages", []):
            if wanted_page is not None and str(page.get("page")) != str(wanted_page):
                continue
            text = str(page.get("text") or "")
            if quote in text:
                exact_hits.append((source, page))
            if normalize_text(quote) in normalize_text(text):
                normalized_hits.append((source, page))
        for table in bundle.get("tables", []):
            if table.get("id") != source.get("id") and table.get("table") != source.get("id"):
                continue
            for record in table.get("records", []):
                if ev.get("row") is not None and str(record.get("row")) != str(ev.get("row")):
                    continue
                text = str(record.get("quote") or "")
                if quote in text:
                    exact_hits.append((source, {"page": ev.get("page", 1), "row": record.get("row")}))
                if normalize_text(quote) in normalize_text(text):
                    normalized_hits.append((source, {"page": ev.get("page", 1), "row": record.get("row")}))
    hits = exact_hits or normalized_hits
    if hits:
        source, locator = hits[0]
        result.update({"exact": bool(exact_hits), "normalized": bool(normalized_hits), "valid": True, "source": source["id"], "page": locator.get("page", ev.get("page", 1))})
        if locator.get("row") is not None:
            result["row"] = locator["row"]
        if len({source_item["id"] for source_item, _ in hits}) > 1 and not ev.get("source"):
            result.update({"valid": False, "ambiguity": "quote occurs in multiple sources; an explicit source is required", "reason": "ambiguous quote across multiple sources"})
        return result
    result["reason"] = "quote does not occur in the cited source/page/row"
    return result


def make_evidence(claim: str, evidence: dict[str, Any], element_type: str, element_id: str) -> dict[str, Any]:
    allowed = {k: v for k, v in evidence.items() if k not in ("valid", "exact", "normalized", "reason")}
    allowed.update({"claim": claim, "element_type": element_type, "element_id": element_id})
    return allowed


def label_supported(label: Any, evidence: dict[str, Any]) -> bool:
    return bool(normalize_text(label)) and normalize_text(label) in normalize_text(evidence.get("quote"))


def numbers_supported(text: Any, evidence: dict[str, Any]) -> tuple[bool, list[str]]:
    expected = NUMBER_RE.findall(str(text or ""))
    quote_numbers = set(NUMBER_RE.findall(str(evidence.get("quote") or "")))
    missing = [value for value in expected if value not in quote_numbers]
    return not missing, missing
