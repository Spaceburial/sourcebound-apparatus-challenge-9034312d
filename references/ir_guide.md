# Evidence-bound IR guide

`intermediate.json` is the true editable source. The Agent writes it from actual materials; the renderer does not perform narrative entity extraction.

## Source rules

1. Use `source_id` from `materials_index.json`. Copy `quote` from that source's extracted page text without paraphrase. Whitespace normalization is only for line-wrap tolerant comparison.
2. Add a page, line, section, or field locator. Page and line locators are checked within the corresponding extracted page/line range; section headings must precede the quote; JSON/CSV fields are checked against the original structured data. Unsupported field-locator types are rejected. Every displayed specification, condition, and numeric value must occur in the attached quote.
3. Register source elements not drawn under `omissions: [{name, reason, source}]`. `standalone: true` is required for a deliberately unconnected node.
4. Use `certainty: inferred` only when the Agent explicitly infers a relation from sequence. It becomes a grey dashed element and an uncertainty record. No connection is preferable to an unsupported connection.

## Minimal structure

```json
{
  "figure_type": "apparatus",
  "title": "Source-derived title",
  "language": "zh-CN",
  "canvas": {"width": 1600, "height": 1000, "auto_expand": true},
  "nodes": [{
    "id": "r1", "label": "Reactor R-1", "type": "reactor",
    "specs": ["80 °C"],
    "interfaces": [{"id": "feed", "side": "left"}, {"id": "out", "side": "right"}],
    "source": {"source_id": "src001", "page": 1, "quote": "Reactor R-1 operates at 80 °C."}
  }],
  "edges": [],
  "steps": [],
  "stages": [],
  "lanes": [],
  "omissions": [],
  "uncertainty": []
}
```

A standalone one-node example is schematically valid only with `"standalone": true`; real apparatus normally has multiple nodes. See `examples/apparatus/apparatus.ir.json` for complete connected input and `examples/route/route.ir.json` for a swimlane route.

## Apparatus and material flow

- Give repeated devices distinct IDs and source-derived labels. `type` selects an editable symbol: `gas_cylinder`, `valve`, `reactor`, `condenser`, `pump`, `reservoir`, `receiver`, `sensor`, `detector`, `filter`, `column`, `sample`, `waste`, or `generic`.
- Declare every used interface with a unique ID, `side: left|right|top|bottom`, and optional fractional `offset` in [0,1]. The renderer converts these to absolute coordinates in `parts.json`.
- Each material/energy/signal/waste/recycle edge uses `from: {node, interface}` and `to: {node, interface}`. Do not use a center-to-center line as a substitute for a port.
- Use `kind: waste` for a waste outlet and `kind: recycle` for return flow. Add `route: bottom` when a separate return bus is appropriate. `medium`, `conditions`, and `label` must preserve source meaning.
- Procedure steps are sorted once and renumbered continuously. Keep original labels in `source_no`; link `part_ids` to existing nodes.

## Technical route and workflow

- `stages` supply ordered columns and `lanes` supply rows such as methods and outputs. Nodes reference their IDs with `stage` and `lane`.
- Use `type: decision` for a decision. Every outgoing branch then needs `condition`; use `kind: loop` for a documented return and `kind: branch` for a conditional forward branch.
- Use `type: milestone` for a milestone. A stage may also carry `milestone` text. `derived_from` records which sourced nodes support a derived stage label.
- Keep card labels short; put detailed operating text in `steps` and evidence, not in a dense node.

## Mechanism-like sources

The same graph supports `figure_type: mechanism` and edge kinds `activate`, `inhibit`, `bind`, `modify`, and `transport`. Use `zones` with `node_ids` for source-stated compartments. Do not force an apparatus workorder into a biological mechanism or infer biological relationships from a mistaken domain label.

## Contract values

Automatic mappings cover common artifact, evidence, verification, change-log, and uncertainty keys. For any other contract key, write:

```json
{
  "exact_contract_key": {
    "value": "source-bound content in the required type",
    "evidence": [{"source_id": "src001", "page": 1, "quote": "verbatim source quote"}]
  }
}
```

Pass this file with `--values`. Keys `case_status`, `status`, `parse`, `verification`, and `missing_information` are deliberately not user-overridable.
