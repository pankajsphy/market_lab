# Wave Analysis — Gap Analysis & Implementation Plan for market_lab

**Status: the computable core is implemented** (`core/fibonacci.py`,
`core/waves.py`, `core/plotly_charts.py`, `dashboard_api/`) and covered by
tests (`tests/core/test_fibonacci.py`, `tests/core/test_waves.py`,
`tests/core/test_plotly_charts.py`) — 609/609 passing, live-verified against
real 4DX.AX and BHP.AX data through the dashboard. The plan below is kept as
the design record; the "What's missing" framing describes the state *before*
this pass.

Companion to [bigbeluga_wave_analysis_lessons.md](bigbeluga_wave_analysis_lessons.md).

## Status at a glance

| # | Lesson | Status | Where |
|---|---|---|---|
| 1 | Wave Analysis Foundations | **Implemented** (the overlap test) | `core/waves.py::_rule_violation` |
| 2 | Impulse Waves (5-Wave Structure) | **Implemented** | `core/waves.py::find_wave_counts` |
| 3 | Corrective Waves (A-B-C) | **Not implemented** | ratios exist in `core/fibonacci.py`; no A-B-C detector |
| 4 | The Rules of Elliott | **Implemented** | `core/waves.py::_rule_violation` |
| 5 | Wave Personality | **Not implemented** — descriptive, not computable | — |
| 6 | Fibonacci with Elliott | **Implemented** | `core/fibonacci.py` + `core/waves.py::_score` |
| 7 | Extended Waves | **Implemented** | `core/waves.py::_extended_wave` |
| 8 | Corrective Triangles | **Not implemented** | — |
| 9 | Combinations / Complex Corrections | **Not implemented** | — |
| 10 | Leading and Ending Diagonals | **Implemented** (classification only) | `core/waves.py::_is_contracting_wedge` |

Lessons 1, 2, 4, 6, 7 and 10 are closed. Lessons 3, 8 and 9 are corrective
structures, deferred (see Gap 3). Lesson 5 is descriptive and has no
detector to write.

---

## Gap 1 — Fibonacci primitives

**What's missing:** nothing in the repo computed a Fibonacci ratio. Grep for
`fib`, every ratio constant, `retrace` and `extension` returned nothing in
`core/`. The one piece of ratio-between-swings logic was
`strategies/vp_playbook/setups/price_action.py::ab_cd`, which hard-codes a
1.0 projection with no ratio parameter and lives in `strategies/`, not
`core/`.

**Plan (implemented):**
- `core/fibonacci.py`: `retracement`, `projection`, `projection_ratio`,
  `nearest_ratio`, `band_fit`, plus `RETRACEMENTS`/`EXTENSIONS` constants
  drawn from Lesson 06.
- Every function is **direction-agnostic** — measured along the leg rather
  than in absolute price — so a falling leg needs no separate code path.
  This is what keeps `core/waves.py` free of up/down branching; the bearish
  case there is one comparison lambda, not a second implementation.
- `band_fit` is what turns Lesson 06's "the zone that comes up most often"
  phrasing into a number: full marks inside the cited zone, tapering to
  zero a tolerance outside it.

---

## Gap 2 — Wave counting (Lessons 1, 2, 4, 6, 7, 10)

**What's missing:** no wave code of any kind. Grep for `wave`, `elliott`,
`impulse`, `motive`, `corrective`, `zigzag` found only unrelated uses —
`impulse` in the SMC order-block sense ("the last opposite-colored candle
before a BOS/ChoCH impulse"), and `zigzag` as a test-fixture helper name.

**Plan (implemented):**
- `core/waves.py`: `WavePoint`, `WaveCount`, and
  ```python
  def find_wave_counts(
      swings: list[SwingPoint], *, allow_diagonal: bool = True, min_score: float = 0.0
  ) -> list[WaveCount]
  ```
  Takes swings rather than re-detecting them, matching
  `core.liquidity.find_liquidity_levels`.

- **Candidates are windows of six *consecutive* swings.** This is the single
  most important design decision. `structure.find_swings` already guarantees
  strict H/L alternation and an impulse alternates by construction, so the
  swing sequence *is* the candidate space. Allowing a count to skip pivots
  would let one be fitted to essentially any series — the standard and fair
  criticism of automated Elliott tools — and would turn a linear scan into a
  combinatorial one.

- **Rules gate, ratios rank.** `_rule_violation` returns *which* rule was
  broken rather than a bare bool, so a rejection can be explained and tests
  can pin the specific rule. `_score` never rejects.

- **Diagonals** (Lesson 10): a count failing *only* rule 3 is re-examined by
  `_is_contracting_wedge` (`len1 > len3 > len5` — contracting, yet rule 2
  intact) and reclassified `kind="diagonal"` rather than discarded.

- **Extensions** (Lesson 7): `_extended_wave` uses a 1.8× margin over the
  next-longest wave, set deliberately above 1.618 — Lesson 06 calls 1.618
  "the ratio most often associated with a third wave", i.e. ordinary, and
  reserves "2.618 and beyond" for a genuine extension. A tighter margin
  labels every textbook impulse as extended.

- `core/plotly_charts.py`: `_add_wave_count` — the file's **first**
  `lines+markers+text` trace. `_add_swings` labels points without connecting
  them and `_add_swing_trendlines` connects two without labelling them; a
  wave count needs both, since the zig-zag is most of the information and is
  meaningless without knowing which vertex is wave 3.

- `dashboard_api/`: catalog id `wave_count` under `CATEGORY_STRUCTURE`,
  added to `_NEEDS_STRUCTURE`, dispatched try/except-and-log. Only the
  best-scoring count is drawn, with its score in the legend.

**Known limitations, all deliberate:**
- **One degree only.** Elliott is fractal and nesting is where automated
  counting becomes unfalsifiable. Lesson 01's "never mix degrees" is
  honoured by never attempting two.
- **Lesson 06's "wave 3 must exceed 1.0 of wave 1" is scored, not
  enforced.** It appears in the Fibonacci lesson as a minimum, not among
  Lesson 04's three rules, so it penalises the score heavily rather than
  invalidating the count.
- **A truncated fifth is rejected.** `_rule_violation` requires wave 5 to
  exceed wave 3. Truncation is real but rare, and allowing it admits
  noticeably more noise.
- **Inherits `find_swings`' blind spot** — its centered window means the
  last `lookback` bars can never contain a swing, so the freshest leg of a
  developing count is invisible until confirmed.

---

## Gap 3 — Corrective structures (Lessons 3, 8, 9) — deferred

**What's missing:** no A-B-C detector, no triangles, no combinations. The
Fibonacci side is already available (`core/fibonacci.py` covers wave B at
0.382–0.618 of A in a zigzag or ≥0.9 in a flat, and wave C at 1.0 or 1.618),
so the ratios are not the blocker.

**Why deferred:** corrections are where wave analysis is least
deterministic. A three-wave move is only identifiable as corrective *in
relation to* the impulse it follows, flats and zigzags differ by degree
rather than kind, and Lesson 09's combinations are explicitly compound
structures — the exact place a mechanical detector produces confident
nonsense. Worth attempting only once lessons 03, 08 and 09 have been read
in full, since a detector written from the titles alone would be invention.

**When picked up:** the natural shape is `find_corrections(swings, after:
WaveCount)` — anchored to a completed impulse rather than scanning freely,
which is both truer to the theory and far more constrained.
