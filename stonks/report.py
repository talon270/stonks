"""Terminal rendering helpers (rich tables, single-stock cards)."""
from __future__ import annotations

import pandas as pd
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()

HEADERS = {
    "name": "Company", "sector": "Sector", "price": "Price", "market_cap_cr": "MCap ₹cr",
    "pe": "P/E", "pb": "P/B", "roe": "ROE%", "debt_to_equity": "D/E",
    "revenue_growth": "Rev g%", "earnings_growth": "EPS g%", "dividend_yield": "Div%",
    "ret_6m": "6m%", "ret_1y": "1y%", "rsi14": "RSI", "trend": "Trend",
    "value_score": "Val", "quality_score": "Qual", "growth_score": "Grw",
    "momentum_score": "Mom", "health_score": "Hlth", "composite": "Score",
    "weight_pct": "Wt%", "pnl_pct": "P&L%", "ev_ebitda": "EV/EBITDA",
}
NARROW = {"pe", "pb", "roe", "rsi14", "value_score", "quality_score", "growth_score",
          "momentum_score", "health_score", "composite", "ret_6m", "ret_1y"}


def fmt(v, col: str = "") -> str:
    if v is None or (isinstance(v, float) and v != v) or v is pd.NA:
        return "–"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, dict):
        return ", ".join(f"{k} {n}" for k, n in v.items()) or "–"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, (int, float)):
        if col == "market_cap_cr":
            return f"{v:,.0f}"
        if abs(v) >= 10000:
            return f"{v:,.0f}"
        return f"{v:,.1f}" if abs(v) >= 100 else f"{v:,.2f}".rstrip("0").rstrip(".")
    s = str(v)
    return s if len(s) <= 26 else s[:25] + "…"


def _colour(col: str, v) -> str:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return ""
    if col.endswith("_score") or col == "composite":
        return "green" if v >= 70 else "yellow" if v >= 45 else "red"
    if col in ("ret_6m", "ret_1y", "ret_3m", "ret_1m", "pnl_pct", "earnings_growth",
               "revenue_growth"):
        return "green" if v > 0 else "red"
    if col == "rsi14":
        return "red" if v > 70 else "cyan" if v < 30 else ""
    return ""


# Long text columns get capped so a wide screen still fits an 80-col terminal.
MAX_WIDTH = {"name": 24, "sector": 11, "industry": 16, "trend": 15}
SECTOR_SHORT = {
    "Basic Materials": "Materials", "Consumer Cyclical": "Cons Cyc",
    "Consumer Defensive": "Cons Def", "Financial Services": "Financials",
    "Communication Services": "Comms", "Industrials": "Industrials",
    "Technology": "Tech", "Healthcare": "Healthcare", "Energy": "Energy",
    "Real Estate": "Real Est", "Utilities": "Utilities",
}


def table(df: pd.DataFrame, cols: list[str], title: str = "",
          index_header: str = "Symbol") -> Table:
    cols = [c for c in cols if c in df.columns]
    t = Table(title=title, header_style="bold cyan", title_style="bold",
              row_styles=["", "on grey11"], expand=False, pad_edge=False,
              padding=(0, 1))
    t.add_column(index_header, style="bold white", no_wrap=True, max_width=12)
    for c in cols:
        numeric = c in NARROW or df[c].dtype.kind in "if"
        t.add_column(HEADERS.get(c, c), justify="right" if numeric else "left",
                     no_wrap=True, overflow="ellipsis", max_width=MAX_WIDTH.get(c))
    for idx, row in df.iterrows():
        cells = []
        for c in cols:
            v = row[c]
            if c == "sector" and isinstance(v, str):
                v = SECTOR_SHORT.get(v, v)
            style = _colour(c, v)
            text = fmt(v, c)
            cells.append(f"[{style}]{text}[/{style}]" if style else text)
        t.add_row(str(idx), *cells)
    return t


def kv_panel(data: dict, title: str, cols: int = 3) -> Panel:
    items = [(k, v) for k, v in data.items() if v is not None and v == v]
    if not items:
        return Panel("no data", title=title)
    rows = (len(items) + cols - 1) // cols
    grid = Table.grid(padding=(0, 3))
    for _ in range(cols):
        grid.add_column(style="dim", justify="left")
        grid.add_column(style="bold", justify="right")
    for r in range(rows):
        cells = []
        for c in range(cols):
            i = r + c * rows
            if i < len(items):
                k, v = items[i]
                cells += [k.replace("_", " "), fmt(v, k)]
            else:
                cells += ["", ""]
        grid.add_row(*cells)
    return Panel(grid, title=f"[bold]{title}", border_style="cyan")


def screen_summary(meta: dict) -> Panel:
    lines = [f"[bold]{meta.get('desc', 'custom screen')}[/bold]", ""]
    lines.append(f"universe: {meta['universe_size']} stocks  →  "
                 f"[bold green]{meta['passed']}[/bold green] passed")
    for n in meta.get("notes", []):
        lines.append(f"  [dim]{n}[/dim]")
    w = ", ".join(f"{k} {v:.0%}" for k, v in meta.get("weights", {}).items() if v)
    if w:
        lines.append(f"\n[dim]score weights: {w}[/dim]")
    return Panel("\n".join(lines), title=f"[bold]screen: {meta.get('preset') or 'custom'}",
                 border_style="green")


DISCLAIMER = (
    "[dim]Data: Yahoo Finance (delayed, occasionally wrong for Indian listings) and "
    "NSE index files. Scores are relative percentile ranks within the screened "
    "universe, not valuations. This is analysis tooling, not investment advice — "
    "verify anything you act on against the company's filings.[/dim]"
)
