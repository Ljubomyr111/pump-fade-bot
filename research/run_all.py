import pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
from scipy.ndimage import uniform_filter
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import *

coins = {b: Coin(b) for b in SHIT + ALTS if load(b) is not None}
U = {"shit": [coins[b] for b in SHIT if b in coins], "alts": [coins[b] for b in ALTS if b in coins]}
U["all"] = U["shit"] + U["alts"]
print({k: len(v) for k, v in U.items()})
rng = np.random.default_rng(7)
hour7 = lambda c: (c.idx.hour == 7)


def rnd(p):
    return lambda c: rng.random(len(c.idx)) < p


STRATS = {
    # name: (side, mask, sep_h, baseline mask)
    "pump_short_any":     (-1, lambda c: c.f.r24low.to_numpy() >= 0.07, 72, lambda c: rnd(0.02)(c)),
    "pump_short_down":    (-1, lambda c: (c.f.r24low.to_numpy() >= 0.07) & c.regime("down"), 72, lambda c: rnd(0.02)(c) & c.regime("down")),
    "pump_short_down90":  (-1, lambda c: (c.f.r24low.to_numpy() >= 0.07) & c.regime("down90"), 72, lambda c: rnd(0.02)(c) & c.regime("down90")),
    "bigpump_short_down": (-1, lambda c: (c.f.r24low.to_numpy() >= np.maximum(0.10, 2.5 * c.f.dvol.to_numpy())) & c.regime("down"), 72, lambda c: rnd(0.02)(c) & c.regime("down")),
    "dump_short_down":    (-1, lambda c: (c.f.r24high.to_numpy() <= -0.07) & c.regime("down"), 72, lambda c: rnd(0.02)(c) & c.regime("down")),
    "trend_short":        (-1, lambda c: hour7(c) & c.regime("down"), 168, lambda c: rnd(0.02)(c) & c.regime("down")),
    "trend_long":         (+1, lambda c: hour7(c) & c.regime("up"), 168, lambda c: rnd(0.02)(c) & c.regime("up")),
    "pump_long_up":       (+1, lambda c: (c.f.r24low.to_numpy() >= 0.07) & c.regime("up"), 72, lambda c: rnd(0.02)(c) & c.regime("up")),
    "dip_long_up":        (+1, lambda c: (c.f.r24high.to_numpy() <= -0.07) & c.regime("up"), 72, lambda c: rnd(0.02)(c) & c.regime("up")),
}

res, store = [], {}
for uname, cs in U.items():
    for sname, (side, mk, sep, base) in STRATS.items():
        ev, R, Hh = evaluate(cs, mk, side, sep)
        if ev is None or not len(ev):
            continue
        evb, Rb, _ = evaluate(cs, base, side, 72)
        Ru, Rbu = r_units(R, ev), r_units(Rb, evb)
        tr = (ev.t < SPLIT).to_numpy(); te = ~tr
        trb = (evb.t < SPLIT).to_numpy(); teb = ~trb
        Mtr = uniform_filter(Ru[tr].mean(0), size=3, mode="nearest")
        a, b = np.unravel_index(np.argmax(Mtr), Mtr.shape)
        Mte = Ru[te].mean(0)
        x, y = Ru[te][:, a, b], Rbu[teb][:, a, b]
        boots = np.array([rng.choice(x, len(x)).mean() - rng.choice(y, len(y)).mean() for _ in range(2000)])
        res.append(dict(universe=uname, strat=sname, n_tr=int(tr.sum()), n_te=int(te.sum()), sl_x=A[a], tp_x=B[b],
                        R_train=round(Ru[tr][:, a, b].mean(), 3), R_test=round(x.mean(), 3),
                        win_test=round((R[te][:, a, b] > 0).mean(), 2), R_rand_test=round(y.mean(), 3),
                        p_vs_rand=round((boots <= 0).mean(), 3), grid_pos_test=round((Mte > 0).mean(), 2),
                        ret_test_pct=round(R[te][:, a, b].mean() * 100, 2)))
        store[(uname, sname)] = (ev, R, Hh, side)
        print(res[-1], flush=True)
pd.DataFrame(res).to_csv("results.csv", index=False)
with open("store.pkl", "wb") as f:
    pickle.dump(store, f)
