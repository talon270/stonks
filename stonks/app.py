"""Shared pipeline: universe -> metrics -> durability -> ranked candidates."""
from __future__ import annotations

import pandas as pd

from . import core, history, metrics, suggest


def build_dataset(universe: str = "nifty500", min_cap_cr: float = 20000,
                  max_age_h: float = 24, progress=None) -> pd.DataFrame:
    """Metrics frame joined with multi-year durability data for the cap-eligible set."""
    uni = core.get_universe(universe)
    tickers = uni["ticker"].tolist()
    infos = core.fetch_info(tickers, max_age_h=max_age_h, progress=progress)
    prices = core.fetch_prices(tickers, max_age_h=max_age_h, progress=progress)
    df = metrics.build_frame(infos, prices)
    if df.empty:
        return df

    # Financial history is the expensive call, so only pull it for names that
    # can clear the size gate anyway.
    eligible = df[pd.to_numeric(df["market_cap_cr"], errors="coerce") >= min_cap_cr]
    recs = history.fetch_financials(eligible["ticker"].tolist(), progress=progress)
    hf = history.to_frame(recs)
    return df.join(hf, how="left", rsuffix="_hist")


def sector_concentration(df: pd.DataFrame, top_n: int = 20) -> list[dict]:
    """Flag when a shortlist is really a bet on one or two sectors."""
    head = df.head(top_n)
    if head.empty or "sector" not in head.columns:
        return []
    counts = head["sector"].fillna("Unknown").value_counts()
    out = []
    for sector, n in counts.items():
        if n >= max(3, top_n * 0.2):
            out.append({"sector": sector, "count": int(n),
                        "pct": round(n / len(head) * 100)})
    return out


def run(universe: str = "nifty500", top: int = 25, gates: dict | None = None,
        weights: dict | None = None, max_age_h: float = 24, progress=None) -> dict:
    g = {**suggest.GATES, **(gates or {})}
    df = build_dataset(universe, g["min_market_cap_cr"], max_age_h, progress)
    if df.empty:
        return {"error": "no data — run `stonks sync` first"}
    res = suggest.build(df, gates=g, weights=weights)
    res["universe"] = universe
    res["top"] = res["results"].head(top)
    res["concentration"] = sector_concentration(res["results"], top)
    res["as_of"] = (res["results"]["date"].mode().iloc[0]
                    if "date" in res["results"] and not res["results"].empty else None)
    return res
