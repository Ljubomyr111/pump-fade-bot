"""Sweep the S1 pump trigger (rise from the 24h low) from 3% to 20%.

For every trigger: SL x TP grid in daily-volatility units, coin AND BTC downtrend, 72h cooldown per coin,
7-day max hold. Parameters are chosen on 2025 (3x3 smoothed) and tested on 2026, then a $330 portfolio
(1.5% risk per trade, max 5 positions) is simulated for the chosen combo.
Usage: PRICES_DIR=data python research/sweep_trigger.py
"""
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.ndimage import uniform_filter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import A, B, COST, SHIT, SPLIT, Coin, load, pick_events  # noqa: E402

OUT = Path(__file__).resolve().parent / "results"
TRIGGERS = [t / 100 for t in range(3, 21)]


def portfolio(ev, R, Hh, a, b, start=None, cash=330.0, risk=0.015, max_open=5):
    """Chronological $330 simulation: risk% of equity per trade, one position per coin."""
    df = ev.copy()
    df["ret"] = R[:, a, b]
    df["sl"] = A[a] * df.dvol
    df["t_in"] = df.t + pd.Timedelta(hours=1)
    df["t_out"] = df.t_in + pd.to_timedelta(Hh[:, a, b], unit="h")
    if start is not None:
        df = df[df.t_in >= start]
    eq, open_, curve = cash, [], [cash]
    for x in df.sort_values("t_in").itertuples():
        for y in [y for y in open_ if y[1] <= x.t_in]:
            eq += y[2]
            open_.remove(y)
            curve.append(eq)
        if len(open_) >= max_open or any(y[0] == x.sym for y in open_) or eq < 50:
            continue
        notional = eq * risk / (x.sl + COST)
        lev = max(1, int(1 / (2 * x.sl + 0.05)))
        if notional / lev + sum(y[3] for y in open_) > eq * 0.95:
            continue
        open_.append((x.sym, x.t_out, notional * x.ret, notional / lev))
    for y in sorted(open_, key=lambda y: y[1]):
        eq += y[2]
        curve.append(eq)
    v = np.array(curve)
    return eq, float(np.max(1 - v / np.maximum.accumulate(v)))


if __name__ == "__main__":
    coins = {b: Coin(b) for b in SHIT if load(b) is not None}
    btc = Coin("BTC")
    btc_down = pd.Series(btc.regime("down"), index=btc.idx)
    rng = np.random.default_rng(11)

    def events(mask_fn):
        rows, R, Hh = [], [], []
        for c in coins.values():
            for i in pick_events(c, mask_fn(c), 72):
                if not btc_down.asof(c.idx[i]):
                    continue
                r = c.outcomes(i, -1)
                if r is None:
                    continue
                rows.append(dict(sym=c.b, t=c.idx[i], dvol=c.f.dvol.iat[i], rise=c.f.r24low.iat[i]))
                R.append(r[0])
                Hh.append(r[1])
        return pd.DataFrame(rows), np.stack(R), np.stack(Hh)

    ev_r, R_r, _ = events(lambda c: (rng.random(len(c.idx)) < 0.02) & c.regime("down"))
    Ru_rand = R_r / (A[None, :, None] * ev_r.dvol.to_numpy()[:, None, None] + COST)
    rand_te = (ev_r.t >= SPLIT).to_numpy()

    rows, store = [], {}
    for trig in TRIGGERS:
        ev, R, Hh = events(lambda c: (c.f.r24low.to_numpy() >= trig) & c.regime("down"))
        Ru = R / (A[None, :, None] * ev.dvol.to_numpy()[:, None, None] + COST)
        tr = (ev.t < SPLIT).to_numpy()
        te = ~tr
        sm_tr = uniform_filter(Ru[tr].mean(0), size=3, mode="nearest")
        a, b = np.unravel_index(np.argmax(sm_tr), sm_tr.shape)            # chosen on 2025 only
        sm_all = uniform_filter(Ru.mean(0), size=3, mode="nearest")
        a2, b2 = np.unravel_index(np.argmax(sm_all), sm_all.shape)       # best on the whole period
        x, y = Ru[te][:, a, b], Ru_rand[rand_te][:, a, b]
        boots = np.array([rng.choice(x, len(x)).mean() - rng.choice(y, len(y)).mean() for _ in range(2000)])
        eq_all, dd_all = portfolio(ev, R, Hh, a, b)
        eq_26, dd_26 = portfolio(ev, R, Hh, a, b, start=SPLIT)
        eq_b, dd_b = portfolio(ev, R, Hh, a2, b2)
        rows.append(dict(trigger=trig, n=len(ev), n_2025=int(tr.sum()), n_2026=int(te.sum()),
                         sl_x=A[a], tp_x=B[b], ratio=round(B[b] / A[a], 2),
                         R_2025=round(Ru[tr][:, a, b].mean(), 3), R_2026=round(x.mean(), 3),
                         R_random_2026=round(y.mean(), 3), p_not_better=round((boots <= 0).mean(), 3),
                         win_2026=round((R[te][:, a, b] > 0).mean(), 2),
                         usd_full=round(eq_all, 0), ret_full=round((eq_all / 330 - 1) * 100, 0), dd_full=round(dd_all * 100, 0),
                         usd_2026=round(eq_26, 0), ret_2026=round((eq_26 / 330 - 1) * 100, 0), dd_2026=round(dd_26 * 100, 0),
                         best_full_sl=A[a2], best_full_tp=B[b2], best_full_R=round(Ru[:, a2, b2].mean(), 3),
                         best_full_ret=round((eq_b / 330 - 1) * 100, 0), best_full_dd=round(dd_b * 100, 0)))
        store[trig] = (ev, Ru.mean(0), Ru[tr].mean(0), Ru[te].mean(0))
        print({k: rows[-1][k] for k in ("trigger", "n", "sl_x", "tp_x", "R_2025", "R_2026", "R_random_2026",
                                         "p_not_better", "ret_full", "dd_full", "ret_2026")}, flush=True)
    res = pd.DataFrame(rows)
    OUT.mkdir(exist_ok=True)
    res.to_csv(OUT / "trigger_sweep.csv", index=False)
    with open(OUT / "trigger_sweep_grids.pkl", "wb") as f:
        pickle.dump({k: (v[1], v[2], v[3], len(v[0])) for k, v in store.items()}, f)
