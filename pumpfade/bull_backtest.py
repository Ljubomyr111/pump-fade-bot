"""How would the combination have done? pump-fade backtest (falling market) + Passivbot backtest (rising windows).

  python -m pumpfade regimes            -> reports/bull_windows.csv: when the rising-market switch was ON
  python -m pumpfade bullbot-backtest   -> runs Passivbot's own backtester on each window, compounds the result

Passivbot downloads its own 1-minute candles (needs internet and its full install: pip install -e ".[full]").
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pandas as pd

from pumpfade.features import compute
from pumpfade.regime import bull_windows


def regimes(cfg, data_dir: str, out_dir: str, start=None, end=None) -> pd.DataFrame:
    f = Path(data_dir) / f"{cfg.filter_symbol}_1h.csv"
    if not f.exists():
        raise SystemExit(f"{f} not found - run: python -m pumpfade download")
    df = pd.read_csv(f, parse_dates=["datetime"], index_col="datetime")
    ff = compute(df).dropna(subset=["ret30"])
    up = ff["up"].copy()
    up.index = up.index + pd.Timedelta(hours=1)                      # known when the candle closes
    if start:
        up = up[up.index >= pd.Timestamp(start, tz="UTC")]
    if end:
        up = up[up.index <= pd.Timestamp(end, tz="UTC")]
    hrs = int((cfg.bull_bot or {}).get("confirm_hours", 48))
    w = pd.DataFrame(bull_windows(up, hrs), columns=["start", "end"])
    w["days"] = ((w["end"] - w["start"]).dt.total_seconds() / 86400).round(1)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    w.to_csv(Path(out_dir) / "bull_windows.csv", index=False)
    total = (up.index[-1] - up.index[0]).total_seconds() / 86400
    print(f"Rising-market switch ({hrs} h confirmation), {up.index[0]:%Y-%m-%d} .. {up.index[-1]:%Y-%m-%d}:")
    print(f"  {len(w)} windows, {w.days.sum():.0f} of {total:.0f} days ON ({w.days.sum() / total:.0%})")
    for _, r in w.iterrows():
        print(f"  {r.start:%Y-%m-%d %H:%M} -> {r.end:%Y-%m-%d %H:%M}  {r.days:5.1f} d")
    return w


def _newest_analysis(base: Path, after: float):
    found = [p for p in base.rglob("analysis.json") if p.stat().st_mtime >= after]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def _metric(an: dict, name: str, default: float) -> float:
    """Passivbot names USD metrics '<name>_usd' (or plain '<name>' when USD and BTC agree)."""
    for k in (f"{name}_usd", name):
        if isinstance(an.get(k), (int, float)):
            return float(an[k])
    return default


def passivbot_backtest(cfg, out_dir: str, min_days: float = 2.0) -> None:
    from pumpfade.bullbot import PassivbotController
    from pumpfade.config import ROOT
    exclude = [b for s in cfg.enabled for b in cfg.universe(s.universe)]
    ctl = PassivbotController(cfg.bull_bot or {}, ROOT, exclude, live=False, logs_dir=Path(cfg.paths["logs"]))
    pdir, user_cfg = ctl.dir, ctl.user_config
    exe = Path(ctl._default_command(user_cfg)[0])
    wfile = Path(out_dir) / "bull_windows.csv"
    if not wfile.exists():
        raise SystemExit("run first: python -m pumpfade regimes")
    if not exe.exists() or not user_cfg.exists():
        raise SystemExit(f"Passivbot not installed ({exe}) or config missing ({user_cfg}). "
                         f"Run scripts\\install_passivbot.bat")
    w = pd.read_csv(wfile, parse_dates=["start", "end"])
    base_cfg = ctl.build_config("normal")                           # same coins as live, normal mode
    rows, mult = [], 1.0
    for _, r in w.iterrows():
        if r.days < min_days:
            continue
        c = json.loads(json.dumps(base_cfg))
        c.setdefault("backtest", {})
        c["backtest"]["start_date"] = f"{r.start:%Y-%m-%d}"
        c["backtest"]["end_date"] = f"{r.end:%Y-%m-%d}"
        p = pdir / "configs" / "_pumpfade_window.json"
        p.write_text(json.dumps(c, indent=2), encoding="utf-8")
        t0 = time.time()
        print(f"\n=== Passivbot backtest {r.start:%Y-%m-%d} .. {r.end:%Y-%m-%d} ({r.days} d)", flush=True)
        subprocess.run([str(exe), "backtest", str(p)], cwd=str(pdir))
        a = _newest_analysis(pdir / c["backtest"].get("base_dir", "backtests"), t0)
        if a is None:
            print("  no analysis.json produced - see the output above")
            continue
        an = json.loads(a.read_text())
        gain = _metric(an, "gain", 1.0)
        dd = _metric(an, "drawdown_worst", float("nan"))
        mult *= gain
        rows.append({"start": r.start, "end": r.end, "days": r.days, "gain_pct": (gain - 1) * 100,
                     "drawdown_worst_pct": dd * 100, "analysis": str(a)})
        print(f"  gain {gain - 1:+.1%}, worst drawdown {dd:.1%}")
    res = pd.DataFrame(rows)
    res.to_csv(Path(out_dir) / "bullbot_backtest.csv", index=False)
    print(f"\nPassivbot over {len(res)} rising-market windows: total {mult - 1:+.1%} (compounded). "
          f"Saved {Path(out_dir) / 'bullbot_backtest.csv'}")
    print("Combine with pump-fade's own result (python -m pumpfade backtest) for the full picture.")
