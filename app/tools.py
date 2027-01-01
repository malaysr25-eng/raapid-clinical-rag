"""The tools the model can call. All data is mock. Every call is checked, timed and limited by code."""
import ast
import json
import operator
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import date
from pathlib import Path

CODES = json.loads((Path(__file__).parent / "icd10_mock.json").read_text(encoding="utf-8"))
TIMEOUT = 2.0
MEMBERS = {
    "MBR-1001": {"plan": "Northfield Advantage Plus", "from": "2025-01-01", "to": "2026-12-31"},
    "MBR-1002": {"plan": "Northfield Advantage", "from": "2024-01-01", "to": "2026-12-31"},
    "MBR-1003": {"plan": "Northfield Advantage", "from": "2025-06-01", "to": "2026-02-28"},
}
SLOW_MEMBER = "MBR-9000"  # The mock payer system never answers for this member, to show the timeout path.
CATALOGUE = """- icd10_lookup(query): look up an ICD-10-CM code, or find codes for a condition. Returns description and mock HCC.
- check_eligibility(member_id, service_date): is the member covered on that date (YYYY-MM-DD)?
- calculate(expression): exact arithmetic with + - * / ** and round(). Use it for any calculation."""
_pool = ThreadPoolExecutor(max_workers=8)


class ToolInputError(ValueError):
    pass


def icd10_lookup(query=None, **_):
    if not query:
        raise ToolInputError("query is required")
    wanted = query.strip().upper()
    if re.fullmatch(r"[A-Z]\d[0-9A-Z](\.[0-9A-Z]{1,4})?", wanted):
        found = [c for c in CODES if c["code"] == wanted]
    else:
        ask = set(re.findall(r"[a-z0-9]+", query.lower())) - {"with", "of", "the", "and", "code", "for", "icd", "10"}
        ranked = [(len(ask & set(re.findall(r"[a-z0-9]+", f"{c['description']} {c['also']}".lower()))) / max(len(ask), 1), c)
                  for c in CODES]
        found = [c for s, c in sorted(ranked, key=lambda x: -x[0]) if s >= .5][:4]
    return {"matches": [{k: c[k] for k in ("code", "description", "hcc")} for c in found]}


def check_eligibility(member_id=None, service_date=None, **_):
    if not member_id or not service_date:
        raise ToolInputError("member_id and service_date are required")
    try:
        day = date.fromisoformat(service_date)
    except ValueError:
        raise ToolInputError("service_date must be YYYY-MM-DD") from None
    member_id = member_id.upper()
    if member_id == SLOW_MEMBER:
        time.sleep(TIMEOUT * 2)
    member = MEMBERS.get(member_id)
    if not member:
        return {"matches": []}
    covered = date.fromisoformat(member["from"]) <= day <= date.fromisoformat(member["to"])
    return {"member_id": member_id, "service_date": service_date, "eligible": covered, "plan": member["plan"],
            "coverage_from": member["from"], "coverage_to": member["to"]}


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.Pow: operator.pow, ast.USub: operator.neg}


def calculate(expression=None, **_):
    if not expression or len(expression) > 120:
        raise ToolInputError("expression is required, at most 120 characters")

    def run(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            left, right = run(node.left), run(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 6:
                raise ToolInputError("exponent too large")
            return OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
            return OPS[type(node.op)](run(node.operand))
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "round" and not node.keywords:
            args = [run(a) for a in node.args]
            return round(args[0], int(args[1])) if len(args) == 2 else round(*args)
        raise ToolInputError("only arithmetic is allowed")

    try:
        value = run(ast.parse(expression, mode="eval").body)
    except (SyntaxError, TypeError, ZeroDivisionError, OverflowError) as e:
        raise ToolInputError(f"cannot calculate: {type(e).__name__}") from None
    return {"expression": expression, "value": round(value, 4)}


TOOLS = {"icd10_lookup": icd10_lookup, "check_eligibility": check_eligibility, "calculate": calculate}


def run_tool(name, arguments, run_id, timeout=TIMEOUT):
    """Run one call and always return a record: a failed tool is information for the model, never a crash."""
    started = time.perf_counter()
    arguments = {k: v for k, v in arguments.items() if v is not None}
    try:
        result = _pool.submit(TOOLS[name], **arguments).result(timeout=timeout)
        status = "not_found" if result.get("matches") == [] else "ok"
    except FutureTimeout:
        status, result = "timeout", {"error": f"{name} did not answer within {timeout:g} seconds"}
    except ToolInputError as e:
        status, result = "invalid", {"error": str(e)}
    except Exception as e:  # A broken tool must not take the request down.
        status, result = "error", {"error": type(e).__name__}
    return {"id": run_id, "name": name, "arguments": arguments, "status": status, "result": result,
            "ms": round((time.perf_counter() - started) * 1000)}
