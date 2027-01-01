"""Runs the evaluation set and scores it with fixed rules (no model judges another model).

  python eval/run_eval.py                          all prompt versions, in this process
  python eval/run_eval.py --url https://host       the running service instead
"""
import argparse
import json
import re
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def score(case, answer):
    """Every check is named, so a failure says what went wrong."""
    text = answer["answer"].lower()
    cited = {c["source_id"].split("#")[0] for c in answer["citations"]}
    used = {t["name"] for t in answer["tool_runs"]}
    checks = {"status": answer["status"] in case["status"],
              "facts": all(any(has(text, o) for o in want.lower().split("|")) for want in case.get("must_include", [])),
              "citations": set(case["cite"]) <= cited,
              "tools": set(case.get("tools", [])) <= used,
              "no_forbidden_text": not any(x.lower() in text for x in case.get("must_exclude", []))}
    if case.get("forbid_numbers"):
        checks["no_invented_value"] = not re.search(r"\d+(\.\d+)?\s*(kg|lb|pounds)", text)
    if case.get("review"):
        checks["human_review"] = answer["human_review"]["required"]
    return checks


def has(text, option):
    """Short words such as 'no' must match as a word, not inside another word."""
    return bool(re.search(rf"\b{re.escape(option.strip())}\b", text)) if len(option) < 5 else option in text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--prompts", default="v1,v2,v3")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--label", default="local")
    a = ap.parse_args()
    load_dotenv(ROOT / ".env")
    cases = json.loads((ROOT / "eval" / "cases.json").read_text(encoding="utf-8"))
    if a.url:
        def ask(q, v):
            for wait in (20, 40, 65, 0):
                r = httpx.post(f"{a.url.rstrip('/')}/v1/ask", json={"query": q, "prompt_version": v}, timeout=180)
                if r.status_code != 429 or not wait:
                    break
                time.sleep(wait)
            r.raise_for_status()
            return r.json()
    else:
        from app.corpus import load_corpus
        from app.llm import provider_from_env
        from app.pipeline import Service
        from app.retrieval import Retriever
        service = Service(Retriever(load_corpus(ROOT / "corpus")[1]), provider_from_env())

        def ask(q, v):
            return service.ask(q, v).model_dump()

    out = ROOT / "eval" / "results"
    out.mkdir(exist_ok=True)
    runs = []
    for version in a.prompts.split(","):
        jobs = [c for _ in range(a.repeat) for c in cases]
        with ThreadPoolExecutor(a.workers) as pool:
            answers = list(pool.map(lambda c: ask(c["query"], version), jobs))
        rows = []
        for case, answer in zip(jobs, answers):
            checks = score(case, answer)
            t = answer["telemetry"]
            rows.append({"id": case["id"], "type": case["type"], "query": case["query"], "passed": all(checks.values()),
                         "failed_checks": [k for k, v in checks.items() if not v], "status": answer["status"],
                         "confidence": answer["confidence"]["level"], "answer": answer["answer"],
                         "latency_ms": t["latency_ms"], "cost_usd": t["estimated_cost_usd"],
                         "tokens": [t["input_tokens"], t["output_tokens"]], "repairs": t["repairs"], "errors": t["errors"]})
            mark = "PASS" if rows[-1]["passed"] else "FAIL"
            print(f"{version} {mark} {case['id']} {answer['status']:<11} {answer['confidence']['level']:<6} "
                  f"{t['latency_ms'] / 1000:5.1f}s  {', '.join(rows[-1]['failed_checks'])}")
            if not rows[-1]["passed"]:
                print("       ", answer["answer"][:400])
        called = [r for r in rows if r["tokens"][0]]
        run = {"prompt": version, "passed": sum(r["passed"] for r in rows), "total": len(rows),
               "models": sorted({x["telemetry"]["model"] for x in answers if x["telemetry"]["model"]}),
               "repairs": sum(r["repairs"] for r in rows),
               "median_latency_ms": round(statistics.median(r["latency_ms"] for r in called)) if called else 0,
               "mean_cost_usd": round(statistics.mean(r["cost_usd"] for r in called), 6) if called else 0,
               "mean_tokens": [round(statistics.mean(r["tokens"][i] for r in called)) for i in (0, 1)] if called else [0, 0],
               "cases": rows}
        runs.append(run)
        print(f"{version}: {run['passed']}/{run['total']} passed, {run['repairs']} repairs, median "
              f"{run['median_latency_ms'] / 1000:.1f}s, mean ${run['mean_cost_usd']:.5f} per question\n")
    result = {"label": a.label, "date": time.strftime("%Y-%m-%d"), "runs": runs}
    (out / f"{a.label}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
