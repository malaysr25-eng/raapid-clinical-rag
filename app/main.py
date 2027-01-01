"""HTTP service. Interactive API documentation is at /docs."""
import json
import os
import time
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .corpus import load_corpus
from .llm import provider_from_env
from .pipeline import Service
from .retrieval import Retriever
from .schemas import Answer, AskRequest

ROOT = Path(__file__).parent.parent


class Limits:
    """The public demo runs on a free model allowance, so each visitor and each day has a cap."""

    def __init__(self, per_minute, per_day):
        self.per_minute, self.per_day = per_minute, per_day
        self.recent, self.day, self.count = defaultdict(deque), date.today(), 0

    def check(self, visitor):
        now = time.time()
        if date.today() != self.day:
            self.day, self.count = date.today(), 0
            self.recent.clear()
        calls = self.recent[visitor]
        while calls and calls[0] < now - 60:
            calls.popleft()
        if len(calls) >= self.per_minute:
            raise HTTPException(429, "Too many questions in one minute. Please wait a moment and try again.")
        if self.count >= self.per_day:
            raise HTTPException(429, "Today's question allowance for this demo is used up. It resets at midnight UTC.")
        calls.append(now)
        self.count += 1


def create_app(llm=None, limits=None):
    load_dotenv(ROOT / ".env")
    docs, chunks = load_corpus(ROOT / "corpus")
    service = Service(Retriever(chunks), llm or provider_from_env())
    limits = limits or Limits(int(os.getenv("PER_MINUTE", "12")), int(os.getenv("PER_DAY", "400")))
    app = FastAPI(title="Grounded clinical document service", version="1.0",
                  description="Answers questions from a small synthetic document set, with verified citations.")

    @app.get("/healthz")
    def health():
        return {"status": "ok", "documents": len(docs), "chunks": len(chunks)}

    @app.post("/v1/ask", response_model=Answer)
    def ask(body: AskRequest, request: Request):
        # Render puts the visitor's address last in this header; anything before it can be forged.
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
        limits.check(forwarded or (request.client.host if request.client else "unknown"))
        answer = service.ask(body.query, body.prompt_version)
        t = answer.telemetry
        # No question, answer or chart text is logged: with real data, those would be PHI.
        print(json.dumps({"request_id": t.request_id, "status": answer.status, "confidence": answer.confidence.level,
                          "model": t.model, "model_calls": t.model_calls, "repairs": t.repairs, "errors": t.errors,
                          "latency_ms": t.latency_ms, "tokens": t.input_tokens + t.output_tokens}), flush=True)
        return answer

    @app.get("/v1/documents")
    def documents():
        return [{**d, "chunks": [{"id": c.id, "section": c.section, "text": c.text} for c in chunks if c.doc_id == d["id"]]}
                for d in docs]

    @app.get("/v1/evaluation")
    def evaluation():
        path = ROOT / "eval" / "results" / "summary.json"
        if not path.exists():
            raise HTTPException(404, "No evaluation has been recorded yet.")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/walkthrough", include_in_schema=False)
    def walkthrough():
        return FileResponse(ROOT / "static" / "walkthrough.html")

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    return app
