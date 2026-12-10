"""Canonical graph IR, conservative extraction, and evidence-gated validation."""
from __future__ import annotations

import json
import math
import re
from decimal import Decimal, InvalidOperation
import unicodedata
from pathlib import Path
from typing import Any

from .evidence import evidence_dict, label_supported, make_evidence, normalize_text, numbers_supported, resolve_evidence

EDGE_KINDS = {"activate", "inhibit", "bind", "modify", "transport", "contain", "sequence"}
KIND_ALIASES = {
    "activation": "activate", "activates": "activate", "promote": "activate", "promotes": "activate", "induce": "activate", "upregulate": "activate", "激活": "activate", "促进": "activate", "诱导": "activate", "上调": "activate",
    "inhibition": "inhibit", "inhibits": "inhibit", "suppress": "inhibit", "repress": "inhibit", "block": "inhibit", "downregulate": "inhibit", "抑制": "inhibit", "阻断": "inhibit", "下调": "inhibit",
    "binding": "bind", "binds": "bind", "interact": "bind", "interaction": "bind", "associate": "bind", "结合": "bind", "互作": "bind",
    "modification": "modify", "phosphorylate": "modify", "phosphorylation": "modify", "ubiquitinate": "modify", "acetylate": "modify", "methylate": "modify", "dephosphorylate": "modify", "修饰": "modify", "磷酸化": "modify", "泛素化": "modify", "乙酰化": "modify", "甲基化": "modify", "去磷酸化": "modify",
    "translocation": "transport", "transports": "transport", "translocate": "transport", "export": "transport", "import": "transport", "转运": "transport", "易位": "transport", "运输": "transport",
    "contains": "contain", "comprise": "contain", "include": "contain", "包含": "contain", "包括": "contain", "组成": "contain",
    "precedes": "sequence", "follows": "sequence", "then": "sequence", "随后": "sequence", "然后": "sequence", "先于": "sequence",
}


def stable_id(label: str, prefix: str, used: set[str]) -> str:
    normalized = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")[:36] or prefix
    candidate = f"{prefix}-{base}"
    index = 2
    while candidate in used:
        candidate = f"{prefix}-{base}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def canonical_kind(value: Any) -> str | None:
    phrase = normalize_text(value)
    kind = phrase.replace(" ", "_")
    if kind in EDGE_KINDS:
        return kind
    direct = KIND_ALIASES.get(kind) or KIND_ALIASES.get(phrase)
    if direct:
        return direct
    for action, verbs in globals().get("ACTIONS", {}).items():
        for verb in verbs:
            normalized_verb = normalize_text(verb)
            if phrase == normalized_verb or phrase.startswith(normalized_verb + " "):
                return action
    passive_words = list(PASSIVE_KINDS)
    passive = re.search(r"\b(" + "|".join(passive_words) + r")\b", phrase)
    if passive:
        return PASSIVE_KINDS[passive.group(1)]
    return None


PASSIVE_KINDS = {
    **dict.fromkeys(("activated", "stimulated", "upregulated", "promoted", "enhanced", "induced"), "activate"),
    **dict.fromkeys(("downregulated", "inhibited", "suppressed", "repressed", "blocked"), "inhibit"),
    **dict.fromkeys(("bound", "interacted", "associated", "complexed"), "bind"),
    **dict.fromkeys(("dephosphorylated", "phosphorylated", "ubiquitinated", "acetylated", "methylated"), "modify"),
    **dict.fromkeys(("transported", "translocated", "exported", "imported"), "transport"),
    **dict.fromkeys(("contained", "included", "comprised"), "contain"),
}
NOMINAL_KINDS = {"activation": "activate", "upregulation": "activate", "promotion": "activate", "inhibition": "inhibit", "downregulation": "inhibit", "suppression": "inhibit", "repression": "inhibit", "binding": "bind", "interaction": "bind", "phosphorylation": "modify", "dephosphorylation": "modify", "ubiquitination": "modify", "acetylation": "modify", "methylation": "modify", "translocation": "transport"}


def _negated_before(text: str) -> bool:
    before = text[-48:]
    if re.search(r"\b(?:never|no\s+longer|not|cannot|can\s+not|did\s+not|does\s+not|didn't|doesn't|fail(?:s|ed)?\s+to|without)\b[\w\s,()-]{0,24}$", before, re.I):
        return True
    return bool(re.search(r"(?:不再|从未|未|没有|无法|不能|不(?!仅|但))[\u4e00-\u9fff\w\s]{0,12}$", before))


FINITE_PREDICATE = re.compile(r"\b(?:is|are|was|were|be|been|being|has|have|had|does?|did|can|could|will|would|may|might|must|shall|should|regulates?|modulates?|controls?|mediates?|signals?|responds?|expresses?|localizes?|accumulates?|changes?|increases?|decreases?|reduces?|remains?|observed|measured|reported|showed|shows?|demonstrates?)\b|(?:位于|存在|表达|观察|测定|显示|表明|调节|介导|响应)", re.I)


def _predicate_matches(text: str) -> list[tuple[int, int]]:
    forms = set(PASSIVE_KINDS)
    for kind, verbs in globals().get("ACTIONS", {}).items():
        for verb in verbs:
            normalized = normalize_text(verb)
            if not normalized or " " not in normalized and not normalized.isascii():
                continue
            forms.add(normalized)
            last = normalized.rsplit(" ", 1)[-1]
            if last.isascii():
                if last.endswith("sses"):
                    base = last[:-2]
                elif last.endswith(("ates", "ites", "utes", "izes", "ises", "oses", "es")):
                    base = last[:-1]
                elif last.endswith("ies"):
                    base = last[:-3] + "y"
                else:
                    base = last[:-1] if last.endswith("s") else last
                forms.add(normalized.rsplit(" ", 1)[0] + " " + base if " " in normalized else base)
    for alias in KIND_ALIASES:
        normalized = normalize_text(alias)
        if normalized and not re.search(r"(?:ation|tion|sion|ment|ing|ence)$", normalized):
            forms.add(normalized)
    forms.update({"activate", "inhibit", "stimulate", "enhance", "induce", "bind", "transport", "contain", "modify", "phosphorylate", "dephosphorylate", "upregulate", "downregulate"})
    pattern = re.compile(r"(?<![a-z])(?:" + "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True) if form) + r")(?![a-z])")
    positions = [(match.start(), match.end()) for match in pattern.finditer(text)]
    positions.extend((match.start(), match.end()) for match in FINITE_PREDICATE.finditer(text))
    return sorted(set(positions))


def _starts_independent_clause(text: str) -> bool:
    for start, _ in _predicate_matches(text):
        subject = text[:start].strip()
        if not subject:
            continue
        if "," in subject and not re.match(r"\s*(?:and|then|but|while|whereas)\b", text):
            continue
        return True
    return False


def _evidence_clauses(quote: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"(?:[.!?。！？；;]\s*|\n+|,?\s*\b(?:but|however|whereas|while|although|though|because|since)\b\s*|但是|但|然而|因为|由于|尽管|虽然)", str(quote or "")) if part.strip()]
    clauses: list[str] = []
    for part in parts:
        start = 0
        for comma in re.finditer(r",\s+", part):
            if _starts_independent_clause(part[comma.end():]):
                clauses.append(part[start:comma.start()].strip())
                start = comma.end()
        if part[start:].strip():
            clauses.append(part[start:].strip())
    return clauses


def _has_negation(text: str) -> bool:
    return bool(re.search(r"\b(?:never|no\s+longer|not|cannot|can\s+not|fail(?:s|ed)?\s+to|without)\b", text, re.I) or re.search(r"(?:不再|从未|未|没有|无法|不能|不(?!仅|但))", text))


def _entity_position(text: str, label: str, start: int = 0, end: int | None = None, reverse: bool = False) -> int:
    pattern = re.escape(label)
    if label and re.match(r"[A-Za-z0-9_]", label[0]):
        pattern = r"(?<![A-Za-z0-9_])" + pattern
    if label and re.match(r"[A-Za-z0-9_]", label[-1]):
        pattern += r"(?![A-Za-z0-9_])"
    limit = len(text) if end is None else end
    matches = list(re.finditer(pattern, text[start:limit]))
    if not matches:
        return -1
    return start + (matches[-1] if reverse else matches[0]).start()


def _entity_regex(label: str) -> str:
    pattern = re.escape(label)
    if label and re.match(r"[A-Za-z0-9_]", label[0]):
        pattern = r"(?<![A-Za-z0-9_])" + pattern
    if label and re.match(r"[A-Za-z0-9_]", label[-1]):
        pattern += r"(?![A-Za-z0-9_])"
    return pattern


def _source_in_preceding_passive(text: str, src_label: str, active_start: int) -> bool:
    preceding = text[:active_start]
    passive = r"(?:" + "|".join(PASSIVE_KINDS) + r")\s+(?:[\w+./-]+\s+){0,2}by\s+"
    return bool(re.search(passive + _entity_regex(src_label) + r"\s*,?\s*(?:(?:and|then)\s+)?(?:[\w-]+ly\s+)?$", preceding))


def _nominal_reverse_details(text: str, verb: str, start: int, end: int, src_label: str, dst_label: str, source_position: int) -> tuple[bool, int]:
    if verb not in NOMINAL_KINDS or canonical_kind(verb) != NOMINAL_KINDS[verb] or source_position < end:
        return False, -1
    prefix = text[:start]
    if _negated_before(prefix) or re.search(r"\b(?:loss|lack|absence|reduction|decrease)\s+of\s+$|\b(?:decreased|reduced|diminished|lost)\s+$", prefix):
        return False, -1
    segment = text[end:]
    opening = re.match(r"\s+of\s+(?:the\s+)?", segment)
    if not opening:
        return False, -1
    remainder = segment[opening.end():]
    divided = re.match(r"(?P<targets>.+?)\s+by\s+(?P<agents>.+?)\s*$", remainder)
    if not divided:
        return False, -1

    def component_matches(region: str, wanted: str) -> bool:
        for component in re.split(r"\s+(?:and|or)\s+|,\s*", region):
            component = re.sub(r"^the\s+", "", component.strip())
            if normalize_text(component) == wanted:
                return True
        return False

    if not component_matches(divided.group("targets"), dst_label) or not component_matches(divided.group("agents"), src_label):
        return False, -1
    target_position = _entity_position(text, dst_label, end, source_position)
    return True, target_position


def _reverse_agent_supported(text: str, verb: str, start: int, end: int, source_position: int) -> bool:
    auxiliary = r"(?:is|was|were|are|be|been|being|gets?|got)"
    if re.search(r"\b" + auxiliary + r"\b", verb):
        has_auxiliary = True
    else:
        has_auxiliary = bool(re.search(r"\b" + auxiliary + r"\s+(?:[\w-]+\s+){0,2}$", text[:start]))
    if not has_auxiliary:
        return False
    if re.search(r"\bby$", verb):
        return True
    by_agent = re.search(r"\bby\s+", text[end:source_position])
    return by_agent is not None


def _relation_order_supported(src_label: str, dst_label: str, label: str, quote: str, direction: str) -> bool:
    verb = normalize_text(label)
    src, dst = normalize_text(src_label), normalize_text(dst_label)
    if not verb or not src or not dst:
        return False
    if direction == "both":
        return _relation_order_supported(src_label, dst_label, label, quote, "forward") or _relation_order_supported(src_label, dst_label, label, quote, "reverse")
    for clause in _evidence_clauses(quote):
        text = normalize_text(clause)
        predicate_positions = _predicate_matches(text)
        for match in re.finditer(re.escape(verb), text):
            start, end = match.span()
            if _negated_before(text[:start]):
                continue
            later_predicates = [position for position, _ in predicate_positions if position >= end]
            next_verb = min(later_predicates) if later_predicates else len(text) + 1
            boundaries = [end + item.start() for item in re.finditer(r"\s+(?:and|then|and then|as well as)\s+|同时|并且|以及", text[end:])]
            subject_boundary = max((boundary for boundary in boundaries if boundary < next_verb), default=-1)

            def belongs_to_later_proposition(position: int) -> bool:
                later_subject = text[subject_boundary:next_verb] if subject_boundary >= 0 else ""
                relative_auxiliary = re.search(r"\b(?:which|who|that)\s*$", later_subject) and re.match(r"(?:is|are|was|were|be|been|being)\b", text[next_verb:])
                return next_verb <= len(text) and subject_boundary < position < next_verb and subject_boundary >= 0 and not relative_auxiliary

            source_position = _entity_position(text, src, end)
            if direction == "reverse":
                nominal, nominal_target = _nominal_reverse_details(text, verb, start, end, src, dst, source_position)
                target_position = nominal_target if nominal else _entity_position(text, dst, 0, start, reverse=True)
                passive_ok = nominal or _reverse_agent_supported(text, verb, start, end, source_position)
                if target_position >= 0 and end <= source_position <= next_verb and not belongs_to_later_proposition(source_position) and passive_ok:
                    return True
            else:
                if _source_in_preceding_passive(text, src, start):
                    continue
                source_position = _entity_position(text, src, 0, start, reverse=True)
                target_position = _entity_position(text, dst, end)
                if source_position >= 0 and end <= target_position <= next_verb and not belongs_to_later_proposition(target_position):
                    return True
    return False


def _transmembrane_supported(node_label: str, quote: str) -> bool:
    label = normalize_text(node_label)
    if not label:
        return False
    entity = _entity_regex(label)
    direct_patterns = (
        entity + r"\s+(?:is|are|was|were|be|been)\s+(?:a\s+|an\s+)?(?:[\w-]+\s+){0,3}?transmembrane\b",
        entity + r"\s+(?:[\w-]+\s+){0,2}?span(?:s|ning)?\s+(?:the\s+)?membrane\b",
        entity + r"\s*(?:是|为)\s*(?:一种|一个)?\s*跨膜",
        r"\btransmembrane\s+(?:protein\s+)?" + entity + r"\b",
    )
    for clause in _evidence_clauses(quote):
        text = normalize_text(clause)
        for pattern in direct_patterns:
            for statement in re.finditer(pattern, text, re.I):
                spanning = re.search(r"transmembrane|span(?:s|ning)?\s+(?:the\s+)?membrane|跨膜", statement.group(0), re.I)
                if spanning is None:
                    continue
                prefix = text[:statement.start() + spanning.start()]
                if _negated_before(prefix) or re.search(r"\bnon\s*[-–—]?\s*$", prefix, re.I) or re.search(r"非\s*$", prefix):
                    continue
                return True
    return False


def _terminus_supported(terminus: str, zone_label: str, quote: str) -> bool:
    zone = _entity_regex(normalize_text(zone_label))
    letter = re.escape(terminus)
    patterns = (
        rf"\b{letter}\s*[-–—]?\s*(?:terminus|terminal(?:\s+(?:domain|region|tail))?)\s+(?:is|are|was|were|locali[sz](?:es|ed)|resid(?:es|ed))\s+(?:in|within|inside|on|to)?\s*(?:the\s+)?{zone}\b",
        rf"\b{letter}\s*端\s*(?:位于|定位于|在)\s*{zone}",
    )
    for clause in _evidence_clauses(quote):
        text = normalize_text(clause)
        for pattern in patterns:
            for match in re.finditer(pattern, text, re.I):
                if not _negated_before(text[:match.start()]) and not _has_negation(match.group(0)):
                    return True
    return False


def _zone_membership_supported(node_label: str, zone_label: str, quote: str) -> bool:
    node, zone = normalize_text(node_label), normalize_text(zone_label)
    for clause in _evidence_clauses(quote):
        text = normalize_text(clause)
        if node not in text or zone not in text:
            continue
        for predicate in re.finditer(r"\b(?:contains?|contained|includes?|included|holds?)\b|包含|含有", text):
            if _negated_before(text[:predicate.start()]):
                continue
            if text.rfind(zone, 0, predicate.start()) >= 0 and text.find(node, predicate.end()) >= 0:
                return True
        for predicate in re.finditer(r"\b(?:locat(?:ed|es|ing)|locali[sz](?:ed|es)|resid(?:es|ed)|present|found)\b|位于|定位于|存在于", text):
            tail = text[predicate.end():]
            if not _negated_before(text[:predicate.start()]) and text.rfind(node, 0, predicate.start()) >= 0 and re.match(r"\s*(?:in|within|inside|to|于|在)?\s*(?:the\s+)?" + re.escape(zone) + r"\b", tail):
                return True
        if re.search(re.escape(zone) + r"\s+" + re.escape(node) + r"\b", text) and not _has_negation(text):
            return True
        direct_location = re.escape(node) + r"\s+(?:is|are|was|were)\s+(?:a\s+|an\s+)?(?:[\w-]+\s+){0,3}?(?:on|in|within|inside)\s+(?:the\s+)?" + re.escape(zone) + r"\b"
        membrane_protein = re.escape(node) + r"\s+(?:is|are|was|were)\s+(?:a\s+|an\s+)?(?:transmembrane\s+|membrane-associated\s+)?membrane\s+protein\b" if zone == "membrane" else r"(?!)"
        if not _has_negation(text) and (re.search(direct_location, text) or re.search(membrane_protein, text)):
            return True
    return False


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        return Decimal(str(value).strip()).is_finite()
    except (InvalidOperation, ValueError, TypeError):
        return False


def _same_value(first: Any, second: Any) -> bool:
    if _is_number(first) and _is_number(second):
        try:
            return Decimal(str(first).strip()) == Decimal(str(second).strip())
        except (InvalidOperation, ValueError, TypeError):
            return False
    return normalize_text(first) == normalize_text(second) and bool(normalize_text(first))


def _render_float(value: Any) -> float | None:
    try:
        decimal = Decimal(str(value).strip())
        number = float(decimal)
        if not math.isfinite(number) or (decimal != 0 and number == 0):
            return None
        if decimal != 0:
            relative_error = abs((Decimal.from_float(number) - decimal) / decimal)
            if relative_error > Decimal("1e-12"):
                return None
        return number
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return None


def safe_unique_id(value: Any, prefix: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or prefix)).strip("-") or prefix
    if not (base[0].isalpha() or base[0] == "_"):
        base = f"{prefix}-{base}"
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def _find_record(evidence: Any, bundle: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    ev = evidence_dict(evidence)
    table_name = ev.get("table") or ev.get("source")
    row_no = ev.get("row")
    if table_name is None or row_no is None:
        return None, None
    target = normalize_text(table_name)
    target_stem = normalize_text(Path(str(table_name)).stem)
    matches = []
    for table in bundle.get("tables", []):
        identifiers = {normalize_text(table.get("id")), normalize_text(table.get("table")), normalize_text(Path(str(table.get("id"))).stem)}
        source = next((item for item in bundle.get("sources", []) if item.get("id") == table.get("id")), None)
        if source:
            identifiers.update((normalize_text(source.get("name")), normalize_text(Path(str(source.get("name"))).stem)))
        if target not in identifiers and target_stem not in identifiers:
            continue
        record = next((item for item in table.get("records", []) if str(item.get("row")) == str(row_no)), None)
        if record is not None:
            matches.append((table, record))
    return matches[0] if len(matches) == 1 else (None, None)


def _cell(record: dict[str, Any], column: Any) -> Any:
    values = record.get("values", {})
    if column in values:
        return values[column]
    matches = [key for key in values if normalize_text(key) == normalize_text(column)]
    return values[matches[0]] if len(matches) == 1 else None


def _record_reference(reference: Any, bundle: dict[str, Any], column: str | None = None) -> dict[str, Any]:
    ev = evidence_dict(reference)
    source_column = ev.get("column") or ev.get("field") or column
    table, record = _find_record(ev, bundle)
    if table is not None and record is not None:
        ev.update({"source": table["id"], "table": table["id"], "row": record["row"], "quote": record["quote"]})
    if source_column:
        ev["column"] = str(source_column)
        ev["field"] = str(source_column)
    return ev


def _header_evidence(table: dict[str, Any], bundle: dict[str, Any], series_column: str | None = None) -> dict[str, Any]:
    source = next((item for item in bundle.get("sources", []) if item.get("id") == table.get("id")), None)
    if source and table.get("delimiter") == "json" and series_column:
        token = json.dumps(series_column, ensure_ascii=False)
        for page in source.get("pages", []):
            if token in str(page.get("text") or ""):
                return {"source": table["id"], "page": page.get("page", 1), "field": series_column, "quote": token}
    if source:
        for page in source.get("pages", []):
            for line in str(page.get("text") or "").splitlines():
                if line.strip() and all(column in line for column in table.get("columns", [])):
                    return {"source": table["id"], "page": page.get("page", 1), "row": 1, "quote": line}
    quote = str(table.get("delimiter", ",")).join(str(c) for c in table.get("columns", []))
    if table.get("delimiter") == "json":
        quote = json.dumps(series_column or table.get("columns", []), ensure_ascii=False)
    return {"source": table.get("id"), "page": 1, "row": 1, "quote": quote}


def _canvas(raw: dict[str, Any]) -> tuple[int, int]:
    canvas = raw.get("canvas") if isinstance(raw.get("canvas"), dict) else {}
    width = raw.get("width", canvas.get("width", 1200))
    height = raw.get("height", canvas.get("height", 800))
    try:
        width = max(480, min(3000, int(float(width))))
        height = max(360, min(2400, int(float(height))))
    except (ValueError, TypeError):
        width, height = 1200, 800
    return width, height


def _normalize_series(item: dict[str, Any], series_index: int, bundle: dict[str, Any], used_series_ids: set[str], used_point_ids: set[str]) -> tuple[dict[str, Any] | None, list[dict[str, str]], list[dict[str, Any]]]:
    prefix = f"graph.series[{series_index}]"
    issues: list[dict[str, str]] = []
    evidence_rows: list[dict[str, Any]] = []
    name = str(item.get("name") or item.get("label") or "").strip()
    series_id = safe_unique_id(item.get("id") or f"s{series_index}", "s", used_series_ids)
    series_ev = resolve_evidence(item.get("evidence"), bundle) if item.get("evidence") else {}
    rows: list[dict[str, Any]] = []
    for row_index, point in enumerate(item.get("rows") or item.get("points") or item.get("data") or [], 1):
        field_prefix = f"{prefix}.rows[{row_index}]"
        y_value = point.get("y") if isinstance(point, dict) and point.get("y") is not None else point.get("value") if isinstance(point, dict) else None
        if not isinstance(point, dict) or not _is_number(y_value):
            issues.append({"field": field_prefix, "reason": "point is not an object with a finite numeric y/value; removed"})
            continue
        x_value = point.get("x") if point.get("x") is not None else point.get("category", point.get("label"))
        ev = _record_reference(point.get("evidence") or point.get("source"), bundle, str(point.get("column") or name or "y"))
        table, record = _find_record(ev, bundle)
        y_column = ev.get("column")
        if table is None or record is None or not y_column:
            issues.append({"field": field_prefix, "reason": "data point lacks a resolvable table/row/column reference; removed"})
            continue
        actual_y = _cell(record, y_column)
        if not _is_number(actual_y) or not _same_value(y_value, actual_y):
            issues.append({"field": field_prefix, "reason": f"declared y {y_value!r} does not equal source cell {table['id']}!{y_column}[{record['row']}]={actual_y!r}; removed"})
            continue
        ev = resolve_evidence(ev, bundle)
        if not ev.get("valid") or not numbers_supported(str(actual_y), ev)[0]:
            issues.append({"field": field_prefix, "reason": "source cell raw numeric text cannot be verified verbatim in its source row; removed"})
            continue
        x_column = ev.get("x_column") or point.get("x_column")
        if x_column:
            actual_x = _cell(record, x_column)
            x_candidates = [x_column] if _same_value(x_value, actual_x) else []
        else:
            x_candidates = [column for column in record.get("values", {}) if column != y_column and _same_value(x_value, _cell(record, column))]
            actual_x = _cell(record, x_candidates[0]) if len(x_candidates) == 1 else None
        if len(x_candidates) != 1 or actual_x is None or not _same_value(x_value, actual_x):
            issues.append({"field": field_prefix, "reason": "x value does not resolve uniquely to a source column/cell; provide x_column; removed"})
            continue
        x_column = str(x_candidates[0])
        ev["x_column"] = x_column
        render_y = _render_float(actual_y)
        render_x = _render_float(actual_x) if _is_number(actual_x) else None
        if render_y is None or (_is_number(actual_x) and render_x is None):
            issues.append({"field": field_prefix, "reason": "source value exceeds finite rendering range, underflows to zero, or loses material precision; explicit source-supported rescaling is required"})
            continue
        point_id = safe_unique_id(point.get("id") or f"{series_id}-row-{record['row']}", "p", used_point_ids)
        normalized_point = {"id": point_id, "x": render_x if _is_number(actual_x) else str(actual_x), "x_raw": str(actual_x), "y": render_y, "y_raw": str(actual_y), "column": str(y_column), "x_column": x_column, "evidence": ev}
        evidence_rows.append(make_evidence(f"data {name}: x={actual_x}, y={actual_y}", ev, "data", point_id))

        if point.get("err") is not None:
            error_label = str(item.get("error_label") or "").strip()
            error_reference = point.get("err_source") if isinstance(point.get("err_source"), dict) else {}
            source_reference = point.get("source") if isinstance(point.get("source"), dict) else {}
            error_column = error_reference.get("column") or source_reference.get("error_column") or point.get("error_column")
            candidate_columns = [error_column] if error_column else [column for column in record.get("values", {}) if column not in (y_column, x_column) and error_label and normalize_text(error_label) in normalize_text(column) and _same_value(point.get("err"), _cell(record, column))]
            actual_error = _cell(record, candidate_columns[0]) if len(candidate_columns) == 1 and candidate_columns[0] else None
            error_ev = _record_reference({"table": table["id"], "row": record["row"], "column": candidate_columns[0]}, bundle) if actual_error is not None else {}
            error_ev = resolve_evidence(error_ev, bundle) if error_ev else {}
            error_header = resolve_evidence(_header_evidence(table, bundle, str(candidate_columns[0])), bundle) if actual_error is not None else {}
            error_ok = bool(error_label) and _is_number(actual_error) and _same_value(point.get("err"), actual_error) and error_ev.get("valid") and error_header.get("valid") and label_supported(error_label, error_header) and numbers_supported(str(actual_error), error_ev)[0]
            if not error_ok:
                issues.append({"field": f"{field_prefix}.err", "reason": "error value/meaning cannot be bound to one source error column and source-supported error_label; error bar omitted"})
            else:
                render_error = _render_float(actual_error)
                if render_error is None:
                    issues.append({"field": f"{field_prefix}.err", "reason": "error value exceeds finite rendering range or loses material precision; error bar omitted"})
                else:
                    normalized_point.update({"err": render_error, "err_raw": str(actual_error), "error_column": str(candidate_columns[0]), "error_evidence": error_ev, "error_label": error_label, "error_label_evidence": error_header})
                    evidence_rows.append(make_evidence(f"error value {error_label}={actual_error} for {name}", error_ev, "error_value", point_id))
        if point.get("n") is not None:
            n_column = point.get("n_column") or (point.get("source") or {}).get("n_column") if isinstance(point.get("source"), dict) else point.get("n_column")
            actual_n = _cell(record, n_column) if n_column else None
            if actual_n is not None and _same_value(point.get("n"), actual_n) and numbers_supported(str(actual_n), ev)[0]:
                normalized_point["n"] = actual_n
                normalized_point["n_column"] = n_column
                evidence_rows.append(make_evidence(f"sample size n={actual_n} for {name}", ev, "sample_size", point_id))
            else:
                issues.append({"field": f"{field_prefix}.n", "reason": "sample size lacks an explicit matching n_column; n omitted"})
        rows.append(normalized_point)
    if not name or not rows:
        issues.append({"field": prefix, "reason": "series has no name or no source-valid points; removed"})
        return None, issues, []
    if not series_ev.get("valid") or not label_supported(name, series_ev):
        issues.append({"field": prefix, "reason": "series name lacks valid header evidence; series removed"})
        return None, issues, []
    chart_type = item.get("chart_type") or "bar"
    if chart_type == "bar":
        x_keys = [format(Decimal(str(point.get("x_raw", point["x"]))).normalize(), "f") if _is_number(point.get("x_raw", point["x"])) else normalize_text(point.get("x_raw", point["x"])) for point in rows]
        duplicates = sorted({key for key in x_keys if x_keys.count(key) > 1})
        if duplicates:
            issues.append({"field": f"{prefix}.rows.x", "reason": f"duplicate x values in one bar series would occlude marks: {duplicates}; provide an explicit replicate/category mapping or choose a non-bar representation"})
            return None, issues, []
    series = {"id": series_id, "name": name, "rows": rows, "evidence": series_ev}
    chart_type = item.get("chart_type")
    if chart_type in ("bar", "line", "scatter"):
        series["chart_type"] = chart_type
    elif chart_type is not None:
        issues.append({"field": f"{prefix}.chart_type", "reason": "unknown chart type; renderer default used"})
    color = item.get("color")
    if color:
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(color)):
            series["color"] = str(color).upper()
        else:
            issues.append({"field": f"{prefix}.color", "reason": "color must be #RRGGBB; palette fallback used"})
    evidence_rows.append(make_evidence(f"series/legend {name}", series_ev, "legend", series_id))
    error_rows = [point for point in rows if point.get("err") is not None]
    if error_rows:
        series["error_label"] = error_rows[0]["error_label"]
        series["error_evidence"] = error_rows[0]["error_label_evidence"]
        evidence_rows.append(make_evidence(f"error bar meaning {series['error_label']} for {name}", series["error_evidence"], "error_meaning", series_id))
    return series, issues, evidence_rows


def _normalize_encodings(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Validate explicit data-to-visual mappings without inventing scales or defaults."""
    result: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    entries = raw if isinstance(raw, list) else []
    used: set[str] = set()
    for index, item in enumerate(entries, 1):
        field_name = f"graph.encodings[{index}]"
        if not isinstance(item, dict):
            issues.append({"field": field_name, "reason": "visual encoding is not an object; removed"})
            continue
        target = normalize_text(item.get("target")).replace("nodes", "node").replace("edges", "edge")
        channel = normalize_text(item.get("channel")).replace("-", "_").replace(" ", "_")
        channel = {"node_fill": "fill", "node_size": "scale", "size": "scale", "edge_stroke_width": "stroke_width", "linewidth": "stroke_width", "line_width": "stroke_width"}.get(channel, channel)
        allowed = (target == "node" and channel in {"fill", "scale"}) or (target == "edge" and channel == "stroke_width")
        field = str(item.get("field") or "").strip()
        domain, visual_range = item.get("domain"), item.get("range")
        numbers = [_render_float(value) for value in domain] if isinstance(domain, list) else []
        valid_domain = len(numbers) == 2 and all(value is not None for value in numbers) and numbers[0] < numbers[1]
        valid_range = isinstance(visual_range, list) and len(visual_range) >= 2
        if valid_range and channel == "fill":
            valid_range = all(isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value) for value in visual_range)
        elif valid_range:
            valid_range = all(_render_float(value) is not None for value in visual_range)
        if not allowed or not field or not valid_domain or not valid_range or normalize_text(item.get("scale") or "linear") != "linear":
            issues.append({"field": field_name, "reason": "encoding requires target/channel, a source field, an increasing two-value numeric domain, a compatible range and linear scale; removed"})
            continue
        encoding_id = safe_unique_id(item.get("id") or f"encoding-{index}", "encoding", used)
        normalized = {"id": encoding_id, "target": target, "channel": channel, "field": field, "scale": "linear", "domain": numbers, "range": visual_range, "missing": "not_reported"}
        if item.get("label"):
            normalized["label"] = str(item["label"])
        if item.get("unit"):
            normalized["unit"] = str(item["unit"])
        result.append(normalized)
    return result, issues


def _normalize_visual_data(item: dict[str, Any], element_id: str, field_prefix: str, bundle: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[dict[str, Any]]]:
    values: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    evidence_rows: list[dict[str, Any]] = []
    for index, entry in enumerate(item.get("data_values") or [], 1):
        location = f"{field_prefix}.data_values[{index}]"
        if not isinstance(entry, dict) or not entry.get("field"):
            issues.append({"field": location, "reason": "visual data requires a field and exact table/row/column evidence; removed"})
            continue
        field = str(entry["field"])
        ev = _record_reference(entry.get("evidence") or entry.get("source"), bundle, field)
        table, record = _find_record(ev, bundle)
        column = ev.get("column") or field
        if normalize_text(field) != normalize_text(column):
            issues.append({"field": location, "reason": f"visual field {field!r} must match its source column {column!r}; use encoding.label for display wording; removed"})
            continue
        actual = _cell(record, column) if record is not None else None
        declared = entry.get("value", actual)
        if table is None or record is None or not _is_number(actual) or not _same_value(declared, actual):
            issues.append({"field": location, "reason": "visual data value does not resolve to the declared numeric source table/row/column; removed"})
            continue
        ev = resolve_evidence(ev, bundle)
        if not ev.get("valid") or not numbers_supported(str(actual), ev)[0]:
            issues.append({"field": location, "reason": "visual data source row or numeric text could not be verified verbatim; removed"})
            continue
        normalized = {"field": field, "value": _render_float(actual), "evidence": ev}
        if normalized["value"] is None:
            issues.append({"field": location, "reason": "visual data exceeds finite rendering range or loses precision; removed"})
            continue
        values.append(normalized)
        evidence_rows.append(make_evidence(f"visual encoding {field}={actual} for {element_id}", ev, "visual_data", element_id))
    return values, issues, evidence_rows


def normalize_graph(raw: dict[str, Any], bundle: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]], list[str], list[dict[str, Any]]]:
    issues: list[dict[str, str]] = []
    uncertainty: list[str] = []
    evidence_rows: list[dict[str, Any]] = []
    raw = dict(raw or {})
    raw_extraction_issues = [dict(item) for item in raw.get("extraction_issues") or [] if isinstance(item, dict) and item.get("reason")]
    for item in raw_extraction_issues:
        issues.append(dict(item))
    raw_kind = normalize_text(raw.get("kind") or raw.get("graph_type") or raw.get("workorder") or raw.get("mode"))
    has_series = bool(raw.get("series"))
    kind = "chart" if has_series or raw_kind in ("chart", "data", "source_value_chart") else "pathway" if raw_kind in ("pathway", "mechanism", "biological_mechanism_pathway") else "edit" if raw_kind in ("edit", "source_edit") or raw.get("operations") or raw.get("edits") else "concept"
    width, height = _canvas(raw)
    encodings, encoding_issues = _normalize_encodings(raw.get("encodings"))
    issues.extend(encoding_issues)
    raw_metadata = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    extraction = str(raw.get("extraction") or raw_metadata.get("extraction") or "agent_or_structured")
    graph: dict[str, Any] = {"case_id": bundle["case_id"], "kind": kind, "title": str(raw.get("title") or "Source-bound scientific figure"), "width": width, "height": height, "canvas": {"width": width, "height": height}, "language": raw.get("language", "auto"), "extraction": extraction, "extraction_issues": raw_extraction_issues, "nodes": [], "edges": [], "series": [], "axes": raw.get("axes") or {}, "annotations": [], "zones": [], "encodings": encodings, "contract_values": raw.get("contract_values") if isinstance(raw.get("contract_values"), dict) else {}, "legend": raw.get("legend", True), "metadata": {"extraction": extraction}}
    zone_strings: list[str] = []
    if isinstance(raw_metadata.get("review"), dict):
        graph["metadata"]["review"] = dict(raw_metadata["review"])
    used_zone_ids: set[str] = set()
    used_zone_labels: set[str] = set()
    zone_id_aliases: dict[str, str] = {}
    for zone_index, zone in enumerate(raw.get("zones") or [], 1):
        if isinstance(zone, str):
            zone_strings.append(zone)
            continue
        if not isinstance(zone, dict):
            continue
        label = str(zone.get("label") or zone.get("name") or "").strip()
        ev = resolve_evidence(zone.get("evidence"), bundle)
        if not label or not ev.get("valid") or not label_supported(label, ev):
            issues.append({"field": f"graph.zones[{zone_index}]", "reason": "compartment label lacks a valid source quote containing the label; zone removed"})
            continue
        if normalize_text(label) in used_zone_labels:
            issues.append({"field": f"graph.zones[{zone_index}].label", "reason": "duplicate compartment label would make layout mapping ambiguous; zone removed"})
            continue
        zone_id = safe_unique_id(zone.get("id") or f"zone-{zone_index}", "zone", used_zone_ids)
        used_zone_labels.add(normalize_text(label))
        if zone.get("id"):
            zone_id_aliases[normalize_text(zone["id"])] = zone_id
        normalized_zone = {"id": zone_id, "label": label, "evidence": ev}
        graph["zones"].append(normalized_zone)
        evidence_rows.append(make_evidence(f"compartment {label}", ev, "compartment", normalized_zone["id"]))
    used_ids: set[str] = set()
    reference_ids: dict[str, list[str]] = {}
    exact_entity_ids: dict[str, list[str]] = {}

    def add_reference(value: Any, node_id: str) -> None:
        key = normalize_text(value)
        if key and node_id not in reference_ids.setdefault(key, []):
            reference_ids[key].append(node_id)

    raw_nodes = raw.get("nodes") or raw.get("entities") or []
    allowed_pathway_types = {"gene", "protein", "complex", "cell", "compartment", "entity"}
    for index, item in enumerate(raw_nodes, 1):
        if not isinstance(item, dict):
            issues.append({"field": f"graph.nodes[{index}]", "reason": "node is not an object and was removed"})
            continue
        label = str(item.get("label") or item.get("name") or "").strip()
        ev = resolve_evidence(item.get("evidence") or item.get("source"), bundle)
        if not label or not ev.get("valid") or not label_supported(label, ev):
            issues.append({"field": f"graph.nodes[{index}]", "reason": f"node {label or index!r} lacks a valid source quote containing its exact label; removed"})
            continue
        numbers_ok, missing_numbers = numbers_supported(label, ev)
        if not numbers_ok:
            issues.append({"field": f"graph.nodes[{index}]", "reason": f"node label numbers absent from evidence: {missing_numbers}; removed"})
            continue
        original_id = str(item.get("id") or "")
        node_id = safe_unique_id(original_id or f"n-{label}", "n", used_ids)
        node_type = normalize_text(item.get("type") or item.get("kind") or "entity").replace(" ", "_")
        if kind == "pathway" and node_type not in allowed_pathway_types:
            issues.append({"field": f"graph.nodes[{index}].type", "reason": f"unsupported biological entity type {node_type!r}; retained as unresolved entity"})
            node_type = "entity"
        if kind == "pathway" and node_type == "entity":
            uncertainty.append(f"Entity {label} has no resolved gene/protein/complex/cell/compartment type; its diamond shape marks this uncertainty.")
        node = {"id": node_id, "label": label, "type": node_type, "evidence": ev}
        for key in ("shape", "italic", "x", "y"):
            if item.get(key) is not None:
                node[key] = item[key]
        for key in ("canonical_name", "species", "state"):
            value = item.get(key)
            if value is not None and str(value).strip():
                if label_supported(value, ev):
                    node[key] = str(value).strip()
                else:
                    issues.append({"field": f"graph.nodes[{index}].{key}", "reason": "normalized identity/state text is absent from the entity evidence; omitted without changing the source label"})
        aliases = item.get("aliases") if isinstance(item.get("aliases"), list) else []
        retained_aliases = []
        for alias in aliases:
            if isinstance(alias, str) and alias.strip() and label_supported(alias, ev) and normalize_text(alias) != normalize_text(label):
                retained_aliases.append(alias.strip())
            else:
                issues.append({"field": f"graph.nodes[{index}].aliases", "reason": f"alias {alias!r} lacks entity-specific source evidence or duplicates the display label; omitted"})
        if retained_aliases:
            node["aliases"] = list(dict.fromkeys(retained_aliases))
        if isinstance(item.get("database_ids"), dict):
            identifiers = {str(key): str(value) for key, value in item["database_ids"].items() if str(value).strip() and label_supported(value, ev)}
            if identifiers:
                node["database_ids"] = identifiers
            if len(identifiers) != len(item["database_ids"]):
                issues.append({"field": f"graph.nodes[{index}].database_ids", "reason": "one or more database identifiers lack exact source evidence and were omitted"})
        zone_value = item.get("zone") or item.get("compartment")
        if zone_value:
            matched_zone = next((zone for zone in graph["zones"] if zone["id"] == zone_id_aliases.get(normalize_text(zone_value), zone_value) or normalize_text(zone["label"]) == normalize_text(zone_value)), None)
            zone_label = matched_zone["label"] if matched_zone else str(zone_value)
            zone_ev = resolve_evidence(item.get("zone_evidence"), bundle) if item.get("zone_evidence") else ev
            if zone_ev.get("valid") and label_supported(label, zone_ev) and label_supported(zone_label, zone_ev) and _zone_membership_supported(label, zone_label, str(zone_ev.get("quote") or "")):
                node["zone"] = zone_label
                node["zone_evidence"] = zone_ev
            else:
                issues.append({"field": f"graph.nodes[{index}].zone", "reason": "node-specific evidence lacks an unnegated containment/location relation or direct compartment modifier; compartment left unassigned"})
        if item.get("transmembrane") is True:
            topology_ev = resolve_evidence(item.get("topology_evidence"), bundle) if item.get("topology_evidence") else ev
            topology_text = str(topology_ev.get("quote") or "")
            if topology_ev.get("valid") and label_supported(label, topology_ev) and _transmembrane_supported(label, topology_text):
                node["transmembrane"] = True
                node["topology_evidence"] = topology_ev
                evidence_rows.append(make_evidence(f"entity {label} is transmembrane", topology_ev, "topology", node_id))
                if isinstance(item.get("termini"), dict):
                    termini = {}
                    for terminus in ("N", "C"):
                        zone_name = item["termini"].get(terminus)
                        if zone_name and label_supported(zone_name, topology_ev) and _terminus_supported(terminus, str(zone_name), topology_text):
                            termini[terminus] = str(zone_name)
                        elif zone_name:
                            issues.append({"field": f"graph.nodes[{index}].termini.{terminus}", "reason": "terminus orientation lacks explicit topology evidence; omitted"})
                    if termini:
                        node["termini"] = termini
            else:
                issues.append({"field": f"graph.nodes[{index}].transmembrane", "reason": "transmembrane topology requires explicit source evidence containing the entity and transmembrane/spanning statement; ordinary membrane placement retained"})
        visual_values, visual_issues, visual_evidence = _normalize_visual_data(item, node_id, f"graph.nodes[{index}]", bundle)
        issues.extend(visual_issues)
        evidence_rows.extend(visual_evidence)
        if visual_values:
            node["data_values"] = visual_values
        graph["nodes"].append(node)
        if original_id:
            add_reference(original_id, node_id)
            if node_id not in exact_entity_ids.setdefault(original_id, []):
                exact_entity_ids[original_id].append(node_id)
        add_reference(label, node_id)
        add_reference(node_id, node_id)
        for alias in node.get("aliases", []):
            add_reference(alias, node_id)
        evidence_rows.append(make_evidence(f"entity {label}", ev, "entity", node_id))
        if node.get("zone"):
            evidence_rows.append(make_evidence(f"entity {label} located in {node['zone']}", node["zone_evidence"], "compartment_membership", node_id))

    for label in zone_strings:
        supporting_node = next((node for node in graph["nodes"] if label_supported(label, node["evidence"])), None)
        if supporting_node is None:
            issues.append({"field": "graph.zones", "reason": f"compartment {label!r} has no exact supporting entity quote; zone removed"})
            continue
        if normalize_text(label) in used_zone_labels:
            issues.append({"field": "graph.zones", "reason": f"duplicate compartment {label!r}; zone removed"})
            continue
        zone = {"id": safe_unique_id(f"zone-{len(graph['zones']) + 1}", "zone", used_zone_ids), "label": label, "evidence": supporting_node["evidence"]}
        used_zone_labels.add(normalize_text(label))
        graph["zones"].append(zone)
        evidence_rows.append(make_evidence(f"compartment {label}", supporting_node["evidence"], "compartment", zone["id"]))

    raw_edges = raw.get("edges") or raw.get("relations") or []
    used_edge_ids: set[str] = set()
    for index, item in enumerate(raw_edges, 1):
        if not isinstance(item, dict):
            issues.append({"field": f"graph.edges[{index}]", "reason": "edge is not an object and was removed"})
            continue
        src_value = item.get("src", item.get("from", item.get("source_id", item.get("source") if item.get("target") is not None else None)))
        dst_value = item.get("dst", item.get("to", item.get("target", item.get("target_id"))))
        src_candidates = exact_entity_ids.get(str(src_value), reference_ids.get(normalize_text(src_value), []))
        dst_candidates = exact_entity_ids.get(str(dst_value), reference_ids.get(normalize_text(dst_value), []))
        relation_kind = canonical_kind(item.get("kind") or item.get("type") or item.get("relation") or item.get("verb"))
        ev = resolve_evidence(item.get("evidence") or item.get("provenance"), bundle)
        if len(src_candidates) != 1 or len(dst_candidates) != 1:
            issues.append({"field": f"graph.edges[{index}]", "reason": f"relation endpoint reference is missing or ambiguous (src matches={len(src_candidates)}, dst matches={len(dst_candidates)}); use a unique entity id; removed"})
            continue
        src, dst = src_candidates[0], dst_candidates[0]
        if src == dst:
            issues.append({"field": f"graph.edges[{index}]", "reason": "self-referential relations require an explicit reviewed self-loop representation; removed rather than guessed"})
            continue
        if relation_kind not in EDGE_KINDS:
            issues.append({"field": f"graph.edges[{index}]", "reason": f"unsupported relation kind {item.get('kind') or item.get('type')!r}; removed"})
            continue
        if not ev.get("valid"):
            issues.append({"field": f"graph.edges[{index}]", "reason": "relation has no valid source quote; removed"})
            continue
        label = str(item.get("label") or item.get("verb") or "").strip()
        if not label:
            candidates = []
            for action, verbs in ACTIONS.items():
                if action != relation_kind:
                    continue
                for verb in verbs:
                    for match in re.finditer(re.escape(verb), str(ev.get("quote") or ""), re.I):
                        if not _negated_before(normalize_text(ev["quote"])[:match.start()]):
                            candidates.append(ev["quote"][match.start():match.end()])
            unique_candidates = list({normalize_text(candidate): candidate for candidate in candidates}.values())
            if len(unique_candidates) == 1:
                label = unique_candidates[0]
        if not label or not label_supported(label, ev):
            issues.append({"field": f"graph.edges[{index}]", "reason": "edge lacks an exact source verb/label; removed"})
            continue
        if canonical_kind(label) != relation_kind:
            issues.append({"field": f"graph.edges[{index}].kind", "reason": f"edge kind {relation_kind!r} contradicts source label {label!r}; removed"})
            continue
        numbers_ok, missing_numbers = numbers_supported(label, ev)
        if not numbers_ok:
            issues.append({"field": f"graph.edges[{index}]", "reason": f"edge label numbers absent from evidence: {missing_numbers}; removed"})
            continue
        direction_input = str(item.get("direction") or "forward").lower()
        if direction_input not in {"forward", "reverse", "backward", "both"}:
            issues.append({"field": f"graph.edges[{index}].direction", "reason": f"unsupported direction {direction_input!r}; removed rather than defaulting to forward"})
            continue
        if direction_input == "both" and relation_kind != "bind":
            issues.append({"field": f"graph.edges[{index}].direction", "reason": "direction=both is reserved for non-directional binding; removed"})
            continue
        semantic_direction = "both" if relation_kind == "bind" else "reverse" if direction_input in ("reverse", "backward") else "forward"
        node_by_id = {node["id"]: node for node in graph["nodes"]}
        if not _relation_order_supported(node_by_id[src]["label"], node_by_id[dst]["label"], label, str(ev.get("quote") or ""), semantic_direction):
            issues.append({"field": f"graph.edges[{index}].direction", "reason": "source quote does not support the declared subject/object direction or contains a negated relation; removed"})
            continue
        if semantic_direction == "reverse":
            # src/dst are semantic agent/target throughout IR; reverse describes only source syntax.
            direction = "reverse"
        elif semantic_direction == "both":
            direction = "both"
        else:
            direction = "forward"
        edge_id = safe_unique_id(item.get("id") or f"e{index}", "e", used_edge_ids)
        edge = {"id": edge_id, "src": src, "dst": dst, "kind": relation_kind, "direction": direction, "label": label, "evidence": ev}
        if relation_kind == "modify":
            subtype = str(item.get("subtype") or label).strip()
            if label_supported(subtype, ev):
                edge["subtype"] = subtype
        visual_values, visual_issues, visual_evidence = _normalize_visual_data(item, edge_id, f"graph.edges[{index}]", bundle)
        issues.extend(visual_issues)
        evidence_rows.extend(visual_evidence)
        if visual_values:
            edge["data_values"] = visual_values
        graph["edges"].append(edge)
        evidence_rows.append(make_evidence(f"relation {src} {relation_kind} {dst}", ev, "relation", edge_id))

    used_series_ids: set[str] = set()
    used_point_ids: set[str] = set()
    used_series_names: set[str] = set()
    for series_index, item in enumerate(raw.get("series") or [], 1):
        if not isinstance(item, dict):
            issues.append({"field": f"graph.series[{series_index}]", "reason": "series is not an object and was removed"})
            continue
        series, series_issues, series_evidence = _normalize_series(item, series_index, bundle, used_series_ids, used_point_ids)
        issues.extend(series_issues)
        if series is None:
            continue
        if normalize_text(series["name"]) in used_series_names:
            issues.append({"field": f"graph.series[{series_index}].name", "reason": "duplicate series name would make legend mapping ambiguous; series removed"})
            continue
        used_series_names.add(normalize_text(series["name"]))
        graph["series"].append(series)
        evidence_rows.extend(series_evidence)

    target_lookup: dict[str, list[str]] = {}
    for retained_node in graph["nodes"]:
        target_lookup.setdefault(normalize_text(retained_node["id"]), []).append(retained_node["label"])
        target_lookup.setdefault(normalize_text(retained_node["label"]), []).append(retained_node["label"])
    for retained_series in graph["series"]:
        target_lookup.setdefault(normalize_text(retained_series["id"]), []).append(retained_series["name"])
        target_lookup.setdefault(normalize_text(retained_series["name"]), []).append(retained_series["name"])
        for point in retained_series["rows"]:
            category_labels = [str(point.get("x_raw", point["x"]))]
            target_lookup.setdefault(normalize_text(point["id"]), []).extend(category_labels)
            target_lookup.setdefault(normalize_text(point.get("x_raw", point["x"])), []).extend(category_labels)
    used_annotation_ids: set[str] = set()
    for index, item in enumerate(raw.get("annotations") or [], 1):
        if not isinstance(item, dict) or not item.get("text"):
            continue
        ev = resolve_evidence(item.get("evidence"), bundle)
        raw_targets = item.get("targets", item.get("target"))
        targets = [str(value) for value in raw_targets] if isinstance(raw_targets, list) else [str(raw_targets)] if raw_targets is not None else []
        target_labels = list(dict.fromkeys(label for target in targets for label in target_lookup.get(normalize_text(target), [])))
        is_significance = bool(re.search(r"(?:significan|p\s*[<>=]|\*+|显著)", str(item.get("text")), re.I))
        target_ok = bool(targets) and all(normalize_text(target) in target_lookup for target in targets) and (not is_significance or len(targets) >= 2)
        target_quotes_ok = bool(target_labels) and all(label_supported(label, ev) for label in target_labels)
        if not ev.get("valid") or not label_supported(item["text"], ev) or not target_ok or not target_quotes_ok:
            issues.append({"field": f"graph.annotations[{index}]", "reason": "annotation requires exact text evidence plus source-mentioned valid targets; significance needs at least two targets; removed"})
            continue
        annotation_id = safe_unique_id(item.get("id") or f"a{index}", "a", used_annotation_ids)
        annotation = {"id": annotation_id, "text": str(item["text"]), "targets": targets, "evidence": ev}
        for coordinate in ("x", "y"):
            if item.get(coordinate) is not None:
                annotation[coordinate] = item[coordinate]
        graph["annotations"].append(annotation)
        evidence_rows.append(make_evidence(f"annotation {item['text']} for {','.join(targets)}", ev, "annotation", annotation_id))

    if kind == "chart":
        generic_axis_labels = {"value", "values", "x", "y", "category", "categories", "数值", "类别"}
        normalized_axes = {}
        raw_axes = raw.get("axes") if isinstance(raw.get("axes"), dict) else {}
        actual_axis_columns = {"x": {normalize_text(point["x_column"]) for series in graph["series"] for point in series["rows"]}, "y": {normalize_text(point["column"]) for series in graph["series"] for point in series["rows"]}}
        for axis in ("x", "y"):
            settings = raw_axes.get(axis) if isinstance(raw_axes.get(axis), dict) else {}
            label = str(settings.get("label") or "").strip()
            ev = resolve_evidence(settings.get("evidence"), bundle) if settings.get("evidence") else {}
            if label and label.casefold() not in generic_axis_labels and (len(actual_axis_columns[axis]) != 1 or normalize_text(label) not in actual_axis_columns[axis]):
                issues.append({"field": f"graph.axes.{axis}.label", "reason": f"axis label {label!r} does not match the actual mapped source column(s); generic axis label used"})
                label = "Value" if axis == "y" else "Category"
            if label and label.casefold() not in generic_axis_labels and (not ev.get("valid") or not label_supported(label, ev)):
                for retained_series in graph["series"]:
                    candidate = retained_series["evidence"]
                    if label_supported(label, candidate):
                        ev = candidate
                        break
            if label and label.casefold() not in generic_axis_labels and (not ev.get("valid") or not label_supported(label, ev)):
                issues.append({"field": f"graph.axes.{axis}.label", "reason": f"axis label {label!r} lacks exact source evidence; generic axis label used"})
                label = "Value" if axis == "y" else "Category"
            if not label:
                label = graph["series"][0]["name"] if axis == "y" and len(graph["series"]) == 1 else "Value" if axis == "y" else "Category"
                if graph["series"] and label == graph["series"][0]["name"]:
                    ev = graph["series"][0]["evidence"]
            unit = str(settings.get("unit") or "").strip()
            if unit and (not ev.get("valid") or not label_supported(unit, ev)):
                issues.append({"field": f"graph.axes.{axis}.unit", "reason": f"axis unit {unit!r} lacks exact source evidence; unit removed"})
                unit = ""
            axis_value = {"label": label, "evidence": ev}
            if unit:
                axis_value["unit"] = unit
            normalized_axes[axis] = axis_value
            if label.casefold() not in generic_axis_labels and ev.get("valid"):
                evidence_rows.append(make_evidence(f"{axis}-axis label {label}", ev, "axis", axis))
        graph["axes"] = normalized_axes

    if kind == "chart" and not graph["series"]:
        issues.append({"field": "graph.series", "reason": "chart has no source-valid data series"})
    if kind in ("concept", "pathway") and not graph["nodes"]:
        issues.append({"field": "graph.nodes", "reason": "diagram has no source-valid entities"})
    if kind in ("concept", "pathway") and graph["nodes"] and not graph["edges"]:
        uncertainty.append("No source-valid inter-entity relations were available; the figure shows entities only.")
    if kind == "pathway" and graph["zones"] and any(not node.get("zone") for node in graph["nodes"]):
        uncertainty.append("One or more entities have no source-supported compartment; they are isolated in 'Compartment not specified', not assigned by biological plausibility.")
    for encoding in graph.get("encodings", []):
        elements = graph["nodes"] if encoding["target"] == "node" else graph["edges"]
        for element in elements:
            if not any(value.get("field") == encoding["field"] for value in element.get("data_values", [])):
                uncertainty.append(f"Visual encoding {encoding['id']} has no source-valid {encoding['field']} value for {element['id']}; fallback styling marks data as not reported.")
    if graph["metadata"]["extraction"] == "verb_patterns":
        uncertainty.append("Relations were extracted by conservative verb patterns; source sentences without an explicit supported verb were not inferred.")
    return graph, issues, uncertainty, evidence_rows


EN = r"[A-Za-z0-9][A-Za-z0-9_+./-]*(?:\s+[A-Za-z0-9][A-Za-z0-9_+./-]*){0,3}?"
ZH = r"[\u4e00-\u9fffA-Za-z0-9_+./-]{1,30}?"
ACTIONS = {
    "inhibit": ["downregulates", "suppresses", "inhibits", "represses", "blocks", "抑制", "阻断", "下调"],
    "activate": ["upregulates", "stimulates", "activates", "promotes", "enhances", "induces", "激活", "促进", "增强", "诱导", "上调"],
    "bind": ["interacts with", "associates with", "complexes with", "binds to", "binds", "结合", "互作"],
    "modify": ["dephosphorylates", "phosphorylates", "ubiquitinates", "acetylates", "methylates", "去磷酸化", "磷酸化", "泛素化", "乙酰化", "甲基化"],
    "transport": ["translocates", "transports", "exports", "imports", "转运", "易位", "运输"],
    "contain": ["consists of", "comprises", "contains", "includes", "包含", "包括"],
}


def _clean_entity(value: str) -> str:
    value = value.strip(" \t\n,.;:!?()[]{}")
    value = re.sub(r"^(?:the|a|an|and|then|thus|therefore|however|in addition|此外|然后|因此)\s+", "", value, flags=re.I)
    return value.strip()


def auto_concept(bundle: dict[str, Any], pathway: bool = False) -> dict[str, Any]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str, str]] = set()
    for segment in bundle.get("segments", []):
        quote = segment["text"]
        clauses = re.split(r"(?<=[.!?。！？；;])\s*|\n", quote)
        for clause in clauses:
            if not clause.strip():
                continue
            for kind, verbs in ACTIONS.items():
                verb_pattern = "|".join(re.escape(v) for v in sorted(verbs, key=len, reverse=True))
                pattern = re.compile(rf"(?P<src>{EN}|{ZH})\s*(?P<verb>{verb_pattern})\s*(?P<dst>{EN}|{ZH})", re.I)
                for match in pattern.finditer(clause):
                    if _negated_before(clause[:match.start("verb")]):
                        continue
                    raw_subject = _clean_entity(match.group("src"))
                    src = raw_subject
                    dst = _clean_entity(match.group("dst"))
                    verb = match.group("verb")
                    unsafe_subject = bool(re.search(r"\bby\b|\b(?:is|are|was|were|be|been|being)\b|\b(?:" + "|".join(PASSIVE_KINDS) + r")\b", raw_subject, re.I) or re.search(r"(?:\band\b|\bor\b|,)\s*$", raw_subject, re.I))
                    unsafe_destination = normalize_text(dst) in {"from", "to", "by", "in", "into", "within"} or bool(re.match(r"^(?:from|to|by)\b", normalize_text(dst)))
                    if not src or not dst or normalize_text(src) == normalize_text(dst) or unsafe_subject or unsafe_destination:
                        continue
                    # Keep only a short source-supported clause as the evidence quote.
                    evidence = {"source": segment["source"], "page": segment.get("page", 1), "quote": clause.strip()}
                    for label in (src, dst):
                        key = normalize_text(label)
                        if key not in nodes:
                            nodes[key] = {"id": f"n{len(nodes) + 1}", "label": label, "type": "entity", "evidence": evidence}
                    signature = (normalize_text(src), normalize_text(dst), kind, normalize_text(clause))
                    if signature not in seen_edges:
                        seen_edges.add(signature)
                        edges.append({"src": nodes[normalize_text(src)]["id"], "dst": nodes[normalize_text(dst)]["id"], "kind": kind, "label": verb, "evidence": evidence})
            for passive_verb, kind in PASSIVE_KINDS.items():
                pattern = re.compile(rf"(?P<dst>{EN}|{ZH})\s+(?:is|are|was|were|be|been|being)\s+(?P<verb>{re.escape(passive_verb)})\s+by\s+(?P<src>{EN}|{ZH})", re.I)
                for match in pattern.finditer(clause):
                    if _negated_before(clause[:match.start("verb")]):
                        continue
                    dst = _clean_entity(match.group("dst"))
                    trailing = clause[match.end("src"):].strip(" \t.")
                    if trailing and not re.match(r"(?:in|within|during|after|before|through|via)\b", trailing, re.I):
                        continue
                    src = _clean_entity(re.split(r"\s+(?:in|within|during|after|before|through|via)\s+", match.group("src"), maxsplit=1, flags=re.I)[0])
                    if not src or not dst or normalize_text(src) == normalize_text(dst) or re.search(r"\b(?:and|or)\b|,", src) or re.search(r"\b(?:and|or)\b|,", dst):
                        continue
                    evidence = {"source": segment["source"], "page": segment.get("page", 1), "quote": clause.strip()}
                    for label in (src, dst):
                        key = normalize_text(label)
                        if key not in nodes:
                            nodes[key] = {"id": f"n{len(nodes) + 1}", "label": label, "type": "entity", "evidence": evidence}
                    signature = (normalize_text(src), normalize_text(dst), kind, normalize_text(clause))
                    if signature not in seen_edges:
                        seen_edges.add(signature)
                        edges.append({"src": nodes[normalize_text(src)]["id"], "dst": nodes[normalize_text(dst)]["id"], "kind": kind, "label": match.group("verb"), "direction": "reverse", "evidence": evidence})
    draft = {"kind": "pathway" if pathway else "concept", "title": "Source-bound mechanism" if pathway else "Source-bound relationship schematic", "nodes": list(nodes.values()), "edges": edges, "extraction": "verb_patterns"}
    if pathway:
        case = bundle.get("case", {})
        constraints = case.get("constraints") if isinstance(case.get("constraints"), dict) else {}
        canvas = case.get("canvas") if isinstance(case.get("canvas"), dict) else constraints.get("canvas") if isinstance(constraints.get("canvas"), dict) else {}
        draft["canvas"] = dict(canvas) if canvas else {"width": 1400, "height": 1100}
    return _enrich_pathway_draft(bundle, draft) if pathway else draft


def _enrich_pathway_draft(bundle: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
    """Add only explicit type/location/topology statements to a reviewable draft."""
    statements: list[dict[str, Any]] = []
    for segment in bundle.get("segments", []):
        for clause in re.split(r"(?<=[.!?。！？])\s*|\n", str(segment.get("text") or "")):
            clause = clause.strip()
            if clause:
                statements.append({"text": clause, "evidence": {"source": segment["source"], "page": segment.get("page", 1), "quote": clause}})
    nodes = {normalize_text(node["label"]): node for node in draft.get("nodes", [])}
    issues: list[dict[str, str]] = list(draft.get("extraction_issues") or [])

    def direct_type(label: str, text: str) -> str | None:
        entity = _entity_regex(normalize_text(label))
        patterns = (
            entity + r"\s+(?:is|are|was|were)\s+(?:a\s+|an\s+)?(?:[\w-]+\s+){0,3}?\b(gene|protein|complex|cell)\b",
            entity + r"\s+(gene|protein|complex|cell)\b",
            r"\b(gene|protein|complex|cell)\s+" + entity + r"\b",
        )
        for pattern in patterns:
            match = re.search(pattern, normalize_text(text), re.I)
            if match:
                prefix = normalize_text(text)[:match.start(1)]
                prefix = re.split(r"\b(?:but|whereas|however|although)\b|[.;]", prefix)[-1]
                if not _negated_before(prefix):
                    return match.group(1).casefold()
        return None

    def type_mentioned(label: str, text: str) -> bool:
        entity = _entity_regex(normalize_text(label))
        normalized = normalize_text(text)
        return bool(re.search(entity + r"\b[^.!?;]{0,60}\b(?:gene|protein|complex|cell)\b|\b(?:gene|protein|complex|cell)\b[^.!?;]{0,40}" + entity + r"\b", normalized, re.I))

    def direct_locations(label: str, text: str) -> list[str]:
        if not re.search(_entity_regex(normalize_text(label)), normalize_text(text)):
            return []
        found = []
        for match in re.finditer(r"\b(?:located|localized|localised|residing|resides|resided|present|found)\s+(?:in|within|inside|on|to)\s+(?:the\s+)?(?P<zone>[A-Za-z][A-Za-z0-9_+./-]*(?:\s+[A-Za-z][A-Za-z0-9_+./-]*){0,2})", text, re.I):
            zone = re.split(r"\s+(?:and|but|while|whereas|then|during|after|before|upon|by)\s+|,", match.group("zone"), maxsplit=1, flags=re.I)[0].strip(" .;:")
            if zone and _zone_membership_supported(label, zone, text):
                found.append(zone)
        return list(dict.fromkeys(found))

    # Add standalone entities only when a direct biological annotation exists.
    for statement in statements:
        text = statement["text"]
        subject = re.match(rf"\s*(?P<label>{EN})\s+(?:is|are|was|were)\b", text, re.I)
        if not subject:
            continue
        label = _clean_entity(subject.group("label"))
        key = normalize_text(label)
        if not label or key in nodes:
            continue
        if direct_locations(label, text) or _transmembrane_supported(label, text) or direct_type(label, text) or type_mentioned(label, text):
            nodes[key] = {"id": f"n{len(nodes) + 1}", "label": label, "type": "entity", "evidence": statement["evidence"]}

    zone_evidence: dict[str, dict[str, Any]] = {}
    for key, node in nodes.items():
        label = node["label"]
        related = [statement for statement in statements if re.search(_entity_regex(key), normalize_text(statement["text"]))]
        type_candidates = [(statement, direct_type(label, statement["text"])) for statement in related]
        type_candidates = [(statement, value) for statement, value in type_candidates if value]
        distinct_types = list(dict.fromkeys(value for _, value in type_candidates))
        if len(distinct_types) == 1:
            node["type"] = distinct_types[0]
            node["evidence"] = type_candidates[0][0]["evidence"]
        elif len(distinct_types) > 1:
            issues.append({"field": f"auto_pathway.{node['id']}.type", "reason": f"conflicting explicit entity types {distinct_types}; unresolved entity retained for review"})
        elif any(type_mentioned(label, statement["text"]) for statement in related):
            issues.append({"field": f"auto_pathway.{node['id']}.type", "reason": "explicit type statement is negated or unresolved; generic entity retained for review"})

        location_candidates = [(statement, zone) for statement in related for zone in direct_locations(label, statement["text"])]
        distinct_locations = list(dict.fromkeys(normalize_text(zone) for _, zone in location_candidates))
        if len(distinct_locations) == 1:
            statement, zone = location_candidates[0]
            node["zone"] = zone
            node["zone_evidence"] = statement["evidence"]
            zone_evidence.setdefault(normalize_text(zone), statement["evidence"])
        elif len(distinct_locations) > 1:
            issues.append({"field": f"auto_pathway.{node['id']}.zone", "reason": f"multiple explicit compartments {distinct_locations}; state-specific reviewed nodes required"})

        topology_candidates = [statement for statement in related if _transmembrane_supported(label, statement["text"])]
        if topology_candidates:
            node["transmembrane"] = True
            node["topology_evidence"] = topology_candidates[0]["evidence"]
            zone_vocabulary = set(zone_evidence)
            zone_vocabulary.update(("extracellular", "extracellular space", "membrane", "plasma membrane", "cytoplasm", "cytosol", "nucleus", "nuclear membrane", "mitochondrial membrane"))
            original_zone_names = {normalize_text(zone): zone for _, zone in location_candidates}
            original_zone_names.update({"0": "Extracellular", "1": "Membrane", "2": "Cytoplasm", "3": "Nucleus", "extracellular": "Extracellular", "extracellular space": "Extracellular space", "membrane": "Membrane", "plasma membrane": "Plasma membrane", "cytoplasm": "Cytoplasm", "cytosol": "Cytosol", "nucleus": "Nucleus", "nuclear membrane": "Nuclear membrane", "mitochondrial membrane": "Mitochondrial membrane"})
            termini: dict[str, str] = {}
            for terminus in ("N", "C"):
                candidates = []
                for statement in related:
                    for zone_key in zone_vocabulary:
                        zone_name = original_zone_names.get(zone_key, zone_key)
                        if _terminus_supported(terminus, zone_name, statement["text"]):
                            candidates.append((zone_key, zone_name, statement))
                distinct = list(dict.fromkeys(zone_key for zone_key, _, _ in candidates))
                if len(distinct) == 1:
                    zone_key, zone_name, statement = candidates[0]
                    termini[terminus] = zone_name
                    zone_evidence.setdefault(zone_key, statement["evidence"])
                elif len(distinct) > 1:
                    issues.append({"field": f"auto_pathway.{node['id']}.termini.{terminus}", "reason": f"conflicting explicit terminus locations {distinct}; omitted"})
            if termini:
                node["termini"] = termini

    draft["nodes"] = list(nodes.values())
    draft["zones"] = [{"id": f"auto-zone-{index}", "label": next((node["zone"] for node in draft["nodes"] if normalize_text(node.get("zone")) == key), key), "evidence": ev} for index, (key, ev) in enumerate(zone_evidence.items(), 1)]
    # Prefer the source's own capitalization from terminus evidence when no located node supplied it.
    for zone in draft["zones"]:
        if zone["label"] in {"0", "1", "2", "3"}:
            zone["label"] = {"0": "Extracellular", "1": "Membrane", "2": "Cytoplasm", "3": "Nucleus"}[zone["label"]]
        elif zone["label"].islower():
            for statement in statements:
                match = re.search(r"\b(" + "|".join(("Extracellular(?: space)?", "Plasma membrane", "Membrane", "Cytoplasm", "Cytosol", "Nucleus", "Nuclear membrane", "Mitochondrial membrane")) + r")\b", statement["text"], re.I)
                if match and normalize_text(match.group(1)) == normalize_text(zone["label"]):
                    zone["label"] = match.group(1)
                    break
    if issues:
        draft["extraction_issues"] = issues
    return draft


def _companion_candidates(column: str, columns: list[str], kinds: tuple[str, ...]) -> list[str]:
    base = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*$", "", column).strip()
    suffix = "|".join(re.escape(kind) for kind in kinds)
    pattern = re.compile(rf"^{re.escape(base)}(?:\s+|_+|-+|\s*[\(\[])(?:{suffix})\s*[\)\]]?\s*$", re.I)
    return [candidate for candidate in columns if candidate != column and pattern.match(candidate)]


def auto_chart(bundle: dict[str, Any]) -> dict[str, Any]:
    candidates = []
    for table in bundle.get("tables", []):
        records = table.get("records", [])
        if not records:
            continue
        numeric = [column for column in table.get("columns", []) if sum(_is_number(record["values"].get(column)) for record in records) >= max(1, int(0.6 * len(records)))]
        if numeric:
            candidates.append((table, numeric))
    if not candidates:
        return {"kind": "chart", "title": "Source-bound data chart", "series": [], "extraction": "table_mapping"}
    table, numeric = candidates[0]
    columns = table.get("columns", [])
    x_column = next((column for column in columns if column not in numeric), columns[0])
    if x_column in numeric and len(numeric) > 1:
        x_column = numeric[0]
    y_columns = [column for column in numeric if column != x_column and not re.search(r"(?:^|[\s_(\[])(?:err|error|sd|sem|se|n)(?:$|[\s_)\]])", column, re.I)]
    if not y_columns and x_column in numeric:
        y_columns = [x_column]
    header_ev = _header_evidence(table, bundle)
    series = []
    extraction_issues: list[dict[str, str]] = []
    for column in y_columns:
        series_ev = _header_evidence(table, bundle, column)
        error_candidates = _companion_candidates(column, columns, ("sd", "sem", "se", "error", "err"))
        n_candidates = _companion_candidates(column, columns, ("n",))
        if len(error_candidates) > 1:
            extraction_issues.append({"field": f"auto_chart.{column}.error_column", "reason": f"multiple source companion columns matched: {error_candidates}; error bars omitted"})
        if len(n_candidates) > 1:
            extraction_issues.append({"field": f"auto_chart.{column}.n_column", "reason": f"multiple sample-size columns matched: {n_candidates}; n omitted"})
        error_column = error_candidates[0] if len(error_candidates) == 1 else None
        n_column = n_candidates[0] if len(n_candidates) == 1 else None
        error_match = re.search(r"(sd|sem|se|error|err)\s*[\)\]]?\s*$", error_column or "", re.I)
        rows = []
        for record in table.get("records", []):
            values = record.get("values", {})
            if column not in values or not _is_number(values.get(column)):
                continue
            source = {"table": table["id"], "column": column, "x_column": x_column, "row": record["row"]}
            point = {"x": values.get(x_column), "y": values.get(column), "source": source}
            if error_column and _is_number(values.get(error_column)):
                point["err"] = values.get(error_column)
                source["error_column"] = error_column
            if n_column and values.get(n_column) not in (None, ""):
                point["n"] = values.get(n_column)
                point["n_column"] = n_column
            rows.append(point)
        series_item = {"name": column, "rows": rows, "evidence": series_ev}
        if error_match:
            series_item["error_label"] = error_match.group(1)
        series.append(series_item)
    task = normalize_text(bundle.get("task"))
    chart_type = "bar" if "bar" in task or "柱状" in task else "scatter" if "scatter" in task or "散点" in task else "line" if "line" in task or "折线" in task or _is_number(table["records"][0]["values"].get(x_column)) else "bar"
    for item in series:
        item["chart_type"] = chart_type
    y_axis = {"label": y_columns[0] if len(y_columns) == 1 else "Value", "evidence": series[0]["evidence"] if len(series) == 1 else header_ev}
    return {"kind": "chart", "title": "Source-bound data chart", "series": series, "chart_type": chart_type, "axes": {"x": {"label": x_column, "evidence": header_ev}, "y": y_axis}, "extraction": "table_mapping", "extraction_issues": extraction_issues}


def raw_graph_from_case(bundle: dict[str, Any]) -> dict[str, Any] | None:
    case = bundle.get("case", {})
    for key in ("graph", "graph_json", "figure_spec"):
        value = case.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            path = Path(value)
            if not path.is_absolute():
                path = Path(bundle["case_dir"]) / path
            if path.is_file():
                return json.loads(path.read_text(encoding="utf-8-sig"))
    if any(key in case for key in ("nodes", "entities", "edges", "relations", "series")):
        return {key: case[key] for key in ("kind", "mode", "title", "nodes", "entities", "edges", "relations", "series", "axes", "zones", "annotations", "canvas", "encodings", "contract_values", "source_svg", "base_svg", "editable_source", "operations", "edits", "export", "constraints") if key in case}
    return None


def build_graph(bundle: dict[str, Any], supplied: dict[str, Any] | None = None, workorder: str | None = None) -> tuple[dict[str, Any], list[dict[str, str]], list[str], list[dict[str, Any]]]:
    raw = supplied or raw_graph_from_case(bundle)
    if raw is None:
        task = normalize_text(bundle.get("task"))
        if workorder == "chart":
            raw = auto_chart(bundle)
        elif workorder in ("concept", "pathway"):
            raw = auto_concept(bundle, workorder == "pathway")
        elif workorder == "edit":
            raw = {"kind": "edit", "title": "Source-preserving SVG edit"}
        else:
            wants_chart = any(term in task for term in ("chart", "plot", "graph", "bar", "scatter", "line", "数据图", "柱状", "折线", "散点")) and bool(bundle.get("tables"))
            if wants_chart:
                raw = auto_chart(bundle)
            else:
                pathway = any(term in task for term in ("pathway", "mechanism", "通路", "机制图")) or str(bundle.get("case", {}).get("workorder", "")) == "biological_mechanism_pathway"
                raw = auto_concept(bundle, pathway)
                if not raw.get("edges") and bundle.get("tables"):
                    raw = auto_chart(bundle)
    return normalize_graph(raw, bundle)
