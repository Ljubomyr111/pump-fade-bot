import json
import sys

import pandas as pd
import pytest

from pumpfade.bullbot import PassivbotController
from pumpfade.brokers import PaperBroker
from pumpfade.engine import Bot
from pumpfade.market import HistoricalData
from pumpfade.regime import RegimeSwitch, bull_windows
from tests.test_bot import candles, cfg  # noqa: F401  (fixture)

H = pd.Timedelta(hours=1)


def test_regime_needs_confirmation_both_ways():
    sw, t = RegimeSwitch(confirm_hours=3), pd.Timestamp("2026-01-01", tz="UTC")
    seq = [1, 1, 0, 1, 1, 1, 1, 0, 0, 1, 0, 0, 0]
    flips = [sw.update(t + i * H, bool(v)) for i, v in enumerate(seq)]
    assert flips[5] == "on" and flips.count("on") == 1             # 1,1 then a 0 resets; 3 in a row switch on
    assert flips[12] == "off" and flips.count("off") == 1           # 0,0,1 resets; 0,0,0 switches off
    st = sw.dump()
    sw2 = RegimeSwitch(3)
    sw2.restore(st)
    assert sw2.dump() == st


def test_bull_windows():
    idx = pd.date_range("2026-01-01", periods=12, freq="1h", tz="UTC")
    up = pd.Series([0, 1, 1, 1, 1, 0, 0, 0, 1, 1, 1, 1], index=idx).astype(bool)
    w = bull_windows(up, confirm_hours=2)
    assert w == [(idx[2], idx[6]), (idx[9], idx[11])]


@pytest.fixture
def pb(tmp_path):
    d = tmp_path / "passivbot"
    (d / "configs").mkdir(parents=True)
    (d / "configs" / "pumpfade_bull.json").write_text(json.dumps(
        {"live": {"user": "sub_01", "forced_mode_long": "", "ignored_coins": {"long": ["XMR"], "short": []}},
         "bot": {"long": {}}}))
    return d


def _ctl(pb, tmp_path, live, turn="tp_only", cmd=None):
    return PassivbotController({"passivbot_dir": str(pb), "on_market_turn": turn}, tmp_path, ["TRUMP", "OP"],
                               live=live, logs_dir=tmp_path / "logs", command=cmd)


def test_config_written_with_mode_and_excluded_coins(pb, tmp_path):
    ctl = _ctl(pb, tmp_path, live=False)
    out = ctl.write_config(ctl.mode_for(False))
    c = json.loads(out.read_text())
    assert c["live"]["forced_mode_long"] == "tp_only" and c["live"]["forced_mode_short"] == "tp_only"
    assert c["live"]["ignored_coins"]["long"] == ["OP", "TRUMP", "XMR"] and c["live"]["user"] == "sub_01"
    c = json.loads(ctl.write_config(ctl.mode_for(True)).read_text())
    assert c["live"]["forced_mode_long"] == ""                      # normal
    assert _ctl(pb, tmp_path, False, "panic").mode_for(False) == "panic"
    with pytest.raises(ValueError):
        _ctl(pb, tmp_path, False, "yolo")


def test_paper_mode_never_launches(pb, tmp_path):
    launched = []
    ctl = _ctl(pb, tmp_path, live=False, cmd=lambda p: launched.append(p) or ["x"])
    assert "would run in normal" in ctl.apply(True)
    assert ctl.apply(True) is None
    assert "tp_only" in ctl.apply(False)
    assert launched == [] and ctl.proc is None


def test_live_switches_restarts_and_stops(pb, tmp_path):
    started = []

    def cmd(p):
        started.append(json.loads(p.read_text())["live"]["forced_mode_long"])
        return [sys.executable, "-c", "import time; time.sleep(60)"]

    ctl = _ctl(pb, tmp_path, live=True, cmd=cmd)
    try:
        assert "normal" in ctl.apply(True) and ctl.running()
        assert (tmp_path / "logs" / "passivbot.pid").read_text() == str(ctl.proc.pid)
        assert ctl.apply(True) is None                              # nothing to do
        first = ctl.proc
        assert "tp_only" in ctl.apply(False)
        assert first.poll() is not None and ctl.running()          # old process stopped, new one running
        ctl.proc.kill()
        ctl.proc.wait()
        assert "restarted after exit" in ctl.apply(False)          # crash -> restarted in the same mode
        assert started == ["", "tp_only", "tp_only"]
    finally:
        ctl.stop(timeout=5)
    assert not (tmp_path / "logs" / "passivbot.pid").exists()


class SpyController:
    def __init__(self):
        self.calls = []

    def apply(self, on):
        self.calls.append(on)
        return None


def test_engine_switches_second_bot_in_rising_market(cfg):  # noqa: F811
    cfg.universes = {"shitcoins": ["TRUMP"], "alts": []}
    cfg.bull_bot = {"confirm_hours": 24}
    frames = {"BTC": candles(seed=1, drift=+0.0008), "TRUMP": candles(seed=2)}
    spy = SpyController()
    bot = Bot(cfg, HistoricalData(frames), PaperBroker(330, cfg.taker_fee, cfg.slippage), persist=True,
              use_llm=False, bull_bot=spy)
    for t in frames["BTC"].index[2300:2400]:
        bot.step(t + H)
    assert bot.regime.on and all(spy.calls)                          # warm-up from history: ON from the first hour
    assert not bot.closed and not bot.broker.positions               # no shorts in a rising market
    assert "RISING" in (cfg.paths["reports"] / "report_paper.md").read_text()
    bot2 = Bot(cfg, HistoricalData(frames), PaperBroker(330, cfg.taker_fee, cfg.slippage), use_llm=False)
    assert bot2.regime.on                                            # state survives a restart


@pytest.mark.skipif(sys.platform == "win32", reason="fake passivbot is a shell script")
def test_bullbot_backtest_compounds_windows(cfg, pb, tmp_path, capsys):  # noqa: F811
    from pumpfade.bull_backtest import passivbot_backtest
    exe = pb / "venv" / "bin" / "passivbot"
    exe.parent.mkdir(parents=True)
    exe.write_text(f"#!{sys.executable}\nimport json,os,sys,time\nc=json.load(open(sys.argv[2]))\n"
                   "assert 'TRUMP' in c['live']['ignored_coins']['long'] and c['live']['forced_mode_long']==''\n"
                   "d=os.path.join('backtests',str(time.time()));os.makedirs(d)\n"
                   "json.dump({'gain_usd':1.1,'drawdown_worst_usd':0.2},open(os.path.join(d,'analysis.json'),'w'))\n")
    exe.chmod(0o755)
    cfg.bull_bot = {"passivbot_dir": str(pb)}
    rep = cfg.paths["reports"]
    rep.mkdir(parents=True)
    pd.DataFrame({"start": ["2026-01-01", "2026-02-01", "2026-03-01"], "end": ["2026-01-10", "2026-02-01", "2026-03-20"],
                  "days": [9.0, 0.5, 19.0]}).to_csv(rep / "bull_windows.csv", index=False)
    passivbot_backtest(cfg, str(rep))
    res = pd.read_csv(rep / "bullbot_backtest.csv")
    assert len(res) == 2 and res.gain_pct.round(1).tolist() == [10.0, 10.0]     # the 0.5-day window is skipped
    assert "+21.0%" in capsys.readouterr().out
