# Multi-seed evaluation: MemoryMesh vs RAG with dates

## Method

- **Dev seeds** (1337, 7): the seeds the generator and the rules were developed against.
- **Held-out seeds**: have not been run yet. They are run once, after the generator is frozen, and reported separately.
- Commit at the time of this run (not a freeze): `9c17a06c894d064c844a67486915e39657aa8dc5`
- World per seed: 20 services, 180 days, 40 questions at most.
- Models: gemini-3.5-flash-lite (answers and parsing), gemini-embedding-001 (embeddings).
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
| current | 100.0% ± 0.0% (100.0%-100.0%) · 8/8, 8/8 | 87.5% ± 0.0% (87.5%-87.5%) · 7/8, 7/8 |
| as-of | 95.0% ± 7.1% (90.0%-100.0%) · 10/10, 9/10 | 90.0% ± 14.1% (80.0%-100.0%) · 10/10, 8/10 |
| context | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 |
| conflict | 100.0% ± 0.0% (100.0%-100.0%) · 8/8, 8/8 | 87.5% ± 17.7% (75.0%-100.0%) · 8/8, 6/8 |
| backfill | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 | 100.0% ± 0.0% (100.0%-100.0%) · 4/4, 4/4 |
| dependency | 50.0% ± 0.0% (50.0%-50.0%) · 3/6, 3/6 | 0.0% ± 0.0% (0.0%-0.0%) · 0/6, 0/6 |
| overall | 91.3% ± 1.8% (90.0%-92.5%) · 37/40, 36/40 | 77.5% ± 7.1% (72.5%-82.5%) · 33/40, 29/40 |

**errored** (excluded from every rate, never counted as wrong): MemoryMesh 0 · baseline 0

**Caveat recall** (per seed): MemoryMesh 1/1, 1/1 · baseline 0/1, 0/1
**Stale-answer rate** (per seed): MemoryMesh 0/40, 0/40 · baseline 1/40, 2/40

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
- This report has the dev seeds 1337 and 7 only. Seed 42 and the held-out seeds (2027, 99, 555) are not in it: the Gemini free-tier daily embedding quota (1,000 requests) ran out while seed 42 was being ingested. Seeds 1337 and 7 finished (425 and 592 requests) and replay from their caches at no cost; no held-out seed has been run.
- The dependency category is distorted by how its questions are phrased: "Is X still verified on S prod?" is a yes/no question, but the scorer compares the library name, so answers such as "yes" and "No" fail for both systems (most of the baseline's 0/6 is this artefact, and so are two of MemoryMesh's three misses per seed). The phrasing will be fixed before the held-out run, which means the dev seeds are re-run on the fixed generator.
- One MemoryMesh miss per seed is real: on the question whose right answer is null (nothing verified yet) it answers a value from another service (15, 16) instead of null, because retrieval is not restricted to the service asked about when the parser names none and the answer model picks a nearby fact. The same happened on one pre-history as-of question in seed 7.
- With two seeds per group the sample sd is just the spread of two numbers.

Reproduce:

`python eval/multiseed.py --dev 1337,7 --services 20 --days 180 --questions 40`
