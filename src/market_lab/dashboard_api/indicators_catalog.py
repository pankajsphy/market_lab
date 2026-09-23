"""Static catalog of chart-overlay indicators the dashboard can toggle.

This is deliberately separate from `strategies.registry.SETUP_REGISTRY`:
that registry only covers `vp_playbook`'s TradeLevel-producing setups (half
of what's browsable here) -- the `core.pd_array` zone kinds aren't
`detect(df, atr) -> list[TradeLevel]`-shaped, so forcing them into that
registry would be the wrong shape for the wrong reason. This catalog is
purely descriptive (id/label/category/description) for populating the
dashboard's indicator picker; `chart_service.py` is what actually knows how
to compute each one.
"""

from __future__ import annotations

CATEGORY_PORTFOLIO = "portfolio"  # your own ledger drawn on the chart -- see portfolio.db
CATEGORY_PATTERN = "pattern"  # candlestick price-action patterns -- see core.patterns
CATEGORY_OVERLAY = "overlay"  # price-panel overlays: moving averages, VWAP, Bollinger Bands, trendlines
CATEGORY_ZONE = "zone"
CATEGORY_SETUP_LEVEL = "setup_level"
CATEGORY_STRUCTURE = "structure"
CATEGORY_VOLUME_PROFILE = "volume_profile"
CATEGORY_SUBCHART = "subchart"  # bottom panel below Price, not a price overlay/zone
CATEGORY_SMC_LUXALGO = "smc_luxalgo"  # LuxAlgo's "Smart Money Concepts" -- see core.smc_luxalgo

INDICATORS: list[dict] = [
    {
        "id": "portfolio_trades",
        "label": "My Buys / Sells",
        "category": CATEGORY_PORTFOLIO,
        "description": "Your executed trades for this symbol from the Portfolio ledger, marked at the fill price and labelled with the share count.",
    },
    {
        "id": "hammer",
        "label": "Hammer",
        "category": CATEGORY_PATTERN,
        "description": "Potential bullish reversal after downtrend (1-candle bullish pattern).",
    },
    {
        "id": "inverted_hammer",
        "label": "Inverted Hammer",
        "category": CATEGORY_PATTERN,
        "description": "Needs confirmation (1-candle bullish pattern).",
    },
    {
        "id": "shooting_star",
        "label": "Shooting Star",
        "category": CATEGORY_PATTERN,
        "description": "Potential bearish reversal after uptrend (1-candle bearish pattern).",
    },
    {
        "id": "hanging_man",
        "label": "Hanging Man",
        "category": CATEGORY_PATTERN,
        "description": "Bearish reversal signal (1-candle bearish pattern).",
    },
    {
        "id": "dragonfly_doji",
        "label": "Dragonfly Doji",
        "category": CATEGORY_PATTERN,
        "description": "Bullish reversal when after downtrend (1-candle bullish pattern).",
    },
    {
        "id": "gravestone_doji",
        "label": "Gravestone Doji",
        "category": CATEGORY_PATTERN,
        "description": "Bearish reversal when after uptrend (1-candle bearish pattern).",
    },
    {
        "id": "bullish_marubozu",
        "label": "Bullish Marubozu",
        "category": CATEGORY_PATTERN,
        "description": "Strong bullish momentum (1-candle bullish pattern).",
    },
    {
        "id": "bearish_marubozu",
        "label": "Bearish Marubozu",
        "category": CATEGORY_PATTERN,
        "description": "Strong bearish momentum (1-candle bearish pattern).",
    },
    {
        "id": "bullish_engulfing",
        "label": "Bullish Engulfing",
        "category": CATEGORY_PATTERN,
        "description": "Reversal pattern (2-candle bullish pattern).",
    },
    {
        "id": "bearish_engulfing",
        "label": "Bearish Engulfing",
        "category": CATEGORY_PATTERN,
        "description": "Reversal pattern (2-candle bearish pattern).",
    },
    {
        "id": "piercing_line",
        "label": "Piercing Line",
        "category": CATEGORY_PATTERN,
        "description": "Bullish reversal (2-candle bullish pattern).",
    },
    {
        "id": "dark_cloud_cover",
        "label": "Dark Cloud Cover",
        "category": CATEGORY_PATTERN,
        "description": "Bearish reversal (2-candle bearish pattern).",
    },
    {
        "id": "bearish_sash",
        "label": "Bearish Sash",
        "category": CATEGORY_PATTERN,
        "description": "Bearish reversal without a full engulfing close (2-candle bearish pattern).",
    },
    {
        "id": "upside_tasuki_gap",
        "label": "Upside Tasuki Gap",
        "category": CATEGORY_PATTERN,
        "description": "Bullish continuation (3-candle bullish pattern).",
    },
    {
        "id": "downside_tasuki_gap",
        "label": "Downside Tasuki Gap",
        "category": CATEGORY_PATTERN,
        "description": "Bearish continuation (3-candle bearish pattern).",
    },
    {
        "id": "morning_star",
        "label": "Morning Star",
        "category": CATEGORY_PATTERN,
        "description": "Major reversal (3-candle bullish pattern).",
    },
    {
        "id": "evening_star",
        "label": "Evening Star",
        "category": CATEGORY_PATTERN,
        "description": "Major reversal (3-candle bearish pattern).",
    },
    {
        "id": "three_white_soldiers",
        "label": "Three White Soldiers",
        "category": CATEGORY_PATTERN,
        "description": "Strong continuation (3-candle bullish pattern).",
    },
    {
        "id": "three_black_crows",
        "label": "Three Black Crows",
        "category": CATEGORY_PATTERN,
        "description": "Strong continuation (3-candle bearish pattern).",
    },
    {
        "id": "rising_three_methods",
        "label": "Rising Three Methods",
        "category": CATEGORY_PATTERN,
        "description": "Bullish continuation (5-candle bullish pattern).",
    },
    {
        "id": "falling_three_methods",
        "label": "Falling Three Methods",
        "category": CATEGORY_PATTERN,
        "description": "Bearish continuation (5-candle bearish pattern).",
    },
    {
        "id": "sma10",
        "label": "SMA (10)",
        "category": CATEGORY_OVERLAY,
        "description": "Simple Moving Average, 10-period.",
    },
    {
        "id": "sma30",
        "label": "SMA (30)",
        "category": CATEGORY_OVERLAY,
        "description": "Simple Moving Average, 30-period.",
    },
    {
        "id": "sma60",
        "label": "SMA (60)",
        "category": CATEGORY_OVERLAY,
        "description": "Simple Moving Average, 60-period.",
    },
    {
        "id": "sma180",
        "label": "SMA (180)",
        "category": CATEGORY_OVERLAY,
        "description": "Simple Moving Average, 180-period.",
    },
    {
        "id": "ema10",
        "label": "EMA (10)",
        "category": CATEGORY_OVERLAY,
        "description": "Exponential Moving Average, 10-period.",
    },
    {
        "id": "ema30",
        "label": "EMA (30)",
        "category": CATEGORY_OVERLAY,
        "description": "Exponential Moving Average, 30-period.",
    },
    {
        "id": "ema60",
        "label": "EMA (60)",
        "category": CATEGORY_OVERLAY,
        "description": "Exponential Moving Average, 60-period.",
    },
    {
        "id": "ema180",
        "label": "EMA (180)",
        "category": CATEGORY_OVERLAY,
        "description": "Exponential Moving Average, 180-period.",
    },
    {
        "id": "vwap",
        "label": "VWAP + Bands",
        "category": CATEGORY_OVERLAY,
        "description": "Volume-Weighted Average Price with +/- 1 standard-deviation bands. Resets each session on intraday bars, monthly on daily bars, yearly on weekly bars.",
    },
    {
        "id": "bollinger_bands",
        "label": "Bollinger Bands",
        "category": CATEGORY_OVERLAY,
        "description": "20-period SMA midline with +/- 2 standard-deviation bands.",
    },
    {
        "id": "trend_projection",
        "label": "Trend Projection (Linear Regression)",
        "category": CATEGORY_OVERLAY,
        "description": "Linear-regression fit over the recent lookback window, projected forward.",
    },
    {
        "id": "trendlines_swing",
        "label": "Swing Trendlines (Support/Resistance)",
        "category": CATEGORY_OVERLAY,
        "description": "The longest valid trendline connecting rising swing lows (support) and falling swing highs (resistance).",
    },
    {
        "id": "fair_value_gap",
        "label": "Fair Value Gap",
        "category": CATEGORY_ZONE,
        "description": "3-candle imbalance; a bullish/bearish gap price tends to retrace into.",
    },
    {
        "id": "order_blocks",
        "label": "Order Blocks",
        "category": CATEGORY_ZONE,
        "description": "Last opposite-colored candle before a BOS/ChoCH impulse.",
    },
    {
        "id": "breaker_blocks",
        "label": "Breaker Blocks",
        "category": CATEGORY_ZONE,
        "description": "An Order Block that later failed and flipped to the opposite bias.",
    },
    {
        "id": "mitigation_blocks",
        "label": "Mitigation Blocks",
        "category": CATEGORY_ZONE,
        "description": "The origin candle body of a failed swing leg at a ChoCH.",
    },
    {
        "id": "unicorn",
        "label": "Unicorn",
        "category": CATEGORY_ZONE,
        "description": "Confluence between a same-direction Breaker Block and Fair Value Gap.",
    },
    {
        "id": "ob_fvg_confluence",
        "label": "Order Block + FVG Confluence",
        "category": CATEGORY_ZONE,
        "description": "Confluence between a same-direction Order Block and Fair Value Gap.",
    },
    {
        "id": "entry_zones",
        "label": "Entry Zones (Aggressive/Conservative)",
        "category": CATEGORY_ZONE,
        "description": "Marks each Order Block / Breaker Block's aggressive (touch) and conservative (confirmed rejection) entry price.",
    },
    {
        "id": "ndog",
        "label": "New Day Opening Gap",
        "category": CATEGORY_ZONE,
        "description": "Gap between one daily bar's close and the next bar's open.",
    },
    {
        "id": "nwog",
        "label": "New Week Opening Gap",
        "category": CATEGORY_ZONE,
        "description": "Like NDOG, but only across week boundaries (Friday close to Monday open).",
    },
    {
        "id": "volume_weighted_order_block",
        "label": "Volume-Weighted Order Block",
        "category": CATEGORY_ZONE,
        "description": "Raw-pivot order block confirmed by an ATR-displacement trigger, filtered by volume strength.",
    },
    {
        "id": "volume_accumulation",
        "label": "Volume Accumulation",
        "category": CATEGORY_SETUP_LEVEL,
        "description": "Rotation-then-breakout, priced at the rotation's Volume Profile POC.",
    },
    {
        "id": "trend",
        "label": "Trend",
        "category": CATEGORY_SETUP_LEVEL,
        "description": "Same rotation-then-breakout shape, but only when continuing an existing trend.",
    },
    {
        "id": "rejection",
        "label": "Rejection",
        "category": CATEGORY_SETUP_LEVEL,
        "description": "Strong swing rejection, priced at the rejection window's Volume Profile POC.",
    },
    {
        "id": "structure",
        "label": "Structure (Swings + BOS/ChoCH)",
        "category": CATEGORY_STRUCTURE,
        "description": "Swing highs/lows and Break of Structure / Change of Character events.",
    },
    {
        "id": "ms_trend_matrix",
        "label": "MS Trend Matrix [BigBeluga]",
        "category": CATEGORY_STRUCTURE,
        "description": "Faithful port of BigBeluga's Market Structure Trend Matrix: ChoCh flips, ATR trailing stop, and an infinite target ladder. A different model from Structure above -- no BOS concept, single always-latest pivot tracking.",
    },
    {
        "id": "dealing_range",
        "label": "Premium/Discount Zone",
        "category": CATEGORY_STRUCTURE,
        "description": "Premium/Discount/Equilibrium bands from the two most recent swings.",
    },
    {
        "id": "swing_strength",
        "label": "Swing Strength (Rejection Quality)",
        "category": CATEGORY_STRUCTURE,
        "description": "Labels each swing an aggressive 'strong' rejection or a 'weak' multi-bar test.",
    },
    {
        "id": "structural_swing_quality",
        "label": "Swing Strength (Structural Protection)",
        "category": CATEGORY_STRUCTURE,
        "description": "Labels each swing 'strong' if the opposite swing protecting it is still unbroken, 'weak' if it already broke.",
    },
    {
        "id": "swing_failure_pattern",
        "label": "Swing Failure Pattern (SFP)",
        "category": CATEGORY_STRUCTURE,
        "description": "A wick past a prior swing high/low that closes back inside the range -- a liquidity sweep.",
    },
    {
        "id": "resting_liquidity",
        "label": "Buyside / Sellside Liquidity",
        "category": CATEGORY_STRUCTURE,
        "description": "Unswept swing highs (buyside) and lows (sellside) as standing pools of stop orders, plus recently swept ones faded. The levels themselves, persisted until taken -- Swing Failure Pattern above marks only the sweeping candle, and LuxAlgo's Equal Highs/Lows marks only the pivot pair. ICT naming: buyside sits above price.",
    },
    {
        "id": "sfp_liquidity_combo",
        "label": "SFP at Liquidity (Combo)",
        "category": CATEGORY_STRUCTURE,
        "description": "The two above, where they land on the same price: a Swing Failure Pattern that swept an unswept liquidity pool (BigBeluga Market Concepts lesson 13). Roughly 4-10% of SFPs qualify, so this is the filtered view of that overlay rather than a second copy of it. Filled once the next bar confirms; a larger marker means an order block or FVG also sat in the swept wick's path, the lesson's highest-conviction tier.",
    },
    {
        "id": "rsi_divergence",
        "label": "RSI Divergence",
        "category": CATEGORY_STRUCTURE,
        "description": "Price and RSI disagreeing across two swing pivots. Regular (solid) argues reversal -- price made the extreme and the oscillator refused; hidden (dashed) argues continuation -- the oscillator made it and price refused. The classic, and what most traders mean by divergence. Divergence is common and, here, edgeless: measured on this watchlist 38% appear on one oscillator alone, and requiring five to agree moved the hit rate 48.8% to 50.6% on a 72% smaller sample. Read agreement as rarity, not as confirmation. Confirmed late -- the second pivot needs bars either side of it before it exists.",
    },
    {
        "id": "macd_divergence",
        "label": "MACD Divergence",
        "category": CATEGORY_STRUCTURE,
        "description": "Price and MACD disagreeing across two swing pivots. Regular (solid) argues reversal -- price made the extreme and the oscillator refused; hidden (dashed) argues continuation -- the oscillator made it and price refused. Uses the MACD line, not the histogram -- the histogram is a derivative and crosses so often it diverges almost everywhere. Divergence is common and, here, edgeless: measured on this watchlist 38% appear on one oscillator alone, and requiring five to agree moved the hit rate 48.8% to 50.6% on a 72% smaller sample. Read agreement as rarity, not as confirmation. Confirmed late -- the second pivot needs bars either side of it before it exists.",
    },
    {
        "id": "cvd_divergence",
        "label": "CVD Divergence",
        "category": CATEGORY_STRUCTURE,
        "description": "Price and CVD disagreeing across two swing pivots. Regular (solid) argues reversal -- price made the extreme and the oscillator refused; hidden (dashed) argues continuation -- the oscillator made it and price refused. Order flow rather than momentum, so the words change: regular divergence is exhaustion (the new extreme came on less delta) and hidden is absorption (delta pushed and price refused). Delta is inferred from candle shape, not a bid/ask feed. Divergence is common and, here, edgeless: measured on this watchlist 38% appear on one oscillator alone, and requiring five to agree moved the hit rate 48.8% to 50.6% on a 72% smaller sample. Read agreement as rarity, not as confirmation. Confirmed late -- the second pivot needs bars either side of it before it exists.",
    },
    {
        "id": "obv_divergence",
        "label": "OBV Divergence",
        "category": CATEGORY_STRUCTURE,
        "description": "Price and OBV disagreeing across two swing pivots. Regular (solid) argues reversal -- price made the extreme and the oscillator refused; hidden (dashed) argues continuation -- the oscillator made it and price refused. On-Balance Volume -- signs the whole bar's volume by its direction, so it is deliberately crude and read only for disagreement with price. Divergence is common and, here, edgeless: measured on this watchlist 38% appear on one oscillator alone, and requiring five to agree moved the hit rate 48.8% to 50.6% on a 72% smaller sample. Read agreement as rarity, not as confirmation. Confirmed late -- the second pivot needs bars either side of it before it exists.",
    },
    {
        "id": "stoch_divergence",
        "label": "Stochastic Divergence",
        "category": CATEGORY_STRUCTURE,
        "description": "Price and Stochastic disagreeing across two swing pivots. Regular (solid) argues reversal -- price made the extreme and the oscillator refused; hidden (dashed) argues continuation -- the oscillator made it and price refused. Where the close sits in its recent range. Noisier than RSI; expect more of them. Divergence is common and, here, edgeless: measured on this watchlist 38% appear on one oscillator alone, and requiring five to agree moved the hit rate 48.8% to 50.6% on a 72% smaller sample. Read agreement as rarity, not as confirmation. Confirmed late -- the second pivot needs bars either side of it before it exists.",
    },
    {
        "id": "mfi_divergence",
        "label": "MFI Divergence",
        "category": CATEGORY_STRUCTURE,
        "description": "Price and MFI disagreeing across two swing pivots. Regular (solid) argues reversal -- price made the extreme and the oscillator refused; hidden (dashed) argues continuation -- the oscillator made it and price refused. Volume-weighted RSI, so it catches an advance running on progressively less money, which RSI cannot see. Divergence is common and, here, edgeless: measured on this watchlist 38% appear on one oscillator alone, and requiring five to agree moved the hit rate 48.8% to 50.6% on a 72% smaller sample. Read agreement as rarity, not as confirmation. Confirmed late -- the second pivot needs bars either side of it before it exists.",
    },
    {
        "id": "channel",
        "label": "Channel / Wedge",
        "category": CATEGORY_STRUCTURE,
        "description": "The channel or wedge the recent swing pivots describe, drawn as its two bounding trendlines (BigBeluga Market Concepts lesson 18). Lines are fitted through pivots and labelled with their touch count, and are drawn only from the bar the pattern became drawable -- a line drawn back across its own span shows a pattern nobody could have seen forming. Distinct from Swing Trendlines, which takes the convex hull and constrains support to never slope down, so it can only ever draw a converging pair; an ascending or descending channel cannot be expressed there at all. A wedge is tinted by the lesson's stated bias, but read that with the measurement: walk-forward over 63 tickers, rising wedges broke down 65.9% of the time and falling wedges broke up 74.1% -- yet plain ascending and descending channels did it harder (69.5% and 83.8%), and a symmetrical triangle, which converges without sloping, is 53%. The slope predicts the break, not the convergence the lesson credits. docs/channels.md has the rest.",
    },
    {
        "id": "opening_range",
        "label": "Opening Range (ORB)",
        "category": CATEGORY_STRUCTURE,
        "description": "Each session's first 30 minutes as a band, with the break of it marked (BigBeluga Market Concepts lesson 17: \"whoever wins the opening range battle often sets the tone for the rest of the session\"). A solid line is a decisive break -- the bar closed at least 0.10 ATR past the edge; a dotted one drifted through, which the lesson calls a likely fake-out. An \u2717 means the break failed, closing back inside the range. Intraday only: on daily bars a \"first 30 minutes\" is the whole session, so nothing is drawn. The band never projects to the right edge -- it bounds one day's open, not the chart. The momentum claim was measured and does not hold. Judged by whether price closes back inside the range, drifting breaks look far worse (87% against 62%) -- but that is close to arithmetic, since a bar that closed just past the edge needs a smaller move to get back in. Judged by a fixed adverse move from the entry, the gradient vanishes: every momentum band sits at 56-57%, and the strongest breaks are the worst at 65%. Filtering the break-and-retest setup on momentum moves it 49.0% to 50.4%. Read the dotted/solid distinction as a description of the break, not a grade of it. docs/opening_range.md has both measurements.",
    },
    {
        "id": "wave_entries",
        "label": "Wave Entries",
        "category": CATEGORY_STRUCTURE,
        "description": "The three entry zones of BigBeluga Wave Analysis lesson 13, each drawn with the Elliott rule that invalidates it: W2 (50-61.8% of wave one, invalidated beyond wave one's start), W4 (23.6-38.2% of wave three, invalidated at the wave one high) and C (wave C reaching equality with wave A). The dotted line is the invalidation, and it is drawn hard on purpose -- the lesson's point is that it is \"the only objective part of the idea\", and that a far invalidation means a smaller position, not a nearer stop. A tick means the zone was reached AND a lower-degree change of character followed; reaching alone is not the trade. Measured on this watchlist, that distinction is the setup: taking the zone as a resting order wins 49.6% over 7,821 trades, while waiting for the change of character wins 63.0% over 308. Only entries still in play are drawn -- an invalidated zone is a level the rules already discarded. There is deliberately no wave-five entry: the lesson refuses late fifth waves.",
    },
    {
        "id": "volume_nodes",
        "label": "Volume Nodes (HVN/LVN)",
        "category": CATEGORY_STRUCTURE,
        "description": "The shelves and gaps inside the volume profile (BigBeluga Market Concepts lesson 15). A dark band is a High Volume Node -- heavy trading, which the lesson says acts as a magnet and provides support/resistance. A faint band is a Low Volume Node, a thin stretch \"price tends to move THROUGH quickly\"; the pattern to read is acceleration through an LVN and a stall at the next HVN. Distinct from the Volume Profile histogram, which shows the same distribution without naming its features, and from the POC alone. An LVN is only marked between two accepted HVNs: a thin patch with no shelf beyond it has nothing to accelerate toward, and the profile's untraded tails are thin because nothing happened there rather than because trade was rejected there. Built on a finer 48-bin profile than the histogram's 24, because a valley cannot resolve inside a bin a tenth of the range wide -- measured, at 24 bins most tickers show no LVN at all. Backward-looking by construction.",
    },
    {
        "id": "key_level_stacks",
        "label": "Key Level Stacks",
        "category": CATEGORY_STRUCTURE,
        "description": "Prices where several independent kinds of level agree (BigBeluga Market Concepts lesson 16: \"when multiple reference levels stack near each other, the combined level becomes extremely strong\"). Draws at most six, because the lesson's own conclusion is a cap -- \"two or three well-chosen reference levels beat a dozen scattered lines\". The label counts agreeing *families* (prior-period levels, structure, zones, profile, range), never members: three FVGs at one price is one observation with a stutter, and counting members would let the chattiest detector decide. Three families is the floor and it was measured, not chosen -- across 62 watchlist tickers, two-family clusters cover 44% of a chart's price range against 19% for three, so two agreeing is common rather than confluent. Prior-period levels and profile levels decay with age and with each retest; S/R levels do not, because for them age and tests are what qualified the level in the first place.",
    },
    {
        "id": "sr_map",
        "label": "S/R Map (Multi-Timeframe)",
        "category": CATEGORY_STRUCTURE,
        "description": "A pruned map of ~8 horizontal support/resistance zones, built from separately fetched Daily and 4H bars and projected onto this chart (BigBeluga Market Concepts, lesson 14). Each zone has been tested at least twice and is ranked on test count, age, reaction quality and volume; thicker and more solid means higher timeframe, and a level whose role has flipped is marked. Distinct from Swing Trendlines, whose lines are sloped, and from Buyside/Sellside Liquidity, which marks the swing extremes price has *not* yet taken. Decision points, not entry triggers.",
    },
    {
        "id": "wave_count",
        "label": "Elliott Wave Count",
        "category": CATEGORY_STRUCTURE,
        "description": "Best-fitting 5-wave impulse over the chart's swings, validated against Elliott's three rules and scored on the Fibonacci ratios (BigBeluga Wave Analysis, lessons 4, 6, 10 and 12). One degree only, and the legend carries the fit score -- wave counts are ambiguous, so a low score means treat it lightly. A count labelled 'truncated' is a fifth wave that finished its own five sub-waves but failed to exceed wave 3; the legend says by how much.",
    },
    {
        "id": "weekly_high_low",
        "label": "Previous Week High/Low",
        "category": CATEGORY_STRUCTURE,
        "description": "The high/low of the most recent fully completed calendar week.",
    },
    {
        "id": "corporate_actions",
        "label": "Dividends & Splits",
        "category": CATEGORY_OVERLAY,
        "description": (
            "Ex-dividend dates and stock splits marked under the price, from the broker's "
            "corporate-action record. Dates only: these charts are forward-adjusted and the "
            "feed's reference prices are not, so a price drawn from it would sit at the wrong "
            "level by exactly the adjustment -- and look plausible doing it. A split is marked "
            "distinctly from a dividend, because one rewrites the whole prior series and the "
            "other is a cash event. US, HK and CN only."
        ),
    },
    {
        "id": "vwap_band_profile",
        "label": "VWAP Band Profile & Candle Delta [BigBeluga]",
        "category": CATEGORY_VOLUME_PROFILE,
        "description": (
            "Faithful port of BigBeluga's Session VWAP Profile & Candle Delta. An anchored VWAP "
            "with +/-2 standard-deviation bands, plus a volume profile per anchor period whose "
            "bins span the bands rather than the price range -- a bar closing outside them "
            "contributes nothing. Each bin is labelled with how many bullish and bearish candles "
            "closed in it. The anchor is the script's own auto timeframe, which targets ~200 "
            "candles: seven months on daily bars, so a year of data draws two profiles. The "
            "newest period's bins and POC still move as it fills. The triangle signals mark a "
            "bar trading beyond a band and closing back inside; measured over 6,952 intraday "
            "trades that reading is indistinguishable from the plain close-outside one "
            "(49.0% vs 48.9% Wilson lower bound) and neither clears the 54.5% needed at 5bp -- "
            "see docs/vwap_band_profile.md."
        ),
    },
    {
        "id": "volume_profile",
        "label": "Volume Profile",
        "category": CATEGORY_VOLUME_PROFILE,
        "description": "Point of Control and Value Area, computed over the whole visible window.",
    },
    {
        "id": "capital_flow",
        "label": "Capital Flow (US/HK/CN)",
        "category": CATEGORY_SUBCHART,
        "description": (
            "Daily net capital flow split by order size, as a sub-chart panel. Bars are the "
            "institutional side (the gateway's super+big aggregate); the line is retail. Two "
            "series rather than one net figure because the value is in them disagreeing -- "
            "inflow driven entirely by the small bucket while the big buckets sell is retail "
            "buying what institutions are distributing, which a single bar cannot show. "
            "Order size stands in for participant, which is an assumption, not a fact about "
            "who traded. The distribution is heavy-tailed -- a rebalance or block day can run "
            "8x the 95th percentile and flatten the rest of the panel -- so the axis is left "
            "honest and you zoom, rather than clipping bars into looking smaller than they are. "
            "Empty for ASX names: this account's gateway serves no AU data."
        ),
    },
    {
        "id": "volume",
        "label": "Volume",
        "category": CATEGORY_SUBCHART,
        "description": "Per-bar traded volume, as a sub-chart panel below Price.",
    },
    {
        "id": "rsi",
        "label": "RSI (14)",
        "category": CATEGORY_SUBCHART,
        "description": "Relative Strength Index, as a sub-chart panel below Price.",
    },
    {
        "id": "macd",
        "label": "MACD",
        "category": CATEGORY_SUBCHART,
        "description": "MACD line, signal line, and histogram, as a sub-chart panel below Price.",
    },
    {
        "id": "volume_delta",
        "label": "Volume Delta",
        "category": CATEGORY_SUBCHART,
        "description": "Per-bar buy/sell volume imbalance (approximated from candle direction), as a sub-chart panel.",
    },
    {
        "id": "nwo",
        "label": "Neural Weight Oscillator",
        "category": CATEGORY_SUBCHART,
        "description": "A port of Zeiierman's Neural Weight Oscillator: three normalised components (Trend, Mean Reversion, Momentum) combined by a Best-Worst Method weighting, on a 0-100 scale with a signal line, a histogram and reversal dots. Read it knowing three things the published description does not say. At the shipped weights it is two-thirds trend (0.635 / 0.259 / 0.106), so it is a trend oscillator whose reversal character comes entirely from the 30/70 gate on the dots -- which is why those two lines are drawn solid and the 20/80 extremes dotted. A dot needs a crossover AND that zone AND a \"sweep\" of the low ten bars back; the author's description mentions only the crossover. And \"neural\" is a three-input linear model with no hidden layer. Drawn with the adaptive layer OFF, because with it on the oscillator's value on a given date depends on how much history was loaded. docs/neural_weight_oscillator.md has the measurements.",
    },
    {
        "id": "cvd",
        "label": "Cumulative Volume Delta (CVD)",
        "category": CATEGORY_SUBCHART,
        "description": "Running total of Volume Delta over the whole visible window -- deliberately NOT reset per session, so the level is window-start-dependent and only its slope and its divergences from price carry meaning.",
    },
    {
        "id": "smc_internal_structure",
        "label": "Internal Structure (BOS/CHoCH)",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: short-lookback (5-bar leg) BOS/CHoCH, dashed. A different pivot model from Structure above.",
    },
    {
        "id": "smc_swing_structure",
        "label": "Swing Structure (BOS/CHoCH)",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: long-lookback (50-bar leg) BOS/CHoCH, solid.",
    },
    {
        "id": "smc_internal_order_blocks",
        "label": "Internal Order Blocks",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: order block anchored to the most-extreme candle across the internal-structure impulse leg.",
    },
    {
        "id": "smc_swing_order_blocks",
        "label": "Swing Order Blocks",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: order block anchored to the most-extreme candle across the swing-structure impulse leg.",
    },
    {
        "id": "smc_equal_highs_lows",
        "label": "Equal Highs/Lows (EQH/EQL)",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: near-equal consecutive swing highs/lows, a liquidity-pool marker.",
    },
    {
        "id": "smc_fair_value_gaps",
        "label": "Fair Value Gaps (LuxAlgo)",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: a stricter, auto-thresholded FVG variant -- distinct from Fair Value Gap above.",
    },
    {
        "id": "smc_mtf_levels",
        "label": "Highs & Lows MTF (D/W/M)",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: prior Day/Week/Month high/low (PDH/PDL, PWH/PWL, PMH/PML), projected forward.",
    },
    {
        "id": "smc_strong_weak",
        "label": "Strong/Weak High/Low (LuxAlgo)",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: the current trailing top/bottom, labeled Strong/Weak by the prevailing swing trend.",
    },
    {
        "id": "smc_premium_discount",
        "label": "Premium/Discount Zones (LuxAlgo)",
        "category": CATEGORY_SMC_LUXALGO,
        "description": "LuxAlgo SMC: thin bands at the top/bottom 5% and middle +-2.5% of the trailing range -- not a 50/50 split.",
    },
]

_BY_ID = {item["id"]: item for item in INDICATORS}


def all_indicator_ids() -> list[str]:
    return [item["id"] for item in INDICATORS]


def is_known(indicator_id: str) -> bool:
    return indicator_id in _BY_ID
