# Research scripts

Reproduce the walk-forward study (see `docs/RESEARCH.md`):

```
python -m pumpfade download --data data --start 2025-01-01     # candles for all coins in config
PRICES_DIR=data python research/run_all.py                       # 9 strategy families x 3 universes
PRICES_DIR=data python research/deep.py                          # quarter-by-quarter + SL/TP landscapes
PRICES_DIR=data python research/portfolio.py                     # $330 portfolio simulation
FUNDING=walt PRICES_DIR=data python research/run_all.py          # with Walt snapshot funding (original study)
```

`results/` holds the outputs used in RESEARCH.md: the walk-forward table and the two blind LLM replays
(Muse Spark via OpenRouter; the model only saw candles and headlines published before each decision).
