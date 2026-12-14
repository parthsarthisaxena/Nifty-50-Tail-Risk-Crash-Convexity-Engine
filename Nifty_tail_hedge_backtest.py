"""
Nifty 50 Tail-Risk & Crash-Convexity Engine (Cap30_Trail35%)
------------------------------------------------------------
Evaluates a T-bill-funded 5% OTM put-buying strategy on Nifty 50 (^NSEI)
under harsh Indian execution friction (3.0% one-way option slippage,
0.10% sell-side STT, statutory charges, and flat brokerage).

Outputs:
  - Full-period (2008-Present) and Recent-regime (2016-Present) metrics
  - Year-by-year return breakdown
  - Ex-2020 attribution (isolating non-crisis insurance carry)
  - Log-scale equity curve and drawdown chart (nifty_cap30_trail35_backtest.png)
"""

import math
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import yfinance as yf

# ==========================================
# 1. CONFIGURATION
# ==========================================
TICKER = "^NSEI"
WARMUP_START = "2007-01-01"       # Warm up 50-DMA before ^INDIAVIX starts in 2008
VIX_START = "2008-01-01"
END_DATE = None

RISK_FREE_RATE = 0.0615           # ~6.15% India 91-day T-bill yield proxy

# Cap30_Trail35% Strategy Parameters
ENTRY_BUFFER = 0.01               # 1% close below 50-DMA to trigger entry
VIX_CAP = 30.0                    # Skip entries/rolls when India VIX >= 30
PUT_DTE = 30                      # 30 calendar days to expiry
PUT_ROLL_BARS = 21                # Roll every 21 trading days
PUT_BUDGET_PCT = 0.010            # Spend 1.0% of NAV per entry/roll
PUT_OTM_PCT = 0.05                # 5% OTM put strike
OTM5_SKEW_MULT = 1.15             # +15% IV markup proxy for 5% OTM skew
TRAIL_ACTIVATE_MULT = 3.0         # Arm trailing stop once put hits 3.0x entry
TRAIL_DROP = 0.35                 # Exit if MTM drops 35% from running peak

# Portfolio Blend Parameters
BLEND_EQUITY_WT = 0.60            # 60% Nifty 50 / 40% Cap30_Trail35% (quarterly rebalanced)

# Harsh Cost Model (3.0% One-Way Slippage + Indian Statutory Charges)
OPTION_SLIPPAGE = 0.030           # 3.0% one-way option slippage
STT_SELL_PCT = 0.0010             # 0.10% STT on sell-side option premium
OTHER_STATUTORY_PCT = 0.0005      # ~0.05% one-way proxy (NSE txn + SEBI + stamp + GST)
BROKERAGE_PER_ORDER_INR = 23.60   # Rs. 20 flat + 18% GST per executed order
REFERENCE_CAPITAL_INR = 2500000.0 # Rs. 25 lakh reference account for flat-fee scaling


# ==========================================
# 2. BLACK-SCHOLES PUT PRICER
# ==========================================
def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_put_price(S, K, T_years, r, sigma):
    if T_years <= 0:
        return max(K - S, 0.0)
    if sigma <= 0:
        return max(K * math.exp(-r * T_years) - S, 0.0)
    sqrt_T = math.sqrt(T_years)
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T_years) / (sigma * sqrt_T)
    d2 = d1 - sigma * sqrt_T
    return K * math.exp(-r * T_years) * norm_cdf(-d2) - S * norm_cdf(-d1)


# ==========================================
# 3. DATA LOADER (NIFTY 50 + INDIA VIX)
# ==========================================
def _flatten_yf_columns(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df


def load_data():
    print(f"Downloading {TICKER} from {WARMUP_START} and ^INDIAVIX from {VIX_START}...")
    nifty = yf.download(TICKER, start=WARMUP_START, end=END_DATE, auto_adjust=False, progress=False)
    vix = yf.download("^INDIAVIX", start=VIX_START, end=END_DATE, auto_adjust=False, progress=False)

    nifty = _flatten_yf_columns(nifty)[["Open", "High", "Low", "Close"]].copy()
    vix = _flatten_yf_columns(vix)[["Close"]].rename(columns={"Close": "VIX"})

    nifty.index = pd.to_datetime(nifty.index).tz_localize(None).normalize()
    vix.index = pd.to_datetime(vix.index).tz_localize(None).normalize()

    nifty["DMA_50"] = nifty["Close"].rolling(50).mean()
    nifty["RET"] = nifty["Close"].pct_change()

    df = nifty.join(vix, how="inner")
    df["VIX"] = df["VIX"].ffill()
    df = df.dropna(subset=["Close", "DMA_50", "RET", "VIX"])
    print(f"Aligned {len(df)} trading days: {df.index[0].strftime('%Y-%m-%d')} to {df.index[-1].strftime('%Y-%m-%d')}")
    return df


# ==========================================
# 4. CAP30_TRAIL35% BACKTEST ENGINE
# ==========================================
def run_cap30_trail35(df):
    daily_rf = RISK_FREE_RATE / 252.0
    dates = df.index
    closes = df["Close"].values
    mas = df["DMA_50"].values
    vix_vals = df["VIX"].values

    flat_brok_nav = (BROKERAGE_PER_ORDER_INR / REFERENCE_CAPITAL_INR) * 100.0
    buy_cost_mult = 1.0 + OPTION_SLIPPAGE + OTHER_STATUTORY_PCT
    sell_cost_mult = max(1.0 - OPTION_SLIPPAGE - STT_SELL_PCT - OTHER_STATUTORY_PCT, 0.0)

    tbill_cash = 100.0
    nav = [100.0]

    put_active = False
    put_strike = 0.0
    put_units = 0.0
    put_entry_date = None
    put_entry_price = 0.0
    put_peak_price = 0.0
    put_bars_held = 0
    wait_for_ma_reset = False

    entries = 0
    rolls = 0
    trail_exits = 0
    max_mult = 0.0

    def open_put(S, vix_raw, curr_date):
        nonlocal tbill_cash, put_active, put_strike, put_units
        nonlocal put_entry_date, put_entry_price, put_peak_price, put_bars_held

        sigma = (vix_raw / 100.0) * OTM5_SKEW_MULT
        K = S * (1.0 - PUT_OTM_PCT)
        p_in = bs_put_price(S, K, PUT_DTE / 365.0, RISK_FREE_RATE, sigma)
        if p_in <= 0:
            put_active = False
            return 0.0

        budget = tbill_cash * PUT_BUDGET_PCT
        tbill_cash -= (budget + flat_brok_nav)
        put_units = budget / (p_in * buy_cost_mult)
        put_strike = K
        put_entry_date = curr_date
        put_entry_price = p_in
        put_peak_price = p_in
        put_active = True
        put_bars_held = 0
        return put_units * p_in

    def close_put(p_curr):
        nonlocal tbill_cash, put_active, put_units
        proceeds = put_units * p_curr * sell_cost_mult
        tbill_cash += max(proceeds - flat_brok_nav, 0.0)
        put_active = False
        put_units = 0.0

    for i in range(1, len(df)):
        curr_S = float(closes[i])
        curr_vix = float(vix_vals[i])
        curr_date = dates[i]

        tbill_cash *= (1.0 + daily_rf)

        # Strictly causal signals from t-1 close
        prev_close = closes[i - 1]
        prev_ma = mas[i - 1]
        prev_vix = vix_vals[i - 1]

        recovered_ma = prev_close >= prev_ma
        if recovered_ma:
            wait_for_ma_reset = False

        trigger_entry = (
            (not wait_for_ma_reset)
            and (prev_close < prev_ma * (1.0 - ENTRY_BUFFER))
            and (prev_vix < VIX_CAP)
        )

        put_mtm = 0.0
        if put_active:
            put_bars_held += 1
            days_elapsed = (curr_date - put_entry_date).days
            rem_dte = max(PUT_DTE - days_elapsed, 0)
            sigma = (curr_vix / 100.0) * OTM5_SKEW_MULT
            p_curr = bs_put_price(curr_S, put_strike, rem_dte / 365.0, RISK_FREE_RATE, sigma)

            put_peak_price = max(put_peak_price, p_curr)
            peak_mult = (put_peak_price / put_entry_price) if put_entry_price > 0 else 0.0
            max_mult = max(max_mult, peak_mult)

            hit_trail_stop = (
                (peak_mult >= TRAIL_ACTIVATE_MULT)
                and (p_curr <= put_peak_price * (1.0 - TRAIL_DROP))
            )

            if recovered_ma:
                close_put(p_curr)
            elif hit_trail_stop:
                close_put(p_curr)
                wait_for_ma_reset = True
                trail_exits += 1
            elif put_bars_held >= PUT_ROLL_BARS or rem_dte == 0:
                close_put(p_curr)
                if prev_vix < VIX_CAP:
                    put_mtm = open_put(curr_S, curr_vix, curr_date)
                    rolls += 1
            else:
                put_mtm = put_units * p_curr
        else:
            if trigger_entry:
                put_mtm = open_put(curr_S, curr_vix, curr_date)
                entries += 1

        nav.append(tbill_cash + put_mtm)

    stats = {
        "entries": entries,
        "rolls": rolls,
        "trail_exits": trail_exits,
        "peak_mult": round(max_mult, 2),
    }
    return pd.Series(nav, index=dates), stats


def build_quarterly_blend(equity_curve, hedge_curve, eq_wt=BLEND_EQUITY_WT):
    """Quarterly-rebalanced blend of Nifty 50 + Cap30_Trail35%."""
    ret_eq = equity_curve.pct_change().fillna(0.0).values
    ret_hg = hedge_curve.pct_change().fillna(0.0).values
    dates = equity_curve.index

    eq_val = 100.0 * eq_wt
    hg_val = 100.0 * (1.0 - eq_wt)
    nav = [100.0]

    for i in range(1, len(dates)):
        eq_val *= (1.0 + ret_eq[i])
        hg_val *= (1.0 + ret_hg[i])
        total = eq_val + hg_val

        # Rebalance at the start of each new calendar quarter
        if dates[i].quarter != dates[i - 1].quarter:
            eq_val = total * eq_wt
            hg_val = total * (1.0 - eq_wt)

        nav.append(total)

    return pd.Series(nav, index=dates)


# ==========================================
# 5. REPORTING & PLOTTING
# ==========================================
def summarize_curves(res, rf_rate=RISK_FREE_RATE):
    years = (res.index[-1] - res.index[0]).days / 365.25
    daily_rf = rf_rate / 252.0
    rows = []

    for col in res.columns:
        eq = res[col]
        daily_ret = eq.pct_change().dropna()
        cagr = ((eq.iloc[-1] / eq.iloc[0]) ** (1.0 / years) - 1.0) * 100
        ann_vol = daily_ret.std() * np.sqrt(252) * 100
        max_dd = ((eq - eq.cummax()) / eq.cummax()).min() * 100
        sharpe = ((daily_ret.mean() - daily_rf) / daily_ret.std()) * np.sqrt(252) if daily_ret.std() > 0 else 0.0

        rows.append({
            "Strategy": col,
            "Total Ret (%)": round(((eq.iloc[-1] / eq.iloc[0]) - 1.0) * 100, 2),
            "CAGR (%)": round(cagr, 2),
            "Ann. Vol (%)": round(ann_vol, 2),
            "Max DD (%)": round(max_dd, 2),
            "Sharpe (Rf)": round(sharpe, 2),
        })
    return pd.DataFrame(rows).set_index("Strategy")


def summarize_ex_year(res, exclude_year=2020, rf_rate=RISK_FREE_RATE):
    daily_rf = rf_rate / 252.0
    rows = []

    for col in res.columns:
        daily_ret = res[col].pct_change().dropna()
        ex_ret = daily_ret[daily_ret.index.year != exclude_year]

        ex_eq = (1.0 + ex_ret).cumprod() * 100.0
        years = len(ex_ret) / 252.0

        total_ret = (ex_eq.iloc[-1] / 100.0 - 1.0) * 100.0
        cagr = ((ex_eq.iloc[-1] / 100.0) ** (1.0 / years) - 1.0) * 100.0
        ann_vol = ex_ret.std() * np.sqrt(252) * 100.0
        max_dd = ((ex_eq - ex_eq.cummax()) / ex_eq.cummax()).min() * 100.0
        sharpe = ((ex_ret.mean() - daily_rf) / ex_ret.std()) * np.sqrt(252) if ex_ret.std() > 0 else 0.0

        rows.append({
            "Strategy": col,
            "Ex-2020 Total Ret (%)": round(total_ret, 2),
            "Ex-2020 CAGR (%)": round(cagr, 2),
            "Ex-2020 Vol (%)": round(ann_vol, 2),
            "Ex-2020 Max DD (%)": round(max_dd, 2),
            "Ex-2020 Sharpe (Rf)": round(sharpe, 2),
        })

    return pd.DataFrame(rows).set_index("Strategy")


def yearly_table(res):
    rows = []
    for year, grp in res.groupby(res.index.year):
        row = {"Year": year}
        for col in res.columns:
            row[col] = round(((grp[col].iloc[-1] / grp[col].iloc[0]) - 1.0) * 100, 2)
        rows.append(row)
    return pd.DataFrame(rows).set_index("Year")


def plot_results(res, save_path="nifty_cap30_trail35_backtest.png"):
    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(13, 8.5), sharex=True, gridspec_kw={"height_ratios": [2, 1]}
    )

    styles = {
        "Unhedged_Nifty":       ("#7f7f7f", "--", 1.4),
        "T_Bills_Only":         ("#bcbd22", ":",  1.5),
        "Cap30_Trail35%":       ("#ff7f0e", "-",  1.8),
        "Blend_60_40_QtrRebal": ("#1f77b4", "-",  2.1),
    }

    for col in res.columns:
        color, ls, lw = styles.get(col, ("black", "-", 1.5))
        ax1.plot(res.index, res[col], label=col, color=color, linestyle=ls, linewidth=lw)
        dd = ((res[col] - res[col].cummax()) / res[col].cummax()) * 100
        ax2.plot(dd.index, dd, label=col, color=color, linestyle=ls, linewidth=1.2)

    ax1.set_yscale("log")
    ax1.set_title("Nifty 50 Tail-Risk Engine (Cap30_Trail35%) & 60/40 Blend — 3.0% Slippage + STT", fontsize=12, fontweight="bold")
    ax1.set_ylabel("Portfolio Value (Log, Base = 100)")
    ax1.legend(loc="upper left")
    ax1.grid(True, alpha=0.3, which="both")

    ax2.set_ylabel("Drawdown (%)")
    ax2.set_xlabel("Date")
    ax2.legend(loc="lower left", ncol=2, fontsize=9)
    ax2.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig(save_path, dpi=150)
    print(f"\nChart saved to: {save_path}")
    plt.show()


if __name__ == "__main__":
    df = load_data()

    unhedged = (df["Close"] / df["Close"].iloc[0]) * 100.0
    daily_rf = RISK_FREE_RATE / 252.0
    tbills = pd.Series(100.0 * np.cumprod(np.r_[1.0, np.full(len(df) - 1, 1.0 + daily_rf)]), index=df.index)

    cap30_trail35, st = run_cap30_trail35(df)
    blend_60_40 = build_quarterly_blend(unhedged, cap30_trail35, eq_wt=BLEND_EQUITY_WT)

    res_df = pd.DataFrame({
        "Unhedged_Nifty": unhedged,
        "T_Bills_Only": tbills,
        "Cap30_Trail35%": cap30_trail35,
        "Blend_60_40_QtrRebal": blend_60_40,
    })

    print(f"\n=== EXECUTION STATS ({OPTION_SLIPPAGE*100:.1f}% SLIPPAGE + {STT_SELL_PCT*100:.2f}% SELL STT) ===")
    print(
        f"Cap30_Trail35% -> Entries: {st['entries']}, Rolls: {st['rolls']}, "
        f"Trail Exits: {st['trail_exits']}, Peak Put Mult: {st['peak_mult']}x"
    )

    print(f"\n=== FULL PERIOD SUMMARY ({res_df.index[0].strftime('%Y-%m-%d')} to {res_df.index[-1].strftime('%Y-%m-%d')}) ===")
    print(summarize_curves(res_df))

    print("\n=== RECENT REGIME (2016 - PRESENT) ===")
    print(summarize_curves(res_df.loc["2016-01-01":]))

    print("\n=== YEAR-BY-YEAR RETURNS (%) ===")
    print(yearly_table(res_df))

    print("\n=== FULL PERIOD EX-2020 SUMMARY ===")
    print(summarize_ex_year(res_df, exclude_year=2020))

    print("\n=== RECENT REGIME (2016 - PRESENT) EX-2020 SUMMARY ===")
    print(summarize_ex_year(res_df.loc["2016-01-01":], exclude_year=2020))

    plot_results(res_df)