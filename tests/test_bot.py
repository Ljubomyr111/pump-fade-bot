import numpy as np
import pandas as pd
import pytest

from pumpfade import config as cfgmod
from pumpfade import risk, strategies
from pumpfade.brokers import LiveBroker, PaperBroker
from pumpfade.engine import Bot
from pumpfade.features import compute
from pumpfade.market import HistoricalData


def candles(n=2600, drift=-0.0004, seed=0, pump_at=None, pump=0.12, start="2026-01-01"):
    rng = np.random.default_rng(seed)
    r = drift + 0.004 * rng.standard_normal(n)
    if pump_at is not None:
        r[pump_at - 6:pump_at] = np.log1p(pump) / 6
        r[pump_at:pump_at + 60] = -0.004
    c = 10 * np.exp(np.cumsum(r))
    o = np.concatenate([[c[0]], c[:-1]])
    idx = pd.date_range(start, periods=n, freq="1h", tz="UTC")
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * 0.999, "close": c}, index=idx)


@pytest.fixture
def cfg(tmp_path):
    c = cfgmod.load()
    c.paths = {k: tmp_path / k for k in ("state", "logs", "reports")}
    return c


def test_example_config_loads(cfg):
    assert cfg.mode == "paper" and [s.name for s in cfg.enabled] == ["s1_pump_fade"]
    assert cfg.enabled[0].risk_per_trade == 0.015
    assert "TRUMP" in cfg.universe("shitcoins") and "BTC" in cfg.universe("all")
    assert cfg.symbol("1000PEPE") == "1000PEPE/USDT:USDT"


def test_features_are_causal():
    df = candles()
    f_full = compute(df)
    f_cut = compute(df.iloc[:2300])
    cols = ["r24low", "r24high", "ret30", "dvol", "down"]
    pd.testing.assert_frame_equal(f_full[cols].iloc[2299:2300], f_cut[cols].iloc[-1:], check_exact=False)


def test_signal_rules(cfg):
    df = candles(pump_at=2500)
    f = compute(df)
    row = f.iloc[2499]
    s1 = cfg.enabled[0]
    sig = strategies.check(s1, "TRUMP", f.index[2499], row, btc_down=True)
    assert sig and sig.stop_pct == pytest.approx(0.75 * row.dvol) and sig.take_pct == pytest.approx(3 * row.dvol)
    assert sig.sl > sig.price > sig.tp
    assert strategies.check(s1, "TRUMP", f.index[2499], row, btc_down=False) is None


def test_sizing_risk_and_leverage():
    sz = risk.size(330, 0.02, 0.04, 0.0005, 0.0005, 0.05, 10)
    assert sz.risk_usd == pytest.approx(6.6)
    assert sz.notional == pytest.approx(6.6 / 0.042)
    assert sz.leverage == 7                                  # 1 / (0.08 + 0.05) = 7.7
    assert sz.margin == pytest.approx(sz.notional / 7)


def test_paper_broker_stop_take_and_funding():
    b = PaperBroker(330, 0.0005, 0.0)
    t = pd.Timestamp("2026-01-01", tz="UTC")
    p = b.open_short("X", "s1", 100.0, 100.0, 5, 0.05, 0.15, 5.0, t)
    assert p.sl == pytest.approx(105) and p.tp == pytest.approx(85)
    b.apply_funding("X", 0.001, 100.0)                      # short receives 0.1% of 100$
    rec = b.on_candle("X", t, 100, 104, 84, 90)             # TP inside the candle, stop not touched
    assert rec["reason"] == "take_profit" and rec["pnl_usd"] == pytest.approx(15 - 0.05 - 0.0425 + 0.1, abs=1e-6)
    assert b.cash == pytest.approx(330 + rec["pnl_usd"], abs=1e-6)
    b.open_short("Y", "s1", 100.0, 100.0, 5, 0.05, 0.15, 5.0, t)
    rec = b.on_candle("Y", t, 107, 108, 99, 100)            # gap above the stop -> filled at the open
    assert rec["reason"] == "stop_loss" and rec["exit"] == pytest.approx(107)


def _bot(cfg, frames):
    data = HistoricalData(frames)
    broker = PaperBroker(330, cfg.taker_fee, cfg.slippage)
    return Bot(cfg, data, broker, persist=True, use_llm=False), data, broker


def test_bot_shorts_pump_in_downtrend_and_exits(cfg):
    cfg.universes = {"shitcoins": ["TRUMP"], "alts": []}
    frames = {"BTC": candles(seed=1), "TRUMP": candles(seed=2, pump_at=2450)}
    bot, data, broker = _bot(cfg, frames)
    for t in frames["BTC"].index[2300:2600]:
        bot.step(t + pd.Timedelta(hours=1))
    assert bot.closed or broker.positions
    trades = bot.closed + [p.to_dict() for p in broker.positions.values()]
    assert all(t["strategy"] == "s1_pump_fade" for t in trades)
    assert (cfg.paths["reports"] / "report_paper.md").exists()
    # restart restores state
    bot2, _, broker2 = _bot(cfg, frames)
    assert broker2.cash == pytest.approx(broker.cash) and len(bot2.closed) == len(bot.closed)


def test_no_trades_when_btc_rises(cfg):
    cfg.universes = {"shitcoins": ["TRUMP"], "alts": []}
    frames = {"BTC": candles(seed=1, drift=+0.0006), "TRUMP": candles(seed=2, pump_at=2450)}
    bot, _, broker = _bot(cfg, frames)
    for t in frames["BTC"].index[2300:2600]:
        bot.step(t + pd.Timedelta(hours=1))
    assert not bot.closed and not broker.positions


class FakeExchange:
    def __init__(self, fail_sl=False):
        self.orders, self.pos, self.fail_sl = [], {}, fail_sl
        self.mk = {"TRUMP/USDT:USDT": {"contractSize": 1, "limits": {"leverage": {"max": 20}, "amount": {"min": 0.1}, "cost": {"min": 5}}}}

    def load_markets(self): return self.mk
    def set_margin_mode(self, *a): pass
    def set_leverage(self, *a): pass
    def amount_to_precision(self, s, x): return f"{x:.1f}"
    def price_to_precision(self, s, x): return f"{x:.4f}"
    def fetch_ticker(self, s): return {"last": 10.0}
    def cancel_all_orders(self, s): self.orders.append(("cancel", s))
    def fetch_my_trades(self, s, since=None): return [{"side": "buy", "price": 10.4}]
    def fetch_balance(self): return {"total": {"USDT": 330.0}}

    def create_order(self, s, typ, side, amount, price=None, params=None):
        params = params or {}
        if self.fail_sl and "stopLossPrice" in params:
            raise RuntimeError("rejected")
        self.orders.append((side, amount, params))
        if side == "sell" and not params:
            self.pos[s] = amount
        if side == "buy" and params == {"reduceOnly": True}:
            self.pos[s] = 0
        return {"id": str(len(self.orders)), "average": 10.0, "filled": amount}

    def fetch_positions(self, syms):
        return [{"symbol": s, "contracts": self.pos.get(s, 0), "contractSize": 1} for s in syms]


def test_live_broker_places_exchange_side_stop_and_take():
    ex = FakeExchange()
    b = LiveBroker(ex, "USDT", 0.0005)
    p = b.open_short("TRUMP", "s1", 10.0, 100.0, 5, 0.04, 0.12, 2.0, pd.Timestamp("2026-01-01", tz="UTC"))
    kinds = [o[2] for o in ex.orders]
    assert {} in kinds and any("stopLossPrice" in k and k["reduceOnly"] for k in kinds) \
        and any("takeProfitPrice" in k for k in kinds)
    assert p.sl == pytest.approx(10.4) and p.tp == pytest.approx(8.8)
    assert b.sync() == []                                   # still open on the exchange
    ex.pos["TRUMP/USDT:USDT"] = 0                           # stop hit on the exchange
    recs = b.sync()
    assert recs and recs[0]["reason"] == "stop_loss" and "TRUMP" not in b.positions


def test_live_broker_closes_if_stop_cannot_be_placed():
    ex = FakeExchange(fail_sl=True)
    b = LiveBroker(ex, "USDT", 0.0005)
    p = b.open_short("TRUMP", "s1", 10.0, 100.0, 5, 0.04, 0.12, 2.0, pd.Timestamp("2026-01-01", tz="UTC"))
    assert p is None and ex.pos["TRUMP/USDT:USDT"] == 0


def test_backtest_runs_on_csv_dir(cfg, tmp_path):
    from pumpfade.backtest import run
    cfg.universes = {"shitcoins": ["TRUMP", "OP"], "alts": []}
    d = tmp_path / "data"
    d.mkdir()
    for b, fr in {"BTC": candles(seed=1), "TRUMP": candles(seed=2, pump_at=2450), "OP": candles(seed=3, pump_at=2500)}.items():
        fr.rename_axis("datetime").to_csv(d / f"{b}_1h.csv")
    report, tr, eq = run(cfg, str(d), out_dir=str(tmp_path / "rep"))
    assert "Backtest" in report and len(eq) > 100
    assert (tmp_path / "rep" / "backtest.md").exists()


class FakeOHLCV:
    """ccxt-like public exchange serving candles up to a moving clock."""
    def __init__(self, frames, clock):
        self.frames, self.clock = frames, clock

    def load_markets(self):
        return {f"{b}/USDT:USDT": {} for b in self.frames}

    def fetch_ohlcv(self, sym, tf, since=None, limit=1000):
        df = self.frames[sym.split("/")[0]]
        df = df[(df.index >= pd.Timestamp(since, unit="ms", tz="UTC")) & (df.index <= self.clock["now"])].iloc[:limit]
        return [[int(t.timestamp() * 1000), r.open, r.high, r.low, r.close, 0] for t, r in df.iterrows()]

    def fetch_funding_rate(self, sym):
        return {"fundingRate": 0.0001}


def test_live_data_feeds_the_bot(cfg):
    from pumpfade.market import LiveData
    cfg.universes = {"shitcoins": ["TRUMP"], "alts": []}
    frames = {"BTC": candles(seed=1), "TRUMP": candles(seed=2, pump_at=2450)}
    clock = {"now": frames["BTC"].index[2440]}          # includes the still-open candle; must be ignored
    data = LiveData("fake", exchange=FakeOHLCV(frames, clock), history_hours=2400)
    bot = Bot(cfg, data, PaperBroker(330, cfg.taker_fee, cfg.slippage), persist=False, use_llm=False)
    for h in range(2440, 2480):
        clock["now"] = frames["BTC"].index[h]
        bot.step(frames["BTC"].index[h] + pd.Timedelta(minutes=1))       # 1 min after candle h-1 closed
        assert data.candles["TRUMP"].index[-1] == frames["BTC"].index[h - 1]   # closed candles only
    assert bot.broker.positions or bot.closed


def test_live_bot_skips_coins_the_exchange_does_not_list(cfg):
    cfg.universes = {"shitcoins": ["TRUMP", "OP"], "alts": []}
    frames = {"BTC": candles(seed=1), "TRUMP": candles(seed=2), "OP": candles(seed=3)}
    broker = LiveBroker(FakeExchange(), "USDT", 0.0005)          # FakeExchange lists only TRUMP
    bot = Bot(cfg, HistoricalData(frames), broker, persist=False, use_llm=False)
    assert bot.tradable == {"TRUMP"}
