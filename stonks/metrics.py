"""Metric computation: technical indicators from OHLCV, fundamentals from Yahoo info.

Nothing here touches the network. Everything is derived from what core.py cached.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252


# --------------------------------------------------------------------------
# technical indicators
# --------------------------------------------------------------------------
def rsi(close: pd.Series, window: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    # Wilder's smoothing
    avg_gain = gain.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100 * (avg_gain > 0))


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    line = close.ewm(span=fast, adjust=False).mean() - close.ewm(span=slow, adjust=False).mean()
    sig = line.ewm(span=signal, adjust=False).mean()
    return line, sig, line - sig


def atr(df: pd.DataFrame, window: int = 14) -> pd.Series:
    prev = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(),
                    (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()


def _ret(close: pd.Series, days: int):
    if len(close) <= days:
        return None
    past = close.iloc[-days - 1]
    return None if not past else round((close.iloc[-1] / past - 1) * 100, 2)


def _drawdown(close: pd.Series) -> float | None:
    if close.empty:
        return None
    peak = close.cummax()
    return round(((close / peak - 1) * 100).min(), 2)


def technicals(df: pd.DataFrame) -> dict:
    """Full technical snapshot for one stock's OHLCV history."""
    if df is None or len(df) < 30:
        return {}
    df = df.dropna(subset=["Close"])
    close, vol = df["Close"], df["Volume"]
    last = float(close.iloc[-1])

    sma = {n: float(close.rolling(n).mean().iloc[-1]) if len(close) >= n else None
           for n in (20, 50, 100, 200)}
    r = rsi(close)
    macd_line, macd_sig, macd_hist = macd(close)
    a = atr(df)
    win52 = close.tail(TRADING_DAYS)
    hi52, lo52 = float(win52.max()), float(win52.min())
    daily = close.pct_change().dropna()
    vol20 = float(vol.tail(20).mean()) if len(vol) >= 20 else None
    vol60 = float(vol.tail(60).mean()) if len(vol) >= 60 else None

    out = {
        "price": round(last, 2),
        "date": str(df.index[-1].date()),
        "history_days": len(close),
        "sma20": _r(sma[20]), "sma50": _r(sma[50]),
        "sma100": _r(sma[100]), "sma200": _r(sma[200]),
        "rsi14": _r(float(r.iloc[-1]), 1),
        "macd": _r(float(macd_line.iloc[-1]), 2),
        "macd_signal": _r(float(macd_sig.iloc[-1]), 2),
        "macd_hist": _r(float(macd_hist.iloc[-1]), 2),
        "atr14": _r(float(a.iloc[-1])),
        "atr_pct": _r(float(a.iloc[-1]) / last * 100, 2),
        "high_52w": round(hi52, 2), "low_52w": round(lo52, 2),
        "pct_from_52w_high": round((last / hi52 - 1) * 100, 2) if hi52 else None,
        "pct_above_52w_low": round((last / lo52 - 1) * 100, 2) if lo52 else None,
        "ret_1w": _ret(close, 5), "ret_1m": _ret(close, 21),
        "ret_3m": _ret(close, 63), "ret_6m": _ret(close, 126),
        "ret_1y": _ret(close, TRADING_DAYS),
        "volatility_ann": _r(float(daily.std() * np.sqrt(TRADING_DAYS) * 100), 1),
        "max_drawdown_2y": _drawdown(close),
        "avg_volume_20d": int(vol20) if vol20 else None,
        "volume_surge": _r(vol20 / vol60, 2) if vol20 and vol60 else None,
        "turnover_20d_cr": _r(vol20 * last / 1e7, 1) if vol20 else None,
    }
    out["above_sma50"] = bool(sma[50] and last > sma[50])
    out["above_sma200"] = bool(sma[200] and last > sma[200])
    out["golden_cross"] = bool(sma[50] and sma[200] and sma[50] > sma[200])
    out["trend"] = _trend(last, sma)
    out["rsi_zone"] = ("overbought" if out["rsi14"] and out["rsi14"] > 70 else
                       "oversold" if out["rsi14"] and out["rsi14"] < 30 else "neutral")
    out["macd_state"] = "bullish" if out["macd_hist"] and out["macd_hist"] > 0 else "bearish"
    return out


def _trend(last: float, sma: dict) -> str:
    s50, s200 = sma.get(50), sma.get(200)
    if not (s50 and s200):
        return "insufficient data"
    if last > s50 > s200:
        return "strong uptrend"
    if last > s200 and last > s50:
        return "uptrend"
    if last < s50 < s200:
        return "strong downtrend"
    if last < s200:
        return "downtrend"
    return "sideways"


def _r(v, nd=2):
    return None if v is None or (isinstance(v, float) and v != v) else round(float(v), nd)


# --------------------------------------------------------------------------
# fundamentals
# --------------------------------------------------------------------------
def _num(info: dict, *keys):
    for k in keys:
        v = info.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            return float(v)
    return None


def _pct(v, cap: float | None = None):
    """Yahoo returns growth/margin ratios as fractions; render as percent.

    `cap` drops implausible values (restatements, base effects off a near-zero
    quarter) rather than letting them dominate a growth rank.
    """
    if v is None:
        return None
    pct = round(v * 100, 2)
    if cap is not None and abs(pct) > cap:
        return None
    return pct


def fundamentals(info: dict) -> dict:
    """Normalised fundamental snapshot. Money values in ₹ crore."""
    if not info:
        return {}
    cr = 1e7  # 1 crore
    mcap = _num(info, "marketCap")
    equity = _num(info, "bookValue")
    eps = _num(info, "trailingEps")
    price = _num(info, "currentPrice", "regularMarketPrice", "previousClose")
    net_income = _num(info, "netIncomeToCommon")
    debt = _num(info, "totalDebt")
    cash = _num(info, "totalCash")
    ebitda = _num(info, "ebitda")
    ev = _num(info, "enterpriseValue")
    shares = _num(info, "sharesOutstanding")

    roe = _num(info, "returnOnEquity")
    if roe is None and eps and equity:  # Yahoo often omits it for Indian names
        roe = eps / equity
    roa = _num(info, "returnOnAssets")

    out = {
        "name": info.get("longName") or info.get("shortName"),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "price": _r(price),
        "market_cap_cr": _r(mcap / cr, 0) if mcap else None,
        "cap_tier": _cap_tier(mcap / cr if mcap else None),
        # valuation
        "pe": _r(_num(info, "trailingPE")),
        "forward_pe": _r(_num(info, "forwardPE")),
        "pb": _r(_num(info, "priceToBook")),
        "ps": _r(_num(info, "priceToSalesTrailing12Months")),
        "peg": _r(_num(info, "pegRatio", "trailingPegRatio")),
        "ev_ebitda": _r(ev / ebitda) if ev and ebitda else None,
        "dividend_yield": _r(_num(info, "dividendYield")),
        # quality / returns
        "roe": _pct(roe),
        "roa": _pct(roa),
        "profit_margin": _pct(_num(info, "profitMargins")),
        "operating_margin": _pct(_num(info, "operatingMargins")),
        "gross_margin": _pct(_num(info, "grossMargins")),
        # growth (capped at ±500% — beyond that it is almost always a data artifact)
        "revenue_growth": _pct(_num(info, "revenueGrowth"), cap=500),
        "earnings_growth": _pct(_num(info, "earningsGrowth"), cap=500),
        "earnings_growth_q": _pct(_num(info, "earningsQuarterlyGrowth"), cap=500),
        # balance sheet
        "debt_to_equity": _r(_num(info, "debtToEquity")),
        "current_ratio": _r(_num(info, "currentRatio")),
        "quick_ratio": _r(_num(info, "quickRatio")),
        "total_debt_cr": _r(debt / cr, 0) if debt else None,
        "cash_cr": _r(cash / cr, 0) if cash else None,
        "net_debt_cr": _r((debt - cash) / cr, 0) if debt is not None and cash is not None else None,
        "ebitda_cr": _r(ebitda / cr, 0) if ebitda else None,
        "fcf_cr": _r(_num(info, "freeCashflow") / cr, 0) if _num(info, "freeCashflow") else None,
        # per share / misc
        "eps": _r(eps),
        "book_value": _r(equity),
        "beta": _r(_num(info, "beta")),
        "shares_cr": _r(shares / cr, 2) if shares else None,
        "promoter_like_insider": _pct(_num(info, "heldPercentInsiders")),
        "institutional_holding": _pct(_num(info, "heldPercentInstitutions")),
        "analyst_target": _r(_num(info, "targetMeanPrice")),
        "recommendation": info.get("recommendationKey"),
    }
    if out["analyst_target"] and price:
        out["analyst_upside"] = round((out["analyst_target"] / price - 1) * 100, 1)
    # Earnings yield and a crude Graham-style sanity number
    if out["pe"]:
        out["earnings_yield"] = round(100 / out["pe"], 2)
    if net_income and mcap:
        out["net_income_cr"] = round(net_income / cr, 0)
    return out


def _cap_tier(mcap_cr: float | None) -> str | None:
    if not mcap_cr:
        return None
    if mcap_cr >= 100_000:
        return "mega"
    if mcap_cr >= 20_000:
        return "large"
    if mcap_cr >= 5_000:
        return "mid"
    if mcap_cr >= 500:
        return "small"
    return "micro"


def build_frame(infos: dict[str, dict], prices: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Combine cached fundamentals + prices into one row-per-stock DataFrame."""
    rows = []
    for tk in sorted(set(infos) | set(prices)):
        f = fundamentals(infos.get(tk, {}))
        t = technicals(prices.get(tk))
        if not f and not t:
            continue
        row = {"ticker": tk, "symbol": tk.removesuffix(".NS").removesuffix(".BO")}
        row.update(f)
        # price from history is fresher than the info blob
        row.update({k: v for k, v in t.items() if k != "price"})
        if t.get("price"):
            row["price"] = t["price"]
        rows.append(row)
    return pd.DataFrame(rows).set_index("symbol") if rows else pd.DataFrame()
