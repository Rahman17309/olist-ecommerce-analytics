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
    ("md", """\
**Reading:** Jan–Aug 2018 had 135% more orders than Jan–Aug 2017 and 138% more GMV, while average order
value stayed flat (R$137 in both periods). Growth was volume: more customers and sellers, not bigger
baskets. November 2017 (Black Friday) is the single biggest month. Order volume has been flat since
January 2018 — the YoY rate falls from +809% to +50% because the base caught up, not because demand fell."""),
    ("md", "## 3. Delivery: how often is the promise broken, and where?"),
    ("code", '''\
late_m = con.sql("""
SELECT purchase_month AS month,
       COUNT(*)                                              AS delivered,
       ROUND(100.0 * AVG(CASE WHEN is_late THEN 1 ELSE 0 END), 2) AS late_pct,
       ROUND(MEDIAN(delivery_days), 1)                       AS median_days,
       ROUND(MEDIAN(promised_days), 1)                       AS median_promised_days
FROM orders WHERE in_window AND is_late IS NOT NULL
GROUP BY 1 ORDER BY 1
""").df()
late_m'''),
    ("code", '''\
fig, ax = plt.subplots(figsize=(10, 3.8))
ax.bar(late_m["month"], late_m["late_pct"], width=25,
       color=[BAD if v >= 10 else ACCENT for v in late_m["late_pct"]])
ax.yaxis.set_major_locator(mtick.MultipleLocator(5))
ax.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
ax2 = ax.twinx(); ax2.plot(late_m["month"], late_m["median_days"], color=INK, marker="o", ms=3)
ax2.set_ylabel("median delivery days", color=INK); ax2.set_ylim(0, late_m["median_days"].max() * 1.4)
ax2.spines["top"].set_visible(False); ax2.grid(False)
ax.set_ylabel("% delivered after promised date")
worst = late_m.nlargest(3, "late_pct")
ax.set_title("Late-delivery rate by purchase month (red ≥ 10%) — line: median delivery days",
             loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "02_late_rate_by_month.png"); plt.show()
print("worst months:", ", ".join(f"{m:%b %Y} {v:.1f}%" for m, v in zip(worst.month, worst.late_pct)))'''),
    ("md", """\
**Reading:** lateness is not steady — it spikes in Nov 2017 (Black Friday) and again in Feb–Mar 2018,
when median delivery time also peaked. From April 2018 delivery got faster and lateness fell back, so the
problem is capacity at peaks, not a permanent level."""),
    ("code", '''\
state = con.sql("""
WITH d AS (
    SELECT c.customer_state AS state, o.is_late, o.delivery_days, o.promised_days
    FROM orders o JOIN customers c USING (customer_id)
    WHERE o.in_window AND o.is_late IS NOT NULL
)
SELECT state, COUNT(*) AS delivered,
       ROUND(100.0 * AVG(CASE WHEN is_late THEN 1 ELSE 0 END), 2) AS late_pct,
       ROUND(MEDIAN(delivery_days), 1) AS median_days,
       ROUND(MEDIAN(promised_days), 1) AS median_promised_days,
       -- share of ALL delivered orders (a window here would only see the states left after HAVING)
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM d), 2) AS share_of_orders_pct
FROM d GROUP BY 1 HAVING COUNT(*) >= 500 ORDER BY late_pct DESC
""").df()
overall_late = con.sql("""SELECT 100.0 * AVG(CASE WHEN is_late THEN 1 ELSE 0 END) AS v
    FROM orders WHERE in_window AND is_late IS NOT NULL""").df()["v"].iloc[0]
sp_sellers = con.sql("""SELECT 100.0 * AVG(CASE WHEN seller_state = 'SP' THEN 1 ELSE 0 END) AS v
    FROM sellers""").df()["v"].iloc[0]
print(f"overall late rate {overall_late:.2f}%; {len(state)} states with ≥ 500 delivered orders; "
      f"{sp_sellers:.1f}% of sellers are based in SP")
state'''),
    ("code", '''\
s = state.sort_values("late_pct")
fig, ax = plt.subplots(figsize=(10, 5))
ax.barh(s["state"], s["late_pct"], color=[BAD if v > 1.5 * overall_late else ACCENT
                                          for v in s["late_pct"]])
ax.axvline(overall_late, color=INK, ls="--", lw=1)
ax.text(overall_late + .2, len(s) - .4, f"all states {overall_late:.1f}%", fontsize=8, color=INK)
for y, (v, d) in enumerate(zip(s["late_pct"], s["delivered"])):
    ax.text(v + .2, y, f"{v:.1f}%  (n={d:,})", va="center", fontsize=8, color=INK)
ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
ax.set_xlim(0, s["late_pct"].max() * 1.3)
ax.set_title("Late-delivery rate by customer state (≥ 500 delivered orders) — red: > 1.5× average",
             loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "02_late_rate_by_state.png"); plt.show()'''),
    ("md", """\
**Reading:** lateness is geographic. São Paulo (SP), which takes 42% of delivered orders and hosts 60% of sellers,
has a 4.5% late rate; the North-East states (MA, CE, BA, PB) and Rio (RJ) are 2–4× worse. RJ matters most
in volume: 12,310 delivered orders at 12.1% late. Distant states already get longer promises (median
30 days for MA vs 19 for SP) and are still late more often, so the promise is not compensating enough."""),
    ("md", "## 4. Satisfaction: what does a late delivery do to the review?"),
    ("code", '''\
dist = con.sql("""
SELECT review_score, COUNT(*) AS reviews,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS pct
FROM order_reviews r JOIN orders o USING (order_id) WHERE o.in_window
GROUP BY 1 ORDER BY 1
""").df()
dist'''),
    ("code", '''\
by_late = con.sql("""
WITH d AS (
    SELECT r.review_score, r.has_comment,
           CASE WHEN o.days_late <= 0  THEN '0 · on time'
                WHEN o.days_late <= 3  THEN '1 · 1–3 days late'
                WHEN o.days_late <= 7  THEN '2 · 4–7 days late'
                WHEN o.days_late <= 14 THEN '3 · 8–14 days late'
                ELSE                        '4 · 15+ days late' END AS bucket
    FROM orders o JOIN order_reviews r USING (order_id)
    WHERE o.in_window AND o.is_late IS NOT NULL
)
SELECT bucket, COUNT(*) AS reviews,
       ROUND(AVG(review_score), 2)                                     AS avg_score,
       ROUND(100.0 * AVG(CASE WHEN review_score = 1 THEN 1 ELSE 0 END), 1) AS one_star_pct,
       ROUND(100.0 * AVG(CASE WHEN review_score = 5 THEN 1 ELSE 0 END), 1) AS five_star_pct,
       ROUND(100.0 * AVG(CASE WHEN has_comment THEN 1 ELSE 0 END), 1)   AS with_comment_pct
FROM d GROUP BY 1 ORDER BY 1
""").df()
by_late'''),
    ("code", '''\
fig, ax = plt.subplots(1, 2, figsize=(12, 3.9))
labels = by_late["bucket"].str.slice(4)
ax[0].bar(labels, by_late["avg_score"], color=[ACCENT] + [BAD] * (len(by_late) - 1))
ax[0].set_ylim(1, 5); ax[0].set_title("Average review score (1–5)", loc="left", color=INK)
ax[1].bar(labels, by_late["one_star_pct"], color=[ACCENT] + [BAD] * (len(by_late) - 1))
ax[1].yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
ax[1].set_title("Share of 1-star reviews", loc="left", color=INK)
for a, col, fmt in [(ax[0], "avg_score", "{:.2f}"), (ax[1], "one_star_pct", "{:.1f}%")]:
    for x, v in enumerate(by_late[col]):
        a.text(x, v, fmt.format(v), ha="center", va="bottom", fontsize=9, color=INK)
    a.tick_params(axis="x", labelsize=8, rotation=15)
fig.suptitle("Late deliveries turn 5-star customers into 1-star customers", x=.01, ha="left",
             fontweight="bold", color=INK)
fig.tight_layout(); fig.savefig(IMG / "02_review_by_lateness.png"); plt.show()'''),
    ("md", """\
**Reading:** the drop is steep and immediate. On-time orders average 4.29 stars with 6.6% 1-star
reviews; even 1–3 days late cuts the average by a full star and quadruples the 1-star share, and beyond
a week roughly 7 in 10 reviews are 1-star. Late customers also write comments more often."""),
    ("code", '''\
# How much of all 1-star reviews come from late orders? (descriptive, not causal yet)
share = con.sql("""
SELECT ROUND(100.0 * AVG(CASE WHEN o.is_late THEN 1 ELSE 0 END), 2)          AS late_share_of_all_pct,
       ROUND(100.0 * AVG(CASE WHEN o.is_late THEN 1 ELSE 0 END)
             FILTER (WHERE r.review_score = 1), 2)                            AS late_share_of_1star_pct
FROM orders o JOIN order_reviews r USING (order_id)
WHERE o.in_window AND o.is_late IS NOT NULL
""").df()
share'''),
    ("md", """\
Late orders are 6.68% of reviewed deliveries but 36.82% of all 1-star reviews. This is descriptive:
late orders may also differ in category, region or seller, which Thursday's analysis controls for."""),
    ("md", "## 5. Sellers: how concentrated is GMV?"),
    ("code", '''\
import numpy as np
sel = con.sql("""
SELECT seller_id, SUM(price) AS gmv, COUNT(DISTINCT order_id) AS orders
FROM order_items i JOIN orders o USING (order_id) WHERE o.in_window GROUP BY 1
""").df().sort_values("gmv", ascending=False).reset_index(drop=True)
cum = sel["gmv"].cumsum() / sel["gmv"].sum()
n = len(sel)
top1, top10 = cum.iloc[int(np.ceil(n * .01)) - 1], cum.iloc[int(np.ceil(n * .10)) - 1]
x = np.sort(sel["gmv"].to_numpy())
gini = (2 * np.arange(1, n + 1) - n - 1).dot(x) / (n * x.sum())
small = (sel["orders"] < 10).mean()
print(f"{n:,} active sellers · top 1% → {top1:.1%} of GMV · top 10% → {top10:.1%} · "
      f"Gini {gini:.3f} · {small:.1%} of sellers have < 10 orders")'''),
    ("code", '''\
asc = sel["gmv"].sort_values().to_numpy()
lor = np.insert(asc.cumsum() / asc.sum(), 0, 0)
fig, ax = plt.subplots(figsize=(5.5, 5))
ax.plot(np.linspace(0, 1, n + 1), lor, color=ACCENT, lw=2, label="sellers")
ax.plot([0, 1], [0, 1], color=MUTED, ls="--", lw=1, label="perfect equality")
ax.fill_between(np.linspace(0, 1, n + 1), lor, np.linspace(0, 1, n + 1), color=ACCENT, alpha=.08)
ax.xaxis.set_major_formatter(mtick.PercentFormatter(1)); ax.yaxis.set_major_formatter(mtick.PercentFormatter(1))
ax.set_xlabel("share of sellers (smallest → largest)"); ax.set_ylabel("share of GMV")
ax.set_title(f"Seller GMV is concentrated — Gini {gini:.2f}\\ntop 10% of sellers = {top10:.0%} of GMV",
             loc="left", color=INK)
ax.legend(frameon=False, loc="upper left")
fig.tight_layout(); fig.savefig(IMG / "02_seller_lorenz.png"); plt.show()'''),
    ("md", """\
**Reading:** a long tail — most sellers are small, and the top 10% carry two-thirds of GMV. That makes a
seller scorecard practical: a few hundred sellers decide most of the customer experience."""),
    ("md", "## 6. Retention: do customers come back?"),
    ("code", '''\
rep = con.sql("""
WITH p AS (
    SELECT c.customer_unique_id, COUNT(DISTINCT o.order_id) AS n_orders
    FROM orders o JOIN customers c USING (customer_id)
    WHERE o.in_window AND o.order_status <> 'canceled' GROUP BY 1
)
SELECT COUNT(*) AS customers,
       COUNT(*) FILTER (WHERE n_orders >= 2) AS repeat_customers,
       ROUND(100.0 * COUNT(*) FILTER (WHERE n_orders >= 2) / COUNT(*), 2) AS repeat_pct,
       MAX(n_orders) AS max_orders
FROM p
""").df()
rep'''),
    ("md", """\
**Reading:** about 3 in 100 customers ordered more than once (canceled orders excluded). Olist is close to
a one-purchase business, so the first delivery is effectively the whole relationship — another reason
lateness matters. Wednesday's cohort query checks whether a late first order lowers this further."""),
    ("md", "## 7. How customers pay"),
    ("code", '''\
con.sql("""
WITH p AS (
    SELECT payment_type, COUNT(DISTINCT order_id) AS orders, SUM(payment_value) AS value,
           AVG(payment_installments) AS avg_inst
    FROM payments JOIN orders USING (order_id) WHERE in_window GROUP BY 1
)
SELECT payment_type, orders, ROUND(100.0 * value / SUM(value) OVER (), 1) AS value_share_pct,
       ROUND(avg_inst, 1) AS avg_installments
FROM p ORDER BY value DESC
""").df()'''),
    ("md", "## 8. First findings — and what the rest of the week tests"),
    ("code", '''\
on_time, worst_b = by_late.iloc[0], by_late.iloc[-1]
late_all = by_late.iloc[1:]
late_avg = (late_all["avg_score"] * late_all["reviews"]).sum() / late_all["reviews"].sum()
late_1s = (late_all["one_star_pct"] * late_all["reviews"]).sum() / late_all["reviews"].sum()
findings = pd.DataFrame([
    ("Growth", f"Jan–Aug 2018 orders +{ytd.loc['growth %','orders']:.0f}% YoY, GMV "
               f"+{ytd.loc['growth %','gmv_brl_m']:.0f}%, AOV flat at R${ytd.loc[2018,'aov_brl']:.0f}"),
    ("Mix", f"{n80} of {len(cat)} categories make 80% of GMV; health_beauty and watches_gifts lead"),
    ("Delivery", f"{overall_late:.2f}% of delivered orders late; worst state "
                 f"{state.iloc[0].state} at {state.iloc[0].late_pct:.1f}%"),
    ("Satisfaction", f"on time: {on_time.avg_score:.2f} avg, {on_time.one_star_pct:.1f}% 1-star · "
                     f"late: {late_avg:.2f} avg, {late_1s:.1f}% 1-star · "
                     f"15+ days late: {worst_b.one_star_pct:.1f}% 1-star"),
    ("Sellers", f"top 10% of {n:,} sellers = {top10:.1%} of GMV (Gini {gini:.2f})"),
    ("Retention", f"only {rep.repeat_pct[0]:.2f}% of customers ordered twice"),
], columns=["area", "finding"])
with pd.option_context("display.max_colwidth", 200):
    display(findings)'''),
    ("md", """\
**Next:**
- **Wed (SQL):** seller scorecard (late rate, review score, GMV rank with window functions), the delivery
  funnel (purchase → approval → carrier → customer) to see *which leg* causes lateness, and cohorts.
- **Thu (statistics):** is the late-delivery effect on reviews real once category, state, seller and
  basket size are controlled for? Test it properly (difference with confidence intervals, a regression with
  controls), rather than reading it off this chart."""),
]


# ---------------------------------------------------------------- 03 · SQL deep-dive
NB03 = [
    ("md", """\
# 03 · SQL deep-dive: which delivery leg fails, which sellers, and does it cost repeat business?

**Questions for this notebook** (following Day 2's leads):
1. When an order is late, *which leg* of the journey caused it — payment approval, the seller handing the
   parcel to the carrier, or the carrier's transit?
2. Do sellers who miss their shipping deadline drive lateness, and which **seller → customer state
   routes** produce most late orders?
3. **Seller scorecard:** which high-volume sellers are reliably worse than the marketplace on delivery
   or reviews, with guards against small samples?
4. **Retention:** what do monthly cohorts look like once split baskets are removed, and does a late or
   badly-reviewed first order lower the chance of a second?

All business logic lives in standalone, commented SQL files in [`sql/`](../sql) (CTEs, window functions,
`UNPIVOT`, `FILTER`, `QUANTILE_CONT`), so they can be reviewed and reused outside the notebook. Each
section prints the query, runs it on DuckDB and reads the result. Conventions as before: in-window orders,
GMV = Σ item price, people = `customer_unique_id`."""),
    ("code", SETUP + '''\
from IPython.display import Markdown, display
import numpy as np
from scipy import stats

SQL = ROOT / "sql"

def show_sql(name):
    display(Markdown(f"`sql/{name}`\\n```sql\\n{(SQL / name).read_text().strip()}\\n```"))

def run_sql(name):
    return con.sql((SQL / name).read_text()).df()'''),
    ("md", "## 1. Which leg of the delivery makes an order late?"),
    ("code", 'show_sql("01_delivery_legs.sql")'),
    ("code", '''\
legs = run_sql("01_delivery_legs.sql")
print(f"orders used: {legs.orders_used[0]:,}; left out because a leg was negative "
      f"(e.g. approved after the carrier pickup): {legs.orders_with_negative_leg[0]:,}")
legs.drop(columns=["orders_used", "orders_with_negative_leg"])'''),
    ("code", '''\
# Validation: the three leg means must add up to the mean purchase -> delivery time of the same orders.
check = con.sql("""
SELECT is_late, AVG(delivery_days) AS mean_total
FROM orders
WHERE in_window AND is_late IS NOT NULL AND order_approved_at IS NOT NULL
  AND order_delivered_carrier_date IS NOT NULL
  AND order_approved_at >= order_purchase_timestamp
  AND order_delivered_carrier_date >= order_approved_at
  AND order_delivered_customer_date >= order_delivered_carrier_date
GROUP BY 1 ORDER BY 1
""").df().set_index("is_late")["mean_total"]
sum_on, sum_late = legs.on_time_mean_days.sum(), legs.late_mean_days.sum()
print(f"on time: legs sum {sum_on:.2f} vs total {check[False]:.2f} · "
      f"late: legs sum {sum_late:.2f} vs total {check[True]:.2f}")
assert abs(sum_on - check[False]) < 0.05 and abs(sum_late - check[True]) < 0.05'''),
    ("code", '''\
lab = {"approval": "Payment approval", "seller_handoff": "Seller → carrier",
       "carrier_transit": "Carrier transit"}
y = np.arange(len(legs))[::-1]
fig, ax = plt.subplots(figsize=(10, 3.6))
ax.barh(y + .2, legs.on_time_mean_days, height=.38, color=ACCENT, label="on-time orders")
ax.barh(y - .2, legs.late_mean_days, height=.38, color=BAD, label="late orders")
for yi, (a, b, s) in zip(y, legs[["on_time_mean_days", "late_mean_days", "share_of_excess_pct"]].values):
    ax.text(a + .3, yi + .2, f"{a:.1f} d", va="center", fontsize=8, color=INK)
    ax.text(b + .3, yi - .2, f"{b:.1f} d  ·  {s:.0f}% of the extra time" if s >= 1 else
            f"{b:.1f} d  ·  <1% of the extra time", va="center", fontsize=8,
            color=INK)
ax.set_yticks(y, [lab[l] for l in legs.leg]); ax.set_xlabel("mean days")
ax.set_xlim(0, legs.late_mean_days.max() * 1.45)
ax.legend(frameon=False, loc="upper right")
ax.set_title("Late orders lose their time in the carrier's hands, not at the seller or payment step",
             loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "03_delivery_legs.png"); plt.show()'''),
    ("md", """\
**Reading:** a late order takes about 23 days longer than an on-time one end to end (33.9 vs 11.0 mean days),
and 87% of that extra time is carrier transit; the seller handoff explains about 13% and payment approval almost nothing.
Means are used because they add up exactly across legs (the validation cell checks this); medians tell the
same story (transit 7.0 → 26.2 days). Payment approval is not the problem."""),
    ("md", "## 2. Seller deadlines and the routes that produce late orders"),
    ("code", 'show_sql("02_handoff_vs_late.sql")\nhandoff = run_sql("02_handoff_vs_late.sql")\nhandoff'),
    ("code", '''\
missed, ok = handoff.set_index("seller_handoff").loc[["seller missed shipping limit", "seller shipped on time"]].itertuples(index=False)
print(f"late rate when the seller missed its shipping limit: {missed.late_pct:.1f}% vs "
      f"{ok.late_pct:.1f}% when it shipped on time ({missed.late_pct / ok.late_pct:.1f}×); "
      f"these orders are {missed.share_of_orders_pct:.1f}% of deliveries but "
      f"{missed.share_of_late_orders_pct:.1f}% of late ones")'''),
    ("md", """\
**Reading:** sellers miss the shipping limit on about 9% of orders, and those orders are late about four times
as often (3.9×). That is a lever Olist controls directly through seller rules — but it is the smaller one: about 72%
of late orders were handed over on time and still arrived late, which points back at the carrier leg."""),
    ("code", 'show_sql("03_late_routes.sql")\nroutes = run_sql("03_late_routes.sql")\nroutes.head(12)'),
    ("code", '''\
top_r = routes.head(12).iloc[::-1]
fig, ax = plt.subplots(figsize=(10, 4.8))
ax.barh(top_r.route, top_r.late_orders, color=[BAD if v >= 10 else ACCENT for v in top_r.late_pct])
for yi, (n, p, d) in enumerate(top_r[["late_orders", "late_pct", "delivered"]].values):
    ax.text(n + 12, yi, f"{n:,.0f} late  ·  {p:.1f}% of {d:,.0f}", va="center", fontsize=8, color=INK)
ax.set_xlim(0, top_r.late_orders.max() * 1.45); ax.set_xlabel("late orders (Jan 2017 – Aug 2018)")
ax.set_title(f"Top 12 seller → customer state routes by late orders (red: late rate ≥ 10%)\\n"
             f"together {routes.head(12).share_of_late_pct.sum():.1f}% of all late single-seller orders",
             loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "03_late_routes.png"); plt.show()
print(f"{routes.routes_total[0]} routes in total; top 2 routes = "
      f"{routes.head(2).share_of_late_pct.sum():.1f}% of late orders")'''),
    ("md", """\
**Reading:** two routes out of 408 produce about 39% of late orders. SP → SP has the most late orders only
because it is huge (4.7% late, close to average). **SP → RJ is the real problem lane**: 8.5% of orders, 14.3%
late, 17.6% of all late orders, with a median carrier transit of 9 days against 3.6 within SP. SP → BA, ES and
CE are nearly as bad in rate (12.5–13.9%) but much smaller. A carrier review of the SP → RJ lane is the single most
concentrated fix."""),
    ("md", "## 3. Seller scorecard"),
    ("code", 'show_sql("04_seller_scorecard.sql")\nsc = run_sql("04_seller_scorecard.sql")\nsc.head(15)'),
    ("code", '''\
# How much of the marketplace's pain sits with the watchlist? Totals over ALL single-seller delivered
# orders (including sellers below the 50-order bar).
tot = con.sql("""
WITH single AS (SELECT order_id FROM order_items GROUP BY 1 HAVING COUNT(DISTINCT seller_id) = 1)
SELECT COUNT(*) AS delivered, SUM(CASE WHEN o.is_late THEN 1 ELSE 0 END) AS late_orders,
       SUM(CASE WHEN r.review_score = 1 THEN 1 ELSE 0 END) AS one_star,
       (SELECT SUM(price) FROM order_items JOIN single USING (order_id)
        JOIN orders o2 USING (order_id) WHERE o2.in_window AND o2.is_late IS NOT NULL) AS gmv
FROM orders o JOIN single USING (order_id) LEFT JOIN order_reviews r USING (order_id)
WHERE o.in_window AND o.is_late IS NOT NULL
""").df().iloc[0]
wl = sc[sc.watchlist_reason.notna()]
summary = pd.DataFrame({
    "sellers": [len(sc), len(wl)],
    "share_of_delivered_pct": [100 * sc.delivered.sum() / tot.delivered, 100 * wl.delivered.sum() / tot.delivered],
    "share_of_gmv_pct": [100 * sc.gmv.sum() / tot.gmv, 100 * wl.gmv.sum() / tot.gmv],
    "share_of_late_pct": [100 * sc.late_orders.sum() / tot.late_orders, 100 * wl.late_orders.sum() / tot.late_orders],
    "share_of_1star_pct": [100 * sc.one_star.sum() / tot.one_star, 100 * wl.one_star.sum() / tot.one_star],
}, index=["scored sellers (≥ 50 orders)", "watchlist"]).round(1)
print(f"single-seller delivered orders: {tot.delivered:,.0f}; market late rate {sc.market_late_pct[0]}%; "
      f"review P10 cut-off {sc.review_p10[0]}")
display(sc.watchlist_reason.value_counts().rename("sellers").to_frame())
summary'''),
    ("code", '''\
fig, ax = plt.subplots(figsize=(10, 5.6))
base = sc[sc.watchlist_reason.isna()]
size = lambda g: 12 + 380 * g / sc.gmv.max()
ax.scatter(base.late_pct, base.review_bayes, s=size(base.gmv), color=MUTED, alpha=.45, lw=0,
           label="other scored sellers")
ax.scatter(wl.late_pct, wl.review_bayes, s=size(wl.gmv), color=BAD, alpha=.75, lw=0,
           label=f"watchlist ({len(wl)})")
ax.axvline(sc.market_late_pct[0], color=INK, ls="--", lw=1)
ax.axhline(sc.review_p10[0], color=INK, ls=":", lw=1)
ax.text(sc.market_late_pct[0] + .3, sc.review_bayes.max(), f"market late rate {sc.market_late_pct[0]:.1f}%",
        fontsize=8, color=INK, va="top")
ax.text(sc.late_pct.max(), sc.review_p10[0] + .02, "bottom-10% review cut-off", fontsize=8, color=INK,
        ha="right")
for _, r in wl.nsmallest(5, "gmv_rank").iterrows():
    ax.annotate(f"#{r.gmv_rank} by GMV", (r.late_pct, r.review_bayes), xytext=(6, -10),
                textcoords="offset points", fontsize=7, color=BAD)
ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
ax.set_xlabel("late-delivery rate"); ax.set_ylabel("review score (Bayesian average)")
ax.legend(frameon=False, loc="lower left")
ax.set_title(f"Seller scorecard: {len(sc)} sellers with ≥ 50 orders (bubble = GMV)\\n"
             f"{len(wl)} on the watchlist carry {summary.loc['watchlist','share_of_late_pct']:.0f}% of late orders "
             f"and {summary.loc['watchlist','share_of_1star_pct']:.0f}% of 1-star reviews", loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "03_seller_scorecard.png"); plt.show()'''),
    ("code", '''\
cols = ["gmv_rank", "delivered", "gmv", "late_pct", "late_pct_wilson_low", "missed_ship_limit_pct",
        "review_bayes", "one_star", "watchlist_reason"]
print("Watchlist sellers among the top 50 by GMV (seller ids shortened):")
top_wl = wl[wl.gmv_rank <= 50].assign(seller=lambda d: d.seller_id.str[:8]).set_index("seller")[cols]
top_wl'''),
    ("code", '''\
# Does missing the shipping limit explain the late watchlist sellers? Compare medians.
grp = sc.assign(group=sc.watchlist_reason.fillna("not on watchlist")).groupby("group")
grp[["late_pct", "missed_ship_limit_pct", "review_bayes"]].median().round(2).join(grp.size().rename("sellers"))'''),
    ("md", """\
**Reading:** 78 of the 412 sellers with at least 50 orders land on the watchlist — late more often than the
market even at the optimistic end of a 95% Wilson interval, or in the bottom 10% on shrunk review score.
They handle 20.4% of single-seller deliveries but carry 31.4% of late orders and 29.9% of 1-star reviews.
The "late" sellers miss their shipping limit more than twice as often as sellers off the list (median 9.7%
vs 3.8%; 29.4% for "late + low reviews"), so for them seller rules (handling-time SLAs, penalties) are the
right tool. The "low reviews" sellers deliver on time about as often as everyone else (median late rate
5.9% vs 5.1%), so their problem is product or listing quality, not logistics. Four of the top five sellers
by GMV are on the watchlist, so this is not a long-tail issue — and the Wilson / Bayesian guards keep
small sellers with a few unlucky orders off the list."""),
    ("md", "## 4. Retention: cohorts and the effect of the first experience"),
    ("code", 'show_sql("07_split_baskets.sql")\nsplit = run_sql("07_split_baskets.sql")\nsplit'),
    ("md", """\
**Reading:** Day 2's 3.06% "repeat customers" overstates loyalty: about 29% of them only placed several
orders within the same 24 hours (split baskets — usually several sellers or a payment retry). Customers
who genuinely came back are about 2.2% of all customers. The cohort and repeat queries below therefore
count a return only if it is more than 24 hours after the first order."""),
    ("code", 'show_sql("05_cohort_retention.sql")\ncoh = run_sql("05_cohort_retention.sql")\ncoh.head()'),
    ("code", '''\
tri = coh.pivot(index="cohort", columns="months_since", values="return_pct")
sizes = coh.groupby("cohort")["cohort_size"].first()
tri = tri.reindex(sorted(set(coh.cohort)), columns=range(1, 13))
# mask cells the data cannot observe yet (cohort month + k after Aug 2018)
last = pd.Timestamp("2018-08-01")
for c in tri.index:
    for k in tri.columns:
        if c + pd.DateOffset(months=k) > last:
            tri.loc[c, k] = np.nan
        elif pd.isna(tri.loc[c, k]):
            tri.loc[c, k] = 0.0
fig, ax = plt.subplots(figsize=(11, 6.2))
im = ax.imshow(tri.values, cmap="Blues", aspect="auto", vmin=0, vmax=np.nanpercentile(tri.values, 98))
for i in range(tri.shape[0]):
    for j in range(tri.shape[1]):
        v = tri.values[i, j]
        if not np.isnan(v):
            ax.text(j, i, f"{v:.2f}", ha="center", va="center", fontsize=7,
                    color="white" if v > np.nanpercentile(tri.values, 80) else INK)
ax.set_xticks(range(12), [f"+{k}" for k in tri.columns])
ax.set_yticks(range(len(tri)), [f"{c:%b %Y} (n={sizes[c]:,})" for c in tri.index], fontsize=8)
ax.set_xlabel("months after first purchase"); ax.grid(False)
fig.colorbar(im, ax=ax, fraction=.025, label="% of cohort ordering again")
ax.set_title("Monthly cohorts: % of customers who order again k months later (split baskets excluded)",
             loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "03_cohort_retention.png"); plt.show()
w = coh[coh.apply(lambda r: r.cohort + pd.DateOffset(months=int(r.months_since)) <= last, axis=1)]
curve = (w.groupby("months_since").returning_customers.sum()
         / coh.assign(obs=lambda d: d.cohort).drop_duplicates("cohort")
              .pipe(lambda s: pd.Series({k: s[s.cohort + pd.DateOffset(months=k) <= last].cohort_size.sum()
                                         for k in range(1, 13)})) * 100)
print("weighted return % by month after first purchase:", curve.round(3).to_dict())'''),
    ("md", """\
**Reading:** there is no classic retention curve to manage: in any month after the first purchase only a
few tenths of a percent of a cohort come back, with no cohort standing out. Retention will not move the
numbers in the short term; the first order *is* the customer relationship."""),
    ("code", 'show_sql("06_repeat_by_first_experience.sql")\nrep1 = run_sql("06_repeat_by_first_experience.sql")'),
    ("code", '''\
def wilson(k, n, z=1.96):
    p = k / n; d = 1 + z**2 / n
    c = (p + z**2 / (2 * n)) / d; h = z * np.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / d
    return c - h, c + h

rep1["repeat_pct"] = 100 * rep1.repeaters / rep1.customers
ci = rep1.apply(lambda r: wilson(r.repeaters, r.customers), axis=1, result_type="expand") * 100
rep1["ci_low"], rep1["ci_high"] = ci[0], ci[1]
display(rep1.round(2))

# Two-proportion z-test: late vs on-time first delivery
d = rep1[rep1.dimension == "delivery"].set_index("first_experience")
k1, n1, k0, n0 = d.loc["late", "repeaters"], d.loc["late", "customers"], d.loc["on time", "repeaters"], d.loc["on time", "customers"]
p1, p0 = k1 / n1, k0 / n0; pp = (k1 + k0) / (n1 + n0)
z = (p1 - p0) / np.sqrt(pp * (1 - pp) * (1 / n1 + 1 / n0)); pval = 2 * stats.norm.sf(abs(z))
se = np.sqrt(p1 * (1 - p1) / n1 + p0 * (1 - p0) / n0)
print(f"180-day repeat: late first order {100*p1:.2f}% vs on time {100*p0:.2f}% · "
      f"difference {100*(p1-p0):+.2f} pp (95% CI {100*(p1-p0-1.96*se):+.2f} to {100*(p1-p0+1.96*se):+.2f}) · "
      f"relative {100*(p1/p0-1):+.0f}% · z = {z:.2f}, p = {pval:.3f}")
r = rep1[rep1.dimension == "review"].set_index("first_experience")
table = [[r.loc[g, "repeaters"], r.loc[g, "customers"] - r.loc[g, "repeaters"]] for g in ["1–2 stars", "4–5 stars"]]
chi2, p_rev, _, _ = stats.chi2_contingency(table, correction=False)
print(f"180-day repeat: 1–2 stars {r.loc['1–2 stars','repeat_pct']:.2f}% vs 4–5 stars "
      f"{r.loc['4–5 stars','repeat_pct']:.2f}% · chi-square p = {p_rev:.3f}")'''),
    ("code", '''\
fig, ax = plt.subplots(figsize=(10, 3.6))
plot = rep1[rep1.first_experience != "no review"].reset_index(drop=True)
xs = np.arange(len(plot))
colors = [BAD if e in ("late", "1–2 stars") else ACCENT for e in plot.first_experience]
ax.bar(xs, plot.repeat_pct, color=colors, width=.6)
ax.errorbar(xs, plot.repeat_pct, yerr=[plot.repeat_pct - plot.ci_low, plot.ci_high - plot.repeat_pct],
            fmt="none", ecolor=INK, capsize=4, lw=1)
for x, (v, n) in zip(xs, plot[["repeat_pct", "customers"]].values):
    ax.text(x + .32, v, f"{v:.2f}%\\n(n={n:,.0f})", fontsize=8, color=INK, va="center")
ax.set_xticks(xs, [f"{dim}: {e}" for dim, e in zip(plot.dimension, plot.first_experience)], fontsize=8)
ax.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=1))
ax.set_ylabel("ordered again within 180 days")
ax.set_title("Repeat purchase within 180 days by first-order experience — small gaps, wide 95% CIs",
             loc="left", color=INK)
fig.tight_layout(); fig.savefig(IMG / "03_repeat_by_first_experience.png"); plt.show()'''),
    ("md", """\
**Reading:** customers whose first order arrived late came back within 180 days less often (1.58% vs
2.00%, −21% relative), and customers who gave 1–2 stars less often than those who gave 4–5 stars (1.68% vs 2.03%, p = 0.045). But
the evidence is **borderline**: the pooled z-test gives p = 0.066 for lateness, and the unpooled 95% CI
of the difference only just excludes zero. With a ~2% base rate, even a real effect is worth little in
absolute repeat orders: lateness mainly costs the *review* and the first-order experience, not much repeat
revenue. I would not size R$ impact on repeat purchases from this. Late customers also differ in region and category, so Thursday's
analysis controls for those before calling any of this causal."""),
    ("md", "## 5. What the SQL deep-dive adds"),
    ("code", '''\
transit = legs.set_index("leg").loc["carrier_transit"]
w_sum = summary.loc["watchlist"]
rj = routes.set_index("route").loc["SP → RJ"]
findings = pd.DataFrame([
    ("Delivery legs", f"{transit.share_of_excess_pct:.0f}% of the extra time of late orders is carrier transit "
                      f"(late {transit.late_median_days:.1f} vs on time {transit.on_time_median_days:.1f} median days)"),
    ("Seller deadline", f"missed shipping limit → {missed.late_pct:.1f}% late vs {ok.late_pct:.1f}%; "
                        f"{missed.share_of_late_orders_pct:.1f}% of late orders"),
    ("Routes", f"SP → RJ: {rj.share_of_orders_pct:.1f}% of orders, {rj.late_pct:.1f}% late, "
               f"{rj.share_of_late_pct:.1f}% of all late orders"),
    ("Seller scorecard", f"{len(wl)} of {len(sc)} scored sellers on the watchlist: "
                         f"{w_sum.share_of_delivered_pct:.1f}% of deliveries, {w_sum.share_of_late_pct:.1f}% of late "
                         f"orders, {w_sum.share_of_1star_pct:.1f}% of 1-star reviews"),
    ("Split baskets", f"{split.share_of_multi_order_pct[:2].sum():.1f}% of multi-order customers ordered within "
                      f"24 h only; true return rate {split.pct_of_all_customers.iloc[2]:.2f}%"),
    ("First experience", f"180-day repeat {100*p1:.2f}% after a late first order vs {100*p0:.2f}% on time "
                         f"(p = {pval:.3f})"),
], columns=["area", "finding"])
with pd.option_context("display.max_colwidth", 200):
    display(findings)'''),
    ("md", """\
**Next — Thursday (statistics):** estimate the effect of lateness on review score with controls for state,
category, seller and basket size (regression with robust standard errors, plus a matched comparison), and
re-test the repeat-purchase gap with the same controls."""),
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
    "03_sql_deep_dive.ipynb": NB03,
}

if __name__ == "__main__":
    import sys
    filt = sys.argv[1] if len(sys.argv) > 1 else ""
    NB.mkdir(exist_ok=True)
    for name, cells in NOTEBOOKS.items():
        if filt in name:
            build(cells, NB / name)
