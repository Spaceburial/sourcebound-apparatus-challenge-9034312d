# Source-bound apparatus and technical-route Skill

Create or edit experimental apparatus diagrams, material-flow figures, numbered workflows, stage × lane technical routes, and simple source-bound mechanism graphs. The deliverable is an evidence-linked, editable figure rather than an image-generation prompt.

## Architecture

```text
case.json + task.md + original materials
        ↓ prepare_sources
source manifest + page text + early incomplete result.json
        ↓ Agent scientific extraction (required for narrative sources)
intermediate.json (IR) + optional contract_values.json
        ↓ normalize → semantic/evidence checks → layout → orthogonal A* routing
layered live-text SVG + absolute interface geometry
        ↓ real export + cross-artifact verification
PDF + PNG + parts/pipes/steps + evidence + final result.json
```

The separation is deliberate. The Agent decides what the source means; deterministic code decides where validated elements are drawn and whether deliverables agree. A successful export or quote match does not certify the Agent's scientific interpretation.

## Standard invocation

The evaluator installs this directory as `/skills/weekly-skill`.

```bash
python3 /skills/weekly-skill/run.py \
  --case /input/case.json --out /app/output --work /app/work --prepare-only
```

Read the source index and extracted text, then write `/app/work/figure.ir.json` according to `references/ir_guide.md`.

```bash
python3 /skills/weekly-skill/run.py \
  --case /input/case.json --out /app/output --work /app/work \
  --ir /app/work/figure.ir.json \
  --values /app/work/contract_values.json
```

Omit `--values` when every original `output_contract` key has an unambiguous automatic mapping. Use `--strict` for local regression tests; it returns nonzero unless `case_status=complete`.

## Input handling

- `case.json`: `case_id`/`id`, an optional explicit `figure_ir`/`ir`/`graph`, and `output_contract`. Contract descriptors may be mappings, lists, or JSON-Schema-like properties.
- Materials: paths referenced by the case plus supported files under the case directory. The input directory itself is authoritative; filenames are not scientific evidence.
- Text: UTF-8 TXT, MD, CSV, TSV, JSON, XML, SVG, YAML.
- PDF: `pdftotext -layout` with `pypdf` fallback and page-preserving extraction. Empty/scanned text layers are flagged.
- Office: text extraction from DOCX and slide-ordered PPTX OOXML.
- Images: `tesseract` when available. OCR output is uncertainty-marked and must be visually checked.

Every material receives an ID, SHA-256, byte count, extraction method, status, and page count. Evidence quotes are checked against the extracted source, including page/line ranges, section-heading order, and original JSON/CSV field association when those locators are supplied. Unreadable or empty-partial materials produce missing-information records and a required failed extraction check, so they cannot silently yield `complete`.

## IR and layout guarantees

The schema is in `schema/figure.schema.json`; practical rules and minimal JSON are in `references/ir_guide.md`.

- **Interfaces:** apparatus flow endpoints name declared interfaces. `parts.json` contains absolute interface coordinates after layout.
- **Routing:** all connectors are orthogonal polylines. A* searches an obstacle-aware nonuniform grid; recycle/loop connectors can use a dedicated bus. Unresolved routes fail verification instead of being hidden.
- **Labels:** real font metrics guide wrapping. Edge-label candidates avoid nodes, panels, stage headers, and earlier labels.
- **Routes:** ordered stages form columns and methods/outputs form lanes. Decision branches require conditions; milestones remain source-bound.
- **Steps:** one `steps.json` drives both the figure panel and `steps.md`, with continuous numbering.
- **Editability:** SVG text remains `<text>`, scientific groups carry stable `data-id` values, evidence is in `<desc>`, layers remain separate, and the full IR is embedded in `<metadata id="source-ir">`.
- **Provenance:** `element_sources.json`, `data_map.json`, `source_manifest.json`, `figure.geometry.json`, `change_log.json`, and `consistency_report.json` expose different parts of the audit trail.

## Outputs

| File | Purpose |
|---|---|
| `result.json` | Case state, root-level contract mirror, artifacts, evidence, checks, uncertainty, and changes |
| `intermediate.json` | True editable IR used for regeneration |
| `figure.svg` | Layered editable vector figure with live text |
| `figure.pdf` | Real vector export when a capable renderer is available |
| `figure.png` | Real rendered, decoded, non-blank preview |
| `parts.json` / `pipes.json` | Components, absolute interfaces, connections, and orthogonal points |
| `steps.json` / `steps.md` | Shared numbered procedure source and readable rendering |
| `figure.geometry.json` | Bounds, routes, label boxes, warnings, font and canvas details |
| `element_sources.json` / `data_map.json` | Element-to-source and element-to-encoding mappings |
| `verification.json` / `consistency_report.json` | Executed checks and detailed failures |
| `export.json` / `probe.json` | Actual renderer fallback records and detected runtime capabilities |

## Export behavior

PDF/PNG export tries available renderers in order: CairoSVG, `rsvg-convert`, LibreOffice, then ImageMagick. PDF preview uses `pdftoppm` when available. Temporary conversion files stay on the output filesystem. `pdffonts` checks font embedding; Pillow checks PNG dimensions and non-blank content.

A raster-only PDF can open successfully yet still fail the font/vector requirement. Missing renderers produce an honest `incomplete` result and retain the SVG; no placeholder image is substituted. Font substitution is recorded in `result.json` and `figure.geometry.json`.

## Result states

- `parse.status`: `ok`, `partial`, or `failed` for case/material extraction.
- `case_status`: `complete`, `incomplete`, `blocked`, or `failed` for actual task completion.
- `complete` requires a generated figure, passing required semantic/geometry/export checks, and every required contract value.
- Unknown required contract fields remain null with `null_reasons` and `missing_information`; `contract_values.json` is the explicit Agent path for resolving them.
- Status and verification cannot be overridden through `contract_values.json`.

## Editing

IR edits regenerate the whole figure from one source of truth. Existing SVG edits change only targeted XML elements and check non-target preservation. Operation formats and commands are in `references/editing.md`.

## Minimal examples and preflight

Two invented, explicitly labeled examples are under `examples/`; commands are in `examples/README.md`. They are interface demonstrations, not official cases or prepared answers.

```bash
python3 preflight.py
python3 run.py --case examples/apparatus/case.json \
  --out /tmp/apparatus-output --work /tmp/apparatus-work --strict
python3 run.py --case examples/route/case.json \
  --out /tmp/route-output --work /tmp/route-work --strict
```

The package uses only text resources (`md/json/csv/txt/py/sh`), at most 50 files, 500 KB per file, 2 MB total, LF line endings, and no symlinks. `GITHUB_URL.txt`, when present, must contain an anonymous-access public repository URL on its first line.

## Dependencies and limits

Python 3 is required. Core IR handling and SVG generation use the standard library. Pillow improves font measurement and preview checks. Source/export fallbacks use the tools already available in the execution environment; the Skill performs no runtime downloads, external API calls, or hidden-case lookups.

Narrative scientific extraction requires the calling Agent. The tool does not judge whether an experimental design is sound, does not infer missing connections, and does not produce engineering-scale drawings. OCR quality depends on the source. Direct SVG editing deliberately avoids inventing a full semantic graph. Runtime measurements in `result.json` vary; the SVG is deterministic for the same IR, font metrics, and renderer inputs.

Released under the MIT License; see `LICENSE.txt`.
