"""Fast tests with a scripted model: every failure mode is produced on purpose. No network and no key needed."""
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import tools
from app.corpus import load_corpus, windows
from app.llm import Gemini, ModelUnavailable, Reply, inline_schema
from app.main import Limits, create_app
from app.pipeline import Service
from app.retrieval import Retriever
from app.schemas import ModelStep

DOCS, CHUNKS = load_corpus(Path(__file__).parent.parent / "corpus")
RETRIEVER = Retriever(CHUNKS)
DELETE_Q = "How quickly must an unsupported submitted code be deleted?"
DELETE_CHUNK = next(c for c in CHUNKS if c.section == "Deleting unsupported codes")


class Script:
    """Replies in order; remembers the prompts it was given."""

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def generate(self, system, prompt, schema):
        self.prompts.append(prompt)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return Reply(r if isinstance(r, str) else json.dumps(r), "scripted", 100, 10)


def finish(text, source, quote, **extra):
    return {"action": "finish", "support": "full", "model_confidence": "high",
            "claims": [{"text": text, "sources": [{"source_id": source, "quote": quote}]}], **extra}


def call(name, **arguments):
    return {"action": "call_tools", "tool_calls": [{"name": name, "arguments": arguments}]}


GOOD = finish("A delete must be sent within 60 days.", DELETE_CHUNK.id, "send a delete within 60 days")


def ask(question, *replies):
    llm = Script(*replies)
    return Service(RETRIEVER, llm).ask(question), llm


def test_grounded_answer_has_a_verified_citation():
    a, _ = ask(DELETE_Q, GOOD)
    assert a.status == "answered" and a.answer.endswith("[1]")
    assert a.citations[0].source_id == DELETE_CHUNK.id and a.confidence.level == "high"


def test_malformed_json_is_repaired_with_the_error_fed_back():
    a, llm = ask(DELETE_Q, '{"action": "finish", "claims": [', GOOD)
    assert a.status == "answered" and a.telemetry.repairs == 1
    assert "not valid JSON" in llm.prompts[1]


def test_unexpected_field_is_a_schema_error_not_silently_accepted():
    a, llm = ask(DELETE_Q, {**GOOD, "hcc_codes": ["HCC 23"]}, GOOD)
    assert a.telemetry.repairs == 1 and "hcc_codes" in llm.prompts[1]


def test_invented_quote_source_or_number_never_reaches_the_caller():
    for bad in (finish("A delete must be sent within 60 days.", DELETE_CHUNK.id, "send a delete within one week"),
                finish("A delete must be sent within 60 days.", "policy_made_up#1", "send a delete within 60 days"),
                finish("A delete must be sent within 45 days.", DELETE_CHUNK.id, "send a delete within 60 days")):
        a, _ = ask(DELETE_Q, bad, bad, bad)
        assert a.status == "refused" and not a.claims and a.human_review.required


def test_unproven_claim_is_removed_and_the_proven_one_kept():
    both = {**GOOD, "claims": GOOD["claims"] + [{"text": "The fine is 500 dollars.", "sources": [
        {"source_id": DELETE_CHUNK.id, "quote": "the fine is 500 dollars"}]}]}
    a, _ = ask(DELETE_Q, both, both, both)
    assert a.status == "partial" and len(a.claims) == 1 and "500" not in a.answer
    assert "unproven_claims_removed" in a.telemetry.errors


@pytest.mark.parametrize("question", ["What is the capital of France?", "What is the latest A1c for MBR-7777?",
                                      "What is the recommended starting dose of apixaban for stroke prevention?"])
def test_unsupported_question_is_refused_without_calling_the_model(question):
    a, llm = ask(question)
    assert a.status == "refused" and not llm.prompts and a.confidence.level == "none" and a.human_review.required


def test_model_can_say_the_passages_do_not_answer():
    a, _ = ask("What was Marcus Hale's weight at the February 2026 cardiology visit?",
               {"action": "finish", "support": "none", "claims": [], "missing_information": ["No weight is recorded."]})
    assert a.status == "refused" and a.missing_information == ["No weight is recorded."]


def test_tool_result_feeds_the_next_step_and_is_cited():
    a, llm = ask("What is the body mass index of MBR-1001 from the March 2026 weight and height?",
                 call("calculate", expression="round(81.4 / 1.62 ** 2, 1)"),
                 {**finish("The body mass index is 31.0.", "tool-1", "31.0"), "claims": [
                     {"text": "Weight was 81.4 kg and height 162 cm.", "sources": [{"source_id": next(c.id for c in CHUNKS if c.doc_id == "note_ortiz_2026-03-14" and c.section == "Vitals and results"), "quote": "weight 81.4 kg, height 162 cm"}]},
                     {"text": "The body mass index is 31 kg/m^2.", "sources": [{"source_id": "tool-1", "quote": "31.0"}]}]})
    assert a.tool_runs[0].result["value"] == 31.0 and "31.0" in llm.prompts[1]
    assert a.citations[1].source_type == "tool"


def test_rounding_is_accepted_for_a_tool_result_but_a_wrong_figure_is_not():
    from app.pipeline import is_rounded
    assert is_rounded("31.0", [31.0166]) and is_rounded("31", [31.0166])
    assert not is_rounded("31.1", [31.0166]) and not is_rounded("32", [31.0166])


def test_code_must_be_looked_up_before_it_is_stated():
    a, llm = ask("Which code applies to chronic kidney disease stage 3b for MBR-1001?",
                 finish("The code is N18.32.", next(c.id for c in CHUNKS if "staging" in c.section), "code N18.32"),
                 call("icd10_lookup", query="N18.32"),
                 finish("The code is N18.32.", "tool-1", "N18.32"), "not json")
    assert "not confirmed with icd10_lookup" in llm.prompts[1] and a.status == "answered"  # The worse second reply is ignored.


def test_missing_rule_is_requested_once_and_a_true_answer_is_kept():
    question = "Can a diagnosis from Marcus Hale's 21 April 2026 nurse phone call be submitted for risk adjustment?"
    note = next(c for c in CHUNKS if "phone" in c.doc_id)
    rule = next(c for c in CHUNKS if c.section == "Acceptable encounters")
    bare = finish("No, the contact was an audio-only telephone call.", note.id, "Audio-only telephone call")
    full = {**bare, "claims": bare["claims"] + [{"text": "Audio-only telephone calls are not acceptable.", "sources": [
        {"source_id": rule.id, "quote": "Audio-only telephone calls are not acceptable"}]}]}
    a, llm = ask(question, bare, full)
    assert "does not show it" in llm.prompts[1] and len(a.claims) == 2
    a, llm = ask(question, bare, bare)
    assert a.status == "answered" and len(llm.prompts) == 2


def test_tool_timeout_lowers_confidence_and_cannot_be_cited(monkeypatch):
    real = tools.run_tool
    monkeypatch.setattr("app.pipeline.run_tool", lambda n, a, i: real(n, a, i, timeout=.05))
    request = {"action": "call_tools", "tool_calls": [
        {"name": "check_eligibility", "arguments": {"member_id": m, "service_date": "2026-02-03"}}
        for m in ("MBR-1002", "MBR-9000")]}
    bad = finish("MBR-9000 was eligible.", "tool-2", "MBR-9000")
    good = finish("MBR-1002 was eligible: covered from 2024-01-01 to 2026-12-31.", "tool-1", "true", support="partial",
                  missing_information=["MBR-9000 could not be checked."])
    a, _ = ask("Were MBR-1002 and MBR-9000 eligible on 2026-02-03?", request, bad, good)
    assert [t.status for t in a.tool_runs] == ["ok", "timeout"]
    assert a.status == "partial" and a.confidence.level == "low" and "tool_timeout" in a.telemetry.errors


def test_model_outage_returns_passages_not_a_guess():
    a, _ = ask(DELETE_Q, ModelUnavailable("Please try again in a minute."))
    assert a.status == "unavailable" and a.retrieved and not a.claims


def test_endless_tool_requests_stop():
    a, llm = ask(DELETE_Q, *[call("icd10_lookup", query=f"N18.{i}") for i in range(9)])
    assert a.status == "refused" and len(llm.prompts) <= 5


def test_one_patients_chart_never_answers_for_another():
    for question, other in (("What is the A1c for MBR-1002?", "MBR-1001"), ("Does Rosa Chen have neuropathy?", "MBR-1001")):
        assert all(c.member_id != other for c, _ in RETRIEVER.search(question)[0])


def test_chunks_overlap_and_respect_the_limit():
    parts = windows([f"Sentence {i} has exactly six words." for i in range(60)], limit=40, overlap=1)
    assert all(len(p.split()) <= 46 for p in parts) and len(parts) > 5
    assert parts[1].startswith(parts[0].rsplit("Sentence", 1)[1].join(["Sentence", ""]).strip())


@pytest.mark.parametrize("expression", ["__import__('os')", "9 ** 9 ** 9", "1 / 0", "a + 1", "(1).real"])
def test_calculator_rejects_anything_but_arithmetic(expression):
    assert tools.run_tool("calculate", {"expression": expression}, "t")["status"] == "invalid"


def test_gemini_moves_to_the_next_model_when_rate_limited(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["model"])
        if len(seen) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"status": "completed", "usage": {"total_input_tokens": 5}, "steps": [
            {"type": "model_output", "content": [{"type": "text", "text": "{}"}]}]})

    reply = Gemini(httpx.Client(transport=httpx.MockTransport(handler))).generate("s", "p", {})
    assert len(set(seen)) == 2 and reply.model == seen[1]


def test_gemini_gives_up_with_a_clear_message(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr("app.llm.time.sleep", lambda s: None)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(ModelUnavailable, match="limit"):
        Gemini(client).generate("s", "p", {})


def test_schema_sent_to_the_model_is_self_contained():
    assert "$ref" not in json.dumps(inline_schema(ModelStep))


def test_http_api(capsys):
    client = TestClient(create_app(Script(GOOD, GOOD), Limits(2, 100)))
    r = client.post("/v1/ask", json={"query": DELETE_Q})
    assert r.status_code == 200 and r.json()["status"] == "answered"
    assert "unsupported" not in capsys.readouterr().out  # The log never holds question or chart text.
    assert client.post("/v1/ask", json={"query": "x"}).status_code == 422
    client.post("/v1/ask", json={"query": DELETE_Q})
    assert client.post("/v1/ask", json={"query": DELETE_Q}).status_code == 429
    assert client.get("/healthz").json()["documents"] == len(DOCS) == 9
    assert client.get("/").status_code == client.get("/walkthrough").status_code == 200
