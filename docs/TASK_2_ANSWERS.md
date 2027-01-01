# Task 2: written answers

## 1. Debug it

**The failure.** A simple parser for Task 1 would be:

```python
data = json.loads(reply)
return data["claims"][0]["text"]
```

In production the reply can stop at the token limit: `{"action": "finish", "claims": [{"text": "Code E11.22 is supp`. Then `json.loads`
raises and the request fails. That is the harmless case. Worse is valid JSON with an unexpected shape: the model adds
`"hcc_codes": ["HCC 23"]`, or returns a claim with an empty `sources` list. The simple parser accepts both, and an unsupported claim
reaches a coder looking like a normal one.

**Detecting it.** Count parse failures, schema failures and repairs per request and alert on the rate. My service returns these in
`telemetry`. A rise after a model or prompt change is the early warning.

**The immediate fix.** `parse_step` in `app/pipeline.py` catches the error, validates against a schema that forbids extra fields, and sends
the exact error back to the model, at most twice. If that fails, the service refuses.

**The underlying flaw.** The parser treated model output as trusted data. It is untrusted input, like a web form. The design fix is a
strict contract at the boundary, a bounded repair path, a safe final state, and a check of meaning as well as shape. Valid JSON with an
invented quote is still wrong, so every quote is compared with its source.

## 2. RAG, long context or fine-tuning for HCC coding

**RAG is my default.** HCC coding needs evidence: each code must point to a sentence in a dated, signed note. Retrieval gives that link,
follows yearly guideline changes without retraining, and limits which patient's data the model sees.

**Long context** suits a question about one whole chart, such as "which chronic conditions were assessed this year?", where retrieval may
miss a single mention. It costs more per chart, and citations still need checking.

**Fine-tuning** suits stable, repeated behaviour: finding condition mentions, classifying assertion (confirmed, possible, historical) or
matching an output style. I would not use it to store coding rules, because they change and the model cannot cite them.

**What would change this.** At low volume, use RAG with a capable model. At high volume, with several thousand coder-confirmed examples,
fine-tune a small model for extraction and keep RAG for the rules. If missed conditions are the main error, move from top-k retrieval to
a pass over every section. If unsupported codes are the main error, strengthen verification before changing the model.

## 3. Cost and latency

**Assumptions.** 50,000 charts a month; 2,000 tokens of context plus 500 of instructions; 500 output tokens in total. A tool call means the
model is called again with the result, so about 5,200 input tokens per chart. Totals: 260 million input and 25 million output tokens.

| Tier (list price per million, in / out) | Input | Output | Month |
|---|---|---|---|
| Mid: Claude Sonnet 5.6 ($2.00 / $10.00) | $520 | $250 | **$770** |
| Small: Claude Haiku 5.5 ($0.10 / $0.50) | $26 | $12.50 | **$38.50** |

If the tool can run before the model, one call is enough and the mid tier falls to about $500.

**Latency (estimate).** About 4 to 6 seconds per chart: two model calls of 2 to 3 seconds, and a tool call well under a second. One at a
time, 50,000 charts at 5 seconds take about 69 hours; eight in parallel take about 9 hours a month.

**The best single change** is routing. Send every chart to the small tier and escalate only those that fail a check or have low confidence.
If 15 percent escalate, the cost is about $154, or 80 percent less. Accuracy is protected because the hard cases still reach the stronger
model. The escalation rule must be tested on labelled charts first. Overnight batch pricing would be the next step.

## 4. Failure-mode audit

The Task 1 flow is: search, coverage gate, model loop with tools, grounding check, repair, scored JSON.

| Failure mode | Control |
|---|---|
| **A true quote with a wrong conclusion.** "Possible peripheral neuropathy" is quoted correctly but coded as neuropathy. | The guideline passage is retrieved with the note, and a certified coder confirms every code. Next: a separate assertion check (confirmed, possible, historical, family) that blocks the code. |
| **The right passage is not retrieved.** An unlisted synonym hides a section, so the answer is incomplete. | Coverage gate, missing-information list and review flag. Next: a per-section sweep for chart-level questions, and recall tracked on labelled charts. |
| **A dependency is slow or limited.** Eligibility stops answering or the model returns "too many requests". | Time limits, a second model, bounded retries and a cap on calls. A failed tool cannot be cited and lowers confidence. Next: a queue and circuit breaker for batch work. |

## 5. Evaluating suggested HCC codes

Treat it as measuring agreement with experts, not matching an answer key.

1. **Build the reference set.** Two certified coders label each chart independently, with a code and the supporting sentence. A third settles
   differences. Report how often the coders agree, because that is the realistic ceiling.
2. **Split "correct" into questions people can agree on.** Is the condition documented? Is it current and assessed at this visit? Is the code
   specific enough? Is the encounter acceptable? Use a graded result: supported, supported but less specific, debatable, unsupported.
3. **Measure hallucination separately.** One rate for evidence that is not in the chart, which code can check in full, and one for evidence
   that is real but does not support the code, which needs reviewers. Target zero for the first.
4. **Report precision and recall by HCC group**, with confidence ranges. An unsupported code is a compliance risk and a missed code is lost
   accuracy, so they should not be averaged into one number.
5. **Check confidence and keep watching.** "High" should be right more often than "medium". In use, sample accepted and rejected suggestions
   every month, and include charts with no suggestion, or missed codes stay invisible. A model may pre-sort reviews, but only after its
   agreement with coders has been measured.

## 6. Deployment call

**For a demonstration, yes. For real users or data, not as it is.** The public version holds synthetic records only, has no sign-in, and uses a
free model tier that is not suitable for PHI.

**How I would deploy it tomorrow for RAAPID's team, still with synthetic data:** one container on RAAPID's cloud in a private network, company
sign-on, and keys in a secret manager. Logs would hold request IDs, statuses, timings and error types. Alerts would cover refusal rate, repair
rate, tool failures, latency and daily spend. Each release would carry a version for code, prompt, model and corpus. It would go live only
after the evaluation passes, to a small share of traffic first, and rollback would mean switching back to the previous version.

**Before real data:** an approved model provider with a signed business associate agreement, patient-level access control, an audit trail,
retention rules, a security review, a labelled evaluation on de-identified RAAPID charts, and a period in shadow mode beside certified
coders. Human approval of every submission stays after launch.
