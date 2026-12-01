"""Write the analysis notebooks from source cells, so they are diff-able and rebuildable.

Run:  python src/build_notebooks.py [name-filter]   (then python src/run_notebooks.py to execute them)
"""
from __future__ import annotations

from pathlib import Path

import nbformat as nbf

ROOT = Path(__file__).resolve().parents[1]
NB = ROOT / "notebooks"

SETUP = '''\
from pathlib import Path
import duckdb
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import pandas as pd

ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
CLEAN, RAW, IMG = ROOT / "data/clean", ROOT / "data/raw", ROOT / "images"
IMG.mkdir(exist_ok=True)
pd.set_option("display.width", 160, "display.max_colwidth", 80)
plt.rcParams.update({"figure.dpi": 110, "savefig.dpi": 150, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True, "grid.alpha": .25,
                     "font.size": 10})
INK, ACCENT, MUTED, BAD = "#1f2937", "#2563eb", "#9ca3af", "#dc2626"
con = duckdb.connect()
for t in ["orders", "order_items", "payments", "reviews", "order_reviews", "products",
          "customers", "sellers", "zip_geo"]:
    con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{(CLEAN / t).as_posix()}.parquet')")
'''

NB01 = [
    ("md", """\
# 01 · Data quality: raw Olist export → analysis-ready tables

**Question for this notebook:** can the nine raw Olist files be trusted for the week's analysis, and what
exactly had to change to make them trustworthy?

The cleaning itself lives in `src/clean.py` (one place, re-runnable). This notebook reads its outputs —
the rule log, the quarantine and the validation report — and checks them independently with DuckDB SQL,
so the data-quality story is auditable rather than asserted."""),
    ("code", SETUP),
    ("md", "## 1. What arrived: raw shape of the nine files"),
    ("code", '''\
raw = []
for f in sorted(RAW.glob("*.csv")):
    df = pd.read_csv(f, dtype=str, keep_default_na=False, na_values=[""])
    raw.append({"file": f.name, "rows": len(df), "cols": df.shape[1],
                "exact_dup_rows": int(df.duplicated().sum()),
                "null_cells": int(df.isna().sum().sum()),
                "MB": round(f.stat().st_size / 1e6, 1)})
raw = pd.DataFrame(raw)
raw'''),
    ("md", "## 2. The cleaning rules that fired (from `dq_log.csv`)"),
    ("code", '''\
dq = pd.read_csv(CLEAN / "dq_log.csv")
dq[~dq["action"].isin(["typed"])]'''),
    ("md", """\
## 3. Independent re-checks in SQL

The pipeline says it fixed or flagged these problems. Re-derive the key counts from the clean tables with
DuckDB instead of trusting the log."""),
    ("code", '''\
checks = con.sql("""
WITH o AS (SELECT * FROM orders),
item_tot AS (
    SELECT order_id, SUM(price + freight_value) AS items_value, COUNT(*) AS n_items
    FROM order_items GROUP BY order_id
),
pay_tot AS (SELECT order_id, SUM(payment_value) AS paid FROM payments GROUP BY order_id)
SELECT
    COUNT(*)                                                         AS orders,
    COUNT(*) FILTER (WHERE in_window)                                AS orders_in_window,
    COUNT(*) FILTER (WHERE flag_carrier_before_purchase)             AS carrier_before_purchase,
    COUNT(*) FILTER (WHERE flag_delivered_before_carrier)            AS delivered_before_carrier,
    COUNT(*) FILTER (WHERE flag_delivered_no_date)                   AS delivered_no_date,
    COUNT(*) FILTER (WHERE i.order_id IS NULL)                       AS orders_without_items,
    COUNT(*) FILTER (WHERE p.order_id IS NULL)                       AS orders_without_payment,
    COUNT(*) FILTER (WHERE ABS(p.paid - i.items_value) > 1)          AS payment_mismatch_gt_1brl,
    ROUND(SUM(p.paid - i.items_value) FILTER (WHERE ABS(p.paid - i.items_value) > 1), 2)
                                                                     AS net_mismatch_brl
FROM o
LEFT JOIN item_tot i USING (order_id)
LEFT JOIN pay_tot  p USING (order_id)
""").df().T.rename(columns={0: "value"})
checks'''),
    ("md", "Every count matches the rule log above (R02–R04, R10, R15–R17), so the log is a faithful record."),
    ("code", '''\
val = pd.read_csv(CLEAN / "validation_report.csv")
print(f"{val.passed.sum()}/{len(val)} validation checks passed")
val'''),
    ("md", """\
## 4. Why the analysis window is Jan 2017 – Aug 2018

Trend metrics are only fair over complete, well-populated months. A window function shows each month's
volume against the previous month, which makes the ramp-up and the export cut-off obvious."""),
    ("code", '''\
monthly = con.sql("""
WITH m AS (
    SELECT DATE_TRUNC('month', order_purchase_timestamp) AS month, COUNT(*) AS orders
    FROM orders GROUP BY 1
)
SELECT month, orders,
       LAG(orders) OVER (ORDER BY month)                         AS prev_month,
       ROUND(100.0 * orders / LAG(orders) OVER (ORDER BY month) - 100, 1) AS mom_pct,
       ROUND(100.0 * SUM(orders) OVER (ORDER BY month) / SUM(orders) OVER (), 2) AS cum_share_pct
FROM m ORDER BY month
""").df()
monthly'''),
    ("code", '''\
win = monthly["month"].between("2017-01-01", "2018-08-01")
fig, ax = plt.subplots(figsize=(10, 3.8))
ax.bar(monthly["month"], monthly["orders"], width=25,
       color=[ACCENT if w else MUTED for w in win])
ax.set_title("Orders per purchase month — blue = analysis window (Jan 2017 – Aug 2018)",
             loc="left", color=INK)
ax.set_ylabel("orders"); ax.set_ylim(0, 9600)
ax.yaxis.set_major_formatter(mtick.StrMethodFormatter("{x:,.0f}"))
out_n = int(monthly.loc[~win, "orders"].sum())
ax.annotate(f"{out_n} orders outside the window\\n(2016 ramp-up, Sep–Oct 2018 cut-off)",
            xy=(monthly["month"].iloc[-1], 50), xytext=(pd.Timestamp("2018-04-15"), 8400),
            arrowprops=dict(arrowstyle="->", color=MUTED), color=INK, fontsize=9)
peak = monthly.loc[monthly["orders"].idxmax()]
ax.annotate(f"{peak.orders:,} — {peak.month:%b %Y} (Black Friday)", xy=(peak.month, peak.orders),
            xytext=(pd.Timestamp("2016-10-01"), peak.orders * .92), color=INK, fontsize=9,
            arrowprops=dict(arrowstyle="->", color=MUTED))
fig.tight_layout(); fig.savefig(IMG / "01_orders_per_month_window.png"); plt.show()'''),
    ("md", "## 5. Where the gaps are: missing values after cleaning"),
    ("code", '''\
o = pd.read_parquet(CLEAN / "orders.parquet")
cols = ["order_approved_at", "order_delivered_carrier_date", "order_delivered_customer_date",
        "delivery_days", "paid_value", "items_value"]
miss = (o[cols].isna().groupby(o["order_status"]).sum()
         .assign(orders=o["order_status"].value_counts()).sort_values("orders", ascending=False))
miss'''),
    ("md", """\
Missing delivery dates are almost entirely orders that never reached a customer (shipped, canceled,
unavailable, invoiced…), which is expected, not a defect. Only 8 *delivered* orders lack a date (flagged
by R04)."""),
    ("code", '''\
rules = dq[~dq["action"].isin(["typed"]) & ~dq["rule"].str.startswith("Derive")
           & ~dq["rule"].str.startswith("Collapse")].copy()
rules["label"] = rules["table"] + ": " + rules["rule"].str.slice(0, 64)
rules = rules.sort_values("rows_affected")
fig, ax = plt.subplots(figsize=(11, 7.5))
colors = [BAD if ("quarantin" in a or "dropped" in a) else ACCENT if ("set to" in a or "normalised" in a
          or "translated" in a or "renamed" in a) else MUTED for a in rules["action"]]
ax.barh(rules["label"], rules["rows_affected"], color=colors)
ax.set_xscale("log")
ax.set_xlabel("rows affected (log scale)")
ax.set_title("What the pipeline did — red: removed · blue: corrected · grey: flagged/kept",
             loc="left", color=INK)
for y, v in enumerate(rules["rows_affected"]):
    ax.text(v * 1.1, y, f"{v:,}", va="center", fontsize=8, color=INK)
ax.tick_params(axis="y", labelsize=8)
fig.tight_layout(); fig.savefig(IMG / "01_dq_rules.png"); plt.show()'''),
    ("md", """\
## 6. Payments vs items: an early finding

Paid value and item value (price + freight) agree to within R$1 for most orders. Where they don't, the
gap is mostly *positive*: customers paying more than the basket price, which is what credit-card
instalment interest looks like. Check that against the number of instalments."""),
    ("code", '''\
gap = con.sql("""
WITH inst AS (
    SELECT order_id, MAX(payment_installments) AS max_inst,
           BOOL_OR(payment_type = 'credit_card') AS card
    FROM payments GROUP BY order_id
)
SELECT CASE WHEN o.payment_gap > 1 THEN 'paid more (> R$1)'
            WHEN o.payment_gap < -1 THEN 'paid less (> R$1)'
            ELSE 'within R$1' END                      AS bucket,
       COUNT(*)                                         AS orders,
       ROUND(AVG(i.max_inst), 1)                        AS avg_max_installments,
       ROUND(100.0 * AVG(CASE WHEN i.card THEN 1 ELSE 0 END), 1) AS pct_card,
       ROUND(MEDIAN(o.payment_gap), 2)                  AS median_gap_brl
FROM orders o JOIN inst i USING (order_id)
WHERE o.items_value IS NOT NULL
GROUP BY 1 ORDER BY orders DESC
""").df()
gap'''),
    ("md", """\
Orders that paid more carry far more instalments than the rest, consistent with instalment interest.
**Decision:** GMV in this project is measured on item prices (what sellers sold), not on payment value,
and the mismatch is kept as a flag rather than "corrected".

## 7. Analysis-ready baseline (in-window orders)"""),
    ("code", '''\
base = con.sql("""
WITH o AS (SELECT * FROM orders WHERE in_window),
gmv AS (SELECT order_id, SUM(price) AS gmv, SUM(freight_value) AS freight FROM order_items GROUP BY 1)
SELECT COUNT(*)                                                   AS orders,
       COUNT(DISTINCT c.customer_unique_id)                       AS customers,
       ROUND(SUM(g.gmv) / 1e6, 2)                                 AS gmv_brl_m,
       ROUND(SUM(g.freight) / 1e6, 2)                             AS freight_brl_m,
       ROUND(100.0 * AVG(CASE WHEN order_status = 'delivered' THEN 1 ELSE 0 END), 2) AS pct_delivered,
       ROUND(100.0 * AVG(CASE WHEN is_late THEN 1.0 ELSE 0.0 END) FILTER (WHERE is_late IS NOT NULL), 2)
                                                                  AS pct_late_of_delivered,
       ROUND(MEDIAN(delivery_days), 1)                            AS median_delivery_days
FROM o JOIN customers c USING (customer_id) LEFT JOIN gmv g USING (order_id)
""").df().T.rename(columns={0: "value"})
base'''),
    ("code", '''\
con.sql("""
SELECT COUNT(DISTINCT category) AS categories,
       COUNT(DISTINCT category) FILTER (WHERE category <> 'unknown') AS named_categories,
       COUNT(*) FILTER (WHERE category = 'unknown') AS products_unknown
FROM products""").df()'''),
    ("md", """\
These are the baseline numbers the rest of the week builds on. Tomorrow (EDA) breaks them down by month,
state, category and seller, and starts testing the main hypothesis: **late delivery is what drives
1-star reviews.**"""),
]

# ---------------------------------------------------------------- 02 · EDA
NB02 = [
    ("md", """\
# 02 · Exploratory analysis: growth, mix, delivery and reviews

**Question for this notebook:** what does the marketplace look like across the analysis window
(Jan 2017 – Aug 2018), and where should the deeper work (SQL, statistics) focus?

Each section answers one of the five business questions from the README with a first, descriptive
look. Every number quoted in the markdown is printed by the cell above it.

Conventions: in-window orders only; GMV = Σ item price (freight separate); people are counted on
`customer_unique_id`; lateness = delivered after the date promised at checkout."""),
    ("code", SETUP),
    ("md", "## 1. Growth: orders, GMV and average order value by month"),
    ("code", '''\
monthly = con.sql("""
WITH g AS (SELECT order_id, SUM(price) AS gmv FROM order_items GROUP BY 1),
m AS (
    SELECT purchase_month AS month, COUNT(*) AS orders,
           SUM(g.gmv) AS gmv, AVG(g.gmv) AS aov
    FROM orders o LEFT JOIN g USING (order_id)
    WHERE in_window GROUP BY 1
)
SELECT month, orders, ROUND(gmv / 1e3, 1) AS gmv_brl_k, ROUND(aov, 2) AS aov_brl,
       ROUND(100.0 * orders / LAG(orders, 12) OVER (ORDER BY month) - 100, 1) AS orders_yoy_pct,
       ROUND(AVG(orders) OVER (ORDER BY month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 0)
                                                                       AS orders_3m_avg
FROM m ORDER BY month
""").df()
monthly'''),
    ("code", '''\
ytd = con.sql("""
WITH g AS (SELECT order_id, SUM(price) AS gmv FROM order_items GROUP BY 1)
SELECT YEAR(purchase_month) AS year, COUNT(*) AS orders, ROUND(SUM(gmv) / 1e6, 2) AS gmv_brl_m,
       ROUND(SUM(gmv) / COUNT(g.order_id), 2) AS aov_brl
FROM orders o LEFT JOIN g USING (order_id)
WHERE in_window AND MONTH(purchase_month) <= 8
GROUP BY 1 ORDER BY 1
""").df().set_index("year")
ytd.loc["growth %"] = (ytd.loc[2018] / ytd.loc[2017] * 100 - 100).round(1)
ytd'''),
    ("code", '''\
fig, ax = plt.subplots(1, 2, figsize=(12, 3.8))
ax[0].bar(monthly["month"], monthly["gmv_brl_k"], width=25, color=ACCENT)
ax[0].set_title("GMV per month (R$ thousand)", loc="left", color=INK)
ax[0].yaxis.set_major_formatter(mtick.StrMethodFormatter("{x:,.0f}"))
ax[1].plot(monthly["month"], monthly["aov_brl"], color=INK, marker="o", ms=3)
ax[1].set_title("Average order value (R$)", loc="left", color=INK)
ax[1].set_ylim(0, monthly["aov_brl"].max() * 1.2)
for a in ax:
    a.tick_params(axis="x", rotation=45)
fig.suptitle("Growth came from more orders, not bigger baskets", x=0.01, ha="left",
             fontweight="bold", color=INK)
fig.tight_layout(); fig.savefig(IMG / "02_monthly_growth.png"); plt.show()
print(f"AOV range: R${monthly.aov_brl.min():.2f} – R${monthly.aov_brl.max():.2f}; "
      f"orders range: {monthly.orders.min():,} – {monthly.orders.max():,}")'''),
    ("md", "## 2. Mix: which categories make the money, and how concentrated is it?"),
    ("code", '''\
cat = con.sql("""
WITH c AS (
    SELECT p.category, COUNT(DISTINCT i.order_id) AS orders, SUM(i.price) AS gmv
    FROM order_items i JOIN orders o USING (order_id) JOIN products p USING (product_id)
    WHERE o.in_window GROUP BY 1
)
SELECT category, orders, ROUND(gmv / 1e3, 1) AS gmv_brl_k,
       ROUND(gmv / orders, 2) AS gmv_per_order,
       ROUND(100.0 * gmv / SUM(gmv) OVER (), 2) AS share_pct,
       ROUND(100.0 * SUM(gmv) OVER (ORDER BY gmv DESC) / SUM(gmv) OVER (), 1) AS cum_share_pct,
       RANK() OVER (ORDER BY gmv DESC) AS rnk
FROM c ORDER BY gmv DESC
""").df()
n80 = int((cat["cum_share_pct"] < 80).sum() + 1)
print(f"{len(cat)} categories; the top {n80} make 80% of GMV; top 10 = "
      f"{cat.share_pct.head(10).sum():.1f}%")
cat.head(15)'''),
    ("code", '''\
top = cat.head(15).iloc[::-1]
fig, ax = plt.subplots(figsize=(10, 5.2))
ax.barh(top["category"], top["gmv_brl_k"], color=ACCENT)
for y, (v, s) in enumerate(zip(top["gmv_brl_k"], top["share_pct"])):
    ax.text(v + 15, y, f"R${v:,.0f}k · {s:.1f}%", va="center", fontsize=8, color=INK)
ax.set_xlim(0, top["gmv_brl_k"].max() * 1.25)
ax.set_xlabel("GMV, R$ thousand (Jan 2017 – Aug 2018)")
ax.set_title(f"Top 15 of {len(cat)} categories by GMV — {n80} categories make 80% of it",
             loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "02_category_gmv.png"); plt.show()'''),
]


def build(cells, path: Path) -> None:
    nb = nbf.v4.new_notebook()
    nb.cells = [nbf.v4.new_markdown_cell(s) if k == "md" else nbf.v4.new_code_cell(s)
                for k, s in cells]
    nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    nbf.write(nb, path)
    print("wrote", path.relative_to(ROOT))


NOTEBOOKS = {
    "01_data_quality.ipynb": NB01,
    "02_eda.ipynb": NB02,
}

if __name__ == "__main__":
    import sys
    filt = sys.argv[1] if len(sys.argv) > 1 else ""
    NB.mkdir(exist_ok=True)
    for name, cells in NOTEBOOKS.items():
        if filt in name:
            build(cells, NB / name)
