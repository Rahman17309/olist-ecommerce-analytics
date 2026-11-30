#!/usr/bin/env bash
# Rebuild everything from scratch: download + verify raw data -> cleaning -> notebooks (executed in place).
set -euo pipefail
cd "$(dirname "$0")"
python src/download_data.py
python src/clean.py
python src/build_notebooks.py
python src/run_notebooks.py
