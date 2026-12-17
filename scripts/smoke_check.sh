#!/usr/bin/env bash
# Safe first check: no network, no broker, paper only.
set -e
cd "$(dirname "$0")/.."
PY=""
for cand in python python3; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" --version >/dev/null 2>&1; then PY="$cand"; break; fi
done
if [ -z "$PY" ]; then echo "No working Python found on PATH"; exit 1; fi
echo "Python: $($PY --version 2>&1)"
echo "Running repository and new-module tests..."
"$PY" -m pytest tests -q
echo "Showing Groww connection status (read-only, no token needed for this check)..."
"$PY" trader-groww/groww_cli.py status || true
echo "Safe paper simulator smoke run on fixture candles..."
"$PY" trader-simulator/sim.py run --candles tests/fixtures/trader-simulator/india-sample.json --market india --starting-cash 10000
echo "No live order was placed."
