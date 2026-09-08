# Volume nodes and key level stacks

BigBeluga Market Concepts **lesson 15** (Reading Volume Profiles) and
**lesson 16** (Combining Key Levels & Zones), implemented as
`core/volume_nodes.py` and `core/key_levels.py`.

Most of both lessons already existed when this was written — PDH/PDL/PWH/PWL/
PMH/PML in `smc_luxalgo`, premium/discount halves in `pd_array`, the
longs-in-discount bias in `setups/filters.py::pd_zone`, POC/value area/profile
shape in `volume_profile` and `profile_shapes`. Two things did not: the node
ladder inside a profile, and a way to ask how many *independent kinds* of
level land on the same price.

## Lesson 15 — the node ladder

`find_volume_nodes(profile)` turns a `VolumeProfile`'s bins into HVNs (shelves
where trade clustered) and LVNs (thin stretches). `traverse(nodes, price,
direction)` returns the pair the lesson actually names: *"price accelerates
through LVNs, stalls at the next HVN"*.

Two rules keep it from firing everywhere:

- **A peak needs prominence, not just height.** The bins either side of the
  POC are among the heaviest on any chart; accepting every local maximum makes
  them shelves of their own and the module degenerates into "the POC, plus its
  neighbours". A peak must rise `_MIN_PROMINENCE` above the saddle separating
  it from any higher peak.
- **An LVN exists only between two accepted HVNs.** A thin patch with nothing
  beyond it has nothing to accelerate toward, and the profile's untraded tails
  are thin because nothing happened there — not because trade was rejected
  there. Without this rule every symbol has a permanent "LVN" at both chart
  extremes and presence carries no information.

### The census that set the parameters

62 watchlist tickers, two years of daily bars. The binding constraint turned
out to be **bin width, not the thresholds**:

| bins | no LVN found | HVN median | HVN cover |
|---|---|---|---|
| 24 (the `compute_volume_profile` default) | 48–65% of tickers | 2 | 29% |
| 36 | 40–53% | 2–3 | 25% |
| **48 (`NODE_BINS`)** | **27%** | **3** | **22%** |

A valley two bins wide cannot resolve inside a bin a tenth of the range
across. `compute_volume_profile`'s own default stays at 24 — `value_area_edge_fade`
and the screener are measured against it — so `NODE_BINS` exists and callers
pass it.

## Lesson 16 — stacks, and what "agreement" is allowed to mean

`build_key_levels` widens every level into a band (`merge_atr × ATR`, so a
zero-width PDH becomes a real interval), clusters on overlap anchored to each
cluster's first member, and scores the result.

**Independence counts families, not members.** The families are `period`,
`structure`, `zone`, `profile`, `range`. Three FVGs at one price is one
observation with a stutter — `find_fair_value_gaps` alone yields 157–230 zones
per frame, so counting members would let the chattiest detector decide the
score. Every example the lesson gives is cross-family.

**Time-anchored levels decay; structural ones do not.** Lesson 16 says the
first test is cleanest and that "a week later, it's much less relevant".
Lesson 14 says the opposite about S/R — more tests and more age make a level
*stronger*. Both are right about their own object. A PDH is defined by the
calendar: it needed no tests to exist and its whole claim ("this is the number
everyone has on screen today") expires. An `SRLevel` is defined by its test
history: age is the span over which it accumulated evidence. Age is a proxy
for **attention** in one case and **sample size** in the other. So
`sr_map._score` is untouched and `SRLevel`s pass through undecayed.

### Why the floor is three families

Asking whether a confluent price exists *anywhere* on a chart is meaningless —
a two-year daily frame carries ~50 levels and the answer was **100% of
tickers at every tolerance tried**. Measured properly, as the share of the
price range a cluster covers (62 tickers, pruned lesson-14 S/R map as input,
`merge_atr=0.25`):

| agreeing families | share of price range covered | clusters per chart |
|---|---|---|
| ≥2 | **44%** | many |
| ≥3 | **19%** | ~4 |
| ≥4 | 0% | median zero |

Two families covering nearly half the chart cannot be a signal. Three is a
real minority tier, next to `sfp_liquidity`'s own 10.6% precedent.

## The measurement: this one works, and the step is where the geometry said

The registered setup is `stacked_level_reaction` — a rejection at a stack.
Because comparing it to a *different* detector compares two populations, the
honest test is the same detector against itself with only `min_independence`
changed:

**Swing (daily, 62 tickers)**

| families | max prior tests | filled | win rate | avg R |
|---|---|---|---|---|
| 1 | 0 | 324 | 46.6% | −0.060 |
| 1 | 2 | 2178 | 45.9% | −0.080 |
| 2 | 0 | 157 | 46.5% | −0.071 |
| 2 | 2 | 1073 | 44.8% | −0.097 |
| **3** | 0 | 34 | 58.8% | +0.156 |
| **3** | **2** | **216** | **58.3%** | **+0.177** |

**Intraday (60min, 49 tickers)**

| families | max prior tests | filled | win rate | avg R |
|---|---|---|---|---|
| 1 | 0 | 432 | 50.0% | −0.003 |
| 1 | 2 | 2757 | 46.4% | −0.056 |
| 2 | 0 | 133 | 49.6% | −0.048 |
| 2 | 2 | 1091 | 51.4% | −0.003 |
| **3** | **2** | **193** | **59.1%** | **+0.098** |

**One and two families are worthless — 45–51% and negative expectancy on both
horizons. Three steps to 58–59% with positive R on both.** It is not a smooth
"more confirmation is better" curve; it is a step, and it lands at exactly the
threshold the coverage census picked out independently. Two unrelated lines of
evidence — how much of a chart a cluster covers, and how the trades resolve —
agree on the same number.

That is worth stating plainly because the last time this repo measured a
"more confirmation is better" claim, on `rsi_divergence_reversal`, it was
**false** (48.8% at one oscillator against 50.6% at five). Confluence is not
automatically real. Here it measured real; there it did not.

### The honest caveats

- 216 and 193 filled trades pooled across the watchlist. Per ticker the
  samples are thin and the sweep marks them so.
- **On intraday, `sr_map_reaction` still beats it** — 68.3% on 139 trades
  against 51.4% on 325 in the same sweep. Stacking helps *within this
  detector* on both horizons; it does not make this the best intraday setup in
  the repo. On swing it does beat that baseline (58.3% against 51.8%).
- The exit is generic (1 ATR stop, 1 ATR target). What was measured is the
  lesson's **entry**, not its exit. The lesson's own invalidation — a close
  beyond the far edge of the stack — rides in `metadata`.
- Profiles are backward-looking, which the lesson says itself. A stack is a
  decision point, not a trigger.

## Deliberately not implemented

- **Per-candle volume footprint** — needs intra-bar tick data; the repo has
  OHLCV only, and `compute_volume_profile` already assigns a whole bar's
  volume to its typical-price bin.
- **Narrow-vs-wide value area as a new feature** — `classify_profile_shape`'s
  `value_area_width_frac` plus the `thin` shape already is that sentence, and
  the digest already prints both.
- **Premium/discount as a new detector** — `filters.pd_zone` already
  implements the lesson's entry bias, causally, and is already a sweep
  variant. Only the midpoint was missing, and it enters as one `KeyLevel`
  with `source="equilibrium"`.
- **An LVN-traverse setup.** "Price accelerates through the LVN" is a
  *momentum* claim, and the backtester's fill model waits for price to reach a
  level — so every LVN level would fill by construction and the setup would
  fire on everything. `traverse` is reported in the digest instead.
- **"Watch whether momentum is fading or building into the level"** — a
  discretionary read whose mechanical proxies (`core/divergence.py`, structure
  bias) already exist.
