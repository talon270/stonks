"""Command line interface: stonks sync | screen | stock | compare | portfolio | cache."""
from __future__ import annotations

import argparse
import sys

import pandas as pd
import yfinance as yf

from . import core, frame, metrics, portfolio as pf, report, screen, suggest
from .report import console


def _progress(msg: str) -> None:
    console.print(f"[dim]{msg}[/dim]")


def _parse_filters(items: list[str]) -> dict:
    """--filter roe=15: | pe=:30 | market_cap_cr=1000:50000 | above_sma200=true"""
    out = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"bad --filter {item!r}; use col=min:max or col=true")
        col, val = item.split("=", 1)
        col, val = col.strip(), val.strip()
        if val.lower() in ("true", "false"):
            out[col] = val.lower() == "true"
            continue
        if ":" not in val:
            raise SystemExit(f"bad --filter {item!r}; use col=min:max (either side blank)")
        lo, hi = val.split(":", 1)
        out[col] = (float(lo) if lo.strip() else None, float(hi) if hi.strip() else None)
    return out


# --------------------------------------------------------------------------
def cmd_sync(a):
    console.print(f"[bold]syncing {a.universe}[/bold] (period={a.period})")
    df = frame(a.universe, max_age_h=0 if a.refresh else a.max_age, period=a.period,
               progress=_progress)
    console.print(f"[green]✓[/green] {len(df)} stocks in cache")
    console.print(report.kv_panel(core.cache_stats(), "cache"))


def cmd_universe(a):
    uni = core.get_universe(a.name, refresh=a.refresh)
    console.print(f"[bold]{a.name}[/bold]: {len(uni)} constituents")
    console.print(uni.head(a.top).to_string(index=False))


def cmd_screen(a):
    df = frame(a.universe, max_age_h=a.max_age, period=a.period, progress=_progress)
    if df.empty:
        raise SystemExit("no data — run `stonks sync` first")
    res = screen.run_screen(df, preset=a.preset, filters=_parse_filters(a.filter),
                            top=a.top, min_factors=a.min_factors)
    console.print(report.screen_summary(res["meta"]))
    if res["results"].empty:
        console.print("[yellow]nothing passed these filters — loosen them[/yellow]")
        return
    cols = (a.columns.split(",") if a.columns else
            screen.SCORE_COLS if a.scores else
            screen.FULL_COLS if a.full else screen.DISPLAY_COLS)
    console.print(report.table(res["results"], cols,
                              title=f"top {len(res['results'])} by composite score"))
    console.print(report.DISCLAIMER)
    if a.csv:
        res["all_passed"].to_csv(a.csv)
        console.print(f"[green]✓[/green] {len(res['all_passed'])} rows -> {a.csv}")


def cmd_stock(a):
    tk = core.yahoo_ticker(a.symbol)
    infos = core.fetch_info([tk], max_age_h=a.max_age, progress=_progress)
    prices = core.fetch_prices([tk], period="5y", max_age_h=a.max_age, progress=_progress)
    info = infos.get(tk, {})
    if not info and tk not in prices:
        console.print(f"[yellow]no data for {tk}[/yellow] — renamed, demerged or "
                      "delisted?")
        for s, n in core.suggest_symbols(core.nse_symbol(tk)):
            console.print(f"  did you mean [cyan]{s}[/cyan] — {n}?")
        raise SystemExit(1)
    f = metrics.fundamentals(info)
    t = metrics.technicals(prices.get(tk))

    console.print(f"\n[bold cyan]{f.get('name') or a.symbol}[/bold cyan] "
                  f"({core.nse_symbol(tk)})  [dim]{f.get('sector') or ''} · "
                  f"{f.get('industry') or ''}[/dim]")
    console.print(report.kv_panel({
        "price": t.get("price") or f.get("price"), "as of": t.get("date"),
        "market cap ₹cr": f.get("market_cap_cr"), "cap tier": f.get("cap_tier"),
        "52w high (close)": t.get("high_52w"), "52w low (close)": t.get("low_52w"),
        "from 52w high %": t.get("pct_from_52w_high"), "beta": f.get("beta"),
    }, "snapshot"))
    console.print(report.kv_panel({
        k: f.get(k) for k in ("pe", "forward_pe", "pb", "ps", "ev_ebitda", "peg",
                              "earnings_yield", "dividend_yield", "eps", "book_value",
                              "analyst_target", "analyst_upside", "recommendation")
    }, "valuation"))
    console.print(report.kv_panel({
        k: f.get(k) for k in ("roe", "roa", "profit_margin", "operating_margin",
                              "gross_margin", "revenue_growth", "earnings_growth",
                              "net_income_cr", "ebitda_cr", "fcf_cr")
    }, "quality & growth"))
    console.print(report.kv_panel({
        k: f.get(k) for k in ("debt_to_equity", "current_ratio", "quick_ratio",
                              "total_debt_cr", "cash_cr", "net_debt_cr",
                              "institutional_holding", "promoter_like_insider")
    }, "balance sheet & holding"))
    console.print(report.kv_panel({
        k: t.get(k) for k in ("trend", "sma20", "sma50", "sma200", "above_sma200",
                              "golden_cross", "rsi14", "rsi_zone", "macd_state",
                              "atr_pct", "volatility_ann", "max_drawdown_2y",
                              "volume_surge", "turnover_20d_cr")
    }, "technicals"))
    console.print(report.kv_panel(
        {lbl: t.get(k) for lbl, k in (("1w", "ret_1w"), ("1m", "ret_1m"),
                                      ("3m", "ret_3m"), ("6m", "ret_6m"),
                                      ("1y", "ret_1y"))},
        "returns %", cols=5))

    if a.statements:
        _statements(tk)
    console.print(report.DISCLAIMER)


def _statements(tk: str) -> None:
    y = yf.Ticker(tk)
    for label, getter in (("income statement", "income_stmt"),
                          ("balance sheet", "balance_sheet"),
                          ("cash flow", "cashflow")):
        try:
            df = getattr(y, getter)
        except Exception as exc:
            console.print(f"[yellow]{label}: unavailable ({type(exc).__name__})[/yellow]")
            continue
        if df is None or df.empty:
            continue
        df = (df / 1e7).round(0)  # ₹ crore
        df.columns = [str(c.date()) if hasattr(c, "date") else str(c) for c in df.columns]
        keep = [r for r in df.index if any(k in str(r) for k in (
            "Total Revenue", "Gross Profit", "Operating Income", "Net Income", "EBITDA",
            "Total Assets", "Total Debt", "Stockholders Equity", "Cash And Cash",
            "Operating Cash Flow", "Free Cash Flow", "Capital Expenditure"))]
        sub = df.loc[keep] if keep else df.head(12)
        console.print(f"\n[bold]{label}[/bold] [dim](₹ crore)[/dim]")
        console.print(sub.to_string(max_cols=6))


def _report_unresolved(tickers: list[str]) -> None:
    """Never let a symbol vanish silently — renames and demergers are common."""
    for tk in tickers:
        sym = core.nse_symbol(tk)
        console.print(f"[yellow]no data for {sym}[/yellow] "
                      "[dim](renamed, demerged or delisted?)[/dim]")
        hits = core.suggest_symbols(sym)
        if hits:
            console.print("    closest live NSE symbols: " +
                          "; ".join(f"[cyan]{s}[/cyan] {n}" for s, n in hits))


def cmd_compare(a):
    tickers = [core.yahoo_ticker(s) for s in a.symbols]
    infos = core.fetch_info(tickers, max_age_h=a.max_age, progress=_progress)
    prices = core.fetch_prices(tickers, period="2y", max_age_h=a.max_age,
                               progress=_progress)
    df = metrics.build_frame(infos, prices)
    if df.empty:
        raise SystemExit("no data for those symbols")
    _report_unresolved([t for t in tickers if core.nse_symbol(t) not in df.index])
    df = screen.add_scores(df)
    cols = a.columns.split(",") if a.columns else screen.DISPLAY_COLS
    console.print(report.table(df.sort_values("composite", ascending=False), cols,
                              title="peer comparison"))
    console.print("[dim]Scores are percentiles within this small set only — with a "
                  "handful of names they say who is relatively better, not whether "
                  "any is good.[/dim]")
    console.print(report.DISCLAIMER)


def cmd_portfolio(a):
    holdings = pf.load_holdings(a.file)
    tickers = [core.yahoo_ticker(s) for s in holdings["symbol"]]
    infos = core.fetch_info(tickers, max_age_h=a.max_age, progress=_progress)
    prices = core.fetch_prices(tickers, period="2y", max_age_h=a.max_age,
                               progress=_progress)
    df = screen.add_scores(metrics.build_frame(infos, prices))
    res = pf.analyse(holdings, df)
    if "error" in res:
        raise SystemExit(f"{res['error']}; unresolved: {res['unresolved']}")

    h = res["holdings"].set_index("symbol")
    cols = ["name", "weight_pct", "price", "pe", "roe", "debt_to_equity", "ret_1y",
            "trend", "composite"]
    if "pnl_pct" in h.columns:
        cols.insert(3, "pnl_pct")
    console.print(report.table(h, cols, title=f"holdings ({res['n_holdings']})"))

    console.print(report.kv_panel(res["concentration"], "concentration"))
    if res.get("pnl"):
        console.print(report.kv_panel(res["pnl"], "profit & loss"))
    console.print(report.kv_panel(res["weighted"], "weighted portfolio metrics"))
    if not res["sector_exposure"].empty:
        console.print(report.table(res["sector_exposure"], ["weight_pct", "holdings"],
                                   title="sector exposure", index_header="Sector"))
    if not res["cap_exposure"].empty:
        console.print(report.table(res["cap_exposure"], ["weight_pct", "holdings"],
                                   title="market cap exposure", index_header="Tier"))
    if res["flags"]:
        console.print("\n[bold yellow]structural observations[/bold yellow]")
        for f in res["flags"]:
            console.print(f"  • {f}")
    if res["unresolved"]:
        console.print(f"\n[bold yellow]could not price: "
                      f"{', '.join(res['unresolved'])}[/bold yellow]")
        console.print("[dim]usually a rename, demerger or delisting. "
                      "Closest live NSE symbols:[/dim]")
        for sym in res["unresolved"]:
            hits = core.suggest_symbols(sym)
            if hits:
                console.print(f"  {sym} → " + "; ".join(f"[cyan]{s}[/cyan] {n}"
                                                        for s, n in hits))
    console.print(report.DISCLAIMER)


def cmd_suggest(a):
    from . import app
    res = app.run(a.universe, top=a.top, max_age_h=a.max_age,
                  gates={"min_market_cap_cr": a.min_cap}, progress=_progress)
    if "error" in res:
        raise SystemExit(res["error"])

    console.print(report.kv_panel({
        "universe": f"{res['universe']} ({res['universe_n']} stocks)",
        "candidates": len(res["results"]), "priced as of": res["as_of"],
        "profile": "long-term compounding",
    }, "scan", cols=2))

    console.print("\n[bold]how the universe narrowed[/bold]")
    for s in res["steps"]:
        console.print(f"  [dim]{s['rule']}[/dim] "
                      f"{s['before']} → [bold]{s['after']}[/bold] "
                      f"[red]-{s['dropped']}[/red]")

    console.print()
    console.print(report.table(res["top"], suggest.SUGGEST_COLS,
                               title=f"top {len(res['top'])} candidates to research"))

    if res["concentration"]:
        console.print("\n[bold yellow]sector concentration[/bold yellow]")
        for c in res["concentration"]:
            console.print(f"  • {c['count']} of the top {a.top} are {c['sector']} "
                          f"({c['pct']}%) — this shortlist is partly a sector bet")

    if a.explain:
        for sym in res["top"].index[:a.explain]:
            row = res["top"].loc[sym]
            console.print(f"\n[bold cyan]{sym}[/bold cyan] — {row['name']}  "
                          f"[dim]score {row['score']} · {row['confidence']} confidence[/dim]")
            for r in row["reasons"]:
                console.print(f"   [green]+[/green] {r}")
            for c in row["concerns"]:
                console.print(f"   [red]−[/red] {c}")
            if not row["concerns"]:
                console.print("   [dim]no automated concerns flagged — "
                              "absence of flags is not absence of risk[/dim]")

    if a.csv:
        res["results"].drop(columns=["reasons", "concerns"], errors="ignore").to_csv(a.csv)
        console.print(f"\n[green]✓[/green] {len(res['results'])} rows -> {a.csv}")
    if a.html:
        from . import dashboard
        path = dashboard.write(res, a.html, standalone=not a.fragment)
        console.print(f"[green]✓[/green] dashboard -> {path.resolve()}")
        if not a.fragment:
            console.print(f"[dim]  open it with: xdg-open {path.resolve()}[/dim]")

    console.print(f"\n{report.DISCLAIMER}")
    console.print("[dim]A high score means 'worth researching', not 'buy'. "
                  "Scores rank stocks against each other, so the best of a weak "
                  "field still ranks first.[/dim]")


def cmd_site(a):
    from . import app, site
    res = app.run(a.universe, top=a.top, max_age_h=a.max_age,
                  gates={"min_market_cap_cr": a.min_cap}, progress=_progress)
    if "error" in res:
        raise SystemExit(res["error"])
    out = site.build(res, a.outdir)
    files = sorted(p.name for p in out.iterdir())
    console.print(f"[green]✓[/green] site built in [bold]{out.resolve()}[/bold] "
                  f"({len(res['results'])} candidates)")
    console.print(f"[dim]  {', '.join(files)}[/dim]")
    console.print(f"[dim]  preview: python -m http.server -d {out} 8000[/dim]")


def cmd_cache(a):
    if a.clear:
        core.clear_cache(a.clear)
        console.print(f"[green]✓[/green] cleared {a.clear}")
    console.print(report.kv_panel(core.cache_stats(), "cache", cols=2))


def cmd_presets(a):
    for name, p in screen.PRESETS.items():
        console.print(f"[bold cyan]{name}[/bold cyan] — {p['desc']}")
        for col, cond in p["filters"].items():
            console.print(f"    [dim]{col}{screen._fmt_cond(cond)}[/dim]")


# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="stonks", description="Indian equity analysis: screen, analyse, review.")
    p.add_argument("--max-age", type=float, default=24, dest="max_age",
                   help="reuse cached data younger than N hours (default 24)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sync", help="download/refresh data for a universe")
    s.add_argument("-u", "--universe", default=core.DEFAULT_UNIVERSE)
    s.add_argument("--period", default="2y")
    s.add_argument("--refresh", action="store_true", help="ignore cache")
    s.set_defaults(func=cmd_sync)

    s = sub.add_parser("universe", help="list index constituents")
    s.add_argument("name", nargs="?", default=core.DEFAULT_UNIVERSE,
                   choices=sorted(core.INDEX_URLS))
    s.add_argument("--top", type=int, default=20)
    s.add_argument("--refresh", action="store_true")
    s.set_defaults(func=cmd_universe)

    s = sub.add_parser("screen", help="run a preset or custom screen")
    s.add_argument("preset", nargs="?", choices=sorted(screen.PRESETS))
    s.add_argument("-u", "--universe", default=core.DEFAULT_UNIVERSE)
    s.add_argument("-f", "--filter", action="append",
                   help="col=min:max (repeatable), e.g. roe=18: pe=:25")
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--min-factors", type=int, default=3, dest="min_factors",
                   help="require N of 5 factor scores computable (default 3)")
    s.add_argument("--columns", help="comma-separated columns to display")
    s.add_argument("--scores", action="store_true", help="show factor subscores")
    s.add_argument("--full", action="store_true", help="show every display column")
    s.add_argument("--csv", help="write all passing rows to CSV")
    s.add_argument("--period", default="2y")
    s.set_defaults(func=cmd_screen)

    s = sub.add_parser("stock", help="deep dive on one stock")
    s.add_argument("symbol")
    s.add_argument("--statements", action="store_true", help="also print financials")
    s.set_defaults(func=cmd_stock)

    s = sub.add_parser("compare", help="side-by-side peer comparison")
    s.add_argument("symbols", nargs="+")
    s.add_argument("--columns")
    s.set_defaults(func=cmd_compare)

    s = sub.add_parser("portfolio", help="review a holdings CSV")
    s.add_argument("file")
    s.set_defaults(func=cmd_portfolio)

    s = sub.add_parser("suggest", help="scan for long-term compounding candidates")
    s.add_argument("-u", "--universe", default=core.DEFAULT_UNIVERSE)
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--min-cap", type=float, default=20000, dest="min_cap",
                   help="minimum market cap in ₹ crore (default 20000)")
    s.add_argument("--explain", type=int, default=10, metavar="N",
                   help="print reasons/concerns for the top N (default 10)")
    s.add_argument("--csv", help="write all candidates to CSV")
    s.add_argument("--html", help="write the interactive dashboard to this path")
    s.add_argument("--fragment", action="store_true",
                   help="emit a body fragment for publishing as an Artifact "
                        "instead of a standalone page")
    s.set_defaults(func=cmd_suggest)

    s = sub.add_parser("site", help="build the deployable static site")
    s.add_argument("-o", "--outdir", default="site")
    s.add_argument("-u", "--universe", default=core.DEFAULT_UNIVERSE)
    s.add_argument("--top", type=int, default=200)
    s.add_argument("--min-cap", type=float, default=20000, dest="min_cap")
    s.set_defaults(func=cmd_site)

    s = sub.add_parser("cache", help="cache status / clear")
    s.add_argument("--clear", choices=["all", "info", "prices", "universe"])
    s.set_defaults(func=cmd_cache)

    s = sub.add_parser("presets", help="list screening presets")
    s.set_defaults(func=cmd_presets)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        console.print("[yellow]interrupted[/yellow]")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
