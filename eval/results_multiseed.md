# Multi-seed evaluation: MemoryMesh vs RAG with dates

## Method

- **Dev seeds** (1337, 7): the seeds the generator and the rules were developed against.
- **Held-out seeds**: have not been run yet. They are run once, after the generator is frozen, and reported separately.
- Commit at the time of this run (not a freeze): `724439ba6d25db845b8436263ee1f6f0886430f5`
- World per seed: 20 services, 180 days, 40 questions at most.
- Models: gemini-3.5-flash-lite (answers and parsing), BAAI/bge-base-en-v1.5 (local) (embeddings).
- Both systems get the same episodes, embeddings, model and answer prompt; only the
  memory layer differs. A question whose LLM call failed is `errored`, retried once, and
  left out of the rates, never counted as wrong.
- Spread is the sample standard deviation (n-1) over seeds, with the min-max range; with
  only a few seeds per group it describes the runs, it is not a confidence interval.

## Dev seeds (1337, 7)

### Question answering

Pass rate over answered questions, per seed: mean ± sample sd (min-max).

| Category | MemoryMesh | baseline |
| --- | --- | --- |
| current | 100.0% ± 0.0% (100.0%-100.0%) · 8/8, 8/8 | 93.8% ± 8.8% (87.5%-100.0%) · 7/8, 8/8 |
| as-of | 100.0% ± 0.0% (100.0%-100.0%) · 10/10, 10/10 | 85.0% ± 7.1% (80.0%-90.0%) · 9/10, 8/10 |
| context | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 |
| conflict | 100.0% ± 0.0% (100.0%-100.0%) · 8/8, 8/8 | 75.0% ± 0.0% (75.0%-75.0%) · 6/8, 6/8 |
| backfill | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 |
| dependency | 83.3% ± 0.0% (83.3%-83.3%) · 5/6, 5/6 | 66.7% ± 0.0% (66.7%-66.7%) · 4/6, 4/6 |
| overall | 97.5% ± 0.0% (97.5%-97.5%) · 39/40, 39/40 | 85.0% ± 0.0% (85.0%-85.0%) · 34/40, 34/40 |

**errored** (excluded from every rate, never counted as wrong): MemoryMesh 0 · baseline 0

**Caveat recall** (per seed): MemoryMesh 1/1, 1/1 · baseline 0/1, 0/1
**Stale-answer rate** (per seed): MemoryMesh 0/40, 0/40 · baseline 3/40, 2/40

### Decision match (planted vs actual)

| Planted kind | Match rate: mean ± sample sd (min-max) | Per seed |
| --- | --- | --- |
| base | 100.0% ± 0.0% (100.0%-100.0%) | 111/111, 145/145 |
| corroboration | 100.0% ± 0.0% (100.0%-100.0%) | 21/21, 32/32 |
| dependency | 100.0% ± 0.0% (100.0%-100.0%) | 11/11, 14/14 |
| late_correction | 100.0% ± 0.0% (100.0%-100.0%) | 7/7, 10/10 |
| refinement | 100.0% ± 0.0% (100.0%-100.0%) | 7/7, 10/10 |
| same_day_contradiction | 100.0% ± 0.0% (100.0%-100.0%) | 8/8, 8/8 |
| staging | 100.0% ± 0.0% (100.0%-100.0%) | 14/14, 14/14 |
| stale_low_trust | 100.0% ± 0.0% (100.0%-100.0%) | 11/11, 16/16 |
| overall | 100.0% ± 0.0% (100.0%-100.0%) | 190/190, 249/249 |

## Reading this

- Planted labels are written from the rule table at plant time; matching them is a check of the engine against the spec, and plants are steered away from ambiguous cases.
- Scoring is strict: a less specific answer (3.12 for 3.12.4) is wrong for both systems.
- A handful of seeds per group is a small sample: read the ranges, not just the means.
- Dev seeds only (1337, 7). Held-out seeds: not run, next step. Two seeds per group, so the spread is just the spread of two numbers.
- Embeddings in this run are the local bge-base-en-v1.5 (EMBED_PROVIDER=local) for both systems; the earlier report used Gemini embeddings, so the two reports are not a like-for-like comparison.
- Answers and parsing ran on Gemini (gemini-3.5-flash-lite) at LLM_MAX_RPM=12 with one worker; most calls replayed from the runtime cache (6 new LLM requests on seed 1337, 85 on seed 7), questions were not re-asked on a cache hit.
- Both systems share episodes, embedder, model and answer prompt; only the memory layer differs.

Reproduce:

`python eval/multiseed.py --dev 1337,7 --services 20 --days 180 --questions 40`
