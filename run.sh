#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "========================================================"
echo "  Image to PDF Studio - Local Launcher (macOS / Linux)"
echo "========================================================"

if command -v python3 >/dev/null 2>&1; then
  PY_CMD="python3"
elif command -v python >/dev/null 2>&1; then
  PY_CMD="python"
else
  echo "[ERROR] Python 3 not found. Please install Python 3.9+."
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/2] Creating local virtual environment (.venv)..."
  "$PY_CMD" -m venv .venv
  echo "[2/2] Installing dependencies..."
  ".venv/bin/python" -m pip install --upgrade pip >/dev/null 2>&1
  ".venv/bin/python" -m pip install -r requirements.txt
fi

echo "Starting local web server and opening browser..."
".venv/bin/python" app.py --open
