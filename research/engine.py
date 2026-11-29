"""Unified research engine: signals -> vol-normalised SL/TP grid outcomes -> train/test + random baseline."""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

import os

# Hourly funding rates from a Walt (Telegram Wallet perps) snapshot, Nov-2026 (+ = longs pay shorts).
# FUNDING=walt reproduces the original study; default "none" ignores funding (more conservative, see RESEARCH.md).
WALT_FUNDING = {"1000BONK": 9.6e-05, "1000PEPE": 9.6e-05, "AAVE": 9.6e-05, "ADA": -8e-06, "APT": 2.4e-05, "ARB": 9.6e-05, "ASTER": 9.6e-05, "AVAX": 4.8e-05, "BCH": 9.6e-05, "BNB": 9.6e-05, "BTC": 9.6e-05, "CRV": -0.000552, "DOGE": 9.6e-05, "DOT": -9.6e-05, "ENA": 9.6e-05, "ETH": 8e-05, "FARTCOIN": 9.6e-05, "FIL": 9.6e-05, "HBAR": 9.6e-05, "JUP": -0.000296, "LDO": 9.6e-05, "LINK": 8e-05, "MON": -0.000152, "NEAR": 9.6e-05, "ONDO": 9.6e-05, "OP": 9.6e-05, "PENGU": 9.6e-05, "POL": 9.6e-05, "PUMP": 9.6e-05, "PYTH": -0.000224, "SEI": 9.6e-05, "SOL": 9.6e-05, "SUI": 9.6e-05, "TAO": 9.6e-05, "TRUMP": -0.00012, "TRX": -7.2e-05, "UNI": 9.6e-05, "VIRTUAL": 9.6e-05, "WIF": 9.6e-05, "WLD": 9.6e-05, "WLFI": -0.000824, "XLM": 2.4e-05, "XPL": 9.6e-05, "XRP": 9.6e-05, "ZEC": 9.6e-05, "ZRO": 9.6e-05}
FUNDING_MODE = os.environ.get("FUNDING", "none")
D = Path(__import__("os").environ.get("PRICES_DIR", "var/prices"))
SHIT = ["TRUMP", "WLFI", "PUMP", "WLD", "OP", "ARB", "ENA", "ZRO", "ASTER", "SEI", "1000PEPE", "FARTCOIN", "WIF",
        "1000BONK", "PENGU", "VIRTUAL", "JUP", "XPL", "MON", "LDO", "ONDO", "PYTH"]
ALTS = ["APT", "AVAX", "CRV", "DOGE", "DOT", "FIL", "NEAR", "POL", "SUI", "TAO", "BTC", "AAVE", "ADA", "BCH", "BNB",
        "ETH", "LINK", "SOL", "TRX", "UNI", "XLM", "XRP", "ZEC", "HBAR"]
FEE, SLIP, H = 0.0009, 0.0005, 168
COST = 2 * (FEE + SLIP)
A = np.round(np.arange(0.5, 4.01, 0.25), 2)     # SL multiples of daily vol
B = np.round(np.arange(0.5, 8.01, 0.25), 2)     # TP multiples of daily vol
SPLIT = pd.Timestamp("2026-01-01", tz="UTC")
END = pd.Timestamp("2026-11-22", tz="UTC")


def load(b):
    for n in (f"{b}_perp_1h.csv", f"{b}_1h.csv"):
        f = D / n
        if f.exists():
            df = pd.read_csv(f, parse_dates=["datetime"]).set_index("datetime")[["open", "high", "low", "close"]].astype(float)
            df = df[~df.index.duplicated()].sort_index()
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
            return df.asfreq("1h").ffill()
    return None


def features(df):
    f = pd.DataFrame(index=df.index)
    c = df.close
    f["r24low"] = c / df.low.rolling(24).min() - 1
    f["r24high"] = c / df.high.rolling(24).max() - 1
    f["ret30"] = c.pct_change(720)
    f["ret90"] = c.pct_change(2160)
    c4 = c.resample("4h", label="right", closed="right").last()
    f["ema30"] = c4.ewm(span=180, adjust=False).mean().reindex(df.index, method="ffill")
    f["dvol"] = np.log(c).diff().rolling(720, min_periods=240).std().shift(1) * np.sqrt(24)
    f["close"] = c
    return f


class Coin:
    def __init__(self, b):
        self.b = b
        self.df = load(b)
        self.f = features(self.df)
        self.fr = WALT_FUNDING.get(b, 0.0) if FUNDING_MODE == "walt" else 0.0
        self.o, self.h, self.l, self.c = (self.df[k].to_numpy() for k in ("open", "high", "low", "close"))
        self.idx = self.df.index

    def regime(self, kind):
        f = self.f
        down = (f.close < f.ema30) & (f.ret30 < 0)
        up = (f.close > f.ema30) & (f.ret30 > 0)
        return {"none": pd.Series(True, index=f.index), "down": down, "up": up,
                "down90": down & (f.ret90 < -0.2), "up90": up & (f.ret90 > 0.2)}[kind].to_numpy()

    def outcomes(self, i, side):
        """matrix [len(A), len(B)] net return for entry at open of bar i+1."""
        dv = self.f.dvol.iat[i]
        fut = slice(i + 1, i + 1 + H)
        o, h, l, c = self.o[fut], self.h[fut], self.l[fut], self.c[fut]
        n = len(o)
        if n < H or not np.isfinite(dv) or dv <= 0:
            return None
        e = o[0]
        if side < 0:
            adv, fav, oadv = np.maximum.accumulate(h / e - 1), np.maximum.accumulate(1 - l / e), o / e - 1
        else:
            adv, fav, oadv = np.maximum.accumulate(1 - l / e), np.maximum.accumulate(h / e - 1), 1 - o / e
        s = A * dv
        t = B * dv
        isl = np.searchsorted(adv, s)                 # first bar adverse >= s
        itp = np.searchsorted(fav, t)
        final = side * (c[-1] / e - 1)
        sl_ret = np.where(isl < n, -np.maximum(s, oadv[np.minimum(isl, n - 1)]), 0.0)
        ISL, ITP = isl[:, None], itp[None, :]
        stop_first = (ISL < n) & (ISL <= ITP)
        tp_hit = (~stop_first) & (ITP < n)
        ret = np.where(stop_first, sl_ret[:, None], np.where(tp_hit, t[None, :], final))
        hours = np.where(stop_first, ISL + 1, np.where(tp_hit, ITP + 1, n))
        return ret - COST - side * self.fr * hours, hours


def pick_events(coin, mask, sep_h=72, start=None, end=END):
    idx = np.flatnonzero(mask)
    out, last = [], -10**9
    for i in idx:
        if i < 2200 or i + H + 1 >= len(coin.idx):
            continue
        t = coin.idx[i]
        if t > end or (start is not None and t < start):
            continue
        if i - last >= sep_h:
            out.append(i)
            last = i
    return out


def evaluate(coins, make_mask, side, sep_h=72, label=""):
    """returns DataFrame of events and stacked outcome matrices (ret, hours)."""
    rows, R, Hh = [], [], []
    for c in coins:
        m = make_mask(c)
        for i in pick_events(c, m, sep_h):
            r = c.outcomes(i, side)
            if r is None:
                continue
            rows.append(dict(sym=c.b, t=c.idx[i], i=i, dvol=c.f.dvol.iat[i]))
            R.append(r[0]); Hh.append(r[1])
    ev = pd.DataFrame(rows)
    return ev, np.stack(R) if R else None, np.stack(Hh) if Hh else None


def r_units(ret, ev):
    """convert net return to R (units of risk = SL distance + costs)."""
    s = A[None, :, None] * ev.dvol.to_numpy()[:, None, None]
    return ret / (s + COST)
