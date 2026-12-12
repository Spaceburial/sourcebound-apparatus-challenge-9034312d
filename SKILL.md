---
name: source-bound-setup-routes
description: Use when asked to create or edit an editable experimental apparatus diagram, material-flow chart, numbered workflow, technical route map, swimlane figure, or source-bound mechanism schematic from papers, lists, or existing SVG. Reads actual case materials and writes result.json, layered SVG, PDF, PNG, and verification evidence.
---

# Source-bound apparatus and technical routes

Agent determines scientific meaning; scripts only parse, lay out, render, and verify. Never infer entities, connections, values, or steps from filenames or domain labels.

## Workflow

1. Read `/input/case.json`, `/input/task.md`, and every original `output_contract` field. Copy exact keys and required filenames; do not guess semantics from a field name.
2. Prepare inputs and an early result:
   `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --work /app/work --prepare-only`
   Read `/app/work/materials_index.json`, extracted page text, `/app/work/materials_fulltext.txt`, and `/app/output/probe.json`. **Awaiting Agent IR is not a final deliverable.**
3. Read `/skills/weekly-skill/references/ir_guide.md` and `schema/figure.schema.json`. Personally extract the scientific IR into `/app/work/figure.ir.json`. Every node, edge, and step needs `{source_id, page|line|section|field, quote}` copied verbatim from extracted text. Register omitted source elements and reasons.
4. Apparatus flow endpoints must name declared node interfaces (`side` plus `offset`). Use `waste` and `recycle` explicitly. Routes use stages × lanes; decision branches need conditions. Keep labels concise and preserve source numbering in `source_no`; figure numbering comes only from `steps`.
5. If an output-contract key has no unambiguous automatic mapping, put its exact key and evidence-bound value in `/app/work/contract_values.json`. Never use this file to override status or verification.
6. Render and verify:
   `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --work /app/work --ir /app/work/figure.ir.json`
   Add `--values /app/work/contract_values.json` when needed.
7. Read `ir_validation.json`, `figure.geometry.json`, `consistency_report.json`, `export.json`, and `result.json`; inspect `figure.png`. Correct the IR and rerun until required checks pass. Do not edit SVG coordinates to conceal an IR or layout error.
8. For IR edits, add `--edits /app/work/edits.json`. For an existing SVG, follow `references/editing.md` and use `--svg-source <original.svg> --svg-edits /app/work/svg_edits.json`; preserve non-target elements.
9. Finish only after `result.json` contains `case_id`, every contract key at the root, honest status, sources, uncertainty, and change records. Save partial artifacts rather than exhausting the budget.

## Validation

- Quotes and scientific numbers match source text; endpoint IDs and interfaces exist.
- Pipes are orthogonal, closed at interfaces, and do not cross component interiors.
- Nodes fit the canvas; route cells, labels, and steps do not overflow.
- Procedure numbers are continuous and generated from the same `steps.json`.
- SVG retains live text, stable IDs, layers, and the embedded source IR.
- PDF opens with embedded fonts; PNG decodes and is non-blank.
- `parse.status` describes input extraction; `case_status` is derived from actual checks.

## Failure modes

| Symptom | Action |
|---|---|
| Material missing/unreadable | Record `missing_information`; block unsupported content, never invent it. |
| Ambiguous interface or direction | Record uncertainty; use inferred grey dash only for an explicitly marked inference. |
| Required contract value unresolved | Fill `contract_values.json` or remain `blocked`. |
| Font missing/substituted | Record substitution; inspect PDF glyphs and embedding. |
| PDF/PNG renderer unavailable | Retain editable SVG and exact export failure; remain `incomplete`. |
| Routing/export/check failure | Preserve intermediate files, fix the cause, rerun; never mark `complete`. |

Budget: 900 seconds and 64 model requests per case. Write the skeleton and IR early, then improve incrementally.
