# Extraction sampling

Model: `gemini-3.5-flash-lite` | Samples per episode: 3 | Date: 2026-12-01 | Prompt fingerprint: `f40e8fea`

## How to read this

The recording in `seed/llm_cache.jsonl` is a single draw: the model is not deterministic even at temperature 0, so one recorded answer can be luckier or unluckier than the model's usual behaviour. These samples are separate, fresh draws (each in its own throwaway cache) that never touch the recording. An LLM error counts as a failed sample.

With only 3 samples per episode these are indicative counts, not estimates.

## Per-episode pass rate

| Episode | Pass rate | Passes | Errors | Text |
| --- | --- | --- | --- | --- |
| E1 | 3/3 (100%) | 3 | 0 | payments-api runs Python 3.10 in prod. |
| E2 | 1/3 (33%) | 1 | 0 | foo verified on payments-api prod; relies on Python 3.10. |
| E3 | 3/3 (100%) | 3 | 0 | Upgraded payments-api prod to Python 3.12 today. |
| E4 | 3/3 (100%) | 3 | 0 | payments-api: prod is on 3.12 now. |
| E5 | 3/3 (100%) | 3 | 0 | payments-api staging runs Python 3.13. |
| E6 | 3/3 (100%) | 3 | 0 | pretty sure payments-api prod is still on Python 3.10. |
| E7 | 3/3 (100%) | 3 | 0 | payments-api prod reports Python 3.12.4. |
| E9 | 3/3 (100%) | 3 | 0 | payments-api prod runs Postgres 15. |
| E10 | 3/3 (100%) | 3 | 0 | payments-api prod is on Postgres 16. |
| E11 | 3/3 (100%) | 3 | 0 | Upgraded payments-api prod to Postgres 16 on 2026-03-20. |
| E8 | 3/3 (100%) | 3 | 0 | Correction: payments-api prod ran Python 3.11 from 2026-0... |

**31 of 33 samples matched (94%).**

Episodes matching in every sample: 10 of 11

### E2: what failed

- `unexpected: payments-api runs_python=3.10 [prod] 2026-01-20 (implicit/day)`: 2 of 3 samples

## Reproduce

`python scripts/compare_extraction.py --samples 3` (needs GEMINI_API_KEY; makes 3 requests per episode, and results vary from run to run).
