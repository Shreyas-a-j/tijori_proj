#!/usr/bin/env bash
# Start Tijori Lite locally and open it as a browser app window.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -e .
fi

exec .venv/bin/python -m tijori_lite.launcher "$@"
