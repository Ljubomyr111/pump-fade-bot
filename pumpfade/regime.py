"""Market regime switch with confirmation, so the second bot is not flipped on and off every few hours.

Raw signal each hour: BTC "up" = close above its 30-day EMA and 30-day return > 0 (mirror of the short filter).
The switch turns ON only after the raw signal has been "up" for `confirm_hours` in a row, and OFF only after
it has been "not up" for `confirm_hours` in a row. On 2025-01..2026-11 BTC data: 48 h -> 26 switches, ~39% of time on.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import pandas as pd


@dataclass
class RegimeSwitch:
    confirm_hours: int = 48
    on: bool = False
    run: int = 0                     # how many hours in a row the raw signal has disagreed with the current state
    since: Optional[str] = None      # when the current state started

    def update(self, t: pd.Timestamp, up_raw: bool) -> Optional[str]:
        """Feed one closed hour. Returns "on" / "off" when the state flips, else None."""
        if bool(up_raw) == self.on:
            self.run = 0
            return None
        self.run += 1
        if self.run < self.confirm_hours:
            return None
        self.on, self.run, self.since = bool(up_raw), 0, pd.Timestamp(t).isoformat()
        return "on" if self.on else "off"

    def dump(self) -> Dict:
        return {"on": self.on, "run": self.run, "since": self.since}

    def restore(self, st: Dict) -> None:
        self.on, self.run, self.since = bool(st.get("on", False)), int(st.get("run", 0)), st.get("since")


def bull_windows(up: pd.Series, confirm_hours: int = 48) -> List[Tuple[pd.Timestamp, pd.Timestamp]]:
    """Periods in which the switch would have been ON, from an hourly boolean series (index = candle close time)."""
    sw, out, start = RegimeSwitch(confirm_hours), [], None
    for t, v in up.items():
        flip = sw.update(t, bool(v))
        if flip == "on":
            start = t
        elif flip == "off" and start is not None:
            out.append((start, t))
            start = None
    if start is not None:
        out.append((start, up.index[-1]))
    return out
