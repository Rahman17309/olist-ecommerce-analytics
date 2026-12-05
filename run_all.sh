#!/usr/bin/env bash
# Rebuild everything from scratch: download + verify raw data -> cleaning -> dashboard -> notebooks (executed in place).
set -euo pipefail
cd "$(dirname "$0")"
python src/download_data.py
python src/clean.py
python src/dashboard.py              # stops if a mart does not tie out
python src/screenshot_dashboard.py   # skipped if no Playwright browser is installed
python src/impact.py                 # lever sizing -> data/output/impact/*.csv (notebook 06 re-runs it)
python src/build_notebooks.py
python src/run_notebooks.py
