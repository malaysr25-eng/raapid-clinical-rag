# Chart Evidence Desk

A small service that answers questions from nine synthetic clinical and policy documents. Every statement carries a citation
that code has checked word for word. When the documents do not support an answer, the service refuses and says what is missing.

**Live service:** https://raapid-clinical-rag.onrender.com (free hosting; the first visit can take a minute to start)<br>
**Walkthrough video, 6 min 51 s:** https://raapid-clinical-rag.onrender.com/walkthrough

All patients, members, plans and documents are invented. The ICD-10 to HCC table is a mock and must not be used for coding.

| Read | For |
|---|---|
| [docs/ARCHITECTURE_NOTE.md](docs/ARCHITECTURE_NOTE.md) | Architecture, guardrails, evaluation, limits, production plan |
| [docs/PROMPTS.md](docs/PROMPTS.md) | Three prompt versions, what changed and why |
| [docs/TASK_2_ANSWERS.md](docs/TASK_2_ANSWERS.md) | Written answers for Task 2 |
| [eval/results/RESULTS.md](eval/results/RESULTS.md) | Recorded evaluation runs |

## Run it

Python 3.13.

```
python -m venv .venv
.venv\Scripts\activate          # Windows. On macOS or Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env          # then choose a provider and, for Gemini, add a free key
uvicorn app.main:create_app --factory --port 8021
```

Open http://localhost:8021 for the interface or http://localhost:8021/docs for the API.

```
python ask.py "How quickly must an unsupported submitted code be deleted?"
python -m pytest tests          # 27 tests, no key or network needed
python eval/run_eval.py         # 12 questions on all three prompt versions
```

`POST /v1/ask` with `{"query": "..."}` always returns the same JSON object, defined in [app/schemas.py](app/schemas.py).

## Where things are

| File | Job |
|---|---|
| `corpus/` | The nine synthetic documents |
| `app/corpus.py` | Splits documents into chunks |
| `app/retrieval.py` | In-memory hybrid search and the coverage score |
| `app/tools.py` | Mock code lookup, mock eligibility check, calculator |
| `app/prompts.py` | All three prompt versions |
| `app/llm.py` | Gemini and Claude Code providers, fallback and retries |
| `app/pipeline.py` | The loop, the grounding check, repair, confidence and review flags |
| `app/main.py` | HTTP API, rate limits, log line without question text |
| `static/` | The interface |

An AI coding assistant was used to build this project. The video narration uses a synthetic voice.
