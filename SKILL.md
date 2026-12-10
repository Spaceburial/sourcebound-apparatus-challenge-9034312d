---
name: sourcebound-apparatus
description: Use when asked to create or edit an experimental apparatus diagram, material-flow setup, numbered procedure, technical route, or stage-by-method/output swimlane from source material. Reads /input/case.json and writes /app/output/result.json with editable SVG and real PDF/PNG; also handles source-data charts, biological mechanisms and source-preserving SVG edits when explicitly requested.
---

## Workflow
1. Read `/input/case.json`, `/input/task.md`, every `output_contract` declaration and all original materials. Never infer science from filenames, figure numbers, domain labels or plausible apparatus knowledge.
2. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output` once for an early result, environment probe, source manifest and conservative draft. One invocation handles one case only.
3. Read the originals plus `/app/output/materials.json`, `graph.json` and `review_checklist.json`. Use PDF rendering/OCR when extracted text is insufficient; record unreadable evidence instead of guessing.
4. Start from this case's draft, not an empty graph or a copied answer:
```bash
mkdir -p /app/work
cp /app/output/graph.json /app/work/graph.json
# For a source-data chart, this alternative lists tables/columns and writes a compact draft:
python3 /skills/weekly-skill/chart_scaffold.py --case /input/case.json --out /app/work/graph.json
```
Review every requested element and export against the sources. Keep the coverage checklist in `/app/work`; map each request to an element ID or explicit uncertainty. Follow `schema/graph.schema.json`; examples are synthetic formats, not answers. Correct scientific fields directly in the graph. The second-pass `--reviewed` flag is the native-review attestation and must be used only after this review.
5. Use `kind=apparatus`, `process`, or `route` for this workorder. Preserve exact `parts[].name`, quantities and parameters. Give every part named `interfaces[{id,side}]`; interface x/y are generated layout coordinates, not source facts. Every part must occur in a retained pipe or be explicitly `independent=true`.
6. Define `pipes[]` with unique `from`, `to`, `from_interface`, `to_interface`, source-exact `medium`, `kind=material|recycle|waste|energy|information` and `direction=forward|both|none`. Evidence must contain both endpoints and support the unnegated direction and flow class. Use `none` for a mere physical connection and `both` only for explicit reciprocal/bidirectional evidence. Never complete unspecified pipes, returns or waste outlets.
7. Put procedure text in `steps[]`; numbering is regenerated continuously from source order and `source_no` preserves original labels. Explicit `next`/`depends_on` transitions need corresponding `next_evidence`/`depends_on_evidence` containing both step texts and the relation. Ordinary list order is not a new semantic dependency.
8. Put technical stages in `stages[]` with exact `label`, `objective`, `methods`, `outputs` and optional `milestone`; field-specific evidence may override stage evidence. Use `depends_on` plus `depends_on_evidence` only for stated dependencies. Stage order alone creates only a source-order connector.
9. For source-data charts, use `kind=chart` and compact series `{name,table,x_column,column,error_column,n_column}`; the engine expands exact cell evidence. State aggregation/error/n methods explicitly. Native text observations require verbatim x/y; native visual readings retain estimate uncertainty. Check all six annotation classes. For primary biological figures use `kind=pathway` with sourced entities/relations/zones. For source-preserving edits use `kind=edit`, original `source_svg`, existing IDs or exact unique `target_text`, and operations; ambiguous targets are rejected. Supply source-derived domain values through `contract_values` where supported. Never change an explicit workorder merely to obtain a passing export.
10. Do not stop at the automatic draft. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --graph /app/work/graph.json --reviewed`. Edit the same graph and rerun after corrections; never manually desynchronize SVG, mappings and exports.
11. Inspect actual PNG/PDF, `render_info.json`, `data_map.json`, `verification.json` and `result.json`. Check scientific coverage, arrow direction, return/waste outlets, interface alignment, part crossing, labels, step branches, route lanes and overflow. Preserve the first draft and deterministic review diff; iterate within budget.

## Validation
- Mirror `case_id` and every original contract key at the root with declared types and real file references. Keep `parse.status` separate from `case_status`.
- Every part, pipe, step, stage, populated route cell and explicit transition/dependency resolves independently to a source/page/row and verbatim quote; numbers and units occur in that quote.
- Reparse SVG: unique IDs, editable text/layers, explicit interface coordinates, 100% endpoint closure, orthogonal paths with ≥8 px segments, no part crossings, correct arrow/start/end semantics and one-to-one `data_map` targets.
- Steps are consecutive and route stages use objective/method/output swimlanes; all steps, cells, connectors, labels and legends remain on canvas without overlap.
- Chart marks match source cells or declared derivations; axes/units, ticks, legends, errors, significance and sample size are checked independently. Source edits retain unchanged geometry unless explicitly requested.
- PDF opens with fonts inspected; non-blank PNG meets requested aspect, DPI and color; optional EPS/TIFF are real read-back exports.
- Only source-complete content with all critical checks passing may be `complete`; otherwise retain `incomplete`, `blocked`, or `failed` with exact reasons.

## Failure modes
| Symptom | Action |
|---|---|
| required input/material absent | write `missing_information`; use `blocked` when no valid figure remains |
| ambiguous label, endpoint, quote or direction | require unique IDs/evidence or remove the affected element; never choose silently |
| missing route cell or unreadable passage | show `Not reported`/uncertainty; do not fill from plausibility |
| font missing | use discovered CJK/metric-compatible fallback and record substitution |
| renderer unavailable | follow recorded CairoSVG → rsvg → LibreOffice → PyMuPDF fallbacks |
| layout/export check fails | revise graph/canvas and rerun; never claim complete |

## Budget
At most 900 seconds and 64 model requests per case. Save the honest early result first, then improve the reviewed graph incrementally.
