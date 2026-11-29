"""Brokers. PaperBroker simulates fills on real candles; LiveBroker sends real orders through ccxt.

Both keep SHORT positions only. Exit orders (stop-loss and take-profit) live ON THE EXCHANGE in live mode,
so a crash or a lost connection never leaves a position without a stop.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

import pandas as pd

log = logging.getLogger(__name__)


@dataclass
class Position:
    base: str
    strategy: str
    entry: float
    qty: float
    leverage: int
    margin: float
    sl: float
    tp: float
    opened_at: str                  # ISO time
    risk_usd: float
    fees: float = 0.0
    funding: float = 0.0            # funding received (+) / paid (-) while open (paper only; exchange books it live)
    order_ids: Dict[str, str] = field(default_factory=dict)

    @property
    def notional(self) -> float:
        return self.entry * self.qty

    def to_dict(self) -> Dict:
        return asdict(self)


def short_pnl(p: Position, exit_price: float, taker_fee: float) -> float:
    return (p.entry - exit_price) * p.qty - p.fees - exit_price * p.qty * taker_fee


class PaperBroker:
    def __init__(self, cash: float, taker_fee: float, slippage: float) -> None:
        self.cash = float(cash)
        self.taker_fee = taker_fee
        self.slippage = slippage
        self.positions: Dict[str, Position] = {}

    # state -----------------------------------------------------------
    def dump(self) -> Dict:
        return {"cash": self.cash, "positions": {b: p.to_dict() for b, p in self.positions.items()}}

    def restore(self, d: Dict) -> None:
        self.cash = float(d.get("cash", self.cash))
        self.positions = {b: Position(**p) for b, p in d.get("positions", {}).items()}

    # queries ---------------------------------------------------------
    def equity(self, prices: Optional[Dict[str, float]] = None) -> float:
        eq = self.cash
        for b, p in self.positions.items():
            px = (prices or {}).get(b, p.entry)
            eq += p.margin + (p.entry - px) * p.qty
        return eq

    def used_margin(self) -> float:
        return sum(p.margin for p in self.positions.values())

    # actions ---------------------------------------------------------
    def open_short(self, base: str, strategy: str, price: float, notional: float, leverage: int,
                   stop_pct: float, take_pct: float, risk_usd: float, t: pd.Timestamp, symbol: str = "") -> Optional[Position]:
        fill = price * (1 - self.slippage)              # selling: slippage lowers the price
        qty = notional / fill
        fee = notional * self.taker_fee
        margin = notional / leverage
        if margin + fee > self.cash:
            return None
        self.cash -= margin + fee
        p = Position(base=base, strategy=strategy, entry=fill, qty=qty, leverage=leverage, margin=margin,
                     sl=fill * (1 + stop_pct), tp=fill * (1 - take_pct), opened_at=t.isoformat(), risk_usd=risk_usd,
                     fees=fee)
        self.positions[base] = p
        return p

    def close(self, base: str, price: float, reason: str, t: pd.Timestamp, symbol: str = "") -> Optional[Dict]:
        p = self.positions.pop(base, None)
        if p is None:
            return None
        exit_px = price * (1 + self.slippage)
        pnl = short_pnl(p, exit_px, self.taker_fee)
        self.cash += p.margin + pnl + p.fees           # fees were taken at entry, funding was booked as it came
        pnl += p.funding
        return {**p.to_dict(), "exit": exit_px, "reason": reason, "closed_at": t.isoformat(), "pnl_usd": pnl,
                "r": pnl / p.risk_usd if p.risk_usd else None}

    def apply_funding(self, base: str, rate: float, price: float) -> None:
        """Positive rate: longs pay shorts -> our short receives rate x position value."""
        p = self.positions.get(base)
        if p is None:
            return
        amt = rate * p.qty * price
        p.funding += amt
        self.cash += amt

    def on_candle(self, base: str, t_close: pd.Timestamp, o: float, h: float, l: float, c: float) -> Optional[Dict]:
        """Exit check on a closed candle: stop first (conservative), gaps fill at the open."""
        p = self.positions.get(base)
        if p is None:
            return None
        if h >= p.sl:
            return self.close(base, o if o > p.sl else p.sl, "stop_loss", t_close)
        if l <= p.tp:
            return self.close(base, o if o < p.tp else p.tp, "take_profit", t_close)
        return None

    def sync(self) -> List[Dict]:
        return []


class LiveBroker:
    """Real orders via ccxt (USDT-margined perpetuals, isolated margin)."""

    def __init__(self, exchange, quote: str, taker_fee: float, default_mmr: float = 0.05) -> None:
        self.ex = exchange
        self.quote = quote
        self.taker_fee = taker_fee
        self.default_mmr = default_mmr
        self.positions: Dict[str, Position] = {}
        self.markets = exchange.load_markets()

    @classmethod
    def from_config(cls, cfg) -> "LiveBroker":
        import ccxt
        key, secret = cfg.secrets.get("EXCHANGE_API_KEY"), cfg.secrets.get("EXCHANGE_API_SECRET")
        if not key or not secret:
            raise SystemExit("mode: live needs EXCHANGE_API_KEY and EXCHANGE_API_SECRET in .env")
        params = {"apiKey": key, "secret": secret, "enableRateLimit": True, "options": {"defaultType": "swap"}}
        if cfg.secrets.get("EXCHANGE_API_PASSWORD"):
            params["password"] = cfg.secrets["EXCHANGE_API_PASSWORD"]
        ex = getattr(ccxt, cfg.exchange_id)(params)
        if cfg.sandbox:
            ex.set_sandbox_mode(True)
        return cls(ex, cfg.quote, cfg.taker_fee)

    def symbol(self, base: str) -> str:
        return f"{base}/{self.quote}:{self.quote}"

    # state -----------------------------------------------------------
    def dump(self) -> Dict:
        return {"positions": {b: p.to_dict() for b, p in self.positions.items()}}

    def restore(self, d: Dict) -> None:
        self.positions = {b: Position(**p) for b, p in d.get("positions", {}).items()}

    # queries ---------------------------------------------------------
    def equity(self, prices=None) -> float:
        bal = self.ex.fetch_balance()
        return float((bal.get("total") or {}).get(self.quote) or 0.0)

    def used_margin(self) -> float:
        return sum(p.margin for p in self.positions.values())

    def market_limits(self, base: str) -> Dict:
        m = self.markets[self.symbol(base)]
        lev = ((m.get("limits") or {}).get("leverage") or {}).get("max") or 20
        mmr = m.get("maintenanceMarginRate") or (m.get("info") or {}).get("maintMarginPercent") or self.default_mmr
        try:
            mmr = float(mmr)
            mmr = mmr / 100 if mmr > 0.5 else mmr
        except (TypeError, ValueError):
            mmr = self.default_mmr
        return {"max_leverage": int(lev), "mmr": max(mmr, 0.01), "min_amount": ((m.get("limits") or {}).get("amount") or {}).get("min"),
                "min_cost": ((m.get("limits") or {}).get("cost") or {}).get("min")}

    # actions ---------------------------------------------------------
    def open_short(self, base: str, strategy: str, price: float, notional: float, leverage: int,
                   stop_pct: float, take_pct: float, risk_usd: float, t: pd.Timestamp, symbol: str = "") -> Optional[Position]:
        sym = self.symbol(base)
        for fn, args in (("set_margin_mode", ("isolated", sym)), ("set_leverage", (leverage, sym))):
            try:
                getattr(self.ex, fn)(*args)
            except Exception as exc:                       # already set / not supported: not fatal
                log.info("%s %s: %s", fn, sym, exc)
        cs = float(self.markets[sym].get("contractSize") or 1.0)       # OKX/Gate trade in contracts
        amount = float(self.ex.amount_to_precision(sym, notional / price / cs))
        lim = self.market_limits(base)
        if amount <= 0 or (lim["min_amount"] and amount < lim["min_amount"]) or (lim["min_cost"] and amount * cs * price < lim["min_cost"]):
            log.warning("%s: order too small (amount %s, notional %.2f)", sym, amount, notional)
            return None
        order = self.ex.create_order(sym, "market", "sell", amount)
        fill = float(order.get("average") or order.get("price") or self.ex.fetch_ticker(sym)["last"])
        filled = float(order.get("filled") or amount)          # in contracts
        sl_px = float(self.ex.price_to_precision(sym, fill * (1 + stop_pct)))
        tp_px = float(self.ex.price_to_precision(sym, fill * (1 - take_pct)))
        ids = {"entry": str(order.get("id"))}
        try:
            sl_o = self.ex.create_order(sym, "market", "buy", filled, None, {"stopLossPrice": sl_px, "reduceOnly": True})
            ids["sl"] = str(sl_o.get("id"))
        except Exception as exc:                           # never keep a position without a stop
            log.error("%s: stop-loss order failed (%s) - closing the position", sym, exc)
            self.ex.create_order(sym, "market", "buy", filled, None, {"reduceOnly": True})
            return None
        try:
            tp_o = self.ex.create_order(sym, "market", "buy", filled, None, {"takeProfitPrice": tp_px, "reduceOnly": True})
            ids["tp"] = str(tp_o.get("id"))
        except Exception as exc:
            log.warning("%s: take-profit order failed (%s); the bot will close at TP by itself", sym, exc)
        qty = filled * cs
        fee = qty * fill * self.taker_fee
        p = Position(base=base, strategy=strategy, entry=fill, qty=qty, leverage=leverage,
                     margin=qty * fill / leverage, sl=sl_px, tp=tp_px, opened_at=t.isoformat(),
                     risk_usd=risk_usd, fees=fee, order_ids=ids)
        self.positions[base] = p
        return p

    def close(self, base: str, price: float, reason: str, t: pd.Timestamp, symbol: str = "") -> Optional[Dict]:
        p = self.positions.get(base)
        if p is None:
            return None
        sym = self.symbol(base)
        open_qty = self._exchange_qty(base)
        if open_qty > 0:
            cs = float(self.markets[sym].get("contractSize") or 1.0)
            amt = float(self.ex.amount_to_precision(sym, open_qty / cs))
            o = self.ex.create_order(sym, "market", "buy", amt, None, {"reduceOnly": True})
            price = float(o.get("average") or price)
        self._cancel_all(sym)
        self.positions.pop(base, None)
        pnl = short_pnl(p, price, self.taker_fee)
        return {**p.to_dict(), "exit": price, "reason": reason, "closed_at": t.isoformat(), "pnl_usd": pnl,
                "r": pnl / p.risk_usd if p.risk_usd else None}

    def apply_funding(self, base: str, rate: float, price: float) -> None:
        pass                                               # the exchange books funding itself

    def on_candle(self, base, t_close, o, h, l, c) -> Optional[Dict]:
        """Exchange orders do the work; if the TP order could not be placed, close at TP ourselves."""
        p = self.positions.get(base)
        if p and "tp" not in p.order_ids and l <= p.tp:
            return self.close(base, c, "take_profit", t_close)
        return None

    def sync(self) -> List[Dict]:
        """Positions closed on the exchange (stop / take-profit / liquidation) -> records."""
        out = []
        for base, p in list(self.positions.items()):
            if self._exchange_qty(base) > 0:
                continue
            sym = self.symbol(base)
            exit_px, reason = p.entry, "closed_on_exchange"
            try:
                trades = self.ex.fetch_my_trades(sym, since=int(pd.Timestamp(p.opened_at).timestamp() * 1000))
                buys = [tr for tr in trades if tr.get("side") == "buy"]
                if buys:
                    exit_px = float(buys[-1]["price"])
                    reason = "stop_loss" if exit_px >= p.entry else "take_profit"
            except Exception as exc:
                log.warning("trades for %s unavailable: %s", sym, exc)
            self._cancel_all(sym)
            self.positions.pop(base, None)
            pnl = short_pnl(p, exit_px, self.taker_fee)
            out.append({**p.to_dict(), "exit": exit_px, "reason": reason, "closed_at": pd.Timestamp.now(tz="UTC").isoformat(),
                        "pnl_usd": pnl, "r": pnl / p.risk_usd if p.risk_usd else None})
        return out

    def _exchange_qty(self, base: str) -> float:
        sym = self.symbol(base)
        try:
            for pos in self.ex.fetch_positions([sym]):
                if pos.get("symbol") == sym:
                    return abs(float(pos.get("contracts") or 0)) * float(pos.get("contractSize") or 1)
        except Exception as exc:
            log.warning("positions for %s unavailable: %s", sym, exc)
            return self.positions[base].qty if base in self.positions else 0.0   # unknown -> assume still open
        return 0.0

    def _cancel_all(self, sym: str) -> None:
        try:
            self.ex.cancel_all_orders(sym)
        except Exception as exc:
            log.info("cancel orders %s: %s", sym, exc)
