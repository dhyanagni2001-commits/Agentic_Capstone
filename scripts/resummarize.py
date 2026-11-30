"""Recompute summary metrics from stored per-session results (no re-run). Used when a metric definition changes."""

import json
from pathlib import Path

from evals.metrics import summarize

latest_path = Path("evals/results/latest.json")
latest = json.loads(latest_path.read_text())
results_dir = Path(latest["results_dir"])
for run in latest["runs"]:
    rows = [json.loads(line) for line in (results_dir / f"{run['config']}.jsonl").read_text().splitlines()]
    run["summary"] = summarize(rows)
latest_path.write_text(json.dumps(latest, indent=2))
(results_dir / "summary.json").write_text(json.dumps({k: v for k, v in latest.items() if k != "results_dir"}, indent=2))
print({r["config"]: r["summary"]["silent_error_sessions"]["k"] for r in latest["runs"]})
