"""The request path: retrieve -> gate -> model loop with tools -> verify -> repair -> score -> typed answer.

The model proposes; code decides. Nothing reaches the caller unless its quote is really in a retrieved chunk or tool result.
"""
import json
import re
import time
import uuid

from pydantic import ValidationError

from .llm import ModelUnavailable, extract_json, inline_schema
from .prompts import PROMPTS, build_prompt
from .retrieval import MEMBER, MIN_COVERAGE
from .schemas import Answer, ModelStep
from .tools import run_tool

MAX_MODEL_CALLS = 5
MAX_REPAIRS = 2
MAX_TOOL_CALLS = 8
CONTEXT_WORDS = 1200
CODE = re.compile(r"\b[A-Z]\d[0-9A-Z](?:\.[0-9A-Z]{1,4})?\b")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
UNIT_POWER = re.compile(r"\^\d")
ELIGIBILITY = re.compile(r"\b(eligib\w*|enrolled|active coverage|covered on)\b", re.I)
APPLIES_RULE = re.compile(r"\b(support\w*|criteria|submit\w*|submission|coded?|covered|coverage|qualif\w*|meets?|allowed)\b", re.I)
MEASURED = re.compile(r"\d+(?:\.\d+)?\s*(?:percent|%|mg|mmhg|kg|cm|ml|pg)", re.I)
SCHEMA = inline_schema(ModelStep)
REFUSAL = "The available documents do not contain enough information to answer this question."
GATE = "No passage in the document set matches this question closely enough."


def flat(text):
    """Compare quotes without case, spacing or punctuation differences."""
    return " ".join(re.findall(r"[a-z0-9]+(?:\.\d+)?", text.lower().replace("\u2019", "'")))


def render_tool(t):
    return (f"<tool_result id=\"{t['id']}\" tool=\"{t['name']}\" status=\"{t['status']}\">\n"
            f"arguments: {json.dumps(t['arguments'])}\nresult: {json.dumps(t['result'])}\n</tool_result>")


class Service:
    def __init__(self, retriever, llm):
        self.retriever, self.llm = retriever, llm

    def ask(self, question, prompt_version="v3"):
        run = Run(question.strip(), prompt_version)
        found, coverage = self.retriever.search(run.question)
        run.names_member = bool(self.retriever.members_in(run.question))
        run.passages, run.coverage = within_budget(found), coverage
        # A pure eligibility question is answered by a tool, so it may pass without matching passages.
        by_tool = bool(ELIGIBILITY.search(run.question) and MEMBER.search(run.question))
        if not found and not by_tool:
            run.errors.append("empty_retrieval")
            return run.refuse([GATE])
        if by_tool:
            run.coverage = max(coverage, .8)
        elif coverage < MIN_COVERAGE:
            run.errors.append("low_retrieval_coverage")
            return run.refuse([GATE])
        try:
            return self.reason(run)
        except ModelUnavailable as e:
            run.errors.append("model_unavailable")
            return run.finish("unavailable", str(e), [], ["No answer was generated. The closest passages are listed."],
                              (0, ["The language model could not be reached."]))

    def reason(self, run):
        problems, step, kept = [], None, None
        while run.model_calls < MAX_MODEL_CALLS:
            last = run.model_calls == MAX_MODEL_CALLS - 1 or len(run.tools) >= MAX_TOOL_CALLS
            prompt = build_prompt(run.question, run.passages, run.tools, problems, last, render_tool)
            reply = self.llm.generate(PROMPTS[run.version], prompt, SCHEMA)
            run.count(reply)
            step, problems = parse_step(reply.text)
            if not problems and step.action == "call_tools":
                if last or not step.tool_calls:
                    problems = ["Use action \"finish\": no tool call is possible or none was given."]
                else:
                    self.call_tools(run, step.tool_calls)
                    continue
            if not problems:
                good, problems = verify(step, run)
                if not problems and not kept and not last:
                    # Every claim is proven, but is the deciding fact shown? Ask once, and keep this answer in case the next is worse.
                    problems = missing_basis(good, run)
                    if problems:
                        kept = (step, good)
                        run.errors.append("asked_for_deciding_fact")
                        continue
                if not problems:
                    return run.conclude(step, good, dropped=0)
            if kept:
                return run.conclude(*kept, dropped=0)
            run.errors.append("rejected_reply")
            if run.repairs >= MAX_REPAIRS:
                break
            run.repairs += 1
        if kept:
            return run.conclude(*kept, dropped=0)
        # Repairs are used up: keep only what code could prove, or refuse.
        if step is None or step.action != "finish":
            run.errors.append("unusable_model_output")
            return run.refuse(["The language model did not return a usable reply."])
        good, _ = verify(step, run)
        return run.conclude(step, good, dropped=len(step.claims) - len(good))

    @staticmethod
    def call_tools(run, requests):
        done = {(t["name"], json.dumps(t["arguments"], sort_keys=True)) for t in run.tools}
        for r in requests[:MAX_TOOL_CALLS - len(run.tools)]:
            arguments = r.arguments.model_dump(exclude_none=True)
            key = (r.name, json.dumps(arguments, sort_keys=True))
            if key in done:
                continue
            done.add(key)
            record = run_tool(r.name, arguments, f"tool-{len(run.tools) + 1}")
            run.tools.append(record)
            if record["status"] in ("timeout", "error", "invalid"):
                run.errors.append(f"tool_{record['status']}")


def within_budget(found, limit=CONTEXT_WORDS):
    """Best passages first until the context budget is used, so a longer corpus never means a longer prompt."""
    kept, used = [], 0
    for chunk, score in found:
        size = len(chunk.text.split())
        if kept and used + size > limit:
            break
        kept.append((chunk, score))
        used += size
    return kept


def parse_step(text):
    try:
        data = extract_json(text)
    except ValueError as e:
        return None, [f"The reply was not valid JSON ({e})."]
    try:
        return ModelStep.model_validate(data), []
    except ValidationError as e:
        return None, [f"Schema error at {'.'.join(map(str, x['loc'])) or 'top level'}: {x['msg']}" for x in e.errors()[:6]]


def verify(step, run):
    """Return (claims that are proven, problems with the rest). This is the grounding check."""
    sources = {c.id: c.evidence for c, _ in run.passages}
    sources |= {t["id"]: json.dumps({**t["arguments"], **t["result"]}) for t in run.tools}
    failed = {t["id"] for t in run.tools if t["status"] in ("timeout", "error", "invalid")}
    looked_up = " ".join(json.dumps(t["result"]) for t in run.tools if t["name"] == "icd10_lookup")
    good, problems = [], []
    if step.support is None:
        problems.append("support is required when action is \"finish\".")
    if step.support == "none":
        return [], problems
    if not step.claims:
        problems.append("Give at least one claim with a source, or set support to \"none\".")
    for n, claim in enumerate(step.claims, 1):
        issue = check_claim(claim, sources, failed, run.question, looked_up)
        if issue:
            problems.append(f"Claim {n}: {issue}")
        else:
            good.append(claim)
    return good, problems


def missing_basis(claims, run):
    """What a reviewer would need to check the conclusion: the rule, the measured value, or the coverage dates."""
    if not claims:
        return []
    text = " ".join(c.text for c in claims)
    kinds = {c.id: c.kind for c, _ in run.passages}
    cited = [(s.source_id, s.quote) for c in claims for s in c.sources]
    out = []
    if APPLIES_RULE.search(run.question) and run.names_member:
        if not any(kinds.get(i) in ("policy", "guideline") for i, _ in cited) and {"policy", "guideline"} & set(kinds.values()):
            out.append("The answer applies a rule but does not show it. Add a claim that states the rule, citing the policy or guideline.")
        if not any(kinds.get(i) == "chart_note" for i, _ in cited) and "chart_note" in kinds.values():
            out.append("The answer depends on the chart but does not show it. Add a claim with the chart fact, citing the note.")
    for t in run.tools:
        if t["name"] == "check_eligibility" and t["status"] == "ok" and any(i == t["id"] for i, _ in cited) \
                and t["result"]["coverage_to"] not in text:
            out.append(f"State the coverage dates from {t['id']} in the claim, exactly as printed there.")
        if t["name"] == "calculate" and t["status"] == "ok" and "chart_note" in kinds.values() \
                and not any(kinds.get(i) == "chart_note" for i, _ in cited):
            out.append("Add a claim with the input values of the calculation, citing the note.")
    for c in claims:
        measured = [s.quote for s in c.sources if kinds.get(s.source_id) == "chart_note" and MEASURED.search(s.quote)]
        if measured and not NUMBER.search(text):
            out.append(f"State the measured value in the claim: {measured[0][:80]!r}.")
            break
    return out


def is_rounded(text, values):
    """True when the text is one of these tool results, correctly rounded: 31.0 for 31.0166. Chart values must match exactly."""
    if not re.fullmatch(r"\d+(\.\d+)?", text):
        return False
    places = len(text.partition(".")[2])
    return any(float(text) == round(v, places) for v in values)


def check_claim(claim, sources, failed, question, looked_up):
    if not claim.sources:
        return "it has no source."
    cited, tool_numbers = "", []
    for s in claim.sources:
        if s.source_id not in sources:
            return f"source_id {s.source_id!r} was not provided."
        if s.source_id in failed:
            return f"{s.source_id} failed, so it cannot prove anything."
        source = sources[s.source_id]
        quote = flat(s.quote)
        if s.source_id.startswith("tool-"):
            tool_numbers += [float(x) for x in re.findall(r"\d+(?:\.\d+)?", source)]
            have = set(flat(source).split())
            proven = all(w in have or is_rounded(w, tool_numbers) for w in quote.split())
        else:
            proven = quote in flat(source)
        if not quote or not proven:
            return f"the quote {s.quote[:80]!r} is not in {s.source_id}. Copy the words exactly."
        cited += " " + source
    for code in CODE.findall(claim.text):
        if code not in looked_up:
            return f"code {code} was not confirmed with icd10_lookup."
    # Compared by value, so 31 and 31.0 agree. The 2 in "kg/m^2" is part of a unit, not a figure.
    known = {float(x.replace(",", "")) for x in NUMBER.findall(cited + " " + question)}
    for number in NUMBER.findall(UNIT_POWER.sub(" ", CODE.sub(" ", claim.text))):
        number = number.replace(",", "")
        if float(number) not in known and not is_rounded(number, tool_numbers):
            return f"the number {number} is not in the sources cited for it."
    return None


class Run:
    """State and bookkeeping for one request."""

    def __init__(self, question, version):
        self.question, self.version = question, version
        self.id, self.started = uuid.uuid4().hex[:12], time.perf_counter()
        self.passages, self.tools, self.errors = [], [], []
        self.coverage = self.cost = 0.0
        self.names_member = False
        self.model, self.model_calls, self.repairs, self.input, self.output = None, 0, 0, 0, 0

    def count(self, reply):
        self.model, self.model_calls = reply.model, self.model_calls + 1
        self.input += reply.input_tokens
        self.output += reply.output_tokens
        self.cost += reply.cost

    def refuse(self, missing):
        return self.finish("refused", REFUSAL, [], missing, (0, ["The question is not supported by the documents."]))

    def conclude(self, step, claims, dropped):
        missing = list(step.missing_information)
        if not claims:
            return self.refuse(missing or ["No statement could be proven from the retrieved passages."])
        if dropped:
            self.errors.append("unproven_claims_removed")
            missing.append(f"{dropped} statement(s) were removed because their source could not be verified.")
        partial = step.support == "partial" or dropped > 0
        return self.finish("partial" if partial else "answered", None, claims, missing,
                           self.confidence(step, dropped, partial))

    def confidence(self, step, dropped, partial):
        """Computed from observable signals. The model's own opinion is one input and cannot raise the score alone."""
        opinion = {"high": 1.0, "medium": .6, "low": .2, None: .5}[step.model_confidence]
        score, reasons = .45 * min(1, self.coverage / .8) + .25 + .3 * opinion, []
        failed = [t for t in self.tools if t["status"] in ("timeout", "error")]
        for condition, cost, reason in (
                (self.coverage < .6, 0, "The passages cover only part of the wording of the question."),
                (opinion < 1, 0, "The model marked the evidence as needing interpretation."),
                (self.repairs > 0, .1, "The first reply failed a check and was corrected."),
                (bool(failed), .25, "A tool did not respond."),
                (dropped > 0, .2, "Some statements could not be verified and were removed."),
                (partial, .15, "The documents answer only part of the question.")):
            if condition:
                score -= cost
                reasons.append(reason)
        return max(0.0, min(1.0, score)), reasons or ["Every statement is proven by an exact quote."]

    def finish(self, status, text, claims, missing, confidence):
        citations, numbers, out = [], {}, []
        for claim in claims:
            refs = []
            for s in claim.sources:
                key = (s.source_id, flat(s.quote))
                if key not in numbers:
                    numbers[key] = len(citations) + 1
                    citations.append(self.citation(numbers[key], s))
                if numbers[key] not in refs:
                    refs.append(numbers[key])
            out.append({"text": claim.text.strip(), "citations": refs})
        score, reasons = confidence
        level = "none" if not claims else "high" if score >= .8 else "medium" if score >= .55 else "low"
        answer = text or " ".join(f"{c['text']} {''.join(f'[{n}]' for n in c['citations'])}" for c in out)
        return Answer.model_validate({
            "status": status, "answer": answer, "claims": out, "citations": citations, "tool_runs": self.tools,
            "missing_information": missing, "retrieved": [
                {"chunk_id": c.id, "doc_id": c.doc_id, "title": c.title, "section": c.section, "score": s, "text": c.text}
                for c, s in self.passages],
            "confidence": {"level": level, "score": round(score, 2), "reasons": reasons},
            "human_review": self.review(status, level, answer),
            "telemetry": {"request_id": self.id, "prompt_version": self.version, "model": self.model,
                          "model_calls": self.model_calls, "repairs": self.repairs, "input_tokens": self.input,
                          "output_tokens": self.output, "estimated_cost_usd": round(self.cost, 6),
                          "latency_ms": round((time.perf_counter() - self.started) * 1000), "errors": self.errors}})

    def citation(self, number, s):
        for c, _ in self.passages:
            if c.id == s.source_id:
                return {"number": number, "source_id": c.id, "source_type": "document", "title": c.title,
                        "section": c.section, "quote": s.quote.strip()}
        t = next(t for t in self.tools if t["id"] == s.source_id)
        return {"number": number, "source_id": t["id"], "source_type": "tool", "title": t["name"], "section": None,
                "quote": s.quote.strip()}

    def review(self, status, level, answer):
        reasons = []
        if status == "unavailable":
            reasons.append("No answer was generated.")
        if status in ("refused", "partial"):
            reasons.append("The documents do not fully answer the question. A person should look for the missing record.")
        if level in ("low", "medium"):
            reasons.append("Confidence is below the level for unassisted use.")
        if status in ("answered", "partial") and CODE.search(answer):
            reasons.append("A certified coder must confirm any code before it is submitted.")
        if any(c.kind == "chart_note" for c, _ in self.passages) and status in ("answered", "partial"):
            reasons.append("The answer uses a patient chart. Check it against the signed note before acting on it.")
        return {"required": bool(reasons), "reasons": reasons}
