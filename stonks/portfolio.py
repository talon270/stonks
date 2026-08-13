"""Portfolio review: concentration, sector exposure, valuation and P&L of holdings.

Holdings CSV needs at minimum a `symbol` column. Optional: `quantity`,
`avg_price` (your buy price), or `weight` (percent) if you would rather not
share quantities.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import core, metrics


def load_holdings(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
    aliases = {"stock": "symbol", "ticker": "symbol", "scrip": "symbol",
               "instrument": "symbol", "qty": "quantity", "shares": "quantity",
               "quantity_available": "quantity", "average_price": "avg_price",
               "avg_cost": "avg_price", "buy_price": "avg_price", "cost": "avg_price"}
    df = df.rename(columns={k: v for k, v in aliases.items() if k in df.columns})
    if "symbol" not in df.columns:
        raise ValueError("holdings file needs a 'symbol' column")
    df["symbol"] = df["symbol"].astype(str).str.strip().str.upper().map(core.nse_symbol)
    for c in ("quantity", "avg_price", "weight"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["symbol"]).drop_duplicates("symbol")


def analyse(holdings: pd.DataFrame, frame: pd.DataFrame) -> dict:
    """Join holdings to the metrics frame and compute exposure + risk views."""
    df = holdings.merge(frame.reset_index(), on="symbol", how="left", suffixes=("", "_m"))
    missing = df[df["price"].isna()]["symbol"].tolist()
    df = df[df["price"].notna()].copy()
    if df.empty:
        return {"error": "no holdings could be priced", "unresolved": missing}

    if "quantity" in df.columns and df["quantity"].notna().any():
        df["value"] = df["quantity"] * df["price"]
        if "avg_price" in df.columns and df["avg_price"].notna().any():
            df["invested"] = df["quantity"] * df["avg_price"]
            df["pnl"] = df["value"] - df["invested"]
            df["pnl_pct"] = (df["price"] / df["avg_price"] - 1) * 100
    elif "weight" in df.columns and df["weight"].notna().any():
        df["value"] = df["weight"]
    else:
        df["value"] = 1.0  # equal weight fallback

    total = df["value"].sum()
    df["weight_pct"] = (df["value"] / total * 100).round(2)
    df = df.sort_values("weight_pct", ascending=False)

    w = df["weight_pct"] / 100
    hhi = float((w ** 2).sum())
    out = {
        "holdings": df,
        "unresolved": missing,
        "n_holdings": len(df),
        "total_value": round(float(total), 2) if "quantity" in df.columns else None,
        "concentration": {
            "top1_pct": round(float(df["weight_pct"].iloc[0]), 1),
            "top3_pct": round(float(df["weight_pct"].head(3).sum()), 1),
            "top5_pct": round(float(df["weight_pct"].head(5).sum()), 1),
            "hhi": round(hhi, 4),
            "effective_stocks": round(1 / hhi, 1) if hhi else None,
        },
        "sector_exposure": _group(df, "sector"),
        "cap_exposure": _group(df, "cap_tier"),
        "weighted": _weighted_metrics(df, w),
        "flags": _flags(df),
    }
    if "pnl" in df.columns:
        inv = df["invested"].sum()
        out["pnl"] = {
            "invested": round(float(inv), 2),
            "current": round(float(df["value"].sum()), 2),
            "absolute": round(float(df["pnl"].sum()), 2),
            "pct": round(float(df["pnl"].sum() / inv * 100), 2) if inv else None,
            "winners": int((df["pnl"] > 0).sum()),
            "losers": int((df["pnl"] <= 0).sum()),
        }
    return out


def _group(df: pd.DataFrame, col: str) -> pd.DataFrame:
    if col not in df.columns:
        return pd.DataFrame()
    g = (df.assign(**{col: df[col].fillna("Unknown")})
           .groupby(col)["weight_pct"].agg(["sum", "count"])
           .rename(columns={"sum": "weight_pct", "count": "holdings"})
           .sort_values("weight_pct", ascending=False))
    g["weight_pct"] = g["weight_pct"].round(1)
    return g


def _weighted_metrics(df: pd.DataFrame, w: pd.Series) -> dict:
    out = {}
    for col in ("pe", "pb", "roe", "debt_to_equity", "dividend_yield", "beta",
                "revenue_growth", "earnings_growth", "ret_1y", "volatility_ann",
                "composite"):
        if col not in df.columns:
            continue
        s = pd.to_numeric(df[col], errors="coerce")
        if col in ("pe", "pb"):
            s = s.where(s > 0)
        mask = s.notna()
        if not mask.any():
            continue
        out[col] = round(float((s[mask] * w[mask]).sum() / w[mask].sum()), 2)
        out[f"{col}_coverage"] = f"{int(mask.sum())}/{len(df)}"
    return out


def _flags(df: pd.DataFrame) -> list[str]:
    """Plain observations about portfolio structure — not recommendations."""
    flags = []
    top = df.iloc[0]
    if df["weight_pct"].iloc[0] > 25:
        flags.append(f"{top['symbol']} is {top['weight_pct']:.0f}% of the book — "
                     "single-stock risk dominates portfolio outcomes")
    if len(df) > 2 and df["weight_pct"].head(3).sum() > 60:
        flags.append(f"top 3 holdings are {df['weight_pct'].head(3).sum():.0f}% of value")
    sec = _group(df, "sector")
    if not sec.empty and sec["weight_pct"].iloc[0] > 40:
        flags.append(f"{sec.index[0]} sector is {sec['weight_pct'].iloc[0]:.0f}% "
                     "of the portfolio")
    if len(df) > 30:
        flags.append(f"{len(df)} holdings — hard to track; returns will track an index")
    hi_de = df[pd.to_numeric(df.get("debt_to_equity"), errors="coerce") > 150]
    if len(hi_de):
        flags.append("high leverage (D/E > 150): " + ", ".join(hi_de["symbol"].head(6)))
    exp = df[pd.to_numeric(df.get("pe"), errors="coerce") > 80]
    if len(exp):
        flags.append("P/E above 80: " + ", ".join(exp["symbol"].head(6)))
    losers = pd.to_numeric(df.get("pct_from_52w_high"), errors="coerce") < -35
    if losers.any():
        flags.append("more than 35% below 52w high: " +
                     ", ".join(df[losers]["symbol"].head(6)))
    if "pnl_pct" in df.columns:
        big = df[df["pnl_pct"] < -25]
        if len(big):
            flags.append("down >25% from your cost: " + ", ".join(big["symbol"].head(6)))
    return flags
