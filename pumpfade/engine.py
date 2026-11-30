"""The bot: one step per closed 1h candle. Same code runs live, on paper and in the backtest."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from pumpfade import news_veto, risk, strategies
from pumpfade.regime import RegimeSwitch

log = logging.getLogger("pumpfade")
HOUR = pd.Timedelta(hours=1)


class Bot:
    def __init__(self, cfg, data, broker, notifier=None, persist: bool = True, use_llm: bool = True,
                 bull_bot=None) -> None:
        self.cfg, self.data, self.broker = cfg, data, broker
        self.bull_bot = bull_bot                                   # optional PassivbotController (bullbot.py)
        self.regime = RegimeSwitch(int((cfg.bull_bot or {}).get("confirm_hours", 48)))
        self._regime_warm = False
        self.notifier = notifier
        self.persist = persist
        self.use_llm = use_llm and bool(cfg.llm.get("enabled"))
        self.live = broker.__class__.__name__ == "LiveBroker"
        self.coins = data.available(cfg.coins())
        markets = getattr(broker, "markets", None)                 # live: only coins the exchange lists
        self.tradable = {b for b in self.coins if markets is None or broker.symbol(b) in markets}
        self.last_signal: Dict[str, str] = {}
        self.day_pnl: Dict[str, float] = {}
        self.day_start: Dict[str, float] = {}
        self.closed: List[Dict] = []
        self.equity_curve: List[tuple] = []
        self.last_step: Optional[str] = None
        if persist:
            for k in ("state", "logs", "reports"):
                Path(cfg.paths[k]).mkdir(parents=True, exist_ok=True)
            self._load()

    # ------------------------------------------------------------------ persistence
    @property
    def _state_file(self) -> Path:
        return Path(self.cfg.paths["state"]) / f"state_{self.cfg.mode}.json"

    def _load(self) -> None:
        if not self._state_file.exists():
            return
        st = json.loads(self._state_file.read_text(encoding="utf-8"))
        self.broker.restore(st.get("broker", {}))
        self.last_signal = st.get("last_signal", {})
        self.day_pnl, self.day_start = st.get("day_pnl", {}), st.get("day_start", {})
        self.closed = st.get("closed", [])
        self.last_step = st.get("last_step")
        self.regime.restore(st.get("regime", {}))

    def _save(self) -> None:
        if not self.persist:
            return
        st = {"broker": self.broker.dump(), "last_signal": self.last_signal, "day_pnl": self.day_pnl,
              "day_start": self.day_start, "closed": self.closed[-1000:], "last_step": self.last_step,
              "regime": self.regime.dump()}
        tmp = self._state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
        tmp.replace(self._state_file)

    def _event(self, kind: str, text: str, **kw) -> None:
        log.info(text)
        if self.persist:
            with (Path(self.cfg.paths["logs"]) / "journal.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": pd.Timestamp.now(tz="UTC").isoformat(), "event": kind, "text": text, **kw},
                                   default=str) + "\n")
        if self.notifier and kind in ("open", "close", "error", "start", "regime"):
            self.notifier.send(text)

    # ------------------------------------------------------------------ one candle
    def step(self, now: pd.Timestamp) -> None:
        t_close = now.floor("h")
        t_bar = t_close - HOUR
        for b in self.coins:
            self.data.refresh(b, now)
        prices: Dict[str, float] = {}
        # 1) exits on the candle that just closed
        for b in list(self.broker.positions):
            bar = self.data.bar(b, t_bar)
            if bar is None:
                continue
            prices[b] = float(bar["close"])
            rec = self.broker.on_candle(b, t_close, float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"]))
            p = self.broker.positions.get(b)
            if rec is None and p is not None and t_close - pd.Timestamp(p.opened_at) >= pd.Timedelta(hours=self.cfg.max_hold_hours):
                rec = self.broker.close(b, float(bar["close"]), "time_stop", t_close)
            if rec:
                self._closed(rec, t_close)
        for rec in self.broker.sync():
            self._closed(rec, t_close)
        for b in list(self.broker.positions):                 # funding (paper/backtest; exchanges book it live)
            rate = self.data.funding(b, t_close) if hasattr(self.data, "funding") else None
            if rate:
                self.broker.apply_funding(b, rate, prices.get(b, self.broker.positions[b].entry))
        equity = self.broker.equity(prices)
        self.equity_curve.append((t_close, equity))
        # 2) entries
        btc = self.data.features(self.cfg.filter_symbol, t_bar)
        btc_down = bool(btc is not None and bool(btc["down"]))
        if btc is not None and self.regime.since is None and not self._regime_warm:
            self._warm_regime(t_bar)
        if btc is not None:                                    # rising-market switch for the second bot
            flip = self.regime.update(t_close, bool(btc.get("up", False)))
            if flip:
                self._event("regime", f"MARKET REGIME: rising market {'STARTED' if flip == 'on' else 'ENDED'} "
                                      f"(BTC {'above' if flip == 'on' else 'no longer above'} its 30-day EMA "
                                      f"for {self.regime.confirm_hours} h)")
        if self.bull_bot is not None:
            try:
                msg = self.bull_bot.apply(self.regime.on)
                if msg:
                    self._event("regime", msg)
            except Exception as exc:
                self._event("error", f"bull_bot: {exc}")
        day = t_close.strftime("%Y-%m-%d")
        start_eq = self.day_start.setdefault(day, equity)
        blocked = self.day_pnl.get(day, 0.0) <= -self.cfg.daily_loss_limit * start_eq
        if btc_down:
            for s in self.cfg.enabled:
                for b in self.cfg.universe(s.universe):
                    if b not in self.tradable:
                        continue
                    row = self.data.features(b, t_bar)
                    if row is None:
                        continue
                    sig = strategies.check(s, b, t_bar, row, btc_down)
                    if sig is None:
                        continue
                    key = f"{s.name}|{b}"
                    last = self.last_signal.get(key)
                    if last and t_close - pd.Timestamp(last) < pd.Timedelta(hours=s.cooldown_hours):
                        continue
                    self.last_signal[key] = t_close.isoformat()
                    self._enter(sig, t_close, equity, blocked)
        self.last_step = t_close.isoformat()
        self._save()
        if self.persist:
            self._report(equity)

    def _warm_regime(self, t_bar: pd.Timestamp) -> None:
        """First start: replay the last 30 days of BTC so the switch starts in the right state, not 'off'."""
        self._regime_warm = True
        ff = self.data.feature_frame(self.cfg.filter_symbol) if hasattr(self.data, "feature_frame") else None
        if ff is None:
            return
        ff = ff[(ff.index < t_bar) & (ff.index >= t_bar - 720 * HOUR)].dropna(subset=["ret30"])
        for t, up in ff["up"].items():
            self.regime.update(t + HOUR, bool(up))

    def _enter(self, sig: strategies.Signal, t_close: pd.Timestamp, equity: float, blocked: bool) -> None:
        b = sig.base
        head = (f"SIGNAL {sig.strategy} SHORT {b} @ {sig.price:.6g}  SL +{sig.stop_pct:.1%}  TP -{sig.take_pct:.1%}"
                f"  ({sig.info})")
        why = None
        if b in self.broker.positions:
            why = "already in a position on this coin"
        elif len(self.broker.positions) >= self.cfg.max_open:
            why = f"max {self.cfg.max_open} open positions"
        elif blocked:
            why = "daily loss limit reached"
        elif equity < 20:
            why = "equity too small"
        if why:
            self._event("skip", f"{head} -> skipped: {why}")
            return
        if self.use_llm:
            v = news_veto.check(self.cfg, b, sig.info, sig.stop_pct, sig.take_pct)
            if v.get("veto"):
                self._event("veto", f"{head} -> LLM VETO: {v.get('evidence', '')} ({v.get('reason', '')})", llm=v)
                return
        lim = self.broker.market_limits(b) if self.live else {"mmr": 0.05, "max_leverage": 50}
        sz = risk.size(equity, sig.risk_per_trade, sig.stop_pct, self.cfg.taker_fee, self.cfg.slippage, lim["mmr"],
                       self.cfg.max_leverage, lim["max_leverage"])
        if self.broker.used_margin() + sz.margin > equity * self.cfg.max_margin_share:
            self._event("skip", f"{head} -> skipped: not enough free margin for {sz.margin:.2f}$")
            return
        price = sig.price
        if self.live:
            try:
                price = float(self.broker.ex.fetch_ticker(self.cfg.symbol(b))["last"])
            except Exception:
                pass
        try:
            p = self.broker.open_short(b, sig.strategy, price, sz.notional, sz.leverage, sig.stop_pct, sig.take_pct,
                                       sz.risk_usd, t_close)
        except Exception as exc:
            self._event("error", f"{head} -> order failed: {exc}")
            return
        if p is None:
            self._event("skip", f"{head} -> order rejected (size/balance)")
            return
        self._event("open", f"OPEN {sig.strategy} SHORT {b} entry {p.entry:.6g} qty {p.qty:.6g} x{p.leverage} "
                            f"margin {p.margin:.2f}$ notional {p.notional:.2f}$ SL {p.sl:.6g} TP {p.tp:.6g} "
                            f"risk {sz.risk_usd:.2f}$", position=p.to_dict())

    def _closed(self, rec: Dict, t_close: pd.Timestamp) -> None:
        day = t_close.strftime("%Y-%m-%d")
        self.day_pnl[day] = self.day_pnl.get(day, 0.0) + rec["pnl_usd"]
        self.closed.append(rec)
        r = rec.get("r")
        self._event("close", f"CLOSE {rec['strategy']} SHORT {rec['base']} {rec['reason']}: {rec['pnl_usd']:+.2f}$"
                             + (f" ({r:+.2f}R)" if r is not None else ""), trade=rec)

    def _report(self, equity: float) -> None:
        lines = [f"# pump-fade-bot — {self.cfg.mode.upper()}", "",
                 f"Updated {pd.Timestamp.now(tz='UTC'):%Y-%m-%d %H:%M} UTC. Equity {equity:.2f} {self.cfg.quote}.", "",
                 f"Market regime: {'RISING (second bot on)' if self.regime.on else 'not rising (shorts allowed when BTC falls)'}"
                 f"{' since ' + self.regime.since[:16] if self.regime.since else ''}.", "",
                 "| Strategy | Closed | Win rate | Sum PnL | Avg R | Open now |", "|---|---|---|---|---|---|"]
        for s in self.cfg.strategies:
            cl = [c for c in self.closed if c["strategy"] == s.name]
            op = [b for b, p in self.broker.positions.items() if p.strategy == s.name]
            if not cl and not op and not s.enabled:
                continue
            win = f"{sum(c['pnl_usd'] > 0 for c in cl) / len(cl):.0%}" if cl else "–"
            rs = [c["r"] for c in cl if c.get("r") is not None]
            lines.append(f"| {s.name} | {len(cl)} | {win} | {sum(c['pnl_usd'] for c in cl):+.2f} | "
                         f"{(sum(rs) / len(rs)) if rs else 0:+.2f} | {', '.join(op) or '–'} |")
        (Path(self.cfg.paths["reports"]) / f"report_{self.cfg.mode}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ forever
    def run_forever(self) -> None:
        self._event("start", f"pump-fade-bot started in {self.cfg.mode.upper()} mode, "
                             f"strategies: {', '.join(s.name for s in self.cfg.enabled)}, {len(self.coins)} coins")
        while True:
            now = pd.Timestamp.now(tz="UTC")
            key = now.floor("h").isoformat()
            if now.minute >= 1 and key != self.last_step:      # 1 minute after the hour: candle closed everywhere
                try:
                    self.step(now)
                except Exception as exc:
                    log.exception("step failed")
                    self._event("error", f"step failed: {exc}")
                    self.last_step = key                       # do not retry the same hour in a tight loop
            time.sleep(20)
