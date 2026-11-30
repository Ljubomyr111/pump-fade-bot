"""Indicators. One vectorised function used by BOTH the live bot and the backtest, so they cannot drift apart.

Input: 1h candles indexed by candle OPEN time (UTC), columns open/high/low/close.
Row t describes the candle that opened at t and closed at t+1h; every value in row t is known at t+1h.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def compute(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l = df["close"], df["high"], df["low"]
    f = pd.DataFrame(index=df.index)
    f["close"] = c
    f["r24low"] = c / l.rolling(24).min() - 1          # rise from the lowest low of the last 24 candles
    f["r24high"] = c / h.rolling(24).max() - 1         # fall from the highest high of the last 24 candles
    f["ret30"] = c.pct_change(720)                     # 30-day return
    c4 = c.resample("4h", label="right", closed="right").last()
    f["ema30"] = c4.ewm(span=180, adjust=False).mean().reindex(df.index, method="ffill")   # 30-day EMA on 4h
    lr = np.log(c).diff()
    f["dvol"] = lr.rolling(720, min_periods=240).std().shift(1) * np.sqrt(24)          # daily volatility
    f["down"] = (c < f["ema30"]) & (f["ret30"] < 0)
    f["up"] = (c > f["ema30"]) & (f["ret30"] > 0)       # rising market: used to switch the second (long) bot on
    return f
