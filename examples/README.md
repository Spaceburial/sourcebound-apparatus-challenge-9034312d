# Synthetic minimal examples

These examples contain invented source text solely to demonstrate the interface. They are **not official cases, prepared answers, experimental data, or benchmark results**.

From the package root:

```bash
python3 run.py \
  --case examples/apparatus/case.json \
  --out /tmp/apparatus-output --work /tmp/apparatus-work --strict

python3 run.py \
  --case examples/route/case.json \
  --out /tmp/route-output --work /tmp/route-work --strict
```

The apparatus example covers named interfaces, feed direction, cooling-water recycle, a waste outlet, a numerical specification, and three numbered steps. The route example covers stage × method/output swimlanes, a decision, two branch conditions, a return loop, and a milestone.

A successful run writes real `figure.svg`, `figure.pdf`, `figure.png`, `intermediate.json`, `parts.json`, `pipes.json`, `steps.json`, `element_sources.json`, `figure.geometry.json`, `verification.json`, and `result.json`. `--strict` returns nonzero unless the computed `case_status` is `complete`; ordinary case-level failures otherwise return structured results without crashing the calling Agent.
