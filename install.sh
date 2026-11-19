#!/usr/bin/env bash
# Install Point2BT for this user: a venv in .venv, the app-menu entry, the BT.CPP checker.
# Run again to update after a git pull.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "== creating .venv"
  python3 -m venv --system-site-packages .venv
fi
echo "== installing Point2BT and its Python packages"
.venv/bin/pip install --quiet --upgrade pip
PYTHONWARNINGS=ignore .venv/bin/pip install --quiet -e '.[dev]'
echo "== app menu + checker"
.venv/bin/python -m point2bt.install
echo
echo "Done. Start it from the app menu (Point2BT), or run: $(pwd)/.venv/bin/point2bt"
