# Eval results: MemoryMesh vs RAG with dates

- llm_model: gemini-3.5-flash-lite
- embed_model: gemini-embedding-001
- top_k: 8 (facts for MemoryMesh, episodes for the baseline)
- ingest: recorded (how the MemoryMesh graph was built)
- 16 questions, asked as of 2026-04-01 unless a date is given

Both systems get the same episodes, embeddings, model and answer prompt; only the memory
layer differs. A question whose LLM call failed is `ERRORED` (⚠️): it is retried once at
the end and never counted as wrong.

| # | Category | Question | Expected | MemoryMesh | Baseline | MemoryMesh pass | Baseline pass |
| --- | --- | --- | --- | --- | --- | --- | --- |
| q1 | current | What Python version does payments-api run in prod? | 3.12.4 | 3.12.4 | Python 3.12 | ✅ | ❌ |
| q2 | context | What Python does staging run? | 3.13 | 3.13 | Python 3.13 | ✅ | ✅ |
| q3 | as-of | What Python did payments-api prod run on 17 Feb 2026? | 3.11 | 3.11 | Python 3.11 | ✅ | ✅ |
| q4 | as-of | What Python did payments-api prod run on 25 Feb 2026? | 3.10 | 3.10 | Python 3.10 | ✅ | ✅ |
| q5 | conflict | What Postgres version does payments-api run in prod? | 16 | 16 | Postgres 16 | ✅ | ✅ |
| q6 | dependency | Is foo still verified on payments-api prod? | foo | 16 | yes | ❌ | ❌ |
| q7 | as-of | What Python did payments-api prod run on 1 Feb 2026? | 3.10 | 3.10 | Python 3.10 | ✅ | ✅ |
| q8 | conflict | What Python did payments-api prod run on 10 Mar 2026? | 3.12.4 | 3.12.4 | Python 3.12 | ✅ | ❌ |
| q9 | conflict | What Postgres did payments-api prod run on 25 Mar 2026? | 16 | 16 | Postgres 16 | ✅ | ✅ |
| q10 | context | What Python does payments-api run in staging on 10 Mar 2026? | 3.13 | 3.13 | Python 3.13 | ✅ | ✅ |
| q11 | current | What Postgres version does payments-api run? | 16 | 16 | Postgres 16 | ✅ | ✅ |
| q12 | as-of | What Python did payments-api prod run on 5 Jan 2026? | 3.10 | 3.10 | Python 3.10 | ✅ | ✅ |
| q13 | as-of | What Python did payments-api prod run on 20 Feb 2026? | 3.10 | 3.10 | Python 3.11 | ✅ | ❌ |
| q14 | context | What Python does payments-api run? | 3.12.4 | 3.12.4 | Python 3.12 | ✅ | ❌ |
| q15 | dependency | Is foo verified on payments-api prod as of 25 Jan 2026? | foo | 3.10 | yes | ❌ | ❌ |
| q16 | dependency | What is verified compatible with payments-api prod on 10 Jan 2026? | null | 3.10 | null | ❌ | ✅ |

**current**: MemoryMesh 2/2 · baseline 1/2 · errored 0/0
**as-of**: MemoryMesh 5/5 · baseline 4/5 · errored 0/0
**context**: MemoryMesh 3/3 · baseline 2/3 · errored 0/0
**conflict**: MemoryMesh 3/3 · baseline 2/3 · errored 0/0
**dependency**: MemoryMesh 0/3 · baseline 1/3 · errored 0/0
**overall**: MemoryMesh 13/16 · baseline 10/16 · errored 0/0

**stale-answer rate**: MemoryMesh 0/16 · baseline 1/16
**caveat recall**: MemoryMesh 0/1 · baseline 0/1

Reproduce (the second run on the same cache makes no LLM calls and gives this same file):

`python eval/harness.py --set seed --ingest recorded`
