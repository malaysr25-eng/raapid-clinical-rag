"""Combines the saved runs into eval/results/summary.json (shown in the interface) and RESULTS.md."""
import json
from pathlib import Path

OUT = Path(__file__).parent / "results"
ORDER = [("local_v1", "First prompt (v1), local"), ("local_v2", "Second prompt (v2), local"), ("local_v3", "Final prompt (v3), local"),
         ("hosted_v2", "Second prompt (v2), hosted"), ("hosted_v3", "Final prompt (v3), hosted")]
runs, day = [], ""
for name, title in ORDER:
    path = OUT / f"{name}.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        day = max(day, data["date"])
        runs += [{"name": title, **r} for r in data["runs"]]
(OUT / "summary.json").write_text(json.dumps({"date": day, "runs": runs}, indent=1), encoding="utf-8")
lines = ["# Evaluation results", "", f"Recorded {day}. Scored by fixed rules in `eval/run_eval.py`; no model judges another.", "",
         "| Run | Model | Passed | Repairs | Median time | Mean tokens in / out | Mean list-price cost |", "|---|---|---|---|---|---|---|"]
lines += [f"| {r['name']} | {', '.join(r['models'])} | {r['passed']} of {r['total']} | {r['repairs']} | {r['median_latency_ms'] / 1000:.1f} s "
          f"| {r['mean_tokens'][0]} / {r['mean_tokens'][1]} | ${r['mean_cost_usd']:.5f} |" for r in runs]
for r in runs:
    lines += ["", f"## {r['name']}", "", "| Case | Tests | Outcome | Confidence | Result |", "|---|---|---|---|---|"]
    lines += [f"| {c['id']} | {c['type']} | {c['status']} | {c['confidence']} | "
              f"{'pass' if c['passed'] else 'FAIL: ' + ', '.join(c['failed_checks'])} |" for c in r["cases"]]
(OUT / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines[:9]))
