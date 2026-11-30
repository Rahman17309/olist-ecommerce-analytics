"""Execute every notebook in notebooks/ in place with nbclient, so committed outputs are real.

Run:  python src/run_notebooks.py [name-filter]
"""
from __future__ import annotations

import sys
from pathlib import Path

import nbformat
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parents[1]


def main(filt: str = "") -> None:
    for path in sorted((ROOT / "notebooks").glob("*.ipynb")):
        if filt not in path.name:
            continue
        nb = nbformat.read(path, as_version=4)
        NotebookClient(nb, timeout=900, kernel_name="python3",
                       resources={"metadata": {"path": str(path.parent)}}).execute()
        nbformat.write(nb, path)
        print("executed", path.relative_to(ROOT))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
