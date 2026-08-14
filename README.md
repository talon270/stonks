# stonks — Indian equity analysis toolkit

Screens the NSE universe, analyses single stocks fundamentally and technically,
and reviews a portfolio. Data comes from Yahoo Finance (prices + fundamental
snapshot) and NSE's published index constituent files, cached locally in SQLite
so repeat runs are instant.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./stonks.sh sync            # first run: ~90s to pull the Nifty 500
```

## Commands

```bash
./stonks.sh suggest                    # scan for long-term compounding candidates
./stonks.sh suggest --explain 15       # + reasons and concerns for the top 15
./stonks.sh suggest --html reports/scan.html    # build the interactive dashboard
./stonks.sh suggest --min-cap 5000 --top 40     # widen to mid caps

./stonks.sh screen quality-value       # run a preset screen
./stonks.sh screen momentum --top 30
./stonks.sh screen -f roe=18: -f pe=:25 -f debt_to_equity=:50   # custom filters
./stonks.sh screen growth -u midcap150 --csv out.csv
./stonks.sh screen quality-value --scores   # factor breakdown instead of ratios
./stonks.sh screen quality-value --full     # every column (needs a wide terminal)

./stonks.sh stock HDFCBANK             # single stock deep dive
./stonks.sh stock TCS --statements     # + income/balance/cashflow in ₹ crore

./stonks.sh compare TCS INFY WIPRO HCLTECH LTIM

./stonks.sh portfolio holdings.csv     # exposure, concentration, P&L

./stonks.sh presets                    # what the presets actually filter on
./stonks.sh universe nifty500
./stonks.sh cache                      # cache status; --clear all to reset
```

`--filter col=min:max` accepts a blank on either side (`roe=15:` is "at least
15", `pe=:30` is "at most 30") and `col=true` for booleans like `above_sma200`.
Any column in the metrics frame is filterable.

## The hosted app

`./stonks.sh site` builds a complete static site into `site/` — an installable
web app with the scan data baked in:

```
index.html   dashboard + planner   manifest.webmanifest  installable on a phone
sw.js        offline cache          icon-192/512.png      home-screen icons
data.json    the raw scan numbers   robots.txt
```

Preview it locally with `python -m http.server -d site 8000`.

### Deploying to GitHub Pages

`.github/workflows/refresh.yml` rebuilds and redeploys the site **every weekday
at 13:00 UTC (18:30 IST)**, three hours after the NSE close, and can be run on
demand from the Actions tab. One-time setup:

```bash
gh repo create stonks --public --source=. --push     # or create it in the browser
```

Then in the repository: **Settings → Pages → Source → GitHub Actions**. The
first run publishes to `https://<your-username>.github.io/stonks/`.

The workflow retries the scan three times with backoff — Yahoo throttles
datacenter IPs — and refuses to deploy a page with fewer than 40 candidates, so
a failed scrape leaves yesterday's working site up instead of replacing it with
an empty one. If the refresh stops running, the page itself shows a banner
saying how old its numbers are rather than passing them off as current.

Nothing personal is in the repo: `.gitignore` excludes every CSV except the
example, plus the local cache. Keep it that way if you make it public.

## Universes

`nifty50`, `nifty100`, `nifty200`, `nifty500` (default), `midcap150`,
`smallcap250`, `microcap250`, `total` (~750 stocks).

## Presets

| preset | idea |
| --- | --- |
| `quality-value` | profitable, low-debt, undemanding valuation |
| `growth` | revenue + earnings compounding with momentum confirming |
| `momentum` | above 50/200 DMA, strong 6–12m returns, not overbought |
| `dividend` | yield backed by profitability and manageable debt |
| `deep-value` | cheap on assets and earnings (expect broken stories too) |
| `turnaround` | beaten down from highs but base-building |
| `smallcap-quality` | small caps with high ROE, low leverage, real liquidity |

## The compounding scan (`suggest`)

`screen` ranks on a single snapshot. `suggest` additionally pulls 4–5 years of
annual filings per stock and measures whether the business actually *compounds*:

- **ROE by year** — the average, the worst year, and the volatility. A company
  that earned 25% every year is not the same as one averaging 25% via one
  spike, and only the multi-year view separates them.
- **Revenue and profit CAGR** over 3 and 5 years.
- **Cash conversion** — operating cash flow ÷ net profit, a crude but real
  quality-of-earnings check.
- **Operating margin trend** and **leverage trend** (deleveraging vs levering up).

This matters. Coal India ranks in the top 10 of the snapshot `quality-value`
screen on a 26% ROE — but its ROE fell 52% → 44% → 35% → 26% over four years
with operating margins down 9.6 points. The compounding scan drops it.

Five hard gates run first (size, average ROE, profit record, leverage,
liquidity, sanity cap on P/E). Failing any one excludes a stock outright — no
valuation makes a structurally weak business a compounder. Survivors are scored
on durability (34%), quality (24%), valuation (20%), growth (14%) and balance
sheet health (8%).

Every candidate carries generated **reasons** and **concerns**, and a
**confidence** level. Confidence requires both 4+ years of filings and 2+ years
of listed history, so a recent IPO with flattering numbers cannot quietly
outrank a seasoned business.

### The dashboard

`--html <path>` writes a self-contained interactive page: the narrowing funnel,
ranked cards with subscore bars, a per-year ROE sparkline, reasons and concerns,
plus filters and a table view. Its **weight sliders re-rank live** — drag
valuation up and durability down and the order changes. That is deliberate: it
shows the ranking is a consequence of assumptions you can edit, not a verdict.

## The planner

The dashboard opens with a form for your income, savings, emergency cash, debts
and investing habits, and turns them into a plan: prerequisites first, then an
asset allocation, then position sizes in rupees, and only then a shortlist of
names — filtered and re-weighted for the profile you entered.

**Your numbers never leave the browser.** The page is static and has no server;
the profile lives in `localStorage` and the "Clear my data" button deletes it.
Nothing about it is committed to the repo.

It is a **rules engine, not a model**. Every number traces to a rule, and the
plan ends with a list of every rule that fired to produce it. What it does:

- **Refuses to start with stocks.** Missing insurance, thin emergency cash and
  high-interest debt are ranked ahead of the allocation, with the arithmetic
  shown — a 38% card balance is a guaranteed 38% return that no equity can
  match. If the monthly payment is below the monthly interest it says the
  balance never clears, rather than printing a comforting payoff date.
- **Sizes the direct-equity sleeve to temperament, not ambition.** How you
  answered "your portfolio falls 35%, you…", your experience and the hours you
  will genuinely spend set what fraction of equity may be individual stocks —
  which can legitimately be zero. Below roughly ₹30,000 a position the sleeve
  is folded into the index core, because a stake too small to follow is worse
  than an index unit.
- **Tilts the ranking to the profile** — a short horizon lifts valuation, a
  low-tolerance answer lifts balance-sheet health — and shows the resulting
  weights alongside the reason for each tilt.
- **Caps sectors in the shortlist**, since an ROE-driven screen over-selects
  financials by construction.
- **Teaches.** Twelve lessons ordered by experience, several computed against
  your own numbers: what two extra points of return are worth versus ₹5,000 more
  a month, what one position going to zero costs you, what the median candidate's
  P/E implies about growth.

The output is deliberately blunt about what it cannot see — governance, promoter
pledges, your tax position, your job security. It is not registered advice.

## How scoring works

Each stock gets five subscores — value, quality, growth, health, momentum — as
**percentile ranks against the whole universe** (not just the stocks that pass
your filters), then a weighted composite. A score of 80 means "cheaper /
higher-quality than 80% of the Nifty 500 on these inputs", not "good". Presets
carry their own weights; the `momentum` preset weights momentum 60%, the
`quality-value` preset weights it 0%.

Stocks are scored on a factor only if at least half its inputs are present, and
`--min-factors` (default 3 of 5) drops stocks too data-poor to rank fairly.
Negative P/E and P/B are excluded from value ranks rather than treated as cheap.

## Portfolio file format

A CSV with a `symbol` column. Optionally `quantity` and `avg_price` (gives you
P&L), or `weight` as a percent if you'd rather not put quantities on disk.
Zerodha/Groww holdings exports mostly work as-is — common column names
(`Instrument`, `Qty.`, `Avg. cost`) are auto-mapped. See `holdings.example.csv`.

## Renames, demergers and delistings

Indian tickers change more than you'd expect, and a stale symbol silently
disappearing from a screen or portfolio is the easiest way to get a wrong
answer. Any symbol that fails to resolve is reported, never dropped quietly,
and matched against the full ~2,400-name NSE equity list for successors:

```
$ ./stonks.sh stock TATAMOTORS
no data for TATAMOTORS.NS — renamed, demerged or delisted?
  did you mean TMCV — Tata Motors Limited?
  did you mean TMPV — Tata Motors Passenger Vehicles Limited?
```

Two live examples as of Aug 2026: `TATAMOTORS` split into `TMCV` (commercial
vehicles) and `TMPV` (passenger vehicles); `LTIM` now trades as `LTM`.

## Caveats worth knowing

- **Yahoo's Indian fundamentals are imperfect.** ROE is often missing (this tool
  derives it from EPS ÷ book value), and some ratios lag the last filing. For
  anything you'll act on, check screener.in or the company's own results.
- **Consolidated vs standalone** figures are not distinguished by the source.
- **52-week high/low here are close-based**, computed from 252 sessions of
  adjusted prices, so they differ slightly from the intraday figures on NSE.
- Prices are end-of-day and delayed; this is not a trading terminal.
- Percentile scores are relative. In an expensive market, the cheapest decile
  can still be expensive.
- Nothing here is investment advice.
