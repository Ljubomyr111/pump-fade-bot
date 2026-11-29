#!/usr/bin/env bash
# scripts/run.sh check | paper | live | backtest
cd "$(dirname "$0")/.."
case "$1" in
  check)    .venv/bin/python -m pumpfade check ;;
  paper)    while true; do .venv/bin/python -m pumpfade run; echo "restart in 30s"; sleep 30; done ;;
  live)     read -p "LIVE trading with real money. Type YES: " ok; [ "$ok" = "YES" ] || exit 1
            while true; do .venv/bin/python -m pumpfade run --confirm-live; echo "restart in 30s"; sleep 30; done ;;
  backtest) [ -d data ] || .venv/bin/python -m pumpfade download --data data --start 2025-01-01
            .venv/bin/python -m pumpfade backtest --data data ;;
  *) echo "usage: scripts/run.sh check|paper|live|backtest"; exit 1 ;;
esac
