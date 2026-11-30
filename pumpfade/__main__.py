"""python -m pumpfade <command>

  run        start the bot (paper or live, from config.yaml)
  check      test the setup: config, candles, exchange keys and balance (no orders)
  backtest   replay the strategy on history (download candles first with: download)
  download   fetch public 1h candles for all configured coins into data/
  status     print the current report
  regimes    list the rising-market windows in which the second bot (Passivbot) would run
  bullbot-backtest   run Passivbot's own backtester on those windows (Passivbot must be installed)
"""
from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pandas as pd

from pumpfade import config as config_mod


def _logging(cfg, verbose: bool) -> None:
    Path(cfg.paths["logs"]).mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for h in (logging.StreamHandler(sys.stdout),
              RotatingFileHandler(Path(cfg.paths["logs"]) / "bot.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="pumpfade")
    ap.add_argument("command", choices=["run", "check", "backtest", "download", "status", "regimes", "bullbot-backtest"])
    ap.add_argument("--config")
    ap.add_argument("--data", default="data", help="candles folder for backtest/download")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--confirm-live", action="store_true", help="required to place REAL orders when mode: live")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    cfg = config_mod.load(a.config)
    _logging(cfg, a.verbose)
    log = logging.getLogger("pumpfade")

    if a.command == "download":
        from pumpfade.backtest import download
        download(cfg, a.data, a.start or "2025-01-01")
        return
    if a.command == "backtest":
        from pumpfade.backtest import run
        if not a.verbose:
            logging.getLogger("pumpfade").setLevel(logging.WARNING)
        report, _, _ = run(cfg, a.data, a.start, a.end, str(cfg.paths["reports"]))
        print(report)
        return
    if a.command == "regimes":
        from pumpfade.bull_backtest import regimes
        regimes(cfg, a.data, str(cfg.paths["reports"]), a.start, a.end)
        return
    if a.command == "bullbot-backtest":
        from pumpfade.bull_backtest import passivbot_backtest
        passivbot_backtest(cfg, str(cfg.paths["reports"]))
        return
    if a.command == "status":
        f = Path(cfg.paths["reports"]) / f"report_{cfg.mode}.md"
        print(f.read_text(encoding="utf-8") if f.exists() else "no report yet - start the bot first")
        return

    from pumpfade.market import LiveData
    data = LiveData(cfg.data_exchange, cfg.quote, cfg.history_hours)
    coins = data.available(cfg.coins())
    log.info("mode %s | strategies %s | %d/%d coins listed on %s", cfg.mode, [s.name for s in cfg.enabled],
             len(coins), len(cfg.coins()), cfg.data_exchange)

    if cfg.mode == "live" or a.command == "check":
        broker = None
        if cfg.secrets.get("EXCHANGE_API_KEY"):
            from pumpfade.brokers import LiveBroker
            broker = LiveBroker.from_config(cfg)
            log.info("exchange %s%s: balance %.2f %s", cfg.exchange_id, " (TESTNET)" if cfg.sandbox else "",
                     broker.equity(), cfg.quote)
            missing = [b for b in coins if broker.symbol(b) not in broker.markets]
            if missing:
                log.warning("not tradable on %s: %s", cfg.exchange_id, ", ".join(missing))
        elif cfg.mode == "live":
            raise SystemExit("mode: live but EXCHANGE_API_KEY / EXCHANGE_API_SECRET are empty in .env")
        if a.command == "check":
            now = pd.Timestamp.now(tz="UTC")
            df = data.refresh(cfg.filter_symbol, now)
            f = data.features(cfg.filter_symbol, now.floor("h") - pd.Timedelta(hours=1))
            log.info("%s candles: %d, market filter (downtrend) = %s", cfg.filter_symbol, 0 if df is None else len(df),
                     None if f is None else bool(f["down"]))
            if f is not None:
                log.info("rising-market filter (second bot) = %s", bool(f.get("up", False)))
            bb = cfg.bull_bot or {}
            if bb.get("enabled"):
                from pumpfade.bullbot import PassivbotController
                from pumpfade.config import ROOT
                ctl = PassivbotController(bb, ROOT, [], live=False, logs_dir=Path(cfg.paths["logs"]))
                exe = ctl._default_command(ctl.user_config)[0]
                log.info("bull_bot: Passivbot dir %s | program %s | config %s | on market turn: %s", ctl.dir,
                         "OK" if Path(exe).exists() else "MISSING (run install_passivbot.bat)",
                         "OK" if ctl.user_config.exists() else "MISSING", ctl.on_turn)
            else:
                log.info("bull_bot (Passivbot in rising markets): disabled")
            log.info("LLM veto: %s, Telegram: %s", "on" if cfg.llm.get("enabled") and cfg.secrets.get("LLM_API_KEY") else "off",
                     "on" if cfg.telegram and cfg.secrets.get("TELEGRAM_BOT_TOKEN") else "off")
            log.info("check OK")
            return

    from pumpfade.engine import Bot
    from pumpfade.notify import Notifier
    if cfg.mode == "live":
        if not a.confirm_live:
            raise SystemExit("mode: live places REAL orders. Start with --confirm-live (start_live.bat does this).")
        log.warning("LIVE TRADING with real money on %s%s", cfg.exchange_id, " TESTNET" if cfg.sandbox else "")
    else:
        from pumpfade.brokers import PaperBroker
        broker = PaperBroker(cfg.paper_cash, cfg.taker_fee, cfg.slippage)
    from pumpfade import bullbot
    bull = bullbot.from_config(cfg, live=cfg.mode == "live")
    if bull is not None:
        log.info("bull_bot ON: Passivbot runs in rising markets (%s), on market turn -> %s",
                 "launched for real" if bull.live else "paper: only logged", bull.on_turn)
    Bot(cfg, data, broker, Notifier(cfg), bull_bot=bull).run_forever()


if __name__ == "__main__":
    main()
