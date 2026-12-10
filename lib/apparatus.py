"""Source-bound apparatus, procedure and technical-route intermediate representation."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from .evidence import label_supported, make_evidence, normalize_text, numbers_supported, resolve_evidence
from .graph import _canvas, safe_unique_id

APPARATUS_KINDS = {"apparatus", "route", "process"}
PART_KEYS = ("parts", "components", "apparatus_parts", "devices", "equipment", "units")
PIPE_KEYS = ("pipes", "connections", "flows", "tubing", "flow_paths")
STEP_KEYS = ("steps", "procedure", "protocol_steps", "procedure_steps")
STAGE_KEYS = ("stages", "phases", "research_stages", "route_stages", "work_packages")
FLOW_WORDS = re.compile(r"(?:\bflow(?:s|ing|ed)?\b|\bfeed(?:s|ing)?\b|\bfed\b|\bsuppl(?:y|ies|ied)\b|\benter(?:s|ing|ed)?\b|\bpass(?:es|ing|ed)?\b|\bpump(?:s|ing|ed)?\b|\bdeliver(?:s|ing|ed)?\b|\breturn(?:s|ing|ed)?\b|\bdrain(?:s|ing|ed)?\b|\btransfer(?:s|ring|red)?\b|\btransmit(?:s|ting|ted)?\b|\bsend(?:s|ing)?\b|\bsent\b|流向|流入|进入|供给|输送|进料|出料|返回|回流|排出|排废)", re.I)
UNSAFE_FLOW = re.compile(r"(?:\b(?:no|not|never|cannot|could|would|might|if|unless)\b|\bmay\s+(?:flow|feed|enter|pass|pump|deliver|return|drain|be|connect)|n['’]t|不(?:再)?(?:流|进|入|供|输|返|回|排|连)|不会|不从|不能|不可|不应|无需|没有|并无|未(?:流|进|从|供|输|返|回|排|连)|禁止|避免|防止|可能|假设|如果|若)", re.I)
BIDIRECTIONAL_WORDS = re.compile(r"(?:\bbidirectional\b|\bboth directions\b|\bback and forth\b|\breciprocal\b|\bexchange(?:s|d)?\b|双向|往返|互换|交换)", re.I)
CONNECTION_WORDS = re.compile(r"(?:\bconnect(?:s|ed|ion)?\b|\battach(?:es|ed)?\b|\blink(?:s|ed)?\b|\bjoin(?:s|ed)?\b|连接|相连|连通|接至)", re.I)


def is_apparatus(graph: dict[str, Any]) -> bool:
    return graph.get("kind") in APPARATUS_KINDS


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _string_list(value: Any) -> list[str]:
    result = []
    for item in _as_list(value):
        if isinstance(item, dict):
            item = item.get("text") or item.get("label") or item.get("name")
        if item is not None and str(item).strip():
            result.append(str(item).strip())
    return result


def infer_text_evidence(label: Any, bundle: dict[str, Any], other: Any = None) -> dict[str, Any]:
    """Attach only a unique source passage containing the exact labels; never invent a quote."""
    wanted = normalize_text(label)
    other_value = normalize_text(other)
    if not wanted:
        return {}
    hits = []
    for segment in bundle.get("segments", []):
        text = str(segment.get("text") or "")
        normalized = normalize_text(text)
        if wanted in normalized and (not other_value or other_value in normalized):
            hits.append({"source": segment.get("source"), "page": segment.get("page", 1), "quote": text})
    unique = {json.dumps(item, ensure_ascii=False, sort_keys=True): item for item in hits}
    return list(unique.values())[0] if len(unique) == 1 else {}


def _evidence(item: dict[str, Any], bundle: dict[str, Any], label: Any = None, other: Any = None) -> dict[str, Any]:
    supplied = item.get("evidence") or item.get("provenance") or item.get("source_ref")
    if supplied:
        return resolve_evidence(supplied, bundle)
    # A source object plus quote is another common representation.
    if item.get("quote") and (item.get("source") or item.get("source_id")):
        return resolve_evidence({"source": item.get("source") or item.get("source_id"), "page": item.get("page"), "quote": item.get("quote"), "row": item.get("row")}, bundle)
    inferred = infer_text_evidence(label, bundle, other)
    return resolve_evidence(inferred, bundle) if inferred else {}


def _valid_label_evidence(label: str, evidence: dict[str, Any]) -> bool:
    if not label or not evidence.get("valid") or not label_supported(label, evidence):
        return False
    return numbers_supported(label, evidence)[0]


def raw_apparatus_from_case(bundle: dict[str, Any]) -> dict[str, Any] | None:
    """Recover explicitly structured apparatus inputs without guessing from a domain label."""
    case = bundle.get("case", {})
    if normalize_text(case.get("kind") or case.get("mode")) in {"edit", "source_edit"} or case.get("base_svg"):
        return None
    found: dict[str, list[Any]] = {"parts": [], "pipes": [], "steps": [], "stages": []}
    aliases = {**{key: "parts" for key in PART_KEYS}, **{key: "pipes" for key in PIPE_KEYS}, **{key: "steps" for key in STEP_KEYS}, **{key: "stages" for key in STAGE_KEYS}}
    visited: set[int] = set()

    def walk(value: Any, depth: int = 0) -> None:
        if depth > 7 or not isinstance(value, dict) or id(value) in visited:
            return
        visited.add(id(value))
        for key, child in value.items():
            normalized = str(key).casefold().replace("-", "_").replace(" ", "_")
            target = aliases.get(normalized)
            if target and isinstance(child, list) and child and all(isinstance(item, (dict, str)) for item in child):
                if target != "steps" or not any(isinstance(item, dict) and ("op" in item or "target_id" in item) for item in child):
                    found[target].append(child)
            if normalized in {"apparatus", "setup", "technical_route", "route", "workflow", "procedure", "protocol", "workorder", "input", "data", "specification", "figure_spec"}:
                if isinstance(child, dict):
                    walk(child, depth + 1)
        # Also accept a nested figure/input object with an explicit apparatus kind.
        if normalize_text(value.get("kind") or value.get("workorder")) in APPARATUS_KINDS | {"apparatus_and_technical_route"}:
            for key, child in value.items():
                normalized = str(key).casefold().replace("-", "_")
                target = aliases.get(normalized)
                if target and isinstance(child, list) and (not found[target] or child not in found[target]):
                    found[target].append(child)

    walk(case)
    if not any(found.values()):
        return None
    result: dict[str, Any] = {"kind": "apparatus", "extraction": "structured_input"}
    issues = []
    for target, candidates in found.items():
        if not candidates:
            continue
        distinct = {json.dumps(value, ensure_ascii=False, sort_keys=True): value for value in candidates}
        if len(distinct) > 1:
            issues.append({"field": f"case.{target}", "reason": "multiple distinct structured collections were found; only the first is drafted and native review is required"})
        result[target] = candidates[0]
    result["stages"] = result.get("stages", [])
    result["kind"] = "route" if result["stages"] and not any(result.get(key) for key in ("parts", "pipes", "steps")) else "process" if result.get("steps") and not any(result.get(key) for key in ("parts", "pipes", "stages")) else "apparatus"
    for key in ("title", "canvas", "width", "height", "language", "font_family", "export"):
        if case.get(key) is not None:
            result[key] = case[key]
    if issues:
        result["extraction_issues"] = issues
    return result


def _canonical_flow_kind(value: Any) -> str | None:
    text = normalize_text(value)
    if not text:
        return "material"
    if text in {"material", "liquid", "gas", "sample", "solvent", "物料", "液体", "气体", "样品", "溶剂"}:
        return "material"
    if text in {"recycle", "recirculation", "return", "feedback", "回流", "循环", "返回"}:
        return "recycle"
    if text in {"waste", "drain", "effluent", "exhaust", "废料", "废液", "废气", "排废", "排放"}:
        return "waste"
    if text in {"energy", "heat", "power", "electrical", "能量", "热", "电"}:
        return "energy"
    if text in {"information", "signal", "data", "control", "信息", "信号", "数据", "控制"}:
        return "information"
    return None


def _structured_flow_support(quote: str, src_id: Any, dst_id: Any, direction: str) -> bool | None:
    """Return record-scoped JSON support, or None when the quote is not a JSON document."""
    try:
        root = json.loads(quote)
    except (json.JSONDecodeError, TypeError):
        return None
    matches: list[dict[str, Any]] = []
    def walk(value: Any) -> None:
        if isinstance(value, dict):
            source = next((value[key] for key in ("from", "src", "upstream") if value.get(key) is not None), None)
            target = next((value[key] for key in ("to", "dst", "downstream") if value.get(key) is not None), None)
            if source is not None and target is not None and normalize_text(source) == normalize_text(src_id) and normalize_text(target) == normalize_text(dst_id):
                matches.append(value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(root)
    if not matches:
        return False
    aliases = {"forward": "forward", "one_way": "forward", "one_way_arrow": "forward", "true": "forward", "yes": "forward", "both": "both", "bidirectional": "both", "two_way": "both", "none": "none", "undirected": "none", "false": "none", "no": "none"}
    for record in matches:
        values = [normalize_text(record[key]) for key in ("direction", "arrow") if record.get(key) is not None]
        if not values:
            if direction != "forward":
                return False
        elif {aliases.get(value, "unknown") for value in values} != {direction}:
            return False
    return True


def _structured_relation_support(quote: str, record_id: Any, field: str, target_id: Any) -> bool | None:
    """Accept only the exact id/field/target relation in the same JSON record."""
    try:
        root = json.loads(quote)
    except (json.JSONDecodeError, TypeError):
        return None
    matched = False
    def walk(value: Any) -> None:
        nonlocal matched
        if isinstance(value, dict):
            if value.get("id") is not None and normalize_text(value["id"]) == normalize_text(record_id) and field in value:
                for target in _as_list(value.get(field)):
                    if isinstance(target, dict):
                        target = next((target[key] for key in ("id", "to", "target", "step", "stage") if target.get(key) is not None), None)
                    if target is not None and normalize_text(target) == normalize_text(target_id):
                        matched = True
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(root)
    return matched


def _relation_direction_supported(first: str, second: str, relation: str, evidence: dict[str, Any]) -> bool:
    """Check directed narrative relations; first→second means next, first depends on second for depends_on."""
    quote = str(evidence.get("quote") or "")
    if not evidence.get("valid") or UNSAFE_FLOW.search(quote):
        return False
    a, b = re.escape(first), re.escape(second)
    if relation == "next":
        positive = [rf"\b{a}\b.{{0,80}}?\b(?:before|then|next|followed by)\b.{{0,80}}?\b{b}\b", rf"\b{b}\b.{{0,80}}?\b(?:after|follows?|depends on)\b.{{0,80}}?\b{a}\b", rf"\bafter\s+{a}\b\s*,?\s*(?:then\s+)?{b}\b", rf"\bbefore\s+{b}\b\s*,?\s*(?:then\s+)?{a}\b", rf"{a}.{{0,60}}?(?:先|随后|然后|之后|再到).{{0,60}}?{b}", rf"{b}.{{0,60}}?(?:在{a}之后|依赖{a})"]
        negative = [rf"\b{b}\b.{{0,80}}?\b(?:before|then|next|followed by)\b.{{0,80}}?\b{a}\b", rf"\b{a}\b.{{0,80}}?\b(?:after|follows?|depends on)\b.{{0,80}}?\b{b}\b", rf"\bafter\s+{b}\b\s*,?\s*(?:then\s+)?{a}\b", rf"\bbefore\s+{a}\b\s*,?\s*(?:then\s+)?{b}\b"]
    else:
        positive = [rf"\b{a}\b.{{0,80}}?\b(?:depends on|after|follows?)\b.{{0,80}}?\b{b}\b", rf"\b{b}\b.{{0,80}}?\b(?:before|precedes|leads to)\b.{{0,80}}?\b{a}\b", rf"{a}.{{0,60}}?(?:依赖|在{b}之后|跟随).{{0,60}}?{b}", rf"{b}.{{0,60}}?(?:先于|之后是|导致).{{0,60}}?{a}"]
        negative = [rf"\b{b}\b.{{0,80}}?\b(?:depends on|after|follows?)\b.{{0,80}}?\b{a}\b", rf"\b{a}\b.{{0,80}}?\b(?:before|precedes|leads to)\b.{{0,80}}?\b{b}\b"]
    return any(re.search(pattern, quote, re.I) for pattern in positive) and not any(re.search(pattern, quote, re.I) for pattern in negative)


def _direction_supported(src: str, dst: str, src_id: str, dst_id: str, direction: str, evidence: dict[str, Any]) -> bool:
    quote = str(evidence.get("quote") or "")
    if UNSAFE_FLOW.search(quote):
        return False
    structured_support = _structured_flow_support(quote, src_id, dst_id, direction)
    if structured_support is not None:
        return structured_support
    if direction == "both":
        return bool(BIDIRECTIONAL_WORDS.search(quote))
    if direction == "none":
        return bool(CONNECTION_WORDS.search(quote))
    a, b = re.escape(src), re.escape(dst)
    from_to = bool(FLOW_WORDS.search(quote) and re.search(rf"\bfrom\s+{a}\b.{{0,160}}?\bto\s+{b}\b", quote, re.I))
    patterns = [
        rf"\b{a}\b\s*(?:-+>|→|=>)\s*{b}\b",
        rf"\b{a}\b.{{0,80}}?\b(?:flows?|feeds?|supplies|enters?|passes|pumps?|delivers?|returns?|drains?)\b.{{0,80}}?\b(?:to|into|toward|towards)\s+{b}\b",
        rf"\bflows?\s+to\s+{b}\b.{{0,100}}?\bfrom\s+{a}\b",
        rf"\b{a}\b.{{0,50}}?\b(?:feeds?|supplies|enters?|passes|pumps?|delivers?|returns?|drains?)\s+{b}\b",
        rf"\b{b}\b.{{0,80}}?\b(?:is|are|was|were)\s+(?:fed|supplied|delivered|returned|pumped)\s+(?:by|from)\s+{a}\b",
        rf"{a}.{{0,80}}?(?:流向|流入|进入|供给|输送至|送到|返回|排至){b}",
        rf"由{a}.{{0,80}}?(?:进入|流向|输送至){b}",
    ]
    return from_to or any(re.search(pattern, quote, re.I) for pattern in patterns)


def normalize_apparatus(raw: dict[str, Any], bundle: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]], list[str], list[dict[str, Any]]]:
    raw = dict(raw or {})
    issues: list[dict[str, str]] = list(item for item in raw.get("extraction_issues", []) if isinstance(item, dict) and item.get("field") and item.get("reason"))
    uncertainty: list[str] = []
    evidence_rows: list[dict[str, Any]] = []
    width, height = _canvas(raw)
    raw_kind = normalize_text(raw.get("kind") or raw.get("workorder"))
    kind = "route" if raw_kind in {"route", "technical_route", "technical-route"} else "process" if raw_kind in {"process", "procedure", "steps"} else "apparatus"
    graph: dict[str, Any] = {
        "case_id": bundle["case_id"], "kind": kind,
        "title": str(raw.get("title") or "Experimental apparatus and technical route"),
        "width": max(720, width), "height": max(480, height), "language": raw.get("language", "auto"),
        "parts": [], "pipes": [], "steps": [], "stages": [], "nodes": [], "edges": [], "series": [], "zones": [], "annotations": [],
        "metadata": {"extraction": raw.get("extraction", "agent_or_structured"), "canvas_explicit": bool(raw.get("canvas") or raw.get("width") or raw.get("height"))},
    }
    if raw.get("contract_values") is not None:
        graph["contract_values"] = raw["contract_values"] if isinstance(raw["contract_values"], dict) else {}
    if raw.get("extraction") in {"conservative_patterns", "automatic"}:
        uncertainty.append("The apparatus/route is a conservative automatic draft; every element and direction requires native source review before completion.")

    parts_by_key: dict[str, list[str]] = defaultdict(list)
    used_part_ids: set[str] = set()
    for index, value in enumerate(_as_list(raw.get("parts") or raw.get("components")), 1):
        item = {"name": value} if isinstance(value, str) else value
        if not isinstance(item, dict):
            issues.append({"field": f"graph.parts[{index}]", "reason": "part is not an object/string and was removed"})
            continue
        label = str(item.get("label") or item.get("name") or item.get("part") or "").strip()
        ev = _evidence(item, bundle, label)
        if not _valid_label_evidence(label, ev):
            issues.append({"field": f"graph.parts[{index}]", "reason": f"part {label or index!r} lacks a unique valid source quote containing its exact label; removed"})
            continue
        part_id = safe_unique_id(item.get("id") or f"p{index}-{label}", "p", used_part_ids)
        part = {"id": part_id, "name": label, "label": label, "type": str(item.get("type") or item.get("kind") or "unit"), "evidence": ev, "interfaces": [], "independent": bool(item.get("independent") or item.get("standalone"))}
        if item.get("quantity") is not None:
            quantity = item["quantity"]
            if numbers_supported(str(quantity), ev)[0] or str(quantity) in str(ev.get("quote") or ""):
                part["quantity"] = quantity
            else:
                issues.append({"field": f"graph.parts[{index}].quantity", "reason": "quantity is absent from the part evidence and was omitted"})
        for key in ("parameters", "notes"):
            if item.get(key):
                values = _string_list(item[key])
                retained = [text for text in values if label_supported(text, ev)]
                part[key] = retained
                if len(retained) != len(values):
                    issues.append({"field": f"graph.parts[{index}].{key}", "reason": "parameter/note text not verbatim supported by part evidence was omitted"})
        raw_interfaces = item.get("interfaces") if isinstance(item.get("interfaces"), list) else _as_list(item.get("interface"))
        used_interfaces: set[str] = set()
        for interface_index, interface_value in enumerate(raw_interfaces, 1):
            interface_item = {"id": interface_value} if isinstance(interface_value, str) else interface_value
            if not isinstance(interface_item, dict):
                continue
            interface_id = safe_unique_id(interface_item.get("id") or interface_item.get("name") or f"port{interface_index}", "port", used_interfaces)
            side = normalize_text(interface_item.get("side") or "right")
            if side not in {"left", "right", "top", "bottom"}:
                issues.append({"field": f"graph.parts[{index}].interfaces[{interface_index}].side", "reason": "interface side must be left/right/top/bottom; right layout side used"})
                side = "right"
            interface = {"id": interface_id, "side": side, "layout_only": True}
            if interface_item.get("label") or interface_item.get("name"):
                interface["label"] = str(interface_item.get("label") or interface_item.get("name"))
            for coordinate in ("x", "y", "offset"):
                if isinstance(interface_item.get(coordinate), (int, float)) and not isinstance(interface_item.get(coordinate), bool):
                    interface[coordinate] = float(interface_item[coordinate])
            if interface_item.get("evidence"):
                interface_ev = resolve_evidence(interface_item["evidence"], bundle)
                if interface_ev.get("valid"):
                    interface["evidence"] = interface_ev
                    evidence_rows.append(make_evidence(f"interface {interface_id} on {label}", interface_ev, "interface", f"{part_id}.{interface_id}"))
                else:
                    issues.append({"field": f"graph.parts[{index}].interfaces[{interface_index}].evidence", "reason": "interface evidence does not resolve; interface retained only as layout geometry"})
            part["interfaces"].append(interface)
        graph["parts"].append(part)
        for key in (part_id, str(item.get("id") or ""), label):
            if key:
                parts_by_key[normalize_text(key)].append(part_id)
        evidence_rows.append(make_evidence(f"apparatus part {label}", ev, "part", part_id))

    part_by_id = {part["id"]: part for part in graph["parts"]}

    def resolve_part(value: Any) -> str | None:
        matches = list(dict.fromkeys(parts_by_key.get(normalize_text(value), [])))
        return matches[0] if len(matches) == 1 else None

    def ensure_interface(part_id: str, requested: Any, pipe_id: str, outgoing: bool) -> str | None:
        part = part_by_id[part_id]
        if requested is not None and str(requested).strip():
            match = next((interface for interface in part["interfaces"] if normalize_text(interface["id"]) == normalize_text(requested) or normalize_text(interface.get("label")) == normalize_text(requested)), None)
            return match["id"] if match else None
        # Unspecified endpoints receive unique, explicitly marked layout ports, avoiding stacked arrows.
        side = "right" if outgoing else "left"
        interface_id = safe_unique_id(f"{pipe_id}-{'out' if outgoing else 'in'}", "port", {item["id"] for item in part["interfaces"]})
        part["interfaces"].append({"id": interface_id, "side": side, "layout_only": True, "generated_for": pipe_id})
        return interface_id

    used_pipe_ids: set[str] = set()
    raw_pipes = _as_list(raw.get("pipes") or raw.get("connections") or raw.get("flows"))
    # IDs are needed for generated interface names; reserve deterministically before endpoint validation.
    pipe_id_by_index = {index: safe_unique_id((item.get("id") if isinstance(item, dict) else None) or f"flow{index}", "flow", used_pipe_ids) for index, item in enumerate(raw_pipes, 1)}
    for index, item in enumerate(raw_pipes, 1):
        if not isinstance(item, dict):
            issues.append({"field": f"graph.pipes[{index}]", "reason": "pipe is not an object and was removed"})
            continue
        from_value = next((item[key] for key in ("from", "src", "from_part", "upstream", "source_id") if item.get(key) is not None), None)
        to_value = next((item[key] for key in ("to", "dst", "to_part", "downstream", "target_id") if item.get(key) is not None), None)
        if from_value is None and not isinstance(item.get("source"), dict):
            from_value = item.get("source")
        if to_value is None:
            to_value = item.get("target")
        src, dst = resolve_part(from_value), resolve_part(to_value)
        pipe_id = pipe_id_by_index[index]
        if not src or not dst or src == dst:
            issues.append({"field": f"graph.pipes[{index}]", "reason": "pipe endpoints are absent, ambiguous, not retained parts, or self-referential; removed"})
            continue
        src_label, dst_label = part_by_id[src]["label"], part_by_id[dst]["label"]
        ev = _evidence(item, bundle, src_label, dst_label)
        if not ev.get("valid"):
            ev = _evidence(item, bundle, src_label)
        if not ev.get("valid") or not (label_supported(src_label, ev) or label_supported(from_value, ev)) or not (label_supported(dst_label, ev) or label_supported(to_value, ev)):
            issues.append({"field": f"graph.pipes[{index}]", "reason": "pipe lacks one valid source quote containing both endpoints; removed"})
            continue
        def canonical_direction(value: Any) -> str | None:
            text = normalize_text(value)
            if text in {"forward", "true", "directed", "one-way", "one_way", "单向", "正向"}:
                return "forward"
            if text in {"both", "bidirectional", "双向"}:
                return "both"
            if text in {"none", "false", "undirected", "无向"}:
                return "none"
            return None
        supplied_directions = [canonical_direction(value) for value in (item.get("direction"), item.get("arrow")) if value is not None]
        if any(value is None for value in supplied_directions) or len(set(supplied_directions)) > 1:
            issues.append({"field": f"graph.pipes[{index}].direction", "reason": "unknown or conflicting direction/arrow value; pipe removed"})
            continue
        direction = supplied_directions[0] if supplied_directions else "forward"
        flow_kind = _canonical_flow_kind(item.get("kind") or item.get("type") or item.get("flow_type"))
        if flow_kind is None:
            issues.append({"field": f"graph.pipes[{index}].kind", "reason": "unknown flow kind; pipe removed rather than coerced to material"})
            continue
        if flow_kind == "recycle" and not re.search(r"recycl|recirculat|return|回流|循环|返回", str(ev.get("quote") or ""), re.I):
            issues.append({"field": f"graph.pipes[{index}].kind", "reason": "recycle semantics lack an explicit return/recycle source statement; pipe removed"})
            continue
        if flow_kind == "waste" and not re.search(r"waste|drain|effluent|exhaust|discard|废|排废|排放|废弃", str(ev.get("quote") or ""), re.I):
            issues.append({"field": f"graph.pipes[{index}].kind", "reason": "waste outlet semantics lack an explicit waste/drain source statement; pipe removed"})
            continue
        if flow_kind == "energy" and not re.search(r"energy|heat|power|electric|thermal|能量|供热|加热|电|功率", str(ev.get("quote") or ""), re.I):
            issues.append({"field": f"graph.pipes[{index}].kind", "reason": "energy semantics lack an explicit energy/heat/power source statement; pipe removed"})
            continue
        if flow_kind == "information" and not re.search(r"information|signal|data|control|信息|信号|数据|控制", str(ev.get("quote") or ""), re.I):
            issues.append({"field": f"graph.pipes[{index}].kind", "reason": "information semantics lack an explicit signal/data/control source statement; pipe removed"})
            continue
        if not _direction_supported(src_label, dst_label, str(from_value), str(to_value), direction, ev):
            issues.append({"field": f"graph.pipes[{index}].direction", "reason": "source quote does not establish the declared material-flow direction; use an ordered source statement or direction=none for a mere physical connection"})
            continue
        from_interface = ensure_interface(src, item.get("from_interface") or item.get("source_interface") or item.get("from_port"), pipe_id, True)
        to_interface = ensure_interface(dst, item.get("to_interface") or item.get("target_interface") or item.get("to_port"), pipe_id, False)
        if not from_interface or not to_interface:
            issues.append({"field": f"graph.pipes[{index}].interfaces", "reason": "declared endpoint interface is not present on the referenced part; pipe removed"})
            continue
        medium = str(item.get("medium") or item.get("material") or item.get("label") or "").strip()
        if medium and not label_supported(medium, ev):
            issues.append({"field": f"graph.pipes[{index}].medium", "reason": "medium/label is not verbatim present in pipe evidence; label omitted"})
            medium = ""
        pipe = {"id": pipe_id, "from": src, "to": dst, "from_interface": from_interface, "to_interface": to_interface, "medium": medium, "kind": flow_kind, "direction": direction, "arrow": direction, "evidence": ev}
        graph["pipes"].append(pipe)
        evidence_rows.append(make_evidence(f"{flow_kind} flow {src_label} to {dst_label}", ev, "pipe", pipe_id))

    for part in graph["parts"]:
        if not part["interfaces"]:
            part["interfaces"].append({"id": "default", "side": "right", "layout_only": True})
        part["interface"] = dict(part["interfaces"][0])
        if part.get("independent"):
            continue
        if not any(pipe["from"] == part["id"] or pipe["to"] == part["id"] for pipe in graph["pipes"]):
            issues.append({"field": f"graph.parts.{part['id']}.independent", "reason": "part is not connected by any retained pipe; set independent=true only if the source describes a standalone unit"})
            part["independent"] = False

    used_step_ids: set[str] = set()
    for index, value in enumerate(_as_list(raw.get("steps") or raw.get("procedure")), 1):
        item = {"text": value} if isinstance(value, str) else value
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or item.get("description") or item.get("label") or item.get("name") or "").strip()
        ev = _evidence(item, bundle, text)
        if not _valid_label_evidence(text, ev):
            issues.append({"field": f"graph.steps[{index}]", "reason": "step text lacks a unique valid verbatim source quote; removed"})
            continue
        step_id = safe_unique_id(item.get("id") or f"step{index}", "step", used_step_ids)
        step = {"id": step_id, "no": len(graph["steps"]) + 1, "text": text, "evidence": ev, "kind": normalize_text(item.get("kind") or item.get("type") or "main")}
        if item.get("no") is not None:
            step["source_no"] = item["no"]
        refs = [resolve_part(value) for value in _as_list(item.get("part_refs") or item.get("parts"))]
        if all(refs):
            step["part_refs"] = refs
        elif refs:
            issues.append({"field": f"graph.steps[{index}].part_refs", "reason": "one or more referenced parts are missing/ambiguous; all references omitted"})
        for field in ("next", "depends_on"):
            if item.get(field) is not None:
                step[field] = [str(value) for value in _as_list(item.get(field))]
                if item.get(f"{field}_evidence") is not None:
                    step[f"_{field}_evidence"] = item.get(f"{field}_evidence")
        graph["steps"].append(step)
        evidence_rows.append(make_evidence(f"procedure step {step['no']}: {text}", ev, "step", step_id))
    step_ids = {step["id"] for step in graph["steps"]}
    step_by_source = {normalize_text(step.get("source_no")): step["id"] for step in graph["steps"] if step.get("source_no") is not None}
    step_by_source.update({normalize_text(step["text"]): step["id"] for step in graph["steps"]})
    for step in graph["steps"]:
        for field in ("next", "depends_on"):
            if field not in step:
                continue
            resolved = [value if value in step_ids else step_by_source.get(normalize_text(value)) for value in step[field]]
            if not all(resolved):
                issues.append({"field": f"graph.steps.{step['id']}.{field}", "reason": "step transition references an unknown step; invalid references removed"})
            supplied_transition_evidence = step.pop(f"_{field}_evidence", None)
            transition_ev = resolve_evidence(supplied_transition_evidence, bundle) if supplied_transition_evidence else step["evidence"]
            retained_targets = []
            for target in resolved:
                if not target:
                    continue
                target_step = next(item for item in graph["steps"] if item["id"] == target)
                quote = str(transition_ev.get("quote") or "")
                structured_support = _structured_relation_support(quote, step["id"], field, target)
                structured = bool(transition_ev.get("valid") and structured_support is True)
                narrative = bool(structured_support is None and label_supported(step["text"], transition_ev) and label_supported(target_step["text"], transition_ev) and _relation_direction_supported(step["text"], target_step["text"], "next" if field == "next" else "depends_on", transition_ev))
                if not structured and not narrative:
                    issues.append({"field": f"graph.steps.{step['id']}.{field}", "reason": f"transition to {target!r} lacks evidence containing both steps and their ordering/dependency; transition removed"})
                    continue
                retained_targets.append(target)
                step.setdefault("transition_evidence", {})[f"{field}:{target}"] = transition_ev
                evidence_rows.append(make_evidence(f"procedure {field} {step['id']} to {target}", transition_ev, "step_transition", f"{step['id']}.{field}.{target}"))
            step[field] = retained_targets

    used_stage_ids: set[str] = set()
    for index, value in enumerate(_as_list(raw.get("stages") or raw.get("phases")), 1):
        item = {"name": value} if isinstance(value, str) else value
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("name") or item.get("stage") or "").strip()
        ev = _evidence(item, bundle, label)
        if not _valid_label_evidence(label, ev):
            issues.append({"field": f"graph.stages[{index}]", "reason": "stage label lacks a unique valid verbatim source quote; removed"})
            continue
        stage_id = safe_unique_id(item.get("id") or f"stage{index}", "stage", used_stage_ids)
        stage = {"id": stage_id, "no": len(graph["stages"]) + 1, "label": label, "evidence": ev, "depends_on": _string_list(item.get("depends_on"))}
        if item.get("depends_on_evidence") is not None:
            stage["_depends_on_evidence"] = item.get("depends_on_evidence")
        if item.get("no") is not None:
            stage["source_no"] = item["no"]
        evidence_rows.append(make_evidence(f"technical-route stage {label}", ev, "stage", stage_id))
        for field in ("objective", "methods", "outputs", "milestone"):
            aliases = {"methods": ("methods", "method", "approach"), "outputs": ("outputs", "output", "deliverable"), "objective": ("objective", "goal", "aim"), "milestone": ("milestone",)}
            raw_value = next((item[key] for key in aliases[field] if item.get(key) is not None), None)
            values = _string_list(raw_value)
            field_ev = resolve_evidence(item.get(f"{field}_evidence"), bundle) if item.get(f"{field}_evidence") else ev
            retained = []
            for text in values:
                if field_ev.get("valid") and label_supported(text, field_ev) and numbers_supported(text, field_ev)[0]:
                    retained.append(text)
                else:
                    issues.append({"field": f"graph.stages[{index}].{field}", "reason": f"route cell {text!r} lacks verbatim field/stage evidence; omitted"})
            if field in {"objective", "milestone"}:
                if retained:
                    stage[field] = retained[0]
            else:
                stage[field] = retained
            if retained:
                evidence_rows.append(make_evidence(f"stage {label} {field}", field_ev, "stage_field", f"{stage_id}.{field}"))
                stage[f"{field}_evidence"] = field_ev
            elif field != "milestone":
                issues.append({"field": f"graph.stages[{index}].{field}", "reason": f"technical-route stage has no source-supported {field}; cell remains explicitly missing"})
        graph["stages"].append(stage)
    stage_ids = {stage["id"] for stage in graph["stages"]}
    stage_lookup = {normalize_text(stage["label"]): stage["id"] for stage in graph["stages"]}
    stage_lookup.update({normalize_text(stage.get("source_no")): stage["id"] for stage in graph["stages"] if stage.get("source_no") is not None})
    for index, stage in enumerate(graph["stages"]):
        resolved = [value if value in stage_ids else stage_lookup.get(normalize_text(value)) for value in stage["depends_on"]]
        if not all(resolved):
            issues.append({"field": f"graph.stages.{stage['id']}.depends_on", "reason": "unknown stage dependency removed"})
        supplied_dependency_evidence = stage.pop("_depends_on_evidence", None)
        dependency_ev = resolve_evidence(supplied_dependency_evidence, bundle) if supplied_dependency_evidence else stage["evidence"]
        retained_dependencies = []
        for source in resolved:
            if not source or source == stage["id"]:
                continue
            source_stage = next(item for item in graph["stages"] if item["id"] == source)
            quote = str(dependency_ev.get("quote") or "")
            structured_support = _structured_relation_support(quote, stage["id"], "depends_on", source)
            structured = bool(dependency_ev.get("valid") and structured_support is True)
            narrative = bool(structured_support is None and label_supported(stage["label"], dependency_ev) and label_supported(source_stage["label"], dependency_ev) and _relation_direction_supported(stage["label"], source_stage["label"], "depends_on", dependency_ev))
            if not structured and not narrative:
                issues.append({"field": f"graph.stages.{stage['id']}.depends_on", "reason": f"dependency on {source!r} lacks evidence containing both stages and their relation; dependency removed"})
                continue
            retained_dependencies.append(source)
            stage.setdefault("dependency_evidence", {})[source] = dependency_ev
            evidence_rows.append(make_evidence(f"stage {stage['id']} depends on {source}", dependency_ev, "stage_dependency", f"{stage['id']}.depends_on.{source}"))
        stage["depends_on"] = retained_dependencies
        # Array/source order controls display sequence only; it never creates a semantic dependency.
    if not graph["parts"] and not graph["steps"] and not graph["stages"]:
        issues.append({"field": "graph", "reason": "no source-valid apparatus part, procedure step or technical-route stage remains"})
    return graph, issues, uncertainty, evidence_rows


def _source_number(value: Any) -> int | None:
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    chinese = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    return chinese.get(text)


def _source_units(text: str) -> list[str]:
    """Keep structured stage/step lines intact; split ordinary prose into exact source sentences."""
    units: list[str] = []
    for line in str(text).splitlines():
        line = line.strip()
        if not line:
            continue
        structured = re.match(r"^(?:(?:step|步骤)?\s*\d+[.):：]|(?:stage|phase|阶段)\s*(?:\d+|[一二两三四五六七八九十]+)|第\s*(?:\d+|[一二两三四五六七八九十]+)\s*阶段)", line, re.I)
        if structured:
            units.append(line)
        else:
            units.extend(piece.strip() for piece in re.split(r"(?<=[。！？!?])|(?<=[.])\s+", line) if piece.strip())
    return units


def auto_apparatus(bundle: dict[str, Any]) -> dict[str, Any]:
    """Conservative draft from explicit lists, arrows and numbered source lines only."""
    structured = raw_apparatus_from_case(bundle)
    if structured is not None:
        return structured
    parts: list[dict[str, Any]] = []
    pipes: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    stages: list[dict[str, Any]] = []
    part_lookup: dict[str, str] = {}
    seen_parts: set[str] = set()

    def evidence(segment: dict[str, Any], quote: str | None = None) -> dict[str, Any]:
        return {"source": segment["source"], "page": segment.get("page", 1), "quote": quote if quote is not None else segment["text"]}

    def add_part(label: str, ev: dict[str, Any]) -> None:
        label = label.strip(" \t,.;:!?()[]{}")
        label = re.sub(r"^(?:a|an|the)\s+", "", label, flags=re.I).strip()
        key = normalize_text(label)
        if not label or key in seen_parts or len(label) > 100:
            return
        seen_parts.add(key)
        part_id = f"p{len(parts) + 1}"
        parts.append({"id": part_id, "name": label, "evidence": ev})
        part_lookup[key] = part_id

    for segment in bundle.get("segments", []):
        for line in _source_units(str(segment.get("text") or "")):
            quote = line.strip()
            if not quote:
                continue
            ev = evidence(segment, quote)
            step_match = re.match(r"^(?:(?:step|步骤)\s*)?(\d+)[.):：]\s*(.+)$", quote, re.I)
            stage_match = re.match(r"^(?:(?:stage|phase|阶段)\s*(\d+|[一二两三四五六七八九十]+)|第\s*(\d+|[一二两三四五六七八九十]+)\s*阶段)\s*[:：-]\s*(.+)$", quote, re.I)
            if stage_match:
                body = stage_match.group(3).strip()
                marker = r"(?:Objective|Method|Output|Milestone|研究目标|研究方法|研究结果|预期结果|目标|方法|产出|里程碑)"
                label = re.split(rf"[.。]\s*(?={marker}\s*[:：])", body, maxsplit=1, flags=re.I)[0].strip()
                stage = {"id": f"stage{len(stages) + 1}", "no": _source_number(stage_match.group(1) or stage_match.group(2)), "name": label, "evidence": ev}
                for match in re.finditer(rf"({marker})\s*[:：]\s*(.*?)(?=[.。]\s*{marker}\s*[:：]|$)", body, re.I):
                    key = normalize_text(match.group(1))
                    field = "objective" if key in {"objective", "目标", "研究目标"} else "methods" if key in {"method", "方法", "研究方法"} else "outputs" if key in {"output", "产出", "研究结果", "预期结果"} else "milestone"
                    stage[field] = match.group(2).strip().rstrip(".。")
                stages.append(stage)
                continue
            if step_match:
                steps.append({"id": f"step{len(steps) + 1}", "no": _source_number(step_match.group(1)), "text": step_match.group(2).strip(), "evidence": ev})
                continue
            list_match = re.search(r"(?:components|parts|equipment|apparatus|setup)\s+(?:include|includes|consists? of|comprises?)\s+(.+)|(?:实验)?(?:装置|部件|设备|系统)(?:包括|包含|为|是)[:：]?\s*(.+)|(?:实验)?(?:装置|设备|系统)由(.+?)组成", quote, re.I)
            if list_match:
                values = next((group for group in list_match.groups() if group is not None), "")
                for label in re.split(r"\s*(?:,|、|\band\b|及|和)\s*", values.rstrip(".。")):
                    add_part(label, ev)
            flow_match = re.match(r"^(?P<medium>[A-Za-z][A-Za-z0-9 _-]{0,39}?)\s+(?P<verb>flows?|drains?|returns?|is\s+pumped)\s+from\s+(?P<src>.+?)\s+to\s+(?P<dst>.+?)[.]?$", quote, re.I)
            if not flow_match:
                flow_match = re.match(r"^(?P<medium>[^从\s]+)\s*从(?P<src>.+?)(?:流向|流入|输送至)(?P<dst>.+?)[。]?$", quote)
                if flow_match:
                    flow_match = {**flow_match.groupdict(), "verb": "流向"}
            if flow_match:
                values = flow_match if isinstance(flow_match, dict) else flow_match.groupdict()
                src, dst = values["src"].strip(), values["dst"].strip()
                add_part(src, ev)
                add_part(dst, ev)
                verb = normalize_text(values["verb"])
                kind = "recycle" if "return" in verb else "waste" if "drain" in verb else "material"
                pipe = {"from": part_lookup[normalize_text(src)], "to": part_lookup[normalize_text(dst)], "kind": kind, "direction": "forward", "evidence": ev}
                if kind != "recycle":
                    pipe["medium"] = values["medium"].strip()
                pipes.append(pipe)
                continue
            arrow_match = re.match(r"^(.{1,70}?)\s*(?:-+>|→|=>)\s*(.{1,70}?)(?:[.。])?$", quote)
            if arrow_match:
                src, dst = arrow_match.group(1).strip(), arrow_match.group(2).strip()
                add_part(src, ev)
                add_part(dst, ev)
                if normalize_text(src) in part_lookup and normalize_text(dst) in part_lookup:
                    pipes.append({"from": part_lookup[normalize_text(src)], "to": part_lookup[normalize_text(dst)], "direction": "forward", "evidence": ev})
    return {"kind": "route" if stages and not (parts or pipes or steps) else "process" if steps and not (parts or pipes or stages) else "apparatus", "title": "Source-bound apparatus and technical route", "parts": parts, "pipes": pipes, "steps": steps, "stages": stages, "extraction": "conservative_patterns"}


def build_apparatus_graph(bundle: dict[str, Any], supplied: dict[str, Any] | None = None, workorder: str | None = None) -> tuple[dict[str, Any], list[dict[str, str]], list[str], list[dict[str, Any]]]:
    raw = supplied or raw_apparatus_from_case(bundle) or auto_apparatus(bundle)
    if workorder in APPARATUS_KINDS:
        raw = dict(raw)
        raw["kind"] = workorder
    return normalize_apparatus(raw, bundle)
