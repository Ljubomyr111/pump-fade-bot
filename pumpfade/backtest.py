"""Backtest = the live Bot replayed hour by hour on history, with the PaperBroker."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from pumpfade.brokers import PaperBroker
from pumpfade.engine import Bot
from pumpfade.market import HistoricalData, _frame

log = logging.getLogger(__name__)


def download(cfg, out_dir: str, start: str = "2025-01-01") -> None:
    """Public 1h candles for every configured coin into out_dir/<BASE>_1h.csv (no API keys needed)."""
    import ccxt
    ex = getattr(ccxt, cfg.data_exchange)({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    markets = ex.load_markets()
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    for b in cfg.coins():
        sym = cfg.symbol(b)
        if sym not in markets:
            print(f"{b}: not listed on {cfg.data_exchange}, skipped")
            continue
        since, parts = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000), []
        while True:
            rows = ex.fetch_ohlcv(sym, "1h", since=since, limit=1000)
            if not rows:
                break
            parts.append(_frame(rows))
            if len(rows) < 2:
                break
            since = rows[-1][0] + 3_600_000
            if since > time.time() * 1000:
                break
        if parts:
            df = pd.concat(parts)
            df = df[~df.index.duplicated()].iloc[:-1]                 # drop the still-open candle
            df.rename_axis("datetime").to_csv(Path(out_dir) / f"{b}_1h.csv")
            nf = _download_funding(ex, sym, b, start, out_dir)
            print(f"{b}: {len(df)} candles, {nf} funding records")


def _download_funding(ex, sym: str, base: str, start: str, out_dir: str) -> int:
    if not ex.has.get("fetchFundingRateHistory"):
        return 0
    since, rows = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000), []
    try:
        while True:
            part = ex.fetch_funding_rate_history(sym, since=since, limit=1000)
            if not part:
                break
            rows += [(r["timestamp"], r["fundingRate"]) for r in part]
            if len(part) < 2 or part[-1]["timestamp"] <= since:
                break
            since = part[-1]["timestamp"] + 1
    except Exception as exc:
        print(f"{base}: funding history unavailable ({exc})")
    if rows:
        fs = pd.DataFrame(rows, columns=["ts", "rate"]).drop_duplicates("ts")
        fs["datetime"] = pd.to_datetime(fs.ts, unit="ms", utc=True)
        fs[["datetime", "rate"]].to_csv(Path(out_dir) / f"{base}_funding.csv", index=False)
    return len(rows)


def run(cfg, data_dir: str, start: Optional[str] = None, end: Optional[str] = None, out_dir: Optional[str] = None):
    data = HistoricalData.from_csv_dir(data_dir, cfg.coins())
    if cfg.filter_symbol not in data.df:
        raise SystemExit(f"no {cfg.filter_symbol} candles in {data_dir} (needed for the market filter)")
    broker = PaperBroker(cfg.paper_cash, cfg.taker_fee, cfg.slippage)
    bot = Bot(cfg, data, broker, persist=False, use_llm=False)
    idx = data.df[cfg.filter_symbol].index
    t0 = idx[2200] if start is None else max(idx[2200], pd.Timestamp(start, tz="UTC"))
    t1 = idx[-1] if end is None else min(idx[-1], pd.Timestamp(end, tz="UTC"))
    for t_bar in idx[(idx >= t0) & (idx <= t1)]:
        bot.step(t_bar + pd.Timedelta(hours=1))
    for b in list(broker.positions):                                # close leftovers at the last price
        bar = data.bar(b, t1)
        if bar is not None:
            bot._closed(broker.close(b, float(bar["close"]), "end_of_test", t1), t1)
    tr = pd.DataFrame(bot.closed)
    eq = pd.Series([e for _, e in bot.equity_curve], index=[t for t, _ in bot.equity_curve])
    final = broker.equity()
    dd = float((1 - eq / eq.cummax()).max()) if len(eq) else 0.0
    lines = [f"# Backtest {t0:%Y-%m-%d} .. {t1:%Y-%m-%d}  ({len(data.df)} coins with data)", "",
             f"Start {cfg.paper_cash:.2f} -> end {final:.2f} {cfg.quote} ({final / cfg.paper_cash - 1:+.1%}), "
             f"max drawdown {dd:.1%}, trades {len(tr)}", ""]
    if len(tr):
        tr["closed_at"] = pd.to_datetime(tr["closed_at"], utc=True)
        lines += ["| Strategy | Trades | Win rate | Avg R | PnL |", "|---|---|---|---|---|"]
        for s, g in tr.groupby("strategy"):
            lines.append(f"| {s} | {len(g)} | {(g.pnl_usd > 0).mean():.0%} | {g.r.mean():+.2f} | {g.pnl_usd.sum():+.2f} |")
        lines += ["", "| Month | PnL | Trades |", "|---|---|---|"]
        for m, g in tr.groupby(tr.closed_at.dt.strftime("%Y-%m")):
            lines.append(f"| {m} | {g.pnl_usd.sum():+.2f} | {len(g)} |")
    report = "\n".join(lines)
    if out_dir:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        tr.to_csv(Path(out_dir) / "backtest_trades.csv", index=False)
        eq.rename("equity").to_csv(Path(out_dir) / "backtest_equity.csv")
        (Path(out_dir) / "backtest.md").write_text(report, encoding="utf-8")
    return report, tr, eq
