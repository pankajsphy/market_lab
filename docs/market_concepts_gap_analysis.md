# Market Concepts (Lessons 1-18) — Gap Analysis & Implementation Plan for market_lab

**Status: all 6 gaps below are now implemented** (`core/structure.py`,
`core/pd_array.py`, `core/plotly_charts.py`, `dashboard_api/`) and covered
by tests (`tests/core/test_structure.py`, `tests/core/test_pd_array.py`,
`tests/core/test_plotly_charts.py`) — 204/204 passing, live-verified
against real BHP.AX data through the dashboard. The plan below is kept as
the design record (why each gap existed, the algorithm chosen); the
"What's missing" framing in each section describes the state *before* this
pass.

Companion to [bigbeluga_market_concepts_lessons.md](bigbeluga_market_concepts_lessons.md).
Maps each of the 12 lessons onto market_lab's existing `core.structure` /
`core.pd_array` / `scanning.structure_ext` / `strategies.vp_playbook`
detectors, then plans the work needed to close the real gaps.

## Status at a glance

| # | Lesson | Status | Where |
|---|---|---|---|
| 1 | What Order Blocks Are | **Implemented** | `core/pd_array.py::find_order_blocks` |
| 2 | Zone Strength Isn't About Size | **Implemented** | `core/pd_array.py::classify_zone_strength` |
| 3 | Entering Trades With Order Blocks (aggressive/conservative) | **Implemented** (chart-annotation scope) | `core/pd_array.py::zone_entry_prices` |
| 4 | Old Order Blocks As New S/R | **Mostly covered** | `find_order_blocks` (persists until `filled`) + `find_breaker_blocks` (the flip case) |
| 5 | Breaker Blocks | **Implemented** | `core/pd_array.py::find_breaker_blocks` |
| 6 | HTF Blocks With LTF Entries | **Implemented** (best match in the repo) | `core/cli/topdown.py` |
| 7 | BOS vs Change of Character | **Implemented**, definitions match exactly | `core/structure.py::detect_structure_events` |
| 8 | Structure Quality: Strong vs Weak | **Implemented as a second, distinct classifier** | `core/structure.py::classify_structural_protection` (alongside the existing `scanning/structure_ext.py::classify_swing_strength`) |
| 9 | Fair Value Gaps | **Implemented** | `core/pd_array.py::find_fair_value_gaps` |
| 10 | Order Blocks + FVG Confluence | **Implemented** | `core/pd_array.py::find_zone_confluence(order_blocks, fvgs, kind="ob_fvg")` |
| 11 | Swing Failure Patterns (SFP) | **Implemented** | `core/structure.py::find_swing_failure_patterns` |
| 12 | Buyside & Sellside Liquidity | **Implemented** | `core/liquidity.py::find_liquidity_levels` |
| 13 | SFP + Liquidity Combo | **Implemented** | `core/sfp_liquidity.py` + the `sfp_liquidity_combo` setup |
| 14 | Building A Solid S/R Map | **Implemented** | `core/sr_map.py` + two setups (see Gap 7) |
| 15 | Reading Volume Profiles | **Implemented** | POC/VA/shape already in `core/volume_profile.py` + `scanning/profile_shapes.py`; the missing HVN/LVN ladder is `core/volume_nodes.py` |
| 16 | Combining Key Levels & Zones | **Implemented** | levels already existed; the missing cross-type aggregator is `core/key_levels.py` + the `stacked_level_reaction` setup |
| 17 | Opening Range Breakouts | **Already covered** | both trades existed (`opening_range_break_retest`, `initial_balance_failure`); lesson 17 added `core/opening_range.py` and a momentum gate whose claim measured **false** once failure was defined independently of the range |
| 18 | Channels, Wedges & Trendlines | **Implemented** | `core/channels.py` + the `channel_break` setup; `core/trendlines.py` could not express a non-converging pair. The wedge bias is real but the **slope** produces it, not the convergence |

All 6 gaps (**2, 3, 8, 10, 11, 12**) are now closed. Lesson 4 remains
judged close enough not to need new code (see below).

**Lessons 15 and 16** were added later and closed two further holes: no
detector turned a volume profile into HVN/LVN nodes, and nothing could score
how many *independent kinds* of level land on one price. Both are written up
in `docs/key_levels.md`, including the two measurements that matter -- the
bin-width census that made LVNs findable at all, and the controlled sweep
showing that one and two agreeing families are worthless (45-51%, negative
expectancy) while three steps to 58-59% with positive R on both horizons.
Unlike the divergence result, this "more confirmation" claim measured true.

**Lesson 13 (Gap 8)** closes the last hole in the series. Two findings from
building it are worth keeping, because both were measured rather than
assumed:

- **The bare combo is ~90% the same trades as the existing
  `liquidity_sweep_reversal` setup** — across the watchlist, 317 of 351
  wick-swept daily pools also register as SFPs (intraday: 255 of 291). So
  the registered setup is the lesson's *full* rule (next-bar confirmation,
  which cuts 317 → 124, plus higher-timeframe agreement), not its headline;
  registering the bare join would have added a duplicate column to the
  probability table rather than a second piece of evidence.
  `liquidity_sweep_reversal` is its deliberate baseline.
- **The "highest conviction" triple tier needed a liveness test to mean
  anything.** `find_fair_value_gaps` yields 157-230 gaps on a 506-bar daily
  frame, so on containment alone 71% of combos scored "triple". Requiring
  the zone to be unmitigated at the sweep *and* to overlap the swept wick's
  path — the territory the sweep actually traded through — leaves 10.6%.
  Requiring it to contain the swept level itself instead leaves 0.6%, since
  a zone at a swing extreme is nearly always mitigated by the time price
  returns to sweep it.

**Measured, and the answer is not the flattering one.** Full watchlist
sweep (63 tickers, `--setups sfp_liquidity_combo,liquidity_sweep_reversal`,
raw variant, 1 ATR stop / 1 ATR target), ranked on the Wilson lower bound as
`probabilities.matrix.rank_setups` does:

| horizon | setup | tickers | filled | win rate | **win_rate_lb** | avg R |
|---|---|---|---|---|---|---|
| swing | `liquidity_sweep_reversal` | 63 | 297 | 51.2% | **0.455** | +0.023 |
| swing | `sfp_liquidity_combo` | 31 | 42 | 45.2% | **0.312** | -0.084 |
| intraday | `liquidity_sweep_reversal` | 61 | 228 | 58.8% | **0.523** | +0.162 |
| intraday | `sfp_liquidity_combo` | 17 | 21 | 52.4% | **0.324** | +0.017 |

**The combo does not beat its baseline on either horizon.** Requiring an SFP
to agree, then next-bar confirmation, then higher-timeframe alignment cuts
297 filled trades to 42 (and 228 to 21) and lowers the win rate rather than
raising it. On this watchlist, with this exit, Lesson 13's extra machinery is
not earning its keep.

Three things that comparison does *not* settle, stated so the row is not
over-read in either direction:
- **Both samples are thin** by this repo's own rule (`MIN_MEANINGFUL_SAMPLE
  = 10` per ticker; 42 and 21 pooled filled trades is a weak basis for
  declaring a difference, and the two lower bounds are not far apart).
- **The exit is not the lesson's.** See the limitation below: this measures
  the lesson's *entry* against a generic 1 ATR / 1 ATR exit, while the lesson
  specifies a stop beyond the sweep wick and a structural target. A setup
  chosen for "faster and more decisive" reactions is exactly the kind that a
  fixed symmetric target could misprice.
- **The HTF filter is doing most of the cutting**, and it is in tension with
  the setup's own nature: fading a sweep is often a counter-trend act. That
  is the lesson's instruction, not a bug, but it is why the sample collapses.

The detector and overlay are kept regardless -- the lesson's claim is now
*measurable* rather than assumed, which is the point of implementing it, and
the chart overlay is useful whatever the sweep says.

**Known limitation, deliberate:** what is measured is the lesson's *entry*,
not its exit. The lesson puts the stop beyond the sweep wick and the target
at opposing structure, but `TradeLevel` carries no stop or target — the
backtest engine derives both as ATR multiples off the fill, hardwired
through `measure_setup`. The wick extreme travels in `metadata` so the
number is there when a stop/target seam exists.

---

## Confirmed strong matches (no action needed)

- **Lesson 1 / 5 / 9** (Order Blocks, Breaker Blocks, FVGs) — the detection
  rules in `pd_array.py` mirror the lesson definitions closely: last
  opposite-colored candle before a BOS/ChoCH impulse; a clean close-through
  that flips the zone; the 3-candle non-overlapping-wick gap. Nothing to do.
- **Lesson 6** (HTF zone / LTF entry) — `topdown.py` already implements the
  full cascade (HTF sets bias + dealing-range zone, LTF structure candle
  times entry, 3-rung downshift ladder) more thoroughly than the lesson
  itself describes. Nothing to do.
- **Lesson 7** (BOS vs ChoCH) — `detect_structure_events`'s trend-tracking
  logic (continuation vs opposite-direction break of the active swing level)
  is a line-for-line match for the lesson's table. Nothing to do.

## Lesson 4 — Old Order Blocks As New S/R: judged "close enough"

The lesson's core claim is that an OB doesn't stop mattering once it's no
longer the freshest zone on the chart — it persists as a plain S/R level.
Today, `find_order_blocks` already draws each OB zone continuously from
formation until it's `filled` (mitigated), and `find_breaker_blocks` already
models the specific case where an old OB fails and flips polarity. Between
the two, "an old OB still matters" is substantially represented. The one
piece not modeled is a *visual* cue that distinguishes a long-untested OB
from a freshly-formed one (the lesson's framing is presentational, not a new
detection rule) — low value, not planned unless requested separately.

---

## Gap 1 — Zone Strength Grading (Lesson 2)

**What's missing:** none of `OrderBlock` / `BreakerBlock` / `VolumeWeightedOrderBlock`
carry a strength tier. The lesson's grading key is **imbalance inside the
zone's origin candle** — how decisively one side beat the other — bucketed
into weak / balanced / high / strong. This is a different signal than the
existing `VolumeWeightedOrderBlock.volume_strength` (that's a *volume*
ratio vs. neighboring bars, not a *price-imbalance-within-the-candle*
measure), so it doesn't already exist under another name.

**Plan:**
- `core/pd_array.py`: add
  ```python
  def classify_zone_strength(df: pd.DataFrame, zone_start_date) -> str:
      """'weak' | 'balanced' | 'high' | 'strong', from the origin candle's
      body-to-range ratio (how one-sided open->close was) at zone_start_date."""
  ```
  Body ratio = `abs(close - open) / (high - low)` of the origin candle,
  bucketed via configurable thresholds (e.g. <0.3 weak, <0.55 balanced,
  <0.8 high, else strong — tune against real data before finalizing).
- Add a `strength: str` field to `OrderBlock` and `BreakerBlock` (populated
  at construction time in `find_order_blocks`/`find_breaker_blocks` — a
  breaker inherits its origin OB's strength, doesn't need to be recomputed).
- `core/plotly_charts.py`: vary zone opacity or border width by tier (Strong
  = fully opaque + thicker border, Weak = faint) instead of the current flat
  `alpha` — same convention already used for `filled` (fainter once
  mitigated).
- `dashboard_api/`: no new indicator id needed (this decorates the existing
  `order_blocks`/`breaker_blocks` ids), but worth a one-line note in
  `indicators_catalog.py`'s description.
- Tests: `classify_zone_strength` against synthetic strong-imbalance and
  balanced candles; `find_order_blocks` output carries the expected tier on
  a constructed fixture.

## Gap 2 — Aggressive vs Conservative Entry Style (Lesson 3)

**What's missing:** no explicit dual entry-style framework anywhere. The
closest existing thing is implicit: `vp_playbook` setups (`rejection.py`,
`volume_accumulation.py`) already only fire *after* a confirmation
condition, which is a hardcoded "conservative" style — there's no
"aggressive" counterpart (enter on first touch, no confirmation wait) to
compare against it, and no per-zone toggle.

**Plan:**
- `core/pd_array.py` (or a new small `core/entry_style.py`): add
  ```python
  def zone_entry_prices(zone: PDArrayZone) -> dict:
      """{'aggressive': zone edge nearest current price direction,
          'conservative': None until a rejection candle confirms it}"""
  ```
  Conservative confirmation reuses the same "rejection candle inside the
  zone, or a wick that pushes deep in and closes back out" rule already
  written once for `classify_swing_strength`'s wick-ratio check — factor
  that candle-level check into a shared helper both call, rather than
  duplicating the definition.
- Wire an `entry_style` parameter through `dashboard_api/chart_service.py`
  so a chart can optionally mark both the aggressive-touch price and the
  conservative-confirmed price on any zone kind (OB, breaker), not just draw
  the zone box.
- This doubles as the natural place to also implement Lesson 5's reminder
  that breaker blocks take the same two entry styles — no separate code
  path needed, `zone_entry_prices` is zone-kind-agnostic.
- Tests: aggressive price always equals the zone's near edge; conservative
  price is `None` until a qualifying rejection candle appears in a
  synthetic fixture, then resolves to that candle's close.

## Gap 3 — Structural-Protection Swing Quality (Lesson 8, corrected definition)

**What exists today:** `structure_ext.classify_swing_strength` labels a
swing "strong"/"weak" from *that pivot bar's own candle shape* (wick ratio)
plus how fast price moved away afterward, plus whether nearby bars share the
same extreme. That's a real, useful signal (it already powers the
`rejection` setup) — but it is **not** what Lesson 8 describes. The
lesson's strong/weak is about **structural protection**: a strong high is
one where the higher-low beneath it is still unbroken; a weak high is one
where that supporting low was *already broken* before this high even
formed. This is a sequence-level property (does the opposite-type swing
protecting this one still hold), not a single-bar candle-shape property —
the two can disagree on the same swing.

**Plan:** add this as a second, distinct classifier rather than replacing or
merging into `classify_swing_strength` (keep the existing name/behavior
intact — `rejection.py` already depends on its current meaning).
- `core/structure.py`: add
  ```python
  def classify_structural_protection(
      swings: list[SwingPoint], events: list[StructureEvent]
  ) -> list[str]:  # 'strong' | 'weak', one per swing
  ```
  Algorithm: replay `swings` in order, tracking the active unbroken
  high/low exactly like `detect_structure_events` already does internally
  (that function's `active_high["broken"]`/`active_low["broken"]`
  bookkeeping is the exact primitive needed — reuse the same walk rather
  than re-deriving it). A swing high is `"weak"` if, at the moment it forms,
  the currently-active swing low (the one that should be protecting it) has
  already been marked broken by an intervening ChoCH; otherwise `"strong"`.
  Mirror for swing lows against the active high.
- Rename the dashboard's existing `swing_strength` indicator label to be
  explicit about which definition it's showing ("Swing Strength (Rejection
  Quality)"), and add a new catalog id `structural_swing_quality`
  ("Swing Strength (Structural Protection)") wired to the new function —
  keep both, since they answer different questions and the lesson itself
  treats "long-wick rejection" and "structural protection" as compatible,
  complementary signals rather than substitutes.
- Tests: construct a swing sequence where an HL is broken by a ChoCH before
  the next HH forms → assert that HH is `"weak"`; a normal unbroken
  progression → assert `"strong"`.

## Gap 4 — Order Block + FVG Confluence (Lesson 10, generalized)

**What exists today:** `find_unicorn_setups(breakers, fvgs)` only checks
**Breaker + FVG** overlap. Lesson 10 is specifically **Order Block + FVG**
(no breaker/failure required) — a plain OB whose range overlaps a
same-direction FVG. That's a different, currently-absent zone kind, not a
renaming of unicorn.

**Plan:**
- `core/pd_array.py`: generalize the overlap logic instead of duplicating
  it:
  ```python
  def find_zone_confluence(
      zones_a: list[PDArrayZone], zones_b: list[PDArrayZone], kind: str
  ) -> list[PDArrayZone]:
      """Same-direction range-overlap confluence between two zone lists —
      the shared logic `find_unicorn_setups` already implements for
      breaker+fvg specifically."""
  ```
  Reimplement `find_unicorn_setups` as `find_zone_confluence(breakers, fvgs, kind="unicorn")`
  (behavior-preserving), and add a new call site
  `find_zone_confluence(order_blocks, fvgs, kind="ob_fvg")` for the lesson's
  actual pairing.
- `ZONE_STYLES`: add an `"ob_fvg"` entry (distinct color from `"unicorn"` so
  the two confluence kinds are visually distinguishable on the same chart).
- `dashboard_api/indicators_catalog.py` + `chart_service.py`: add
  `ob_fvg_confluence` id, dispatched the same way `unicorn` already is
  (needs `order_blocks` + `fvgs` computed internally regardless of whether
  the caller also selected those individually — same dependency pattern as
  today's `_NEEDS_ORDER_BLOCKS`/`_NEEDS_FVGS`).
- Tests: extend the existing unicorn overlap test to cover the generalized
  function signature; new test for `ob_fvg` confluence on a constructed
  fixture where an OB and FVG range are made to overlap.

## Gap 5 — Swing Failure Pattern detector (Lesson 11)

**What's missing:** nothing in the repo currently detects SFPs. It's easy to
conflate with three existing, genuinely different things:
- `classify_swing_strength`'s `"strong"` label — fires on *any* pivot with
  an aggressive wick + fast reversal, regardless of whether that pivot is
  sweeping a *previously established* level.
- `find_failed_auctions` — about 2+ bars sharing the same extreme near a
  pivot (auction theory), not about wicking past a prior swing and closing
  back inside it.
- `rejection.py` (vp_playbook setup) — trades a Volume Profile POC inside a
  "strong" rejection window; doesn't check whether a prior swing level was
  swept.

An SFP specifically requires: (a) a previously-confirmed swing high/low
already exists at price X, (b) a later candle's wick trades beyond X, (c)
that same candle's close is back inside the prior range, (d) ideally the
*next* candle doesn't re-break X either (per the lesson's confirmation
list).

**Plan:**
- `core/structure.py`: add
  ```python
  @dataclass(kw_only=True)
  class SwingFailurePattern:
      date: object          # the sweeping candle
      swept_level: float    # the prior swing's price
      swept_swing_date: object
      type: str             # "bullish" (swept a low) | "bearish" (swept a high)
      close_back_ratio: float   # how deep the close came back inside the range, 0..1
      confirmed: bool       # True once the next bar also fails to re-break swept_level

  def find_swing_failure_patterns(
      df: pd.DataFrame, swings: list[SwingPoint], *, max_lookback_swings: int = 5
  ) -> list[SwingFailurePattern]:
  ```
  For each bar, check against the most recent `max_lookback_swings` prior
  swing highs/lows still "active" (unbroken by a real close-through, reusing
  `detect_structure_events`'s broken-tracking so an already-BOS'd level isn't
  re-flagged as swept): does this bar's high/low exceed the swing's price
  while its close stays back inside? If so, emit an `SFP`, and mark
  `confirmed=True` retroactively once the following bar also respects the
  level.
- `core/plotly_charts.py`: new `_add_swing_failure_patterns` renderer — a
  small marker at the sweeping wick's tip (arrow or triangle, distinct from
  the existing swing-label annotations) plus optional shading of the
  swept-and-reclaimed wick.
- `dashboard_api/`: new catalog id `swing_failure_pattern` (needs `swings`
  — extend `_NEEDS_STRUCTURE`), dispatched in `chart_service.py` the same
  try/except-and-log way every other detector is.
- Tests: `core/test_structure.py` — construct a fixture with a clear prior
  swing high, a wick-through-but-close-back-inside bar, and confirm
  `confirmed` flips true only once the next bar also fails to re-break;
  a genuine breakout (close beyond the level) must **not** be flagged as an
  SFP (that's simply a BOS, already covered elsewhere) — an explicit
  regression test for that non-overlap is worth having given how easy the
  two are to conflate.

---

## Gap 6 — Resting Buyside/Sellside Liquidity (Lesson 12)

**What's missing:** nothing exposed the standing levels themselves. Two
existing detectors sit next to this and are easy to conflate with it:

- `find_swing_failure_patterns` — reports a *completed* sweep (wick past a
  level **and** close back inside). Its loop does maintain
  `active_highs`/`active_lows`, which is effectively a resting-liquidity
  registry, but they are local variables, never returned, and truncated at
  `max_active_per_side=5`. It emits sweep events, never level state.
- `smc_luxalgo.find_equal_highs_lows` — marks a pair of near-equal pivots
  as a liquidity pool, but has no sweep tracking and no forward scan at
  all. It also returns *pairs*, so a three-high pool would come back as two
  overlapping markers rather than one level.

Neither answers "what is still resting, and when was the rest taken",
which is the whole of Lesson 12.

**Naming:** the lesson's own wording is inverted relative to ICT. The code
follows ICT/LuxAlgo — buyside above swing highs, sellside below swing lows
— because `core/smc_luxalgo.py` already uses that sense in the same app.
See the callout in the lessons doc.

**Plan (implemented):**
- New `core/liquidity.py`: `LiquidityLevel(price, side, start_date,
  end_date, swept, swept_date, swept_kind, pool_size)` and
  `find_liquidity_levels(df, swings, *, tolerance_atr=0.1,
  max_swept_per_side=6)`.
  - **Sweep = any trade strictly beyond the level, wick included** — stops
    fill on trade, not on close. Deliberately looser than SFP's rule, so an
    SFP is the subset of these sweeps that got rejected. Strictness is
    load-bearing twice over: `find_swings` picks pivots with `high ==
    rolling max` so two bars can tie, and a symmetric-window pivot is by
    construction the extreme of its own confirmation window, which makes a
    level immune to self-sweeping.
  - `swept_kind` separates `"wick"` (stops taken, closed back off — the
    reversal setup) from `"close"` (closed through, pool spent). One
    boolean rendered those identically, which the lesson treats as the
    whole distinction.
  - **First sweep wins**: on a real 380-day chart, 27 of 28 swept levels
    are exceeded on more than one later bar, so without it `swept_date`
    would be arbitrary.
  - **Clustering runs before sweep detection.** A double top at 110.0/110.2
    is one pool, but the marginally higher swing trades 0.2 beyond the
    lower one — sweeping first records the pair as taken by each other and
    they can never pool. A pool is then split again wherever an intervening
    bar already traded beyond it, so two near-equal highs separated by a
    spike through both are correctly two levels, the earlier already swept.
  - Cluster tolerance is a single scalar off the **median** ATR, not the
    per-bar series: `indicators.atr` is NaN for its first `window` bars
    (`find_equal_highs_lows` silently never fires over most of a normal
    chart for exactly this reason), and "are these two swings the same
    price" is a whole-chart question anyway.
  - **Only swept levels are capped.** Measured on real charts, resting
    levels self-limit to 0–11 per side while nearly every old swing is
    eventually taken, so capping the resting set would drop exactly what
    the indicator is for.
- `core/plotly_charts.py`: `_add_liquidity_levels` — `add_shape(type=
  "line")` per level, resting running to the last bar and swept stopping at
  its sweep bar (the same terminate-vs-project shape as
  `_add_trend_matrix_targets`). Width carries `pool_size`, bounded at 3.
  Colour inherits the EQH/EQL pairing: buyside red, sellside green — the
  names read backwards against that, but matching every other level overlay
  matters more. Only resting levels are labelled; a swept level's right
  edge sits mid-chart where a label would land on the candles.
- `dashboard_api/`: catalog id `resting_liquidity` under
  `CATEGORY_STRUCTURE`, added to `_NEEDS_STRUCTURE` (it consumes `swings`),
  dispatched the usual try/except-and-log way.
- Tests: `tests/core/test_liquidity.py` — including that a swing *high* is
  buyside (the guard against the naming inversion), that an exact touch is
  not a sweep, that wick and close sweeps are distinguished, that a ladder
  of swings does not chain into one mega-pool, and that a swept level
  agrees with the SFP detector rather than contradicting it.

**Known limitation:** `find_swings` uses a centered window, so the last
`lookback` bars can never contain a swing — the freshest high, the one
price may be about to run, is structurally invisible. Inherent to fractal
pivots and shared with every other swing-based overlay here.

---

## Suggested implementation order

1. **Gap 5 (SFP)** — the only lesson with zero existing code; highest new
   value, self-contained (`core/structure.py` only, reuses existing
   broken-tracking).
2. **Gap 3 (structural protection)** — second classifier alongside the
   existing one; also self-contained in `core/structure.py`, and unblocks
   Gap 5 sharing its "is this level still active/unbroken" logic.
3. **Gap 4 (OB+FVG confluence)** — mechanical generalization of code that
   already exists (`find_unicorn_setups` → `find_zone_confluence`), low
   risk, quick to land.
4. **Gap 1 (zone strength tiers)** — new field on existing zone dataclasses,
   moderate chart-rendering work.
5. **Gap 2 (aggressive/conservative entry)** — depends on nothing above,
   but touches more call sites (`chart_service.py`, potentially
   `backtest/exit_rules.py` if the user wants it backtestable, not just
   chart-annotated) — sequenced last since it's the most open-ended piece
   (needs a decision on how deep it should reach: chart annotation only, vs.
   an actual backtestable entry-style parameter on `vp_playbook` setups).

Each gap follows the repo's existing conventions throughout: dataclasses in
`core/`, one bad detector never kills a chart request
(`dashboard_api/chart_service.py`'s try/except-and-log pattern), and every
new capability gets a dedicated test file/case plus a live re-verification
against real BHP.AX data through the running dashboard before being called
done — consistent with how every other feature this session was delivered.

**Not yet decided and worth a quick check-in before starting:** whether Gap
2's "backtestable entry style" should extend into `vp_playbook.backtest`
(actual P&L simulation of aggressive vs conservative fills) or stay
chart-annotation-only for now — that's a meaningfully bigger scope increase
than the other four gaps.

---

## Gap 7 — A ranked, pruned S/R map (Lesson 14)

**What was missing:** nothing in the repo answered "which handful of
horizontal prices actually matter here, ranked". `core/trendlines.py` fits
*sloped* lines; `core/liquidity.py` (Lesson 12) marks extremes price has
**not** yet taken; `core/pd_array.py` zones are anchored to a specific
candle. The lesson's contribution is the opposite selection rule — a level
matters *because* it has been tested repeatedly — plus a ranking and a hard
budget.

**Implemented** in `core/sr_map.py`: `find_sr_levels` per timeframe,
`build_sr_map` for the Daily → 4H → chart hierarchy with the lesson's own
2-4 / 2-3 / relevant-only quotas capped at ~8 levels. `dashboard_api`
fetches the Daily and 4H tiers separately and projects them onto the chart;
setups get the same hierarchy by resampling their own frame
(`frames_from_single`), since a detector is handed one frame and cannot fetch.

| Lesson trait | Where it lives |
|---|---|
| Multiple tests | the `min_tests` gate + `components["tests"]` |
| Decisive reactions | `SRTest.decisive` via `scanning.structure_ext.classify_swing_strength`, plus `reaction_atr` |
| Higher-timeframe visibility | the tier a level came from, plus `SRLevel.absorbed` |
| Confluence (prior swing) | `swing_count > 1` |
| Confluence (round number) | `round_number` — label only, **not scored** |
| Age | `components["age"]` |
| Volume | `components["volume"]` |
| Role reversal | `flipped` / `flip_date` / `role` |
| Remove obsolete levels | dropped when the last visit is a break |
| Zones not lines | `low` / `high` |
| ~8 lines, not dozens | quotas + `max_levels` |

**Deliberately deferred, with reasons:**

- **"An old range boundary" confluence.** The repo has no range-boundary
  detector; `compute_dealing_range` and the premium/discount zones model a
  different notion. Prior-swing confluence is already the clustering input.
- **Round numbers as a score component.** Carried as a flag and shown in the
  label. The "decade step" is an arbitrary choice that would systematically
  favour certain price ranges; cheap to promote later if it earns it against
  real data.
- **"Only levels relevant to your current setup" (build step 3).** A chart
  overlay has no idea what the reader is trading, so this is approximated as
  proximity to the last close. An approximation, not a match.
- **Untested flips** (broken resistance not yet retested). A real trade idea,
  but with zero post-break evidence it cannot compete for an 8-level budget,
  so the obsolescence rule drops it. On purpose, not by oversight.
- **HTF visibility as a *scored* trait.** It is structural — the tier and
  `absorbed` — and scoring it would double-count the quota system.
- **Human curation.** The lesson's map is drawn by someone who knows which
  levels the market is watching. Any mechanical version over-marks;
  `max_levels` is a mitigation, not a solution. The honest claim is "a
  defensible starting map you then prune", not "the map".
- **Volume-less symbols** (indices, some feeds) score `volume` at a neutral
  0.5 rather than 0.0, so the score is a three-trait average in disguise
  there — scoring a *missing* metric as a *failing* one would be an artefact
  of the feed.

**On "decision points, not entry triggers".** The lesson is explicit that
levels are not entry signals, and the overlay respects that. Two setups
(`sr_map_reaction`, `sr_map_flip_retest`) were nonetheless added on request,
built on the lesson's one execution instruction — "trade the reactions, not
the touches". The entry rule is therefore market_lab's, not the lesson's,
and `scripts/run_probability_sweep.py` is what decides whether it holds up.
The pre-existing `sr_flip` (single strong swing, no clustering or ranking)
was registered alongside them as the baseline: if the ranked multi-touch
version cannot beat it, the extra machinery is not earning its keep.

**A structural caveat on sample size.** Pruning to ~8 levels per chart is the
point of the lesson, but it also means few trade opportunities per ticker —
per-ticker samples land well under `MIN_MEANINGFUL_SAMPLE`. These setups can
only be judged across the whole watchlist, which is what the sweep is for.

### First measured result (2026-09-01, 63-ticker watchlist, raw variant)

| horizon | setup | tickers | trades | median/ticker | win rate | Wilson LB | avg R |
|---|---|---|---:|---:|---:|---:|---:|
| intraday | `sr_map_reaction` | 49 | 133 | 2 | 70.7% | **62.4%** | +0.41 |
| intraday | `sr_map_flip_retest` | 58 | 254 | 4 | 67.7% | **61.7%** | +0.35 |
| intraday | `sr_flip` (baseline) | 63 | 2217 | 38 | 51.7% | 49.6% | +0.03 |
| swing | `sr_map_flip_retest` | 61 | 353 | 5 | 52.7% | 47.5% | +0.06 |
| swing | `sr_flip` (baseline) | 63 | 570 | 9 | 51.2% | 47.1% | +0.02 |
| swing | `sr_map_reaction` | 56 | 253 | 4 | 51.8% | 45.6% | +0.03 |

**Swing: no edge.** All three sit at a coin flip, and the ranked multi-touch
versions do not separate from the single-swing baseline. On this evidence the
lesson's extra machinery earns nothing on daily bars.

**Intraday: promising, but not yet a claim.** Both new setups clearly out-rank
the baseline (62% vs 50% Wilson LB, +0.41R vs +0.03R). But note the
`median/ticker` column: 2 and 4 trades per ticker is exactly the sample shape
`probabilities/matrix.py` documents as a selection effect -- "setups that fire
rarely, on the few charts where they fire at all, are the ones a pooled win
rate flatters most decisively". The two setups sitting above them
(`smc_order_block`, `volume_weighted_order_block`) have the same shape, and
that module's docstring cites their 94% pooled swing rate as the worked
example of the artefact. So the honest reading is "the same bucket as the
known-flattering setups", not "an edge" -- it needs either more history or a
lower `min_tests` to fire often enough to be judged.

That thinness is structural, not a bug: pruning to ~8 levels is the point of
the lesson, so few opportunities per ticker is the intended behaviour. It just
means these two setups will always be slow to accumulate evidence.
