"""Cleaning pipeline: nine raw Olist CSVs -> typed, validated Parquet tables in data/clean/.

Principles
- Flag, don't drop. Order rows are never deleted: impossible values are nulled or flagged
  so later steps can choose to include or exclude them, and the decision is visible.
- Every rule is logged to data/clean/dq_log.csv with the rows it touched.
- Rows that are removed (only geolocation outliers) go to data/clean/quarantine.parquet
  with a reason, so nothing disappears silently.
- Validation checks (keys, joins, ranges, row counts) are written to
  data/clean/validation_report.csv and the script exits non-zero if any check fails.

Run:  python src/clean.py
"""
from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
CLEAN = ROOT / "data" / "clean"

# Analysis window: complete, well-populated months only. Before Jan 2017 the marketplace
# was ramping up (329 orders in 2016, with a gap in Nov 2016); after Aug 2018 the export
# stops mid-month (20 orders in Sep-Oct 2018).
WINDOW_START = pd.Timestamp("2017-01-01")
WINDOW_END = pd.Timestamp("2018-09-01")  # exclusive

# Two Portuguese categories present in products but missing from Olist's translation file.
EXTRA_TRANSLATIONS = {
    "pc_gamer": "pc_gamer",
    "portateis_cozinha_e_preparadores_de_alimentos": "portable_kitchen_and_food_preparers",
}

# Brazil's bounding box (incl. offshore islands), used to catch impossible coordinates.
BR_LAT = (-33.75, 5.27)
BR_LNG = (-73.99, -32.39)

PAYMENT_TOLERANCE = 1.00  # R$; differences up to this are rounding


class DQLog:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, table: str, rule: str, n: int, action: str) -> None:
        self.rows.append({"rule_id": f"R{len(self.rows) + 1:02d}", "table": table,
                          "rule": rule, "rows_affected": int(n), "action": action})

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows)


def read(name: str) -> pd.DataFrame:
    return pd.read_csv(RAW / name, dtype=str, keep_default_na=False, na_values=[""])


def strip_accents(s: pd.Series) -> pd.Series:
    """'são paulo ' / 'Sao Paulo' / 'sÃo paulo' -> 'sao paulo'."""
    def f(x):
        if pd.isna(x):
            return x
        x = unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode()
        return " ".join(x.lower().replace("'", " ").split())
    return s.map(f)


# ---------------------------------------------------------------- orders
def clean_orders(log: DQLog) -> pd.DataFrame:
    df = read("olist_orders_dataset.csv")
    ts_cols = ["order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date",
               "order_delivered_customer_date", "order_estimated_delivery_date"]
    for c in ts_cols:
        df[c] = pd.to_datetime(df[c], format="%Y-%m-%d %H:%M:%S", errors="coerce")
    log.add("orders", "Parse 5 timestamp columns (local Brazil time, no tz in source)",
            len(df), "typed")

    bad = df["order_delivered_carrier_date"] < df["order_purchase_timestamp"]
    df["flag_carrier_before_purchase"] = bad
    df.loc[bad, "order_delivered_carrier_date"] = pd.NaT
    log.add("orders", "Handed to carrier before the order was placed", bad.sum(),
            "carrier date set to null, row flagged")

    bad = df["order_delivered_customer_date"] < df["order_delivered_carrier_date"]
    df["flag_delivered_before_carrier"] = bad
    log.add("orders", "Delivered to customer before hand-off to carrier", bad.sum(),
            "flagged (delivery date kept: it drives the customer experience)")

    delivered = df["order_status"].eq("delivered")
    bad = delivered & df["order_delivered_customer_date"].isna()
    df["flag_delivered_no_date"] = bad
    log.add("orders", "Status 'delivered' but no delivery date", bad.sum(),
            "flagged, excluded from delivery-time metrics")

    bad = ~delivered & df["order_delivered_customer_date"].notna()
    df["flag_date_status_mismatch"] = bad
    log.add("orders", "Delivery date present but status is not 'delivered'", bad.sum(),
            "flagged (status kept as exported)")

    df["in_window"] = df["order_purchase_timestamp"].between(
        WINDOW_START, WINDOW_END, inclusive="left")
    log.add("orders", f"Outside analysis window {WINDOW_START:%b %Y}-Aug 2018 (partial months)",
            (~df["in_window"]).sum(), "in_window = False (kept, excluded from trends)")

    # Delivery metrics, only where a real delivery date exists.
    has = df["order_delivered_customer_date"].notna()
    df["delivery_days"] = ((df["order_delivered_customer_date"] - df["order_purchase_timestamp"])
                           .dt.total_seconds() / 86400).where(has)
    df["promised_days"] = ((df["order_estimated_delivery_date"] - df["order_purchase_timestamp"])
                           .dt.total_seconds() / 86400)
    # The promise is a date (00:00), so an order is late if it arrives on a later calendar day.
    df["days_late"] = ((df["order_delivered_customer_date"].dt.normalize()
                        - df["order_estimated_delivery_date"].dt.normalize()).dt.days).where(has)
    df["is_late"] = (df["days_late"] > 0).astype("boolean")
    df.loc[~has, "is_late"] = pd.NA
    log.add("orders", "Derive delivery_days, promised_days, days_late, is_late", has.sum(),
            "derived for delivered orders with a date")
    df["purchase_month"] = df["order_purchase_timestamp"].dt.to_period("M").dt.to_timestamp()
    return df


# ---------------------------------------------------------------- items
def clean_items(log: DQLog, orders: pd.DataFrame) -> pd.DataFrame:
    df = read("olist_order_items_dataset.csv")
    df["order_item_id"] = df["order_item_id"].astype(int)
    df["price"] = df["price"].astype(float)
    df["freight_value"] = df["freight_value"].astype(float)
    df["shipping_limit_date"] = pd.to_datetime(df["shipping_limit_date"], format="%Y-%m-%d %H:%M:%S")
    log.add("order_items", "Type ids, prices (BRL) and shipping limit date", len(df), "typed")
    n = (df["freight_value"] == 0).sum()
    log.add("order_items", "Zero freight (free-shipping promotions)", n, "kept, valid business case")
    n = (~orders["order_id"].isin(df["order_id"])).sum()
    log.add("orders", "Orders with no line items (mostly 'unavailable' / 'canceled')", n,
            "kept; they carry no GMV")
    return df


# ---------------------------------------------------------------- payments
def clean_payments(log: DQLog, orders: pd.DataFrame, items: pd.DataFrame) -> pd.DataFrame:
    df = read("olist_order_payments_dataset.csv")
    df["payment_sequential"] = df["payment_sequential"].astype(int)
    df["payment_installments"] = df["payment_installments"].astype(int)
    df["payment_value"] = df["payment_value"].astype(float)
    log.add("payments", "Type sequence, installments and value (BRL)", len(df), "typed")

    bad = df["payment_installments"] == 0
    df.loc[bad, "payment_installments"] = 1
    log.add("payments", "0 installments (a payment is at least 1 installment)", bad.sum(),
            "set to 1")
    bad = df["payment_type"] == "not_defined"
    log.add("payments", "payment_type 'not_defined' (all R$0.00)", bad.sum(),
            "kept as 'not_defined'")
    n = ((df["payment_value"] == 0) & (df["payment_type"] == "voucher")).sum()
    log.add("payments", "R$0.00 voucher rows", n, "kept (fully used vouchers)")
    n = (~orders["order_id"].isin(df["order_id"])).sum()
    log.add("orders", "Order with no payment record", n, "kept, flagged via payment_gap")

    # Reconcile what was paid with what was sold (items + freight) at order level.
    paid = df.groupby("order_id")["payment_value"].sum().rename("paid_value")
    sold = (items.assign(v=items["price"] + items["freight_value"])
                 .groupby("order_id")["v"].sum().rename("items_value"))
    rec = pd.concat([paid, sold], axis=1)
    rec["payment_gap"] = (rec["paid_value"] - rec["items_value"]).round(2)
    over = (rec["payment_gap"] > PAYMENT_TOLERANCE).sum()
    under = (rec["payment_gap"] < -PAYMENT_TOLERANCE).sum()
    log.add("orders", f"Paid more than items+freight by > R${PAYMENT_TOLERANCE:.0f} "
            "(card instalment interest)", over, "flagged; GMV uses item prices")
    log.add("orders", f"Paid less than items+freight by > R${PAYMENT_TOLERANCE:.0f} "
            "(discounts / partial vouchers)", under, "flagged; GMV uses item prices")
    return df, rec


# ---------------------------------------------------------------- reviews
def clean_reviews(log: DQLog, orders: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = read("olist_order_reviews_dataset.csv")
    df["review_score"] = df["review_score"].astype(int)
    for c in ["review_creation_date", "review_answer_timestamp"]:
        df[c] = pd.to_datetime(df[c], format="%Y-%m-%d %H:%M:%S")
    log.add("reviews", "Type score and timestamps", len(df), "typed")
    n = df["review_id"].duplicated(keep=False).sum()
    log.add("reviews", "Rows whose review_id is shared with another order (one survey for a "
            "multi-order basket)", n, "kept; key is (review_id, order_id)")
    df["has_comment"] = df["review_comment_message"].notna()

    # Order-level view: one review per order, the most recent answer wins.
    multi = df["order_id"].duplicated(keep=False)
    order_rev = (df.sort_values(["order_id", "review_answer_timestamp"])
                   .drop_duplicates("order_id", keep="last"))
    log.add("reviews", "Orders with more than one review", df.loc[multi, "order_id"].nunique(),
            "order-level table keeps the latest answered review")
    n = (~orders["order_id"].isin(df["order_id"])).sum()
    log.add("orders", "Orders with no review", n, "kept; review metrics use reviewed orders")
    return df, order_rev[["order_id", "review_id", "review_score", "has_comment",
                          "review_creation_date", "review_answer_timestamp"]]


# ---------------------------------------------------------------- products
def clean_products(log: DQLog) -> pd.DataFrame:
    df = read("olist_products_dataset.csv")
    df = df.rename(columns={"product_name_lenght": "product_name_length",
                            "product_description_lenght": "product_description_length"})
    log.add("products", "Rename misspelt source columns (*_lenght -> *_length)", 2, "renamed columns")
    num = ["product_name_length", "product_description_length", "product_photos_qty",
           "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"]
    for c in num:
        df[c] = df[c].astype(float)
    bad = df["product_weight_g"] == 0
    df.loc[bad, "product_weight_g"] = np.nan
    log.add("products", "Weight of 0 g (physically impossible)", bad.sum(), "set to null")
    n = df["product_length_cm"].isna().sum()
    log.add("products", "Missing dimensions", n, "kept as null")

    miss = df["product_category_name"].isna()
    df["product_category_name"] = df["product_category_name"].fillna("sem_categoria")
    log.add("products", "Missing category", miss.sum(), "set to 'sem_categoria' / 'unknown'")

    tr = read("product_category_name_translation.csv")
    tr = pd.concat([tr, pd.DataFrame({"product_category_name": list(EXTRA_TRANSLATIONS),
                                      "product_category_name_english": list(EXTRA_TRANSLATIONS.values())}),
                    pd.DataFrame({"product_category_name": ["sem_categoria"],
                                  "product_category_name_english": ["unknown"]})])
    df = df.merge(tr, on="product_category_name", how="left")
    n = df["product_category_name"].isin(EXTRA_TRANSLATIONS).sum()
    log.add("products", "Category missing from Olist's translation file (2 categories)", n,
            "translated manually")
    df = df.rename(columns={"product_category_name_english": "category"})
    return df


# ---------------------------------------------------------------- people & places
def clean_customers_sellers(log: DQLog) -> tuple[pd.DataFrame, pd.DataFrame]:
    cust = read("olist_customers_dataset.csv")
    sell = read("olist_sellers_dataset.csv")
    for df, t, p in [(cust, "customers", "customer"), (sell, "sellers", "seller")]:
        before = df[f"{p}_city"].copy()
        df[f"{p}_city"] = strip_accents(df[f"{p}_city"])
        log.add(t, "City names: lower-case, accents and extra spaces removed",
                (before != df[f"{p}_city"]).sum(), "normalised")
        df[f"{p}_zip_code_prefix"] = df[f"{p}_zip_code_prefix"].str.zfill(5)
    log.add("customers", "customer_id is per order; customer_unique_id is the person "
            f"({cust['customer_unique_id'].nunique():,} people, {len(cust):,} ids)",
            len(cust) - cust["customer_unique_id"].nunique(), "documented; repeat analysis uses unique id")
    return cust, sell


def clean_geolocation(log: DQLog, quarantine: list) -> pd.DataFrame:
    df = read("olist_geolocation_dataset.csv")
    df["geolocation_lat"] = df["geolocation_lat"].astype(float)
    df["geolocation_lng"] = df["geolocation_lng"].astype(float)
    df["geolocation_zip_code_prefix"] = df["geolocation_zip_code_prefix"].str.zfill(5)
    dup = df.duplicated()
    log.add("geolocation", "Exact duplicate rows", dup.sum(), "dropped (no information)")
    df = df[~dup]
    out = ~(df["geolocation_lat"].between(*BR_LAT) & df["geolocation_lng"].between(*BR_LNG))
    q = df[out].copy()
    q["reason"] = "coordinates outside Brazil"
    q["table"] = "geolocation"
    quarantine.append(q)
    log.add("geolocation", "Coordinates outside Brazil's bounding box", out.sum(), "quarantined")
    df = df[~out]
    zip_geo = (df.groupby("geolocation_zip_code_prefix")
                 .agg(lat=("geolocation_lat", "median"), lng=("geolocation_lng", "median"),
                      state=("geolocation_state", lambda s: s.mode().iat[0]),
                      n_points=("geolocation_lat", "size"))
                 .reset_index().rename(columns={"geolocation_zip_code_prefix": "zip_code_prefix"}))
    log.add("geolocation", "Collapse to one point per 5-digit zip prefix (median lat/lng)",
            len(zip_geo), "zip-level table")
    return zip_geo


# ---------------------------------------------------------------- validation
def validate(t: dict, raw_counts: dict) -> pd.DataFrame:
    o, it, p, r, pr, c, s = (t[k] for k in ["orders", "order_items", "payments", "reviews",
                                            "products", "customers", "sellers"])
    checks = [
        ("orders: order_id unique", o["order_id"].is_unique),
        ("orders: row count = raw", len(o) == raw_counts["orders"]),
        ("order_items: (order_id, order_item_id) unique",
         not it.duplicated(["order_id", "order_item_id"]).any()),
        ("order_items: row count = raw", len(it) == raw_counts["order_items"]),
        ("order_items -> orders: every order_id exists", it["order_id"].isin(o["order_id"]).all()),
        ("order_items -> products: every product_id exists", it["product_id"].isin(pr["product_id"]).all()),
        ("order_items -> sellers: every seller_id exists", it["seller_id"].isin(s["seller_id"]).all()),
        ("orders -> customers: every customer_id exists", o["customer_id"].isin(c["customer_id"]).all()),
        ("customers: customer_id unique", c["customer_id"].is_unique),
        ("payments -> orders: every order_id exists", p["order_id"].isin(o["order_id"]).all()),
        ("reviews -> orders: every order_id exists", r["order_id"].isin(o["order_id"]).all()),
        ("reviews: (review_id, order_id) unique", not r.duplicated(["review_id", "order_id"]).any()),
        ("reviews: score in 1..5", r["review_score"].between(1, 5).all()),
        ("order_items: price > 0", (it["price"] > 0).all()),
        ("order_items: freight >= 0", (it["freight_value"] >= 0).all()),
        ("payments: value >= 0", (p["payment_value"] >= 0).all()),
        ("payments: installments >= 1", (p["payment_installments"] >= 1).all()),
        ("orders: no carrier hand-off before purchase",
         not (o["order_delivered_carrier_date"] < o["order_purchase_timestamp"]).any()),
        ("orders: no delivery before purchase",
         not (o["order_delivered_customer_date"] < o["order_purchase_timestamp"]).any()),
        ("orders: every purchase timestamp parsed", o["order_purchase_timestamp"].notna().all()),
        ("products: every product has an English category", pr["category"].notna().all()),
        ("products: product_id unique", pr["product_id"].is_unique),
        ("sellers: seller_id unique", s["seller_id"].is_unique),
    ]
    return pd.DataFrame([{"check": k, "passed": bool(v)} for k, v in checks])


def main() -> int:
    CLEAN.mkdir(parents=True, exist_ok=True)
    log, quarantine = DQLog(), []
    raw_counts = {"orders": len(read("olist_orders_dataset.csv")),
                  "order_items": len(read("olist_order_items_dataset.csv"))}

    orders = clean_orders(log)
    items = clean_items(log, orders)
    payments, rec = clean_payments(log, orders, items)
    reviews, order_rev = clean_reviews(log, orders)
    products = clean_products(log)
    customers, sellers = clean_customers_sellers(log)
    zip_geo = clean_geolocation(log, quarantine)

    orders = orders.merge(rec[["paid_value", "items_value", "payment_gap"]],
                          left_on="order_id", right_index=True, how="left")
    orders["flag_payment_mismatch"] = orders["payment_gap"].abs() > PAYMENT_TOLERANCE

    tables = {"orders": orders, "order_items": items, "payments": payments, "reviews": reviews,
              "order_reviews": order_rev, "products": products, "customers": customers,
              "sellers": sellers, "zip_geo": zip_geo}
    for name, df in tables.items():
        df.to_parquet(CLEAN / f"{name}.parquet", index=False, compression="zstd")
    pd.concat(quarantine).to_parquet(CLEAN / "quarantine.parquet", index=False)

    dq = log.frame()
    dq.to_csv(CLEAN / "dq_log.csv", index=False)
    val = validate(tables, raw_counts)
    val.to_csv(CLEAN / "validation_report.csv", index=False)

    pd.set_option("display.width", 200, "display.max_colwidth", 90)
    print(dq.to_string(index=False))
    print()
    print(val.to_string(index=False))
    print(f"\n{val['passed'].sum()}/{len(val)} validation checks passed")
    print("tables:", {k: len(v) for k, v in tables.items()})
    return 0 if val["passed"].all() else 1


if __name__ == "__main__":
    sys.exit(main())
