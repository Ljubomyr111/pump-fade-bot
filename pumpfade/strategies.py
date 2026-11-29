"""Entry rules and exit levels of the three short strategies."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from pumpfade.config import StrategyCfg


@dataclass
class Signal:
    strategy: str
    base: str
    t_bar: pd.Timestamp          # open time of the candle that triggered (decision at t_bar + 1h)
    price: float                 # close of that candle (reference entry)
    stop_pct: float
    take_pct: float
    risk_per_trade: float
    info: str

    @property
    def sl(self) -> float:
        return self.price * (1 + self.stop_pct)

    @property
    def tp(self) -> float:
        return self.price * (1 - self.take_pct)


def check(s: StrategyCfg, base: str, t_bar: pd.Timestamp, row: pd.Series, btc_down: bool) -> Optional[Signal]:
    """row = features of the just-closed candle of `base`; returns a SHORT signal or None."""
    if not btc_down or not bool(row.get("down", False)):
        return None
    dvol = float(row["dvol"])
    if not np.isfinite(dvol) or dvol <= 0:
        return None
    if s.kind == "pump":
        ok = row["r24low"] >= s.trigger
    elif s.kind == "breakdown":
        ok = row["r24high"] <= -s.trigger
    elif s.kind == "trend":
        ok = (t_bar + pd.Timedelta(hours=1)).hour == s.hour_utc
    else:
        raise ValueError(f"unknown strategy kind {s.kind}")
    if not ok:
        return None
    return Signal(strategy=s.name, base=base, t_bar=t_bar, price=float(row["close"]), stop_pct=s.sl_vol * dvol,
                  take_pct=s.tp_vol * dvol, risk_per_trade=s.risk_per_trade,
                  info=f"24h from low {row['r24low']:+.1%}, from high {row['r24high']:+.1%}, 30d {row['ret30']:+.1%}, "
                       f"daily vol {dvol:.1%}")
