"""Download the Olist Brazilian E-Commerce public dataset into data/raw/ and verify it.

The dataset is published on Kaggle by Olist (olistbr/brazilian-ecommerce, CC BY-NC-SA 4.0).
Kaggle needs an account and API token, so for a one-command rebuild this script pulls the
same nine CSVs from a public GitHub mirror pinned to one commit, then checks every file
against a SHA-256 hash and byte size. If a file ever differs from what this analysis was
built on, the script stops instead of silently analysing different data.

If you prefer the original source: download the zip from
https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce, unzip it into data/raw/
and run this script with --verify-only.

Run:  python src/download_data.py [--verify-only]
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
MIRROR = ("https://raw.githubusercontent.com/tunguyenn99/ecommerce-data-modeling/"
          "63401c2739ae42dd9bbfa7e20227fe7b7de725a3/dataset/")

# file name -> (bytes, sha256)
FILES = {
    "olist_customers_dataset.csv": (9033957, "983a422239e1712ded753b3bf9ecf47dc73f144d306029dcfa99e70a226883d2"),
    "olist_geolocation_dataset.csv": (61273883, "b514f6fc991b9566aeba02aa5d67e2c3630f034b60a0e05aa0d082a3b66d88d6"),
    "olist_order_items_dataset.csv": (15438671, "0bc4d068c4fe38cbb01bd90e8746e3c613fe7b4baef75fab7b0e329701c3e279"),
    "olist_order_payments_dataset.csv": (5777138, "4f713964f2815dbbaa40b9488268c55aac3627bfce5aa96cf58d1f3616de3cc0"),
    "olist_order_reviews_dataset.csv": (14451670, "012b61c7593e34f51fa614efdf802b9c7056ce6aae5307ddb93236e7cfc797d7"),
    "olist_orders_dataset.csv": (17654914, "8df58ef3d2d7e9944010f7beecd9b75367f5588ec6e3c91cec19ae3345ef9ecf"),
    "olist_products_dataset.csv": (2379446, "3e6569628a17fbc75fd206ee357b59e20364b9afa90f5b6cd5b4d624c58aa9cc"),
    "olist_sellers_dataset.csv": (174703, "1f643d2b950373b85735e7794b20986f528d7a000432e7c6f9bcbb44d0846a0e"),
    "product_category_name_translation.csv": (2613, "a81f0d1f27b27e7293f761bc79e3ce8f348ee39c4b3ed3e49bde38f478586278"),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ok(path: Path, size: int, digest: str) -> bool:
    return path.exists() and path.stat().st_size == size and sha256(path) == digest


def main(verify_only: bool = False) -> int:
    RAW.mkdir(parents=True, exist_ok=True)
    bad = []
    for name, (size, digest) in FILES.items():
        path = RAW / name
        if not ok(path, size, digest) and not verify_only:
            print(f"downloading {name} ...", flush=True)
            urllib.request.urlretrieve(MIRROR + name, path)
        status = "ok" if ok(path, size, digest) else "MISMATCH"
        if status != "ok":
            bad.append(name)
        print(f"{status:8s} {name:42s} {size:>11,d} bytes")
    if bad:
        print(f"\n{len(bad)} file(s) missing or different from the pinned version: {bad}")
        return 1
    print("\nall 9 files verified against pinned SHA-256 hashes")
    return 0


if __name__ == "__main__":
    sys.exit(main(verify_only="--verify-only" in sys.argv))
