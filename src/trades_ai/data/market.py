"""Market data: Alpaca bars for stocks and crypto, with an on-disk cache."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from trades_ai.config import Settings

OHLCV = ["open", "high", "low", "close", "volume"]

TIMEFRAMES = {
    "1Day": "Day",
    "1Hour": "Hour",
    "15Min": "15Min",
    "5Min": "5Min",
    "1Min": "1Min",
}

DEFAULT_TTL_SECONDS = 3600


def _safe_name(symbol: str) -> str:
    return symbol.replace("/", "-").replace(":", "_")


class MarketData:
    """Fetches OHLCV bars for stocks and crypto through Alpaca."""

    def __init__(
        self,
        settings: Settings,
        cache_dir: Path | str | None = None,
        cache_ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self.settings = settings
        self.cache_dir = Path(cache_dir) if cache_dir is not None else Path(".cache/bars")
        self.cache_ttl_seconds = cache_ttl_seconds
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def is_crypto(symbol: str) -> bool:
        return "/" in symbol

    def bars(
        self,
        symbol: str,
        timeframe: str | None = None,
        lookback_days: int = 365,
    ) -> pd.DataFrame:
        """Return OHLCV bars for symbol, oldest first, with a UTC DatetimeIndex.

        `timeframe` defaults to `schedule.timeframe` in settings, then to 1Day.
        Whatever is resolved here is what is fetched AND what names the cache
        file: a cache key that disagrees with the data inside it will hand you
        daily bars for an hourly request.
        """
        resolved = self._resolve_timeframe(timeframe)
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=lookback_days)
        # Lookback is part of the cache key: a wider request must not be served a
        # narrower cache, and the same request should not refetch.
        cache_file = self.cache_dir / (
            f"{_safe_name(symbol)}_{resolved}_{lookback_days}d_{self.settings.stock_feed}.csv"
        )

        if cache_file.exists() and not self._is_stale(cache_file):
            cached = self._read_cache(cache_file)
            if cached is not None and not cached.empty:
                return cached

        df = self._fetch(symbol, start, end, resolved)
        df = self._normalize(df)
        self._write_cache(cache_file, df)
        return df

    def _resolve_timeframe(self, timeframe: str | None) -> str:
        """Explicit argument, then settings, then daily. Unknown names raise.

        Silently serving daily bars for an hourly request is the failure this
        guards against, so a typo is an error, not a fallback.
        """
        requested = timeframe or self.settings.schedule.get("timeframe") or "1Day"
        name = str(requested).strip()
        for known in TIMEFRAMES:
            if name.lower() == known.lower():
                return known
        aliases = {"1d": "1Day", "day": "1Day", "1h": "1Hour", "hour": "1Hour"}
        alias = aliases.get(name.lower())
        if alias is not None:
            return alias
        raise ValueError(
            f"unknown timeframe {requested!r}: choose from {', '.join(TIMEFRAMES)}"
        )

    # --- internals -----------------------------------------------------

    def _is_stale(self, path: Path) -> bool:
        age = time.time() - path.stat().st_mtime
        return age > self.cache_ttl_seconds

    def _read_cache(self, path: Path) -> pd.DataFrame | None:
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
        except Exception:
            return None
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        return df

    def _write_cache(self, path: Path, df: pd.DataFrame) -> None:
        try:
            df.to_csv(path)
        except OSError:
            pass

    def _normalize(self, df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame(columns=OHLCV, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
        out = df.copy()
        if isinstance(out.index, pd.MultiIndex):
            out = out.droplevel(0)
        out.index = pd.DatetimeIndex(out.index)
        if out.index.tz is None:
            out.index = out.index.tz_localize("UTC")
        out.index.name = "ts"
        for col in OHLCV:
            if col not in out.columns:
                out[col] = float("nan")
        out = out[OHLCV].astype(float)
        out = out.dropna(subset=["open", "high", "low", "close"])
        out = out[out["volume"].fillna(0) >= 0]
        return out.sort_index()

    def _client(self, crypto: bool):
        """Build only the client that is needed: a crypto backtest should not
        require stock API keys."""
        from alpaca.data.historical import CryptoHistoricalDataClient, StockHistoricalDataClient

        key = self.settings.api_key or None
        secret = self.settings.secret_key or None
        if crypto:
            return CryptoHistoricalDataClient(key, secret)
        return StockHistoricalDataClient(key, secret)

    def _fetch(self, symbol: str, start: datetime, end: datetime, timeframe: str = "1Day") -> pd.DataFrame:
        """Fetch bars from Alpaca. Tests monkeypatch this seam."""
        from alpaca.data.requests import CryptoBarsRequest, StockBarsRequest

        crypto = self.is_crypto(symbol)
        client = self._client(crypto)
        tf = self._timeframe_for(timeframe)

        if crypto:
            request = CryptoBarsRequest(
                symbol_or_symbols=symbol,
                timeframe=tf,
                start=start,
                end=end,
            )
            response = client.get_crypto_bars(request)
        else:
            # The free Alpaca plan has no SIP entitlement; IEX is the feed it
            # will actually serve. Configurable for paid accounts.
            from alpaca.data.enums import DataFeed

            request = StockBarsRequest(
                symbol_or_symbols=symbol,
                timeframe=tf,
                start=start,
                end=end,
                feed=DataFeed(self.settings.stock_feed),
            )
            response = client.get_stock_bars(request)

        df = response.df
        if isinstance(df.index, pd.MultiIndex):
            df = df.xs(symbol, level=0)
        return df

    def _timeframe_for(self, timeframe: str):
        """Map a resolved timeframe name to an Alpaca TimeFrame."""
        from alpaca.data.timeframe import TimeFrame

        name = TIMEFRAMES.get(timeframe, "Day")
        if name == "Day":
            return TimeFrame.Day
        if name == "Hour":
            return TimeFrame.Hour
        from alpaca.data.timeframe import TimeFrameUnit

        return TimeFrame(int(name.replace("Min", "")), TimeFrameUnit.Minute)
