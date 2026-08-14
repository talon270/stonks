"""Generate the self-contained HTML dashboard from a scan result."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

TEMPLATE = Path(__file__).parent / "templates" / "dashboard.html"
PLAN_TEMPLATE = Path(__file__).parent / "templates" / "plan.html"
PLACEHOLDER = "__STONKS_DATA__"
PLAN_PLACEHOLDER = "__STONKS_PLAN__"


def _clean(v):
    """JSON-safe scalar: NaN/NaT -> None, numpy types -> python."""
    if v is None:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if np.isnan(f) else round(f, 2)
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if pd.isna(v):
        return None
    return str(v)


FIELDS = {
    "n": "name", "sec": "sector", "ind": "industry", "p": "price",
    "mc": "market_cap_cr", "pe": "pe", "pb": "pb", "evEbitda": "ev_ebitda",
    "roe": "roe", "roeAvg": "roe_avg", "roeMin": "roe_min", "roeStd": "roe_std",
    "roeYrs": "years_roe_above_15", "roeN": "roe_year_count",
    "rc3": "revenue_cagr_3y", "rc5": "revenue_cagr_5y",
    "pc3": "profit_cagr_3y", "pc5": "profit_cagr_5y",
    "de": "debt_to_equity", "deTrend": "de_trend", "cr": "current_ratio",
    "om": "op_margin_avg", "omTrend": "op_margin_trend", "cc": "cash_conversion",
    "pm": "profit_margin", "roa": "roa_avg", "dy": "dividend_yield",
    "ret1y": "ret_1y", "ret3y": "ret_3m", "d52": "pct_from_52w_high",
    "rsi": "rsi14", "trend": "trend", "turnover": "turnover_20d_cr",
    "listed": "history_days", "conf": "confidence", "score": "score",
    "target": "analyst_target", "upside": "analyst_upside",
}
SCORES = {"dur": "durability_score", "qual": "quality_score",
          "val": "valuation_score", "grw": "growth_score", "hlth": "health_score"}


def build_payload(res: dict) -> dict:
    df = res["results"]
    stocks = []
    for sym, row in df.iterrows():
        rec = {"s": sym}
        for short, col in FIELDS.items():
            rec[short] = _clean(row.get(col))
        rec["sc"] = {k: _clean(row.get(col)) for k, col in SCORES.items()}
        rec["why"] = list(row.get("reasons") or [])
        rec["risk"] = list(row.get("concerns") or [])
        series = row.get("roe_series")
        if isinstance(series, list) and series:
            rec["roeSeries"] = [_clean(x) for x in series]
            yrs = row.get("roe_years")
            rec["roeYears"] = list(yrs) if isinstance(yrs, list) else []
        for key, col in (("rev", "revenue"), ("np", "net_income")):
            s = row.get(col)
            if isinstance(s, list) and s:
                rec[key] = [_clean(x) for x in s]
        stocks.append(rec)

    return {
        "generated": datetime.now().strftime("%d %b %Y, %H:%M"),
        "asOf": res.get("as_of"),
        "universe": res.get("universe"),
        "universeN": res.get("universe_n"),
        "steps": res.get("steps", []),
        "weights": res.get("weights", {}),
        "gates": {k: _clean(v) for k, v in (res.get("gates") or {}).items()},
        "concentration": res.get("concentration", []),
        "stocks": stocks,
    }


# The template is a body fragment because the Artifact host supplies the
# doctype and <head>. Opened straight off disk that would render in quirks mode
# with no charset, so ₹ and — arrive as mojibake; standalone mode wraps it.
SHELL = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Compounding Scan — NSE Large Caps</title>
</head>
<body>
{body}
</body>
</html>
"""


def write(res: dict, path: str | Path, standalone: bool = True) -> Path:
    """Render the dashboard. standalone=True produces a complete document for
    opening off disk; standalone=False produces the fragment an Artifact wants."""
    payload = build_payload(res)
    html = TEMPLATE.read_text(encoding="utf-8")
    for marker in (PLACEHOLDER, PLAN_PLACEHOLDER):
        if marker not in html:
            raise ValueError(f"template missing {marker} placeholder")
    # The planner is a separate file only to keep either one readable; splice it
    # before the data so a stray marker in it would still be caught above.
    html = html.replace(PLAN_PLACEHOLDER, PLAN_TEMPLATE.read_text(encoding="utf-8"))
    # </script> inside JSON would close the tag early
    blob = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    body = html.replace(PLACEHOLDER, blob)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(SHELL.format(body=body) if standalone else body, encoding="utf-8")
    return out
