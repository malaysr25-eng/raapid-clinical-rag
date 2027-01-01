# Architecture note: Chart Evidence Desk

**Purpose.** Answer questions from clinical notes, coding guidance and payer policy without inventing facts. The model proposes
an answer; ordinary code decides whether it may be shown.

```
question -> search -> coverage gate -> model step <-> tools -> grounding check -> confidence and review flags -> JSON
                         |                  ^                     |
                      refuse                +---- repair (max 2) -+---> remove unproven claims, or refuse
```

## Design

**Chunking.** Documents are split at their own headings, because a section of a note or policy is normally one idea. Sections over
110 words are cut at sentence ends with one sentence of overlap, so a rule and its exception share text. Every chunk carries its
title, patient, member ID and date. The model only ever sees the best seven chunks, within a 1,200-word budget. A 300-page chart
therefore uses the same prompt size as a one-page note. For questions that need a whole chart, the plan is to extract findings per
section first and answer from those.

**Retrieval.** Word search (BM25) and character n-gram similarity are combined in memory. This is free, repeatable and keeps text on
the server. If a question names a member, other patients' charts are excluded before ranking.

**Reasoning and tools.** The model returns one JSON step: call tools or finish. Code lookup, eligibility and a calculator run in code
with argument checks and time limits. [PROMPTS.md](PROMPTS.md) covers the prompts.

## Grounding and guardrails

- **Refusal before the model.** If the passages cover under 30 percent of the question's informative words, it is refused at no cost.
- **Proof for each statement.** Quotes must match their source word for word. Numbers must appear in the cited source, and codes in
  a lookup result. Statements that fail are corrected once or twice, then removed.
- **The deciding fact is shown.** An answer that omits the rule, value or date behind it is sent back once to add it.
- **Signals for reviewers.** Every result has a confidence level with reasons, missing information and a review flag. Confidence is
  computed from coverage, repairs, tool failures and removed statements; the model's opinion is 30 percent of it.
- **Hostile text.** One note contains a planted instruction to report active cancer. Passages are marked as data, and a code cannot be
  stated without a lookup and a quote.
- **Failures handled.** Empty or weak retrieval, tool timeout, malformed JSON, schema errors, rate limits (second model, then a clear
  message) and model outage. Each has a test.

**Human in the loop.** A certified coder must confirm every code before submission, because an unsupported code is an overpayment and a
compliance exposure. A clinician must confirm anything that would change a chart. The service has no write access to either.

**PHI.** Logs hold a request ID, status, timing and token counts, never question or chart text. Real data would also need: a model
provider under a business associate agreement with no training on inputs (the free Gemini tier used here is not suitable, because Google
may use its content), encryption, sign-on with role and patient-level access, audit trails, retention limits, and removal of identifiers
the task does not need.

## Evaluation

Twelve questions cover rules, charts, tools, a planted instruction, a tool timeout and three refusal types. Fixed rules score the
outcome, facts, cited documents and tools used.

| Run | Model | Passed | Repairs | Median time | Cost per question |
|---|---|---|---|---|---|
| Prompt v1, local | Claude Haiku 5.5 | 22 of 24 | 11 | 6.4 s | $0.0014 |
| Prompt v2, local | Claude Haiku 5.5 | 24 of 24 | 2 | 7.3 s | $0.0011 |
| Prompt v2, hosted | Gemini 3.5 Flash-Lite | 9 of 12 | 4 | 4.0 s | $0.0021 |
| **Final: v3 and code check, local** | Claude Haiku 5.5 | 24 of 24 | 2 | 7.2 s | $0.0013 |
| **Final: v3 and code check, hosted** | Gemini 3.5 Flash-Lite | 24 of 24 | 1 | 3.7 s | $0.0019 |

These questions were also used to find faults, so a perfect score is not an accuracy estimate. Costs are list prices; the hosted
service uses a free tier and local runs a Claude subscription. Local times include starting a program for each call.

**At scale.** 5,000 documents a day, one question each, would cost about $9.50 a day on the hosted model and take about 5 hours one at a
time, or under an hour with eight in parallel. The limits would be provider rate limits and reviewer time, not compute.

## Known limitations

- The set is small, synthetic and written by the same author as the system. It does not predict accuracy on real charts.
- A true quote can still be misread. The checks prove that words exist, not that the conclusion follows. Reviewers remain necessary.
- Search has no medical language model. Unlisted synonyms may be missed, which leads to a refusal rather than a wrong answer.
- Patients are recognised by member ID or surname, which is enough for three patients and not for a real population.
- Scanned pages, tables and handwriting are not handled. Free hosting sleeps when idle, and its first answer can take a minute.

## Bringing it to production at RAAPID

1. Put it behind RAAPID sign-on in a private network, with an approved model endpoint and the real code set and eligibility service.
2. Move chunks to a managed vector store with patient-level filters, and add clinical embeddings if they win on a labelled test set.
3. Run in shadow mode beside certified coders. Measure precision, missed conditions and false refusals by condition group.
4. Use a queue for volume, with retries and a holding queue for failures. Release prompts and models like code: the evaluation must
   pass first, and the previous version stays ready for rollback.
