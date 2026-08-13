"""Multi-year financial history: the durability metrics a compounding thesis needs.

A single-snapshot ROE tells you nothing about whether a business *compounds*.
This module pulls 4-5 years of annual statements and derives consistency,
CAGR and trend measures from them.
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import yfinance as yf

from .core import _conn

CR = 1e7  # one crore


def _init() -> None:
    with _conn() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS financials (
            symbol TEXT PRIMARY KEY, data TEXT NOT NULL, ts REAL NOT NULL)""")


def _row(df: pd.DataFrame | None, *names: str) -> pd.Series | None:
    """First matching row from a yfinance statement, oldest-first."""
    if df is None or df.empty:
        return None
    for want in names:
        for idx in df.index:
            if str(idx).strip().lower() == want.lower():
                s = pd.to_numeric(df.loc[idx], errors="coerce").dropna()
                if len(s):
                    return s.iloc[::-1]  # yfinance gives newest-first
    return None


def _series(s: pd.Series | None) -> list[float] | None:
    return None if s is None or s.empty else [round(float(v) / CR, 1) for v in s]


def extract(tk: str) -> dict:
    """Pull annual statements for one ticker and reduce to a compact record."""
    y = yf.Ticker(tk)
    try:
        inc, bal = y.income_stmt, y.balance_sheet
    except Exception:
        return {}
    try:
        cfs = y.cashflow
    except Exception:
        cfs = None
    if (inc is None or inc.empty) and (bal is None or bal.empty):
        return {}

    revenue = _row(inc, "Total Revenue", "Operating Revenue")
    net = _row(inc, "Net Income", "Net Income Common Stockholders")
    op = _row(inc, "Operating Income", "EBIT")
    equity = _row(bal, "Stockholders Equity", "Total Equity Gross Minority Interest")
    debt = _row(bal, "Total Debt")
    assets = _row(bal, "Total Assets")
    fcf = _row(cfs, "Free Cash Flow")
    ocf = _row(cfs, "Operating Cash Flow")

    years = [str(c.date().year) for c in (inc.columns if inc is not None and
                                          not inc.empty else [])][::-1]
    rec: dict = {
        "years": years,
        "revenue": _series(revenue), "net_income": _series(net),
        "operating_income": _series(op), "equity": _series(equity),
        "debt": _series(debt), "free_cash_flow": _series(fcf),
    }

    # --- growth -----------------------------------------------------------
    rec["revenue_cagr_3y"] = _cagr(revenue, 3)
    rec["revenue_cagr_5y"] = _cagr(revenue, 5)
    rec["profit_cagr_3y"] = _cagr(net, 3)
    rec["profit_cagr_5y"] = _cagr(net, 5)

    # --- return on equity, year by year -----------------------------------
    roes, roe_years = [], []
    if net is not None and equity is not None:
        common = net.index.intersection(equity.index).sort_values()  # oldest first
        for idx in common:
            e = float(equity[idx])
            if e > 0:
                roes.append(float(net[idx]) / e * 100)
                roe_years.append(str(idx.year) if hasattr(idx, "year") else str(idx))
    if roes:
        rec["roe_series"] = [round(r, 1) for r in roes]
        rec["roe_years"] = roe_years
        rec["roe_avg"] = round(float(np.mean(roes)), 1)
        rec["roe_min"] = round(float(np.min(roes)), 1)
        rec["roe_std"] = round(float(np.std(roes)), 1)
        rec["years_roe_above_15"] = int(sum(r > 15 for r in roes))
        rec["roe_year_count"] = len(roes)

    # --- consistency ------------------------------------------------------
    if net is not None and len(net):
        rec["profitable_years"] = int((net > 0).sum())
        rec["net_income_year_count"] = int(len(net))
    if fcf is not None and len(fcf):
        rec["fcf_positive_years"] = int((fcf > 0).sum())
        rec["fcf_year_count"] = int(len(fcf))
    if ocf is not None and net is not None:
        common = ocf.index.intersection(net.index)
        pos = [float(ocf[i]) / float(net[i]) for i in common if float(net[i]) > 0]
        if pos:  # cash backing for reported profit — a quality-of-earnings check
            rec["cash_conversion"] = round(float(np.mean(pos)), 2)

    # --- margins and leverage trend ---------------------------------------
    if op is not None and revenue is not None:
        common = op.index.intersection(revenue.index)
        m = [float(op[i]) / float(revenue[i]) * 100 for i in common
             if float(revenue[i]) > 0]
        if m:
            rec["op_margin_series"] = [round(x, 1) for x in m]
            rec["op_margin_avg"] = round(float(np.mean(m)), 1)
            if len(m) >= 3:
                rec["op_margin_trend"] = round(m[-1] - float(np.mean(m[:-1])), 1)
    if debt is not None and equity is not None:
        common = debt.index.intersection(equity.index)
        de = [float(debt[i]) / float(equity[i]) * 100 for i in common
              if float(equity[i]) > 0]
        if de:
            rec["de_series"] = [round(x, 1) for x in de]
            if len(de) >= 3:
                rec["de_trend"] = round(de[-1] - de[0], 1)  # negative = deleveraging
    if assets is not None and net is not None:
        common = assets.index.intersection(net.index)
        roa = [float(net[i]) / float(assets[i]) * 100 for i in common
               if float(assets[i]) > 0]
        if roa:
            rec["roa_avg"] = round(float(np.mean(roa)), 1)
    return rec


def _cagr(s: pd.Series | None, years: int) -> float | None:
    """Compound annual growth over the last `years` periods, if data allows."""
    if s is None or len(s) < 2:
        return None
    n = min(years, len(s) - 1)
    start, end = float(s.iloc[-1 - n]), float(s.iloc[-1])
    if start <= 0 or end <= 0:
        return None  # sign changes make CAGR meaningless
    return round(((end / start) ** (1 / n) - 1) * 100, 1)


def fetch_financials(tickers: list[str], max_age_h: float = 168, workers: int = 8,
                     progress=None) -> dict[str, dict]:
    """Cached annual-financial records. Default TTL is a week (they change quarterly)."""
    _init()
    tickers = list(dict.fromkeys(tickers))
    cutoff = time.time() - max_age_h * 3600
    have: dict[str, dict] = {}
    with _conn() as conn:
        for chunk in (tickers[i:i + 400] for i in range(0, len(tickers), 400)):
            q = (f"SELECT symbol,data FROM financials WHERE ts>? AND symbol IN "
                 f"({','.join('?' * len(chunk))})")
            for sym, blob in conn.execute(q, (cutoff, *chunk)):
                try:
                    have[sym] = json.loads(blob)
                except json.JSONDecodeError:
                    pass
    todo = [t for t in tickers if t not in have]
    if progress:
        progress(f"financials: {len(have)} cached, fetching {len(todo)}")
    if not todo:
        return have

    def one(tk):
        for attempt in range(2):
            try:
                return tk, extract(tk)
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        return tk, {}

    batch, done = [], 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for fut in as_completed([pool.submit(one, t) for t in todo]):
            tk, rec = fut.result()
            done += 1
            if rec:
                have[tk] = rec
                batch.append((tk, rec))
            if len(batch) >= 20:
                _store(batch)
                batch = []
            if progress and done % 40 == 0:
                progress(f"  financials {done}/{len(todo)}")
    if batch:
        _store(batch)
    return have


def _store(rows: list[tuple[str, dict]]) -> None:
    now = time.time()
    with _conn() as conn:
        conn.executemany("INSERT OR REPLACE INTO financials VALUES (?,?,?)",
                         [(s, json.dumps(d, default=str), now) for s, d in rows])


DURABILITY_COLS = [
    "revenue_cagr_3y", "revenue_cagr_5y", "profit_cagr_3y", "profit_cagr_5y",
    "roe_avg", "roe_min", "roe_std", "years_roe_above_15", "roe_year_count",
    "profitable_years", "net_income_year_count", "fcf_positive_years",
    "fcf_year_count", "cash_conversion", "op_margin_avg", "op_margin_trend",
    "de_trend", "roa_avg",
]


def to_frame(records: dict[str, dict]) -> pd.DataFrame:
    """Durability records -> DataFrame indexed by NSE symbol."""
    rows = []
    for tk, rec in records.items():
        if not rec:
            continue
        row = {"symbol": tk.removesuffix(".NS").removesuffix(".BO")}
        row.update({c: rec.get(c) for c in DURABILITY_COLS})
        for k in ("roe_series", "roe_years", "op_margin_series", "revenue",
                  "net_income", "years"):
            row[k] = rec.get(k)
        rows.append(row)
    return pd.DataFrame(rows).set_index("symbol") if rows else pd.DataFrame()
