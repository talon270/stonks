"""Candidate generation for long-term compounding.

The output is a ranked shortlist *with its reasoning exposed* — every stock
carries the reasons it surfaced, the concerns against it, and a confidence
level reflecting how much of the underlying data was actually available.
A rank here means "worth researching", not "buy".
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# Long-term compounding profile. Momentum is deliberately near-zero: over a
# 2-5 year horizon, entry trend matters far less than the business itself.
COMPOUNDER_WEIGHTS = {
    "durability": 0.34,   # multi-year consistency — the core of the thesis
    "quality": 0.24,      # current returns on capital
    "valuation": 0.20,    # don't overpay
    "growth": 0.14,       # is the business getting bigger
    "health": 0.08,       # balance sheet
}

# Hard gates. A stock failing any of these is excluded rather than
# down-weighted: no valuation makes a structurally bad business a compounder.
GATES = {
    "min_market_cap_cr": 20000,
    "min_roe_avg": 12.0,          # average ROE across available years
    "min_profitable_years": 3,     # must have a profit record
    "max_debt_to_equity": 150.0,
    "min_turnover_cr": 3.0,        # daily traded value — must be exitable
    "max_pe": 90.0,                # above this, growth assumptions get heroic
}


def _pct_rank(s: pd.Series, higher_better: bool = True,
              positive_only: bool = False) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce")
    if positive_only:
        s = s.where(s > 0)
    r = s.rank(pct=True) * 100
    return r if higher_better else 100 - r


def durability_score(df: pd.DataFrame) -> pd.Series:
    """How reliably has this business earned its returns over multiple years?"""
    parts, weights = [], []

    def add(series, w):
        parts.append(series)
        weights.append(w)

    if "roe_avg" in df:
        add(_pct_rank(df["roe_avg"]), 0.25)
    if "roe_min" in df:  # the worst year matters more than the average
        add(_pct_rank(df["roe_min"]), 0.20)
    if "roe_std" in df:  # volatility of returns is a negative
        add(_pct_rank(df["roe_std"], higher_better=False), 0.10)
    if "years_roe_above_15" in df and "roe_year_count" in df:
        frac = (pd.to_numeric(df["years_roe_above_15"], errors="coerce") /
                pd.to_numeric(df["roe_year_count"], errors="coerce").replace(0, np.nan))
        add(frac * 100, 0.15)
    if "profitable_years" in df and "net_income_year_count" in df:
        frac = (pd.to_numeric(df["profitable_years"], errors="coerce") /
                pd.to_numeric(df["net_income_year_count"], errors="coerce").replace(0, np.nan))
        add(frac * 100, 0.10)
    if "cash_conversion" in df:  # profits backed by actual cash
        cc = pd.to_numeric(df["cash_conversion"], errors="coerce").clip(0, 2)
        add((cc / 2 * 100), 0.10)
    if "op_margin_trend" in df:  # widening or narrowing moat, roughly
        add(_pct_rank(df["op_margin_trend"]), 0.10)

    if not parts:
        return pd.Series(np.nan, index=df.index)
    block = pd.concat(parts, axis=1)
    w = np.array(weights)
    mask = block.notna()
    num = (block.fillna(0) * w).sum(axis=1)
    den = (mask * w).sum(axis=1)
    # need at least half the weight present for a meaningful durability read
    return (num / den.replace(0, np.nan)).where(den >= w.sum() * 0.5).round(1)


def build(df: pd.DataFrame, gates: dict | None = None,
          weights: dict | None = None) -> dict:
    """Apply gates, score, rank, and attach per-stock reasoning."""
    g = {**GATES, **(gates or {})}
    w = {**COMPOUNDER_WEIGHTS, **(weights or {})}
    universe_n = len(df)
    df = df.copy()

    # ---- gates ----------------------------------------------------------
    steps = []

    def gate(mask, label):
        nonlocal df
        before = len(df)
        df = df[mask.reindex(df.index).fillna(False)]
        steps.append({"rule": label, "before": before, "after": len(df),
                      "dropped": before - len(df)})

    num = lambda c: pd.to_numeric(df.get(c), errors="coerce")
    gate(num("market_cap_cr") >= g["min_market_cap_cr"],
         f"market cap ≥ ₹{g['min_market_cap_cr']:,}cr")
    gate(num("roe_avg") >= g["min_roe_avg"],
         f"average ROE ≥ {g['min_roe_avg']}% over available years")
    gate(num("profitable_years") >= g["min_profitable_years"],
         f"profitable in ≥ {g['min_profitable_years']} years")
    gate(num("debt_to_equity").fillna(0) <= g["max_debt_to_equity"],
         f"debt/equity ≤ {g['max_debt_to_equity']}")
    gate(num("turnover_20d_cr") >= g["min_turnover_cr"],
         f"daily turnover ≥ ₹{g['min_turnover_cr']}cr (liquidity)")
    pe = num("pe")
    gate((pe > 0) & (pe <= g["max_pe"]), f"P/E between 0 and {g['max_pe']}")

    if df.empty:
        return {"results": df, "steps": steps, "universe_n": universe_n, "weights": w}

    # ---- scores (ranked within the gated peer set) ----------------------
    df["durability_score"] = durability_score(df)
    df["quality_score"] = pd.concat([
        _pct_rank(df.get("roe", pd.Series(dtype=float))),
        _pct_rank(df.get("roa_avg", pd.Series(dtype=float))),
        _pct_rank(df.get("op_margin_avg", pd.Series(dtype=float))),
        _pct_rank(df.get("profit_margin", pd.Series(dtype=float))),
    ], axis=1).mean(axis=1, skipna=True).round(1)
    df["valuation_score"] = pd.concat([
        _pct_rank(df.get("pe", pd.Series(dtype=float)), False, positive_only=True),
        _pct_rank(df.get("pb", pd.Series(dtype=float)), False, positive_only=True),
        _pct_rank(df.get("ev_ebitda", pd.Series(dtype=float)), False, positive_only=True),
    ], axis=1).mean(axis=1, skipna=True).round(1)
    df["growth_score"] = pd.concat([
        _pct_rank(df.get("revenue_cagr_3y", pd.Series(dtype=float))),
        _pct_rank(df.get("revenue_cagr_5y", pd.Series(dtype=float))),
        _pct_rank(df.get("profit_cagr_3y", pd.Series(dtype=float))),
        _pct_rank(df.get("profit_cagr_5y", pd.Series(dtype=float))),
    ], axis=1).mean(axis=1, skipna=True).round(1)
    df["health_score"] = pd.concat([
        _pct_rank(df.get("debt_to_equity", pd.Series(dtype=float)), False),
        _pct_rank(df.get("de_trend", pd.Series(dtype=float)), False),
        _pct_rank(df.get("current_ratio", pd.Series(dtype=float))),
    ], axis=1).mean(axis=1, skipna=True).round(1)

    score_cols = [f"{k}_score" for k in w]
    block = df[score_cols]
    wv = np.array([w[k] for k in w])
    mask = block.notna()
    df["score"] = ((block.fillna(0) * wv).sum(axis=1) /
                   (mask * wv).sum(axis=1).replace(0, np.nan)).round(1)

    # Confidence reflects how much data backed the score, so a thin-data name
    # cannot quietly outrank a fully-measured one.
    df["data_completeness"] = (mask.sum(axis=1) / len(score_cols) * 100).round(0)
    years = pd.to_numeric(df.get("roe_year_count"), errors="coerce")
    # A recent listing has less public scrutiny and no full market cycle on
    # record, so it cannot earn top confidence however complete its numbers look.
    listed = pd.to_numeric(df.get("history_days"), errors="coerce")
    seasoned = (years >= 4) & (listed >= 480)
    df["confidence"] = np.where(
        (df["data_completeness"] >= 100) & df["durability_score"].notna() & seasoned,
        "high",
        np.where((df["data_completeness"] >= 80) & (years >= 3), "medium", "low"))

    df["reasons"] = [_reasons(r) for _, r in df.iterrows()]
    df["concerns"] = [_concerns(r) for _, r in df.iterrows()]
    df = df.sort_values("score", ascending=False)
    return {"results": df, "steps": steps, "universe_n": universe_n, "weights": w,
            "gates": g}


# --------------------------------------------------------------------------
# rationale
# --------------------------------------------------------------------------
def _v(row, key):
    v = row.get(key)
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else v


def _reasons(row) -> list[str]:
    out = []
    roe_avg, roe_min = _v(row, "roe_avg"), _v(row, "roe_min")
    n_years = _v(row, "roe_year_count")
    if roe_avg and roe_min and n_years and roe_min > 15:
        out.append(f"ROE never fell below {roe_min:.0f}% in {int(n_years)} years "
                   f"(avg {roe_avg:.0f}%)")
    elif roe_avg and roe_avg > 18:
        out.append(f"average ROE {roe_avg:.0f}% over {int(n_years or 0)} years")
    if (std := _v(row, "roe_std")) is not None and std < 4 and roe_avg and roe_avg > 15:
        out.append(f"very stable returns (ROE std {std:.1f})")
    rc5, pc5 = _v(row, "revenue_cagr_5y"), _v(row, "profit_cagr_5y")
    if rc5 and rc5 > 12:
        out.append(f"revenue compounding {rc5:.0f}%/yr over 5 years")
    if pc5 and pc5 > 15:
        out.append(f"profit compounding {pc5:.0f}%/yr over 5 years")
    if (cc := _v(row, "cash_conversion")) and cc >= 0.9:
        out.append(f"profits backed by cash (conversion {cc:.2f}x)")
    if (mt := _v(row, "op_margin_trend")) and mt > 1.5:
        out.append(f"operating margin expanding (+{mt:.1f}pts vs history)")
    de = _v(row, "debt_to_equity")
    if de is not None and de < 25:
        out.append(f"minimal leverage (D/E {de:.0f})")
    if (dt := _v(row, "de_trend")) is not None and dt < -10:
        out.append(f"deleveraging ({dt:.0f}pts of debt/equity removed)")
    pe, pcagr = _v(row, "pe"), _v(row, "profit_cagr_3y")
    if pe and pcagr and pcagr > 0 and pe < pcagr:
        out.append(f"P/E {pe:.0f} below 3y profit growth {pcagr:.0f}%")
    elif pe and pe < 20:
        out.append(f"undemanding valuation (P/E {pe:.0f})")
    if (dy := _v(row, "dividend_yield")) and dy > 2:
        out.append(f"dividend yield {dy:.1f}%")
    return out[:5]


def _concerns(row) -> list[str]:
    """Written as plainly as the positives — the reason to not buy."""
    out = []
    roes = row.get("roe_series")
    if isinstance(roes, list) and len(roes) >= 3 and roes[-1] < roes[0] * 0.7:
        out.append(f"ROE declining: {roes[0]:.0f}% → {roes[-1]:.0f}% "
                   "(business may be deteriorating)")
    if (mt := _v(row, "op_margin_trend")) is not None and mt < -2:
        out.append(f"operating margin compressing ({mt:.1f}pts vs history)")
    rc5 = _v(row, "revenue_cagr_5y")
    if rc5 is not None and rc5 < 5:
        out.append(f"revenue barely growing ({rc5:.0f}%/yr over 5 years)")
    pc5 = _v(row, "profit_cagr_5y")
    if pc5 is not None and pc5 < 0:
        out.append(f"profits shrinking ({pc5:.0f}%/yr over 5 years)")
    pe, pb = _v(row, "pe"), _v(row, "pb")
    if pe and pe > 45:
        out.append(f"expensive at {pe:.0f}x earnings — priced for execution")
    if pb and pb > 12:
        out.append(f"{pb:.0f}x book value leaves no margin of safety")
    de = _v(row, "debt_to_equity")
    if de is not None and de > 80:
        out.append(f"meaningful leverage (D/E {de:.0f})")
    if (dt := _v(row, "de_trend")) is not None and dt > 20:
        out.append(f"debt rising ({dt:+.0f}pts of debt/equity added)")
    if (cc := _v(row, "cash_conversion")) is not None and cc < 0.6:
        out.append(f"weak cash conversion ({cc:.2f}x) — profits not turning into cash")
    if (std := _v(row, "roe_std")) is not None and std > 12:
        out.append(f"erratic returns (ROE swings by {std:.0f}pts) — likely cyclical")
    if (ny := _v(row, "roe_year_count")) is not None and ny < 4:
        out.append(f"only {int(ny)} years of data — limited track record")
    if (hd := _v(row, "history_days")) is not None and hd < 480:
        out.append(f"listed roughly {hd / 250:.1f} years ago — no full market "
                   "cycle on record")
    if (d52 := _v(row, "pct_from_52w_high")) is not None and d52 < -30:
        out.append(f"{abs(d52):.0f}% below 52w high — market sees something")
    if (rsi := _v(row, "rsi14")) is not None and rsi > 72:
        out.append(f"technically overbought (RSI {rsi:.0f}) — entry timing is poor")
    return out[:5]


SUGGEST_COLS = ["name", "sector", "price", "market_cap_cr", "pe", "roe_avg", "roe_min",
                "revenue_cagr_5y", "profit_cagr_5y", "debt_to_equity",
                "durability_score", "valuation_score", "score", "confidence"]
