#!/usr/bin/env python3
"""Inspect one case and write a compact graph.json draft for native scientific review."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chartlib.caseio import dump_json, load_case
from chartlib.graph import auto_chart, expand_graph_shorthand, raw_graph_from_case


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--out", default="/app/work/graph.json")
    parser.add_argument("--reviewed", action="store_true", help="assert that the native agent has reviewed the draft semantics")
    args = parser.parse_args()
    bundle = load_case(args.case)
    print("TABLES")
    for table in bundle.get("tables", []):
        print(json.dumps({"id": table.get("id"), "columns": table.get("columns"), "rows": len(table.get("records", [])), "first_source_row": table.get("records", [{}])[0].get("row") if table.get("records") else None}, ensure_ascii=False))
    print("SOURCES")
    for source in bundle.get("sources", []):
        print(json.dumps({key: source.get(key) for key in ("id", "name", "kind", "origin")}, ensure_ascii=False))
    raw = raw_graph_from_case(bundle) or auto_chart(bundle)
    raw = expand_graph_shorthand(raw, bundle)
    raw["extraction"] = "agent_reviewed" if args.reviewed else "table_mapping"
    target = Path(args.out)
    dump_json(target, raw)
    print(f"DRAFT {target}")
    print("Review table/column choice, units, error meaning, n, annotations, and chart type. Compact series may use {name, table, x_column, column}; the engine expands exact per-cell evidence.")
    if not args.reviewed:
        print("After native review, change extraction to agent_reviewed (or rerun scaffold with --reviewed), then run:")
    else:
        print("Reviewed draft written. Render with:")
    print(f"python3 {ROOT / 'run.py'} --case {args.case} --out /app/output --graph {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
