# UI design reference

Live canvas: https://claude.ai/artifact/K3WCFgEQ7mTvCCk9AEufka (owner-only; these files are the copy in the repo).
Each `*.dc.html` is a self-contained mockup: read the markup for layout/spacing/colours, and the
`renderVals()` script for the sample data and states. Live data replaces every hard-coded value.

## Principles
- **Minimal first.** First look = the graph and a search pill. Details only on hover (tooltip) or click (one panel).
- **Readable graph.** Nodes say what they are ("Python 3.12.4", "Postgres 16"); every edge carries its relation
  ("runs", "uses", "refined from", "replaced", "won over", "verified on").
- **One panel at a time.** Decision trail collapsed until asked for.
- **Honest numbers.** The Evaluation page only shows values from the committed report.

## Stack
Next.js (App Router) · Tailwind · shadcn/ui (Radix) · `cmdk` for ⌘K · lucide-react ·
`@xyflow/react` + `elkjs` for the graph · `motion` for live node/row entry ·
fonts from the `geist` package: `GeistSans`, `GeistMono`.

## Tokens
| Token | Value | Use |
|---|---|---|
| canvas | `#F6F4EE` | page background (dot grid on home: `#E2DED3`, 22px) |
| surface | `#FFFFFF` | panels, pills; ring `#E3DFD5` |
| ink / muted | `#1C1B18` / `#6B6860` | text |
| current | `#2B59C3` | current facts |
| staging | `#2E8A63` | other contexts |
| needs review | `#E0A526` | dependency flags |
| past | hollow, `#B5B0A4` ring | historical facts |
| rejected | `#C9707F`, struck through | refused claims |
| backfill | `#5E44A8` | late news about the past |
| font | Geist Sans UI; Geist Mono for values, versions, dates, confidence |

## Screens
- **home-graph** — `Main.dc.html`: entity centre, labelled edges, past facts trail off the current one,
  rail (Episodes, Timeline, Evaluation), search pill, Session/User/Org switch, time slider, 3-item legend.
- **fact-panel** — `Open.dc.html`: key, big value, status pill, one-sentence why, confidence bar,
  "How memory decided" collapsed.
- **episodes** — `Episodes.dc.html`: Remember box (+ source, Replay seed), filters, one-line rows, expand → Heard / Decided / From.
- **timeline** — `Timeline.dc.html`: lanes per key/context, hover details, ◇ rejected, When true / When learned, as-of slider.
- **search** — `Search.dc.html`, `SearchAnswered.dc.html`: suggestions when empty; answer value first, one sentence,
  source chips, graph-set flag, Why? →, Compare with RAG.
- **evaluation** — `Eval.dc.html`: overall ± spread for both systems, per-category rows, decision-match and reproducibility tiles.
