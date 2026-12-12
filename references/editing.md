# Source-preserving edits

## IR edit and regenerate

Use this path when `intermediate.json` or another explicit IR exists. Supported operations are `add/update/remove` for `node`, `edge`, `step`, `stage`, `lane`, and `zone`, plus `set_canvas` and `add_uncertainty`.

```json
{
  "operations": [{
    "op": "update_node",
    "id": "r1",
    "set": {"label": "Jacketed reactor R-1", "source": {"source_id": "src001", "page": 2, "quote": "The jacketed reactor R-1 was used."}},
    "reason": "Match the revised source terminology"
  }]
}
```

Run with `--ir <old-IR> --edits <edits.json>`. New scientific content requires evidence. Node removal with connected edges is rejected unless `cascade: true` is explicit. Before/after values and reasons enter `change_log.json`.

## Existing SVG edit

Use this path for a pre-existing editable SVG when no IR is available. The editor preserves non-target XML elements and verifies their IDs/content; it does not reconstruct a semantic graph from the picture.

```json
{
  "operations": [
    {"op": "set_text", "id": "label-r1", "text": "Jacketed reactor R-1", "reason": "Terminology correction", "source": {"source_id": "src001", "page": 2, "quote": "The jacketed reactor R-1 was used."}},
    {"op": "set_attribute", "id": "flow-r1-c1", "name": "stroke", "value": "#007C91", "reason": "Match material-flow legend"}
  ]
}
```

Run:

```bash
python3 /skills/weekly-skill/run.py \
  --case /input/case.json --out /app/output --work /app/work \
  --svg-source /input/original.svg --svg-edits /app/work/svg_edits.json
```

Supported SVG operations are `set_text`, `set_attribute`, `set_style`, and `remove_element`. IDs must be unique. Changing IDs is blocked. `set_text` on a group requires one descendant text element or an unambiguous `text_id`. Always inspect the new PNG and `verification.json`; a preservation failure blocks completion.
