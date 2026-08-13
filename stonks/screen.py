"""Screening engine: factor scores, preset filters, ranking."""
from __future__ import annotations

import numpy as np
import pandas as pd

# Factor definitions: column -> higher_is_better.
# Scores are percentile ranks *within the screened universe*, so they are
# relative measures, not absolute verdicts.
FACTORS = {
    "value": {
        "pe": False, "pb": False, "ev_ebitda": False,
        "ps": False, "dividend_yield": True,
    },
    "quality": {
        "roe": True, "roa": True, "profit_margin": True,
        "operating_margin": True,
    },
    "growth": {
        "revenue_growth": True, "earnings_growth": True,
    },
    "health": {
        "debt_to_equity": False, "current_ratio": True,
    },
    "momentum": {
        "ret_3m": True, "ret_6m": True, "ret_1y": True,
        "pct_from_52w_high": True,
    },
}

WEIGHTS = {"value": 0.25, "quality": 0.25, "growth": 0.2, "momentum": 0.2, "health": 0.1}

PRESETS: dict[str, dict] = {
    "quality-value": {
        "desc": "Profitable, low-debt companies at undemanding valuations",
        "filters": {"roe": (15, None), "pe": (0, 30), "debt_to_equity": (None, 75),
                    "market_cap_cr": (2000, None)},
        "weights": {"value": 0.35, "quality": 0.35, "growth": 0.15, "health": 0.15,
                    "momentum": 0.0},
    },
    "growth": {
        "desc": "Revenue and earnings compounding, momentum confirming",
        "filters": {"revenue_growth": (15, None), "earnings_growth": (15, None),
                    "roe": (12, None), "market_cap_cr": (1000, None)},
        "weights": {"growth": 0.4, "quality": 0.25, "momentum": 0.25, "value": 0.05,
                    "health": 0.05},
    },
    "momentum": {
        "desc": "Trending above 50/200 DMA with strong 6-12m returns, not yet overbought",
        "filters": {"ret_6m": (10, None), "rsi14": (40, 75), "above_sma200": True,
                    "turnover_20d_cr": (2, None)},
        "weights": {"momentum": 0.6, "growth": 0.2, "quality": 0.15, "value": 0.05,
                    "health": 0.0},
    },
    "dividend": {
        "desc": "Sustainable payers: yield with profitability and manageable debt",
        "filters": {"dividend_yield": (1.5, None), "roe": (12, None),
                    "debt_to_equity": (None, 100), "market_cap_cr": (2000, None)},
        "weights": {"value": 0.4, "quality": 0.3, "health": 0.2, "growth": 0.1,
                    "momentum": 0.0},
    },
    "deep-value": {
        "desc": "Cheap on assets and earnings; expect to find broken stories too",
        "filters": {"pb": (0, 2), "pe": (0, 18), "debt_to_equity": (None, 100)},
        "weights": {"value": 0.5, "quality": 0.2, "health": 0.2, "growth": 0.1,
                    "momentum": 0.0},
    },
    "turnaround": {
        "desc": "Beaten down from highs but base-building with improving momentum",
        "filters": {"pct_from_52w_high": (None, -25), "ret_3m": (0, None),
                    "roe": (5, None), "market_cap_cr": (1000, None)},
        "weights": {"value": 0.35, "momentum": 0.3, "quality": 0.2, "health": 0.15,
                    "growth": 0.0},
    },
    "smallcap-quality": {
        "desc": "Small caps with large-cap-like returns on capital and low leverage",
        "filters": {"market_cap_cr": (500, 20000), "roe": (18, None),
                    "debt_to_equity": (None, 50), "revenue_growth": (10, None),
                    "turnover_20d_cr": (1, None)},
        "weights": {"quality": 0.35, "growth": 0.3, "value": 0.2, "health": 0.15,
                    "momentum": 0.0},
    },
}


def _pctile(series: pd.Series, higher_is_better: bool) -> pd.Series:
    s = pd.to_numeric(series, errors="coerce")
    if higher_is_better is False:
        # Non-positive P/E, P/B etc. are meaningless as "cheap"; exclude them.
        s = s.where(s > 0)
    ranked = s.rank(pct=True, na_option="keep") * 100
    return 100 - ranked if not higher_is_better else ranked


def add_scores(df: pd.DataFrame, weights: dict | None = None) -> pd.DataFrame:
    """Attach value/quality/growth/health/momentum subscores + weighted composite."""
    if df.empty:
        return df
    df = df.copy()
    weights = {**WEIGHTS, **(weights or {})}
    for factor, cols in FACTORS.items():
        parts = [_pctile(df[c], hib) for c, hib in cols.items() if c in df.columns]
        if parts:
            block = pd.concat(parts, axis=1)
            # Require at least half the inputs present to score the factor.
            enough = block.notna().sum(axis=1) >= max(1, len(parts) // 2)
            df[f"{factor}_score"] = block.mean(axis=1, skipna=True).where(enough).round(1)
        else:
            df[f"{factor}_score"] = np.nan

    score_cols = {f: f"{f}_score" for f in FACTORS}
    num, den = 0.0, 0.0
    for factor, col in score_cols.items():
        w = weights.get(factor, 0)
        if not w:
            continue
        vals = df[col]
        num = num + vals.fillna(0) * w * vals.notna()
        den = den + w * vals.notna()
    df["composite"] = (num / den.replace(0, np.nan)).round(1)
    df["factors_scored"] = df[list(score_cols.values())].notna().sum(axis=1)
    return df


def apply_filters(df: pd.DataFrame, filters: dict) -> tuple[pd.DataFrame, list[str]]:
    """filters: {column: (min,max)} or {column: bool}. Returns (filtered, notes)."""
    notes, out = [], df
    for col, cond in filters.items():
        if col not in out.columns:
            notes.append(f"skipped {col} (not available)")
            continue
        before = len(out)
        if isinstance(cond, bool):
            mask = out[col].astype("boolean").fillna(False) == cond
        else:
            lo, hi = cond
            s = pd.to_numeric(out[col], errors="coerce")
            mask = s.notna()
            if lo is not None:
                mask &= s >= lo
            if hi is not None:
                mask &= s <= hi
        out = out[mask]
        notes.append(f"{col}{_fmt_cond(cond)}: {before} -> {len(out)}")
    return out, notes


def _fmt_cond(cond) -> str:
    if isinstance(cond, bool):
        return f" is {cond}"
    lo, hi = cond
    if lo is not None and hi is not None:
        return f" in [{lo}, {hi}]"
    return f" >= {lo}" if lo is not None else f" <= {hi}"


def run_screen(df: pd.DataFrame, preset: str | None = None,
               filters: dict | None = None, weights: dict | None = None,
               top: int = 25, min_factors: int = 3) -> dict:
    """Run a preset and/or custom filters, score, and rank."""
    meta = {"universe_size": len(df), "preset": preset, "notes": []}
    combined = dict(filters or {})
    if preset:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset!r}; have {sorted(PRESETS)}")
        p = PRESETS[preset]
        combined = {**p["filters"], **combined}
        weights = weights or p.get("weights")
        meta["desc"] = p["desc"]

    # Score against the full universe first so percentiles mean "vs the market",
    # then filter, so a stock's value score does not depend on its peers surviving.
    scored = add_scores(df, weights)
    passed, notes = apply_filters(scored, combined)
    meta["notes"] = notes
    meta["filters"] = combined
    meta["weights"] = {**WEIGHTS, **(weights or {})}

    passed = passed[passed["factors_scored"] >= min_factors]
    ranked = passed.sort_values("composite", ascending=False)
    meta["passed"] = len(ranked)
    return {"meta": meta, "results": ranked.head(top), "all_passed": ranked}


# Default terminal view — kept narrow enough to read. Use --scores for the
# factor breakdown, or --columns to pick your own.
DISPLAY_COLS = ["name", "sector", "price", "market_cap_cr", "pe", "pb", "roe",
                "debt_to_equity", "revenue_growth", "ret_1y", "composite"]

SCORE_COLS = ["name", "market_cap_cr", "value_score", "quality_score",
              "growth_score", "momentum_score", "health_score", "composite"]

FULL_COLS = ["name", "sector", "price", "market_cap_cr", "pe", "pb", "roe",
             "debt_to_equity", "revenue_growth", "earnings_growth",
             "dividend_yield", "ret_6m", "ret_1y", "rsi14", "trend",
             "value_score", "quality_score", "growth_score", "momentum_score",
             "health_score", "composite"]
