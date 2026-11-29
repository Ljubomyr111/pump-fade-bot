import pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import *
store = pickle.load(open("store.pkl", "rb"))
btc = Coin("BTC"); btc_down = pd.Series(btc.regime("down"), index=btc.idx)
bf = lambda ev: np.array([bool(btc_down.asof(t)) for t in ev.t])

def trades(u, s, a_x, b_x, btcf=True):
    ev, R, Hh, side = store[(u, s)]
    a, b = int(np.argmin(abs(A - a_x))), int(np.argmin(abs(B - b_x)))
    m = bf(ev) if btcf else np.ones(len(ev), bool)
    e = ev[m].copy()
    e["ret"] = R[m][:, a, b]; e["hours"] = Hh[m][:, a, b]; e["sl"] = a_x * e.dvol; e["tp"] = b_x * e.dvol
    e["t_in"] = e.t + pd.Timedelta(hours=1); e["t_out"] = e.t_in + pd.to_timedelta(e.hours, unit="h")
    e["strat"] = s
    return e

def simulate(tr, cash=330.0, risk=0.02, max_open=5, start=None):
    tr = tr.sort_values("t_in")
    if start is not None: tr = tr[tr.t_in >= start]
    eq, peak, mdd, open_, out = cash, cash, 0.0, [], []
    curve = []
    for _, x in tr.iterrows():
        for y in [y for y in open_ if y["t_out"] <= x.t_in]:
            eq += y["pnl"]; open_.remove(y); curve.append((y["t_out"], eq))
        peak = max(peak, eq); mdd = max(mdd, 1 - eq / peak)
        if len(open_) >= max_open or any(y["sym"] == x.sym for y in open_) or eq < 50: continue
        notional = eq * risk / (x.sl + COST)
        mmf = 0.06
        lev = max(1, min(10, int(1 / (2 * x.sl + mmf))))
        margin = notional / lev
        if margin + sum(y["margin"] for y in open_) > eq: continue
        pnl = notional * x.ret
        open_.append(dict(sym=x.sym, t_out=x.t_out, pnl=pnl, margin=margin)); out.append(dict(x, pnl=pnl, lev=lev, margin=margin, notional=notional))
    for y in sorted(open_, key=lambda y: y["t_out"]):
        eq += y["pnl"]; curve.append((y["t_out"], eq))
    peak = max([cash] + [v for _, v in curve]); 
    # max drawdown on closed-equity curve
    v = np.array([cash] + [v for _, v in sorted(curve)]); mdd = float(np.max(1 - v / np.maximum.accumulate(v)))
    o = pd.DataFrame(out)
    return dict(n=len(o), final=round(eq, 1), ret=round((eq / cash - 1) * 100, 1), maxdd=round(mdd * 100, 1),
                win=round((o.ret > 0).mean(), 2) if len(o) else None,
                avg_margin=round(o.margin.mean(), 1) if len(o) else None, avg_lev=round(o.lev.mean(), 1) if len(o) else None), o, sorted(curve)

CANDS = {
  "S1 pump-fade shitcoins (coin+BTC downtrend)": ("shit", "pump_short_down", 0.75, 3.0),
  "S2 trend-short all coins (coin+BTC downtrend)": ("all", "trend_short", 1.0, 3.0),
  "S3 breakdown-short all coins (coin+BTC downtrend)": ("all", "dump_short_down", 1.0, 2.25),
}
if __name__ == "__main__":
    allt = []
    for name, (u, s, a, b) in CANDS.items():
        tr = trades(u, s, a, b); allt.append(tr)
        for lbl, st in (("full Apr25-Nov26", None), ("2026 only", SPLIT)):
            m, o, _ = simulate(tr, start=st)
            print(f"{name} | {lbl}: {m}")
        # without BTC filter for reference
        m, _, _ = simulate(trades(u, s, a, b, btcf=False)); print(f"   (no BTC filter, full): {m}")
    comb = pd.concat(allt)
    for lbl, st in (("full", None), ("2026", SPLIT)):
        m, o, c = simulate(comb, risk=0.015, max_open=6, start=st); print(f"COMBINED 3 strategies risk 1.5% | {lbl}: {m}")
    # monthly
    m, o, c = simulate(comb, risk=0.015, max_open=6)
    s = pd.Series([v for _, v in c], index=pd.DatetimeIndex([t for t, _ in c])).resample("ME").last().ffill()
    print((s.pct_change().fillna(s.iloc[0] / 330 - 1) * 100).round(1).to_string())
