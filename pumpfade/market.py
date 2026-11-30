"""Candle sources: live (ccxt public API, no keys) and historical (CSV files) - same interface."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from pumpfade.features import compute

log = logging.getLogger(__name__)
HOUR = pd.Timedelta(hours=1)


def _frame(rows) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close"])
    idx = pd.to_datetime([r[0] for r in rows], unit="ms", utc=True)
    df = pd.DataFrame({"open": [float(r[1]) for r in rows], "high": [float(r[2]) for r in rows],
                       "low": [float(r[3]) for r in rows], "close": [float(r[4]) for r in rows]}, index=idx)
    return df[~df.index.duplicated(keep="last")].sort_index()


class LiveData:
    """Keeps ~100 days of CLOSED 1h candles per coin, refreshed every hour."""

    def __init__(self, exchange_id: str, quote: str = "USDT", history_hours: int = 2400, exchange=None) -> None:
        if exchange is None:
            import ccxt
            exchange = getattr(ccxt, exchange_id)({"enableRateLimit": True, "options": {"defaultType": "swap"}})
        self.ex = exchange
        self.quote = quote
        self.history_hours = history_hours
        self.candles: Dict[str, pd.DataFrame] = {}
        self._markets = None

    def symbol(self, base: str) -> str:
        return f"{base}/{self.quote}:{self.quote}"

    def available(self, bases: List[str]) -> List[str]:
        if self._markets is None:
            self._markets = self.ex.load_markets()
        return [b for b in bases if self.symbol(b) in self._markets]

    def _fetch(self, base: str, since_ms: Optional[int], limit: int) -> pd.DataFrame:
        rows = self.ex.fetch_ohlcv(self.symbol(base), "1h", since=since_ms, limit=limit)
        return _frame(rows)

    def refresh(self, base: str, now: pd.Timestamp) -> Optional[pd.DataFrame]:
        last_closed_open = now.floor("h") - HOUR
        df = self.candles.get(base)
        try:
            if df is None or len(df) < self.history_hours - 50:
                start = last_closed_open - pd.Timedelta(hours=self.history_hours)
                parts, since = [], int(start.timestamp() * 1000)
                while True:
                    part = self._fetch(base, since, 1000)
                    if part.empty:
                        break
                    parts.append(part)
                    if part.index[-1] >= last_closed_open or len(part) < 2:
                        break
                    since = int((part.index[-1] + HOUR).timestamp() * 1000)
                    time.sleep(0.2)
                df = pd.concat(parts) if parts else None
            else:
                new = self._fetch(base, int((df.index[-1] - 3 * HOUR).timestamp() * 1000), 50)
                df = pd.concat([df, new])
        except Exception as exc:                       # network hiccup: keep the old candles
            log.warning("candles for %s unavailable: %s", base, exc)
            return self.candles.get(base)
        if df is None or df.empty:
            return None
        df = df[~df.index.duplicated(keep="last")].sort_index()
        df = df[df.index <= last_closed_open].iloc[-(self.history_hours + 50):]   # closed candles only
        self.candles[base] = df
        return df

    def bar(self, base: str, t_bar: pd.Timestamp) -> Optional[pd.Series]:
        df = self.candles.get(base)
        if df is None or t_bar not in df.index:
            return None
        return df.loc[t_bar]

    def funding(self, base: str, t_close: pd.Timestamp) -> Optional[float]:
        """Current funding rate at a settlement hour (00/08/16 UTC on most exchanges), else None."""
        if t_close.hour % 8 != 0:
            return None
        try:
            return float(self.ex.fetch_funding_rate(self.symbol(base)).get("fundingRate") or 0.0)
        except Exception:
            return None

    def features(self, base: str, t_bar: pd.Timestamp) -> Optional[pd.Series]:
        df = self.candles.get(base)
        if df is None or len(df) < 2200 or df.index[-1] != t_bar:
            return None
        return compute(df).iloc[-1]

    def feature_frame(self, base: str) -> Optional[pd.DataFrame]:
        df = self.candles.get(base)
        return None if df is None else compute(df)


class HistoricalData:
    """Backtest source: precomputed candles + features from CSV files (datetime,open,high,low,close)."""

    def __init__(self, frames: Dict[str, pd.DataFrame], funding: Optional[Dict[str, pd.Series]] = None) -> None:
        self.fund = {b: s.groupby(s.index.floor("h")).sum() for b, s in (funding or {}).items()}
        self.df = {b: d for b, d in frames.items()}
        self.f = {b: compute(d) for b, d in frames.items()}
        self.pos = {b: {t: i for i, t in enumerate(d.index)} for b, d in frames.items()}

    @classmethod
    def from_csv_dir(cls, path: str, bases: List[str]) -> "HistoricalData":
        frames, funding = {}, {}
        for b in bases:
            ff = Path(path) / f"{b}_funding.csv"
            if ff.exists():
                fs = pd.read_csv(ff, parse_dates=["datetime"]).set_index("datetime")["rate"].astype(float)
                if fs.index.tz is None:
                    fs.index = fs.index.tz_localize("UTC")
                funding[b] = fs
            for name in (f"{b}_perp_1h.csv", f"{b}_1h.csv", f"{b}.csv"):
                f = Path(path) / name
                if f.exists():
                    d = pd.read_csv(f, parse_dates=["datetime"]).set_index("datetime")[["open", "high", "low", "close"]]
                    d = d.astype(float)
                    if d.index.tz is None:
                        d.index = d.index.tz_localize("UTC")
                    frames[b] = d[~d.index.duplicated()].sort_index().asfreq("1h").ffill()
                    break
        return cls(frames, funding)

    def funding(self, base: str, t_close: pd.Timestamp) -> Optional[float]:
        s = self.fund.get(base)
        if s is None:
            return None
        v = s.get(t_close)
        return None if v is None else float(v)

    def available(self, bases: List[str]) -> List[str]:
        return [b for b in bases if b in self.df]

    def refresh(self, base: str, now: pd.Timestamp):
        return self.df.get(base)

    def bar(self, base: str, t_bar: pd.Timestamp) -> Optional[pd.Series]:
        i = self.pos.get(base, {}).get(t_bar)
        return None if i is None else self.df[base].iloc[i]

    def features(self, base: str, t_bar: pd.Timestamp) -> Optional[pd.Series]:
        i = self.pos.get(base, {}).get(t_bar)
        if i is None or i < 2200:
            return None
        return self.f[base].iloc[i]

    def feature_frame(self, base: str) -> Optional[pd.DataFrame]:
        return self.f.get(base)
