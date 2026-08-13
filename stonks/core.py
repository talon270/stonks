"""Data layer: disk cache, NSE universe, threaded Yahoo Finance fetching.

All network access funnels through here so the rest of the package can assume
it is working with cached pandas objects.
"""
from __future__ import annotations

import io
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "cache"
CACHE_DIR.mkdir(exist_ok=True)
DB_PATH = CACHE_DIR / "stonks.db"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,application/json,text/html;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# NSE publishes index constituents as plain CSV under nsearchives.
INDEX_URLS = {
    "nifty50": "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv",
    "nifty100": "https://nsearchives.nseindia.com/content/indices/ind_nifty100list.csv",
    "nifty200": "https://nsearchives.nseindia.com/content/indices/ind_nifty200list.csv",
    "nifty500": "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
    "midcap150": "https://nsearchives.nseindia.com/content/indices/ind_niftymidcap150list.csv",
    "smallcap250": "https://nsearchives.nseindia.com/content/indices/ind_niftysmallcap250list.csv",
    "microcap250": "https://nsearchives.nseindia.com/content/indices/ind_niftymicrocap250_list.csv",
    "total": "https://nsearchives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv",
}
DEFAULT_UNIVERSE = "nifty500"


# --------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------
def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=60)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS info (
            symbol TEXT PRIMARY KEY, data TEXT NOT NULL, ts REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS prices (
            symbol TEXT NOT NULL, date TEXT NOT NULL,
            open REAL, high REAL, low REAL, close REAL, volume REAL,
            PRIMARY KEY (symbol, date));
        CREATE TABLE IF NOT EXISTS price_meta (
            symbol TEXT PRIMARY KEY, ts REAL NOT NULL, period TEXT);
        CREATE TABLE IF NOT EXISTS universe (
            name TEXT NOT NULL, symbol TEXT NOT NULL, company TEXT,
            industry TEXT, isin TEXT, ts REAL NOT NULL,
            PRIMARY KEY (name, symbol));
        """
    )
    return conn


def cache_stats() -> dict:
    with _conn() as conn:
        info_n = conn.execute("SELECT COUNT(*) FROM info").fetchone()[0]
        px_n = conn.execute("SELECT COUNT(DISTINCT symbol) FROM prices").fetchone()[0]
        rows = conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
        uni = conn.execute("SELECT name, COUNT(*) FROM universe GROUP BY name").fetchall()
        newest = conn.execute("SELECT MAX(ts) FROM info").fetchone()[0]
    return {
        "db": str(DB_PATH),
        "size_mb": round(DB_PATH.stat().st_size / 1e6, 2) if DB_PATH.exists() else 0,
        "fundamentals_cached": info_n,
        "symbols_with_prices": px_n,
        "price_rows": rows,
        "universes": ", ".join(f"{n}:{c}" for n, c in uni),
        "last_fundamental_fetch": (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(newest)) if newest else None
        ),
    }


def clear_cache(what: str = "all") -> None:
    with _conn() as conn:
        if what in ("all", "info"):
            conn.execute("DELETE FROM info")
        if what in ("all", "prices"):
            conn.execute("DELETE FROM prices")
            conn.execute("DELETE FROM price_meta")
        if what in ("all", "universe"):
            conn.execute("DELETE FROM universe")


# --------------------------------------------------------------------------
# universe
# --------------------------------------------------------------------------
def yahoo_ticker(symbol: str) -> str:
    """NSE symbol -> Yahoo ticker. RELIANCE -> RELIANCE.NS"""
    symbol = symbol.strip().upper()
    return symbol if symbol.endswith((".NS", ".BO")) else f"{symbol}.NS"


def nse_symbol(ticker: str) -> str:
    return ticker.upper().removesuffix(".NS").removesuffix(".BO")


def get_universe(name: str = DEFAULT_UNIVERSE, max_age_days: int = 7,
                 refresh: bool = False) -> pd.DataFrame:
    """Index constituents as a DataFrame: symbol, company, industry, isin, ticker."""
    name = name.lower()
    if name not in INDEX_URLS:
        raise ValueError(f"unknown universe {name!r}; choose from {sorted(INDEX_URLS)}")

    if not refresh:
        with _conn() as conn:
            df = pd.read_sql(
                "SELECT symbol, company, industry, isin, ts FROM universe WHERE name=?",
                conn, params=(name,))
        if len(df) and (time.time() - df["ts"].max()) < max_age_days * 86400:
            df = df.drop(columns=["ts"])
            df["ticker"] = df["symbol"].map(yahoo_ticker)
            return df

    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)
    try:  # NSE hands out a cookie on the homepage; archives are friendlier with it
        session.get("https://www.nseindia.com", timeout=15)
    except requests.RequestException:
        pass
    resp = session.get(INDEX_URLS[name], timeout=30)
    resp.raise_for_status()
    raw = pd.read_csv(io.StringIO(resp.text))
    raw.columns = [c.strip().lower().replace(" ", "_") for c in raw.columns]
    df = pd.DataFrame({
        "symbol": raw["symbol"].str.strip().str.upper(),
        "company": raw.get("company_name", pd.Series(dtype=str)),
        "industry": raw.get("industry", pd.Series(dtype=str)),
        "isin": raw.get("isin_code", pd.Series(dtype=str)),
    }).drop_duplicates("symbol")

    now = time.time()
    with _conn() as conn:
        conn.execute("DELETE FROM universe WHERE name=?", (name,))
        conn.executemany(
            "INSERT OR REPLACE INTO universe VALUES (?,?,?,?,?,?)",
            [(name, r.symbol, r.company, r.industry, r.isin, now)
             for r in df.itertuples()])
    df["ticker"] = df["symbol"].map(yahoo_ticker)
    return df


EQUITY_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"


def get_all_equities(max_age_days: int = 7, refresh: bool = False) -> pd.DataFrame:
    """Every NSE-listed equity (~2400 rows) — used for symbol resolution."""
    if not refresh:
        with _conn() as conn:
            df = pd.read_sql(
                "SELECT symbol, company, isin, ts FROM universe WHERE name='_all'", conn)
        if len(df) and (time.time() - df["ts"].max()) < max_age_days * 86400:
            return df.drop(columns=["ts"])

    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)
    try:
        session.get("https://www.nseindia.com", timeout=15)
    except requests.RequestException:
        pass
    resp = session.get(EQUITY_LIST_URL, timeout=30)
    resp.raise_for_status()
    raw = pd.read_csv(io.StringIO(resp.text))
    raw.columns = [c.strip().lower().replace(" ", "_") for c in raw.columns]
    df = pd.DataFrame({
        "symbol": raw["symbol"].str.strip().str.upper(),
        "company": raw["name_of_company"].str.strip(),
        "isin": raw.get("isin_number", pd.Series(dtype=str)),
    }).drop_duplicates("symbol")
    now = time.time()
    with _conn() as conn:
        conn.execute("DELETE FROM universe WHERE name='_all'")
        conn.executemany(
            "INSERT OR REPLACE INTO universe VALUES ('_all',?,?,'',?,?)",
            [(r.symbol, r.company, r.isin, now) for r in df.itertuples()])
    return df


def suggest_symbols(symbol: str, n: int = 4) -> list[tuple[str, str]]:
    """Closest live NSE symbols/companies for a symbol that no longer resolves.

    Covers renames and demergers (e.g. TATAMOTORS -> TMCV / TMPV).
    """
    import difflib

    try:
        all_eq = get_all_equities()
    except Exception:
        return []
    sym = symbol.upper().strip()
    scored: dict[str, float] = {}
    for row in all_eq.itertuples():
        s = difflib.SequenceMatcher(None, sym, row.symbol).ratio()
        # a dead ticker often survives as a word in the successor's name
        name = (row.company or "").upper()
        if len(sym) >= 4 and sym[:5] in name.replace(" ", ""):
            s = max(s, 0.75)
        if s > 0.55:
            scored[row.symbol] = max(scored.get(row.symbol, 0), s)
    top = sorted(scored.items(), key=lambda kv: -kv[1])[:n]
    lookup = dict(zip(all_eq["symbol"], all_eq["company"]))
    return [(s, lookup.get(s, "")) for s, _ in top]


# --------------------------------------------------------------------------
# fundamentals (Yahoo `info` blob)
# --------------------------------------------------------------------------
def _cached_info(symbols: list[str], max_age_h: float) -> dict[str, dict]:
    cutoff = time.time() - max_age_h * 3600
    out: dict[str, dict] = {}
    with _conn() as conn:
        for chunk in (symbols[i:i + 400] for i in range(0, len(symbols), 400)):
            q = f"SELECT symbol,data FROM info WHERE ts>? AND symbol IN ({','.join('?' * len(chunk))})"
            for sym, blob in conn.execute(q, (cutoff, *chunk)):
                try:
                    out[sym] = json.loads(blob)
                except json.JSONDecodeError:
                    pass
    return out


def _store_info(rows: list[tuple[str, dict]]) -> None:
    now = time.time()
    with _conn() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO info VALUES (?,?,?)",
            [(s, json.dumps(d, default=str), now) for s, d in rows])


def fetch_info(tickers: list[str], max_age_h: float = 24, workers: int = 8,
               progress=None) -> dict[str, dict]:
    """Fundamental snapshot per ticker, cached. Returns {ticker: info dict}."""
    tickers = list(dict.fromkeys(tickers))
    have = _cached_info(tickers, max_age_h)
    todo = [t for t in tickers if t not in have]
    if progress:
        progress(f"fundamentals: {len(have)} cached, fetching {len(todo)}")
    if not todo:
        return have

    def one(tk: str):
        for attempt in range(3):
            try:
                info = yf.Ticker(tk).info or {}
                if info.get("symbol") or info.get("longName") or info.get("shortName"):
                    return tk, info
                return tk, {}
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        return tk, {}

    batch, done = [], 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(one, t): t for t in todo}
        for fut in as_completed(futs):
            tk, info = fut.result()
            done += 1
            if info:
                have[tk] = info
                batch.append((tk, info))
            if len(batch) >= 25:
                _store_info(batch)
                batch = []
            if progress and done % 25 == 0:
                progress(f"  fundamentals {done}/{len(todo)}")
    if batch:
        _store_info(batch)
    return have


# --------------------------------------------------------------------------
# prices
# --------------------------------------------------------------------------
def _fresh_price_symbols(tickers: list[str], max_age_h: float) -> set[str]:
    cutoff = time.time() - max_age_h * 3600
    with _conn() as conn:
        rows = conn.execute("SELECT symbol FROM price_meta WHERE ts>?", (cutoff,)).fetchall()
    return {r[0] for r in rows} & set(tickers)


def _store_prices(frames: dict[str, pd.DataFrame], period: str) -> None:
    now = time.time()
    records, meta = [], []
    for tk, df in frames.items():
        if df is None or df.empty:
            continue
        for ts, row in df.iterrows():
            records.append((tk, str(ts.date()), _f(row.get("Open")), _f(row.get("High")),
                            _f(row.get("Low")), _f(row.get("Close")), _f(row.get("Volume"))))
        meta.append((tk, now, period))
    if not records:
        return
    with _conn() as conn:
        conn.executemany("INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?,?)", records)
        conn.executemany("INSERT OR REPLACE INTO price_meta VALUES (?,?,?)", meta)


def _f(v):
    try:
        v = float(v)
        return None if v != v else v  # drop NaN
    except (TypeError, ValueError):
        return None


def load_prices(tickers: list[str]) -> dict[str, pd.DataFrame]:
    """Read cached OHLCV out of SQLite into {ticker: DataFrame indexed by date}."""
    out: dict[str, pd.DataFrame] = {}
    with _conn() as conn:
        for chunk in (tickers[i:i + 300] for i in range(0, len(tickers), 300)):
            q = (f"SELECT symbol,date,open,high,low,close,volume FROM prices "
                 f"WHERE symbol IN ({','.join('?' * len(chunk))}) ORDER BY date")
            df = pd.read_sql(q, conn, params=chunk, parse_dates=["date"])
            for sym, g in df.groupby("symbol"):
                g = g.drop(columns=["symbol"]).set_index("date")
                g.columns = ["Open", "High", "Low", "Close", "Volume"]
                out[sym] = g
    return out


def fetch_prices(tickers: list[str], period: str = "2y", max_age_h: float = 12,
                 chunk: int = 40, progress=None) -> dict[str, pd.DataFrame]:
    """Daily OHLCV per ticker, cached in SQLite."""
    tickers = list(dict.fromkeys(tickers))
    fresh = _fresh_price_symbols(tickers, max_age_h)
    todo = [t for t in tickers if t not in fresh]
    if progress:
        progress(f"prices: {len(fresh)} cached, downloading {len(todo)}")

    for i in range(0, len(todo), chunk):
        part = todo[i:i + chunk]
        try:
            raw = yf.download(part, period=period, interval="1d", group_by="ticker",
                              auto_adjust=True, progress=False, threads=True,
                              timeout=45)
        except Exception as exc:
            if progress:
                progress(f"  batch {i // chunk + 1} failed: {type(exc).__name__}")
            continue
        frames = {}
        if isinstance(raw.columns, pd.MultiIndex):
            for tk in part:
                if tk in raw.columns.get_level_values(0):
                    frames[tk] = raw[tk].dropna(how="all")
        elif len(part) == 1 and not raw.empty:
            frames[part[0]] = raw.dropna(how="all")
        _store_prices(frames, period)
        if progress:
            progress(f"  prices {min(i + chunk, len(todo))}/{len(todo)}")

    return load_prices(tickers)
