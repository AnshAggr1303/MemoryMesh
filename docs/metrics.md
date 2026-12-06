# Measured latency and token use

Measured live on 6 Dec 2026 with `python scripts/measure_metrics.py`; the raw output is in
[metrics.raw.json](metrics.raw.json). Numbers are from one machine and one run, ten operations each.

## Environment

| | |
| --- | --- |
| LLM (`LLM_MODEL`) | `gemini-3.5-flash-lite` (extraction, value judge, question parsing, answers), free tier |
| Embedder | `BAAI/bge-base-en-v1.5`, local (`EMBED_PROVIDER=local`), 768-d |
| Graph database | Neo4j 5.26.34 Community, in Docker (heap max 1 GB, page cache 512 MB) |
| Hardware | Apple M1, 8 cores, 8 GB RAM, macOS (Darwin 25.5.0), Python 3.13 |

## Latency (seconds, n = 10 each)

| Operation | p50 | p90 | min | max |
| --- | --- | --- | --- | --- |
| `remember` → fact stored (`POST /memory/add?wait=true`: extract, resolve, decide, write) | **1.65** | 2.29 | 1.26 | 2.29 |
| `ask` → answer (`POST /memory/search`: parse, retrieve, rank, answer) | **2.27** | 3.35 | 2.02 | 4.14 |

`remember` is one Gemini call plus local embedding and one Neo4j transaction. `ask` is two Gemini
calls (parse the question, word the answer) around retrieval.

## Token use (Gemini-reported)

| Scenario | LLM calls | Prompt | Output | Total |
| --- | --- | --- | --- | --- |
| One extraction (median of 10 `remember`) | 1 | 554 | 119 | 668 |
| One question (median of 10 `ask`) | 2 | 604 | 114 | 718 |
| Compare with RAG: MemoryMesh search | 2 | 633 | 85 | 718 |
| Compare with RAG: baseline answer | 1 | 666 | 169 | 835 |
| **Compare with RAG, both sides** | 3 | 1,299 | 254 | **1,553** |

The model reported 0 thinking tokens in every call. Compare took 3.4 s end to end.

## How it was measured, and what it does not show

- The real app ran in-process (ASGI, no socket) with its real worker, the local embedder and live Gemini on an **empty LLM cache**, so no call was replayed. The extra network hop of a deployed API is not included.
- Operations were paced 15 s apart and the limiter was at `LLM_MAX_RPM=12`, so the numbers are model and database time, not queueing behind the free-tier limit. Under load or on the limit they will be higher.
- The 11 seed episodes were loaded first (unmeasured), which also warmed the local embedder. A cold start loads the model once (a few seconds).
- Ten samples is a small sample: read p50 as typical, not as a guarantee. Tokens are for short, single-claim messages and short answers.
- Neo4j restarted once during a first attempt (the container, on an 8 GB machine); that run was discarded and everything above is from the complete second run.
