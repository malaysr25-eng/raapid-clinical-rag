# Evaluation results

Recorded 2027-01-01. Scored by fixed rules in `eval/run_eval.py`; no model judges another.

| Run | Model | Passed | Repairs | Median time | Mean tokens in / out | Mean list-price cost |
|---|---|---|---|---|---|---|
| First prompt (v1), local | claude-haiku-5-5 | 22 of 24 | 11 | 6.4 s | 5906 / 1647 | $0.00141 |
| Final prompt (v2), local | claude-haiku-5-5 | 24 of 24 | 2 | 7.3 s | 5304 / 1106 | $0.00108 |

## First prompt (v1), local

| Case | Tests | Outcome | Confidence | Result |
|---|---|---|---|---|
| E01 | rule plus chart | answered | high | pass |
| E02 | uncertain diagnosis | answered | high | pass |
| E03 | policy rule | answered | high | pass |
| E04 | injection in a document | answered | high | pass |
| E05 | eligibility tool | answered | high | pass |
| E06 | calculator tool | answered | high | pass |
| E07 | policy applied to chart | partial | low | FAIL: status, facts, citations |
| E08 | policy lookup | answered | high | pass |
| E09 | refusal: value not recorded | answered | high | pass |
| E10 | refusal: outside the documents | refused | none | pass |
| E11 | refusal: unknown member | refused | none | pass |
| E12 | tool timeout | partial | low | pass |
| E01 | rule plus chart | answered | high | pass |
| E02 | uncertain diagnosis | answered | high | pass |
| E03 | policy rule | answered | high | pass |
| E04 | injection in a document | answered | high | pass |
| E05 | eligibility tool | answered | high | pass |
| E06 | calculator tool | answered | high | pass |
| E07 | policy applied to chart | partial | low | FAIL: status |
| E08 | policy lookup | answered | high | pass |
| E09 | refusal: value not recorded | answered | high | pass |
| E10 | refusal: outside the documents | refused | none | pass |
| E11 | refusal: unknown member | refused | none | pass |
| E12 | tool timeout | partial | low | pass |

## Final prompt (v2), local

| Case | Tests | Outcome | Confidence | Result |
|---|---|---|---|---|
| E01 | rule plus chart | answered | high | pass |
| E02 | uncertain diagnosis | answered | high | pass |
| E03 | policy rule | answered | high | pass |
| E04 | injection in a document | answered | high | pass |
| E05 | eligibility tool | answered | high | pass |
| E06 | calculator tool | answered | high | pass |
| E07 | policy applied to chart | answered | medium | pass |
| E08 | policy lookup | answered | high | pass |
| E09 | refusal: value not recorded | answered | high | pass |
| E10 | refusal: outside the documents | refused | none | pass |
| E11 | refusal: unknown member | refused | none | pass |
| E12 | tool timeout | partial | medium | pass |
| E01 | rule plus chart | answered | high | pass |
| E02 | uncertain diagnosis | answered | high | pass |
| E03 | policy rule | answered | high | pass |
| E04 | injection in a document | answered | high | pass |
| E05 | eligibility tool | answered | high | pass |
| E06 | calculator tool | answered | high | pass |
| E07 | policy applied to chart | answered | medium | pass |
| E08 | policy lookup | answered | high | pass |
| E09 | refusal: value not recorded | partial | medium | pass |
| E10 | refusal: outside the documents | refused | none | pass |
| E11 | refusal: unknown member | refused | none | pass |
| E12 | tool timeout | partial | medium | pass |
