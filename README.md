# Nifty 50 Tail-Risk & Crash-Convexity Engine (`Cap30_Trail35%`)

A systematic research study evaluating whether a low-turnover, T-bill-funded 5% OTM put strategy on the **Nifty 50 (`^NSEI`)** can survive harsh Indian execution friction (**3.0% one-way option slippage + 0.10% sell-side STT + statutory charges & brokerage**) without bleeding out during extended bull markets.

Rather than presenting an overfit "all-weather" backtest, this repository documents the full research trail: **what worked, what failed out-of-sample (US indices), path-dependency risks (Nifty vs. Sensex), rejected overlays, and ex-2020 performance.**

---

## 1. Strategy Rules (`Cap30_Trail35%`)

All signals are evaluated on `t-1` closing prices to eliminate look-ahead bias.

* **Collateral:** ~99% of NAV sits in 91-day Indian T-bills (`6.15%` annualized carry proxy), funding option premium during trend breakdowns.
* **Entry Trigger:** `Close < 50-DMA * 0.99` (1% buffer) **and** `India VIX < 30` (avoids buying puts after panic IV is already priced in).
* **Instrument:** 30-DTE, 5% OTM Put priced synthetically via Black-Scholes using `^INDIAVIX * 1.15` as a 5% OTM skew proxy.
* **Position Sizing:** `1.0%` of NAV per entry or roll.
* **Roll Logic:** Roll every 21 trading days (or at expiry) if Nifty remains below its 50-DMA and `India VIX < 30`.
* **Exit Logic:**
  1. Nifty closes back above its 50-DMA (`Close >= 50-DMA`), **or**
  2. **35% Trailing Profit Stop:** Armed once the put reaches `3.0x` entry price; exits 100% into T-bills if MTM drops 35% from its running peak, then latches flat until Nifty reclaims the 50-DMA.

### Transaction Cost Model
* **Option Slippage:** `3.0%` one-way on all option buys and sells.
* **Statutory Charges:** `0.10%` sell-side STT + `0.05%` one-way proxy (NSE txn, SEBI, stamp duty, GST).
* **Brokerage:** `₹23.60` flat per order (`₹20` + 18% GST), scaled against a `₹25,00,000` reference account.

---

## 2. Backtest Results (2008-03-03 to 2026-12-10)

### Full Period vs. Recent Regime

| Strategy | Full CAGR *(08–26)* | Full Vol | Full Max DD | Full Sharpe *(Rf)* | Recent CAGR *(16–26)* | Recent Vol | Recent Max DD | Recent Sharpe *(Rf)* |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Unhedged Nifty 50** | **9.17%** | 19.88% | -51.72% | **0.25** | **11.54%** | 16.22% | -38.44% | 0.40 |
| **T-Bills Only** | 6.14% | 0.00% | 0.00% | — | 6.16% | 0.00% | 0.00% | — |
| **`Cap30_Trail35%` (Standalone)** | 7.89% | **9.30%** | **-9.04%** | 0.23 | 10.87% | 11.79% | **-9.04%** | **0.43** |
| **60/40 Nifty ETF + `Cap30_Trail35%`** *(Qtr Rebal)* | 9.85% | 11.39% | -32.46% | **0.37** | **12.94%** | **9.27%** | -9.75% | **0.73** |

* `Cap30_Trail35%` executed **92 total crash entries/rolls** over 18.8 years (~5/year) and posted only **one negative calendar year** (`-0.41%` in 2015).

### Ex-2020 Performance (Stripping Out the COVID Crash)

A single `+95.33%` year in 2020 drives a large share of the standalone strategy's excess return. Removing all 2020 trading days isolates the true **insurance carry cost** during non-crisis regimes:

| Metric (`Cap30_Trail35%` Standalone) | Full Period *(Ex-2020)* | Recent Regime *(2016–2026, Ex-2020)* |
| :--- | :---: | :---: |
| **CAGR** *(vs. ~6.34% T-Bills)* | 4.50% | 4.87% |
| **Annualized Volatility** | 4.08% | 4.45% |
| **Max Drawdown** | **-3.90%** | **-3.90%** |
| **Sharpe Ratio (Rf)** | -0.41 | -0.29 |

**Takeaway:** `Cap30_Trail35%` is a **tail-hedge engine, not an all-weather alpha strategy.** In ordinary markets, it sacrifices ~1.5%–1.8%/yr of T-bill yield (with `-3.90%` Max DD) to stay long crisis convexity.

![Equity Curve and Drawdown](nifty_cap30_trail35_bps_overlay.png)

---

## 3. Falsification & Out-of-Sample Findings

To stress-test whether the edge is structural or curve-fit, the base `OTM5_Buf1` engine (1.0% budget, 3.0% slippage) was tested across global indices and alternative overlays:

1. **Failed on US Indices:**
   * **S&P 500 (`^GSPC`/`^VIX`):** `-0.65%` CAGR, `-23.23%` Max DD.
   * **NASDAQ 100 (`^NDX`/`^VXN`):** `-0.83%` CAGR, `-22.76%` Max DD.
   * **Dow Jones (`^DJI`/`^VIX`):** `-0.26%` CAGR, `-19.89%` Max DD.
   * *Why:* Lower US T-bill carry (`2.50%` proxy vs. India's `6.15%`) failed to absorb false-breakdown bleed, and US implied volatility repriced faster on 50-DMA breaks.
2. **Path-Dependency Warning (Nifty 50 vs. Sensex):**
   * Running the identical engine on **Sensex (`^BSESN`)** using the same `^INDIAVIX` series produced `+46.02%` in 2020 vs. Nifty's `+90.73%` (`4.74%` vs. `7.55%` full-period CAGR). A 1–2 day difference in when the 1% buffer crossed before VIX jumped cut the crash payoff in half.
3. **Bull Put Spread Overlay Rejected:**
   * Selling defined-risk 4%/7% OTM Bull Put Spreads during idle bull regimes (`Close > 50-DMA * 1.01`, `VIX < 20`) added **230 extra multi-leg trades** for only `+0.06%` full-period CAGR (`7.95%` vs. `7.89%`)—four-leg slippage under 3.0% friction erased most of the credit.

---

## 4. Known Limitations & Next Steps

* **Synthetic vs. Real Option Chains:** Pricing 5% OTM puts from daily closing `^INDIAVIX` with a fixed `1.15x` skew multiplier is a first-pass research proxy. Real crash-day OTM skew, bid-ask widening, and intraday gap fills require validation on historical NSE EOD/tick option data.
* **In-Sample Selection Bias:** Sequential refinements (`Buf1` -> `Cap30` -> `Trail35%`) were evaluated on the same 2008–2026 Nifty dataset.
* **Next Steps:** Backtest against historical NSE F&O Bhavcopy/tick data and evaluate staggered multi-tranche entries (`0%`, `1%`, `2%` below 50-DMA) to reduce single-day entry-timing sensitivity.

---

## 5. Quick Start

```bash
pip install numpy pandas matplotlib yfinance
python woww.py