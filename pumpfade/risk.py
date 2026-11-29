"""Position sizing and leverage."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Size:
    notional: float
    leverage: int
    margin: float
    risk_usd: float


def size(equity: float, risk_per_trade: float, stop_pct: float, taker_fee: float, slippage: float,
         maint_margin: float, max_leverage: int, exch_max_leverage: int = 125) -> Size:
    """Risk `risk_per_trade` of equity if the stop is hit (fees + slippage included).
    Leverage keeps liquidation at least ~2x farther than the stop: lev <= 1 / (2*stop + maintenance margin)."""
    risk_usd = equity * risk_per_trade
    notional = risk_usd / (stop_pct + 2 * (taker_fee + slippage))
    lev = int(1.0 / (2 * stop_pct + maint_margin))
    lev = max(1, min(lev, max_leverage, exch_max_leverage))
    return Size(notional=notional, leverage=lev, margin=notional / lev, risk_usd=risk_usd)
