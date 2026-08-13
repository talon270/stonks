"""stonks — Indian equity analysis toolkit (NSE universe, Yahoo data, local cache)."""
from . import core, metrics, portfolio, report, screen  # noqa: F401

__version__ = "0.1.0"


def frame(universe: str = "nifty500", max_age_h: float = 24, period: str = "2y",
          progress=None):
    """One-call convenience: cached metrics frame for an index universe."""
    uni = core.get_universe(universe)
    tickers = uni["ticker"].tolist()
    infos = core.fetch_info(tickers, max_age_h=max_age_h, progress=progress)
    prices = core.fetch_prices(tickers, period=period, max_age_h=max_age_h,
                               progress=progress)
    df = metrics.build_frame(infos, prices)
    if not df.empty:
        df = df.join(uni.set_index("symbol")[["industry"]].rename(
            columns={"industry": "nse_industry"}), how="left")
    return df
