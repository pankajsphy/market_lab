> **Research note, kept as written (23 Nov 2026).** Its method now runs for any ticker as the
> Research page's Accumulation panel ([accumulation.md](accumulation.md)), with the companion
> script's defects corrected there. Checked against ASIC and yfinance on 23 Nov: the ASIC figures
> match the 16 Nov report exactly, and the quoted prices and volumes hold, with two exceptions --
> 4DX's 20 Nov range was A$2.12–A$2.30 (not A$2.14–A$2.26), and LTR's run was seven straight
> lower closes (12–20 Nov), one of them a green candle, rather than "six consecutive red candles".
> The substantial-holder notices were not checked. The script named in section 5 is now
> `scripts/accumulation_report.py`.

# ASX Institutional Accumulation Audit: 4DMedical (4DX) & Liontown Resources (LTR)
**Date:** 23 November 2026 (Market data through 20 November 2026 close)  
**Scope:** Multi-factor institutional flow analysis combining ASX substantial holder filings (Forms 603/604/605), ASIC T+4 short-interest disclosures, daily OHLCV price-volume structure, sector relative strength, and late-session/closing-auction proxy metrics.

---

## 1. Executive Summary
* **4DMedical Limited (ASX: 4DX) — Tentative Base-Building / Heavy Short Interest:** After collapsing from ~A$3.84 in late October to A$2.44 on 30 October, 4DX has stabilized in a **A$2.02–A$2.46** consolidation box with daily volume contracting from ~19M shares down to ~3.2M–4.3M shares. While price action shows early seller exhaustion and a minor spring test to A$2.02 on 17 November, JPMorgan's 5 November Form 603 (5.36%) reflects securities lending to prime brokers rather than directional long accumulation, and aggregate short interest has risen to **12.51%**.
* **Liontown Resources Limited (ASX: LTR) — Active Institutional Distribution:** Trading at 52-week lows (**A$0.555**) on surging down-day volume (**72.12M shares** on 20 November vs. ~40.3M daily average), alongside rising short interest (**10.76%**), substantial holder exits (JPMorgan Form 605), and severe sector relative weakness.

---

## 2. ASX-Specific Institutional Flow Framework
Unlike US markets where institutional 13F filings are delayed up to 45 days after quarter-end, the ASX provides near-real-time statutory ownership and short-sale transparency:
1. **Substantial Holder Notices (Corporations Act s671B):**
   * **Form 603 (Becoming a substantial holder):** Lodged within 2 business days of crossing the **5.0% voting power** threshold. Always inspect the **Annexure** to distinguish direct fund accumulation from prime brokerage custody or **Global/Master Securities Lending Agreements (GMSLA/MSLA)**.
   * **Form 604 (Change in substantial holding):** Lodged when a substantial holder's voting power changes by **1.0% or more**.
   * **Form 605 (Ceasing to be a substantial holder):** Lodged when voting power drops below **5.0%**.
2. **ASIC Daily Short Position Reports (T+4 Lag):**
   * Published 4 trading days after trade date on `asic.gov.au` (CSV & PDF). Separates institutional **short-selling supply** from long liquidation on high-volume down days.
3. **Price, Volume & Closing Auction Proxies:**
   * **Volume Contraction & Absorption:** Heavy volume on down days without further price breakdown, followed by shrinking volume inside a tight range.
   * **Close Location Value (CLV) & Session VWAP:** Measures whether institutional orders are absorbing supply into the **4:10 PM AEST/AEDT CSPA closing match** (`CLV > +0.50` and `Close > VWAP`) or dumping into the close (`CLV < -0.50`).
   * **Sector Relative Strength:** Outperformance against the relevant GICS sector index (`^AXHJ` for Health Care, `^AXMJ` for Materials) during market pullbacks.

---

## 3. Multi-Factor Diagnostic Matrix (4DX vs. LTR)

| Analytical Dimension | 4DMedical (ASX: 4DX) | Liontown Resources (ASX: LTR) |
| :--- | :--- | :--- |
| **Substantial Holders (Forms 603/604/605)** | **JPMorgan** lodged a Form 603 on 5 Nov 2026 (5.36% voting power reached 2 Nov). Annexure confirms GMSLA/MSLA securities lending to Citigroup, Goldman Sachs, and Barrenjoey. | **JPMorgan** lodged multiple Form 605 exit notices in late Oct and early Nov; **State Street** lodged a custodial/index Form 604 change notice on 5 Nov 2026. |
| **ASIC Short Interest (T+4)** | **12.51%** (75.38M shares shorted; +2.01 pp MoM as of 16 Nov report). Top-15 most shorted ASX stock. | **10.76%** (343.59M shares shorted; +2.73 pp MoM as of 16 Nov report, up from ~6.0% in late Sep). |
| **Daily OHLCV & Volume Structure** | Sideways range **A$2.02–A$2.46**; volume dried up to ~3.2M–4.3M; minor spring test to A$2.02 on 17 Nov (6.65M vol) closing at A$2.13. | Six consecutive red candles (12–20 Nov) from A$0.715 to **A$0.555**, closing on dead low with 72.12M volume. |
| **Sector Relative Strength** | **Severe underperformance.** S&P/ASX 200 Health Care (`^AXHJ`) recovered ~2% YTD into Nov, while 4DX fell ~46% YTD. | **Severe underperformance.** S&P/ASX 200 Materials (`^AXMJ`) rallied in early Nov, while LTR fell ~65% YTD alongside weak SC6 spodumene prices. |
| **Close Location & Auction Tape** | Closed at **A$2.16** (-4.42% on 20 Nov) in the lower quartile of its intraday range (A$2.14–A$2.26), showing supply into the close. | Closed at **A$0.555** (-4.31% on 20 Nov), matching its exact intraday low (A$0.555–A$0.580) on 72.12M shares—active liquidation/shorting into the 4:10 PM match. |

---

## 4. Key Price & Flow Triggers to Watch
* **For 4DMedical (ASX: 4DX):**
  * **Bullish Confirmation:** High-volume daily close (`> 8M` shares) **above A$2.46**, paired with ASIC T+4 short interest plateauing/declining and a Form 603/604 from a long-only institutional fund manager (non-lending).
  * **Invalidation:** High-volume daily breakdown **below A$2.02**.
* **For Liontown Resources (ASX: LTR):**
  * **Bullish Confirmation:** Selling exhaustion—1 to 2 weeks of contracting volume (`< 25M` shares/day) holding above **A$0.555**, followed by a high-volume reclaim of **A$0.64–A$0.67** (`CLV > +0.50`) and stabilizing short interest.
  * **Invalidation:** Continued high-volume closes at intraday lows below **A$0.555**.

---

## 5. Reproducible Python Workflow
The companion script `asx_accumulation_monitor.py` automates:
1. Pulling daily and 5-minute intraday OHLCV data for `4DX.AX`, `LTR.AX`, and ASX sector benchmarks (`^AXHJ`, `^AXMJ`).
2. Computing **Close Location Value (CLV)**, **20-day Chaikin Money Flow (CMF)**, **Up/Down Volume Ratio**, **5d/20d Volume Contraction**, **Intraday Session VWAP**, **Closing Auction Volume Share (15:55–16:15 Sydney time)**, and **Sector Relative Strength**.
3. Scraping the **ASIC T+4 Short Position Reports table** (`asic.gov.au`) to download daily CSV files, extract historical short interest (`% of total product in issue reported as short positions`), and generate dual-axis PNG charts plotting **Closing Price vs. ASIC Short Interest (%)**.
