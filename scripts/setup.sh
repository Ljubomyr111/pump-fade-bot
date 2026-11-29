#!/usr/bin/env bash
# One-time setup on Linux/macOS (VPS friendly).
set -e
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
[ -f config.yaml ] || cp config.example.yaml config.yaml
[ -f .env ] || cp .env.example .env
echo "Done. Edit config.yaml and .env, then: scripts/run.sh check | paper | live | backtest"
