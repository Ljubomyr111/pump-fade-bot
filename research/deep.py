import pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import *
store = pickle.load(open("store.pkl", "rb"))
btc = Coin("BTC"); btc_down = pd.Series(btc.regime("down"), index=btc.idx)
def show(u, s, a_x, b_x, extra=None):
    ev, R, Hh, side = store[(u, s)]
    Ru = r_units(R, ev)
    a, b = int(np.argmin(abs(A - a_x))), int(np.argmin(abs(B - b_x)))
    m = np.ones(len(ev), bool) if extra is None else extra(ev)
    x = Ru[m][:, a, b]; e = ev[m]
    q = e.t.dt.to_period("Q").astype(str).to_numpy()
    print(f"\n{u}/{s} SL {a_x}xvol TP {b_x}xvol  n={m.sum()} R={x.mean():+.3f} win={np.mean(R[m][:,a,b]>0):.0%} avg hold {Hh[m][:,a,b].mean():.0f}h")
    print("  by quarter:", " ".join(f"{k}:{x[q==k].mean():+.2f}({(q==k).sum()})" for k in sorted(set(q))))
    M = Ru[m].mean(0)
    print("  R landscape SL(rows)xTP(cols):  TP=" + " ".join(f"{v:>5}" for v in [1, 1.5, 2, 3, 4, 6, 8]))
    for sv in [0.5, 0.75, 1, 1.5, 2, 3]:
        ia = int(np.argmin(abs(A - sv)))
        print(f"   SL {sv:>4}: " + " ".join(f"{M[ia, int(np.argmin(abs(B-v)))]:+5.2f}" for v in [1, 1.5, 2, 3, 4, 6, 8]))
bf = lambda ev: np.array([bool(btc_down.asof(t)) for t in ev.t])
show("all", "trend_short", 1.25, 3)
show("all", "trend_short", 1.25, 3, bf)
show("shit", "pump_short_down", 0.5, 3)
show("shit", "pump_short_down", 1.0, 3)
show("shit", "pump_short_down", 1.0, 3, bf)
show("shit", "pump_short_any", 1.0, 3)
show("all", "dump_short_down", 1.0, 2.25)
