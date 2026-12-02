# Eval results: MemoryMesh vs RAG with dates

- llm_model: gemini-3.5-flash-lite
- embed_model: gemini-embedding-001
- top_k: 8 (facts for MemoryMesh, episodes for the baseline)
- ingest: generated (how the MemoryMesh graph was built)
- 14 questions, asked as of 2026-03-26 unless a date is given

Both systems get the same episodes, embeddings, model and answer prompt; only the memory
layer differs. A question whose LLM call failed is `ERRORED` (⚠️): it is retried once at
the end and never counted as wrong.

| # | Category | Question | Expected | MemoryMesh | Baseline | MemoryMesh pass | Baseline pass |
| --- | --- | --- | --- | --- | --- | --- | --- |
| q1 | current | Which Postgres is inventory-api running in prod right now? | 15 | 15 | Postgres 15 | ✅ | ✅ |
| q2 | current | What Postgres version does search-gateway run in prod? | 16 | 16 | 16 | ✅ | ✅ |
| q3 | current | Which Python is orders-api running in prod right now? | 3.11 | 3.11 | Python 3.11 | ✅ | ✅ |
| q4 | as-of | What Postgres did billing-worker prod run on 18 Feb 2026? | 12 | 12 | 12 | ✅ | ✅ |
| q5 | as-of | Which Postgres version was inventory-api running in prod on 10 Jan 2026? | 12 | 12 | Postgres 12 | ✅ | ✅ |
| q6 | as-of | Which Python version was inventory-api running in prod on 22 Mar 2026? | 3.9 | 3.9 | Python 3.9 | ✅ | ✅ |
| q7 | as-of | What Postgres did search-gateway prod run on 22 Mar 2026? | 16 | 16 | Postgres 16 | ✅ | ✅ |
| q8 | as-of | What Python did billing-worker prod run on 11 Jan 2026? | 3.10 | 3.10 | Python 3.10 | ✅ | ✅ |
| q9 | as-of | What Postgres did orders-api prod run on 27 Mar 2026? | 15 | 15 | 15 | ✅ | ✅ |
| q10 | context | What Python does search-gateway run in staging? | 3.12 | 3.12 | Python 3.12 | ✅ | ✅ |
| q11 | context | What Python does orders-api run in staging? | 3.9 | 3.9 | Python 3.9 | ✅ | ✅ |
| q12 | conflict | Which Python is search-gateway currently on in prod? | 3.9 | 3.9 | Python 3.10 | ✅ | ❌ |
| q13 | conflict | What Python version does billing-worker run in prod? | 3.12.3 | 3.12.3 | 3.12.3 | ✅ | ✅ |
| q14 | conflict | Which Postgres is orders-api currently on in prod? | 15 | 15 | Postgres 15 | ✅ | ✅ |

**current**: MemoryMesh 3/3 · baseline 3/3 · errored 0/0
**as-of**: MemoryMesh 6/6 · baseline 6/6 · errored 0/0
**context**: MemoryMesh 2/2 · baseline 2/2 · errored 0/0
**conflict**: MemoryMesh 3/3 · baseline 2/3 · errored 0/0
**overall**: MemoryMesh 14/14 · baseline 13/14 · errored 0/0

**stale-answer rate**: MemoryMesh 0/14 · baseline 1/14
**caveat recall**: MemoryMesh 0/0 · baseline 0/0

## Planted decisions

The generator wrote the expected decision of each planted episode from the rule table,
not by running the engine; a mismatch is a finding about the engine.

**base**: matched 20/20
**corroboration**: matched 4/4
**late_correction**: matched 1/1
**refinement**: matched 1/1
**same_day_contradiction**: matched 2/2
**staging**: matched 4/4
**stale_low_trust**: matched 2/2
**overall**: matched 34/34

Reproduce (the second run on the same cache makes no LLM calls and gives this same file):

`python eval/harness.py --set generated --gen-dir eval/generated/small`
