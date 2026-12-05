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


# ---------------------------------------------------------------- 04 · Statistics
NB04 = [
    ("md", """\
# 04 · Statistics: how much does a late delivery cost in review score — and is it really the lateness?

Day 2 showed that late orders average about 2 stars less than on-time ones. That is a *raw* gap: late
orders are also more often bound for distant states, placed in peak months and in certain categories,
each of which might lower reviews on its own. Before Saturday puts an R$ figure on fixing delivery, this
notebook checks how much of the gap survives once those differences are held fixed.

**Questions**
1. What is the raw gap, and is it statistically solid?
2. Do late and on-time orders differ on things that could also drive reviews (balance check)?
3. How big is the effect after controls — month, geography, product, basket, promised time and **each
   seller's own baseline** (seller fixed effects) — with seller-clustered standard errors?
4. Does a matched comparison (like-for-like orders) agree with the regression?
5. How does the effect grow with days late, and how many 1-star reviews does lateness account for?
6. Robustness: review timing, years, a negative-control outcome.
7. Re-test Day 3's repeat-purchase gap with controls, and check whether the test had the power to see it.

Analysis table: [`sql/08_review_model_base.sql`](../sql/08_review_model_base.sql) (one row per reviewed,
delivered, in-window order). All controls describe the order *before* it ships, so none of them can be a
consequence of the lateness."""),
    ("code", SETUP + '''\
from IPython.display import Markdown, display
import numpy as np
from scipy import stats
import statsmodels.api as sm
import statsmodels.formula.api as smf
import patsy

SQL = ROOT / "sql"
rng = np.random.default_rng(42)

def show_sql(name):
    display(Markdown(f"`sql/{name}`\\n```sql\\n{(SQL / name).read_text().strip()}\\n```"))

def run_sql(name):
    return con.sql((SQL / name).read_text()).df()'''),
    ("md", "## 1. The analysis table"),
    ("code", 'show_sql("08_review_model_base.sql")'),
    ("code", '''\
df = run_sql("08_review_model_base.sql")
# Rare categories would get unstable dummies: pool those with < 100 orders.
cat_n = df["category"].value_counts()
df["cat"] = df["category"].where(df["category"].map(cat_n) >= 100, "other (<100 orders)")
# Same for states with < 100 orders (e.g. 8 orders from sellers in PA, none rated 1 star, which makes the
# logistic model's coefficient for that state run off to infinity).
for raw_col, col in [("cust_state", "cstate"), ("seller_state", "sstate")]:
    n = df[raw_col].value_counts()
    df[col] = df[raw_col].where(df[raw_col].map(n) >= 100, "other (<100 orders)")
df["log_gmv"] = np.log(df["gmv"])
df["freight_share"] = df["freight"] / (df["gmv"] + df["freight"])
df["multi_seller"] = (df["n_sellers"] > 1).astype(int)

# Grain and definition checks
assert df["order_id"].is_unique
assert ((df["days_late"] > 0) == (df["late"] == 1)).all(), "late must mean delivered after the promised date"
print(f"states pooled into 'other': customers {(df.cstate.str.startswith('other')).sum():,} orders, "
      f"sellers {(df.sstate.str.startswith('other')).sum():,} orders")
print(f"orders: {len(df):,} · late: {df.late.sum():,} ({df.late.mean():.2%}) · sellers: {df.seller_id.nunique():,}"
      f" · categories: {df.category.nunique()} ({df.cat.nunique()} after pooling) · months: {df.ym.nunique()}")'''),
    ("md", "## 2. The raw gap"),
    ("code", '''\
g = df.groupby("late")
raw = pd.DataFrame({"orders": g.size(), "mean_stars": g.review_score.mean(),
                    "pct_1_star": g.one_star.mean() * 100,
                    "pct_5_star": g.review_score.apply(lambda s: (s == 5).mean() * 100)}).round(3)
raw.index = ["on time", "late"]
display(raw)

on, late = df.loc[df.late == 0, "review_score"], df.loc[df.late == 1, "review_score"]
t = stats.ttest_ind(late, on, equal_var=False)
u = stats.mannwhitneyu(late, on)
# Bootstrap the difference in means (2,000 resamples, each group resampled separately)
boot = np.array([rng.choice(late.values, len(late)).mean() - rng.choice(on.values, len(on)).mean()
                 for _ in range(2000)])
diff = late.mean() - on.mean()
print(f"difference: {diff:.3f} stars · bootstrap 95% CI {np.percentile(boot, 2.5):.3f} to "
      f"{np.percentile(boot, 97.5):.3f}")
print(f"Welch t = {t.statistic:.1f}, p = {t.pvalue:.1e} · Mann-Whitney p = {u.pvalue:.1e} "
      f"(scores are 1–5 ordinal, so a rank test is the assumption-light check)")
print(f"Cohen's d = {diff / np.sqrt((on.var() + late.var()) / 2):.2f}")'''),
    ("md", """\
The gap is about two stars and far beyond chance. The question is not *whether* late orders get worse
reviews but how much of that is the lateness itself.

## 3. Balance: are late orders different before they ship?

Standardised mean difference (SMD) = difference in means divided by the pooled standard deviation.
A common rule of thumb treats |SMD| > 0.1 as a meaningful imbalance that a comparison must adjust for."""),
    ("code", '''\
def smd(col):
    a, b = df.loc[df.late == 1, col].astype(float), df.loc[df.late == 0, col].astype(float)
    return (a.mean() - b.mean()) / np.sqrt((a.var() + b.var()) / 2)

top_states = ["SP", "RJ", "MG", "BA"]
for s in top_states:
    df[f"cust_{s}"] = (df.cust_state == s).astype(int)
df["peak_month"] = df.ym.isin(["2017-11", "2017-12", "2018-02", "2018-03"]).astype(int)
bal_cols = ["promised_days", "log_gmv", "freight_share", "n_items", "multi_seller", "same_state",
            "peak_month"] + [f"cust_{s}" for s in top_states]
balance = pd.DataFrame({
    "on_time_mean": [df.loc[df.late == 0, c].mean() for c in bal_cols],
    "late_mean": [df.loc[df.late == 1, c].mean() for c in bal_cols],
    "smd": [smd(c) for c in bal_cols]}, index=bal_cols).round(3)
balance["imbalanced"] = balance.smd.abs() > 0.1
balance.sort_values("smd", key=abs, ascending=False)'''),
    ("md", """\
Late orders are clearly different before they ship: more often to Rio and the North-East and less often
within São Paulo, more often outside the customer's state, and more often placed in peak months. Any of
these could lower reviews by itself (a customer in a remote state may be harder to please regardless), so
the raw gap is not yet the effect of lateness.

## 4. Regression ladder: adding controls step by step

Linear probability / OLS on the 1–5 score, so the coefficient on `late` reads directly as *stars*.
Standard errors are **clustered by seller**: orders from the same seller share packaging, listings and
handling, so they are not independent, and ordinary standard errors would be too small.

The last model adds **seller fixed effects**: each seller is compared only with itself (its late orders vs
its own on-time orders), which removes everything stable about a seller — product quality, listing
accuracy, customer service. It is estimated by demeaning every variable within seller
(Frisch–Waugh–Lovell), which gives the same coefficient as 2,900 seller dummies without building them."""),
    ("code", '''\
groups = pd.factorize(df.seller_id)[0]
specs = {
    "M0 raw": "review_score ~ late",
    "M1 + month": "review_score ~ late + C(ym)",
    "M2 + geography": "review_score ~ late + C(ym) + C(cstate) + C(sstate) + same_state",
    "M3 + product & basket": ("review_score ~ late + C(ym) + C(cstate) + C(sstate) + same_state"
                              " + C(cat) + log_gmv + freight_share + n_items + multi_seller + promised_days"),
}
rows, fits = [], {}
for name, f in specs.items():
    m = smf.ols(f, data=df).fit(cov_type="cluster", cov_kwds={"groups": groups})
    fits[name] = m
    lo, hi = m.conf_int().loc["late"]
    rows.append({"model": name, "late_effect_stars": m.params["late"], "ci_low": lo, "ci_high": hi,
                 "se": m.bse["late"], "n_params": len(m.params), "r2": m.rsquared})

def within(formula, data, by):
    """Seller fixed effects via demeaning (FWL). Returns the fitted model on demeaned data."""
    y, X = patsy.dmatrices(formula, data, return_type="dataframe")
    X = X.drop(columns="Intercept")
    key = data.loc[y.index, by].values
    yd = y - y.groupby(key).transform("mean")
    Xd = X - X.groupby(key).transform("mean")
    Xd = Xd.loc[:, Xd.abs().sum() > 1e-9]          # drop columns with no within-seller variation
    return sm.OLS(yd, Xd).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(key)[0]})

m4 = within(specs["M3 + product & basket"], df, "seller_id")
lo, hi = m4.conf_int().loc["late"]
rows.append({"model": "M4 + seller fixed effects", "late_effect_stars": m4.params["late"], "ci_low": lo,
             "ci_high": hi, "se": m4.bse["late"], "n_params": len(m4.params) + df.seller_id.nunique(),
             "r2": np.nan})
ladder = pd.DataFrame(rows).set_index("model").round(3)
ladder["share_of_raw_gap_pct"] = (ladder.late_effect_stars / ladder.late_effect_stars.iloc[0] * 100).round(1)
ladder'''),
    ("code", '''\
fig, ax = plt.subplots(figsize=(10, 3.4))
yy = np.arange(len(ladder))[::-1]
ax.errorbar(ladder.late_effect_stars, yy, xerr=[ladder.late_effect_stars - ladder.ci_low,
            ladder.ci_high - ladder.late_effect_stars], fmt="o", color=BAD, capsize=4)
for yi, v in zip(yy, ladder.late_effect_stars):
    ax.text(v, yi + .22, f"{v:.2f}", ha="center", fontsize=8, color=INK)
ax.set_yticks(yy, ladder.index)
ax.set_xlim(ladder.ci_low.min() - .15, ladder.ci_high.max() + .15)
ax.set_ylim(-.6, len(ladder) - .3)
ax.set_xlabel("effect of a late delivery on review score (stars), 95% CI, seller-clustered")
ax.set_title("The ~2-star penalty survives every control, including each seller's own baseline",
             loc="left", color=INK, fontweight="bold")
fig.tight_layout(); fig.savefig(IMG / "04_effect_ladder.png"); plt.show()'''),
    ("md", """\
Adding controls barely moves the estimate: from −2.02 to −1.94 stars, and every interval overlaps. The
imbalances in section 3 are real but they are not what drives the review gap. Seller fixed effects matter
most conceptually — even comparing a seller's late orders with *its own* on-time orders, the penalty is
almost the full two stars.

## 5. Matched comparison (coarsened exact matching)

A regression assumes the controls enter linearly and additively. A matched comparison makes no such
assumption: compare each late order only with on-time orders from the **same month, same customer state,
same seller state and same product category**, then average the within-cell differences over the late
orders (the effect *on the late orders*, ATT). Cells with no on-time match are dropped and counted."""),
    ("code", '''\
keys = ["ym", "cust_state", "seller_state", "cat"]
cell = df.groupby(keys).late.agg(n_late="sum", n="size").reset_index()
cell["n_on"] = cell.n - cell.n_late
ok = cell[(cell.n_late > 0) & (cell.n_on > 0)]
mt = df.merge(ok[keys + ["n_late", "n_on"]], on=keys)
# CEM weights: late orders weight 1, on-time orders weight n_late / n_on of their cell
mt["w"] = np.where(mt.late == 1, 1.0, mt.n_late / mt.n_on)
mt["cell_id"] = pd.factorize(mt[keys].astype(str).agg("|".join, axis=1))[0]
cem = smf.wls("review_score ~ late", data=mt, weights=mt.w).fit(
    cov_type="cluster", cov_kwds={"groups": mt.cell_id})
lo, hi = cem.conf_int().loc["late"]
print(f"late orders matched: {int(mt.late.sum()):,} of {int(df.late.sum()):,} "
      f"({mt.late.sum() / df.late.sum():.1%}) in {len(ok):,} cells")
print(f"ATT (matched): {cem.params['late']:.3f} stars, 95% CI {lo:.3f} to {hi:.3f}")
# Balance after matching on a variable that was NOT matched on: promised days and basket value
for c in ["promised_days", "log_gmv", "freight_share"]:
    a = np.average(mt.loc[mt.late == 1, c]); b = np.average(mt.loc[mt.late == 0, c], weights=mt.loc[mt.late == 0, "w"])
    print(f"  {c:>14}: late {a:.3f} vs weighted on-time {b:.3f}")'''),
    ("md", """\
The matched estimate agrees with the regression. Matching on month and route does not balance promised
time (late orders were promised about two days less), which is why the regression, which controls for it,
is the main estimate and matching is the check.

## 6. Dose-response with controls, and the 1-star share

If lateness causes the low reviews, the penalty should grow with the number of days late. Reference
group: on-time orders delivered 0–7 days before the promised date. Same controls and seller fixed
effects as M4. Early deliveries are included as a check: they should not look like a *penalty*."""),
    ("code", '''\
bins = [-np.inf, -15, -8, 0, 3, 7, 14, np.inf]
labels = ["15+ d early", "8–14 d early", "0–7 d early (ref)", "1–3 d late", "4–7 d late",
          "8–14 d late", "15+ d late"]
df["lateness"] = pd.cut(df.days_late, bins=bins, labels=labels, right=True)
assert df.lateness.notna().all()
f_dose = specs["M3 + product & basket"].replace(
    "late +", 'C(lateness, Treatment("0–7 d early (ref)")) +')
md = within(f_dose, df, "seller_id")
dose = (pd.DataFrame({"effect_stars": md.params, "lo": md.conf_int()[0], "hi": md.conf_int()[1]})
        .filter(like="lateness", axis=0))
dose.index = [i.split("[T.")[1].rstrip("]") for i in dose.index]
dose = dose.reindex([l for l in labels if "ref" not in l])
dose["orders"] = df.lateness.value_counts().reindex(dose.index)
dose["raw_mean_stars"] = df.groupby("lateness", observed=True).review_score.mean().reindex(dose.index)
print(f"reference group mean: {df.loc[df.lateness == labels[2], 'review_score'].mean():.3f} stars "
      f"({(df.lateness == labels[2]).sum():,} orders)")
dose.round(3)'''),
    ("code", '''\
fig, ax = plt.subplots(figsize=(10, 3.8))
x = np.arange(len(dose))
col = [MUTED if "early" in i else BAD for i in dose.index]
ax.bar(x, dose.effect_stars, color=col)
ax.errorbar(x, dose.effect_stars, yerr=[dose.effect_stars - dose.lo, dose.hi - dose.effect_stars],
            fmt="none", ecolor=INK, capsize=3, lw=1)
for xi, v, n in zip(x, dose.effect_stars, dose.orders):
    ax.text(xi, v - .12 if v < 0 else v + .04, f"{v:+.2f}\\n{n:,} orders", ha="center",
            va="top" if v < 0 else "bottom", fontsize=8, color=INK)
ax.axhline(0, color=INK, lw=.8)
ax.set_xticks(x, dose.index)
ax.set_ylim(min(dose.lo.min() - .5, -3), .85)
ax.set_ylabel("stars vs on time (0–7 d early)")
ax.set_title("Each extra week late costs more stars — after controls and seller fixed effects",
             loc="left", color=INK, fontweight="bold")
fig.tight_layout(); fig.savefig(IMG / "04_dose_response.png"); plt.show()'''),
    ("md", """\
A clear dose-response: one to three days late already costs most of a star, a week late costs two, and
beyond that the score has nowhere left to fall (most reviews are already 1 star). Early delivery earns a
small bonus over arriving just before the deadline — the promise matters, not just the speed.

**How many 1-star reviews does lateness account for?** A logistic model of *1-star yes/no* with the M3
controls. For each late order, predict the probability of a 1-star review as it is, and again with
`late` switched off; the sum of the differences is the number of 1-star reviews attributable to
lateness. The uncertainty comes from 1,000 draws of the coefficients from their (seller-clustered)
sampling distribution."""),
    ("code", '''\
f_logit = specs["M3 + product & basket"].replace("review_score ~", "one_star ~")
lg = smf.logit(f_logit, data=df).fit(disp=0, maxiter=200, cov_type="cluster", cov_kwds={"groups": groups})
L = df[df.late == 1]
X = pd.DataFrame(lg.model.exog, columns=lg.model.exog_names, index=lg.model.data.row_labels)
assert lg.mle_retvals["converged"]
X1 = X.loc[L.index]
X0 = X1.copy(); X0["late"] = 0
draws = rng.multivariate_normal(lg.params.values, lg.cov_params().values, size=1000)
p1, p0 = 1 / (1 + np.exp(-X1.values @ draws.T)), 1 / (1 + np.exp(-X0.values @ draws.T))
attrib = (p1 - p0).sum(axis=0)
point = float((lg.predict(L) - 1 / (1 + np.exp(-(X0.values @ lg.params.values)))).sum())
n1 = int(df.one_star.sum())
print(f"odds ratio for late: {np.exp(lg.params['late']):.2f} "
      f"(95% CI {np.exp(lg.conf_int().loc['late', 0]):.2f}–{np.exp(lg.conf_int().loc['late', 1]):.2f})")
print(f"1-star rate among late orders: actual {L.one_star.mean():.1%}, predicted if on time "
      f"{(1 / (1 + np.exp(-(X0.values @ lg.params.values)))).mean():.1%}")
print(f"1-star reviews attributable to lateness: {point:,.0f} "
      f"(95% interval {np.percentile(attrib, 2.5):,.0f}–{np.percentile(attrib, 97.5):,.0f}) "
      f"of {n1:,} 1-star reviews = {point / n1:.1%} of all 1-star reviews")'''),
    ("md", """\
## 7. Robustness

**(a) Review timing.** Olist sends the review survey around the promised date. For a late order, that
means the customer is often asked for a review *before the parcel arrives* — and the score then rates the
wait, not the product."""),
    ("code", '''\
timing = df.groupby("late").agg(orders=("order_id", "size"),
                                pct_review_before_delivery=("review_before_delivery", "mean"))
timing["pct_review_before_delivery"] *= 100
timing.index = ["on time", "late"]
display(timing.round(2))
late_split = (df[df.late == 1].groupby("review_before_delivery")
              .agg(orders=("order_id", "size"), mean_stars=("review_score", "mean"),
                   pct_1_star=("one_star", "mean"), median_days_late=("days_late", "median")))
late_split["pct_1_star"] *= 100
late_split.index = ["late, reviewed after delivery", "late, reviewed before delivery"]
late_split.round(3)'''),
    ("code", '''\
grp = np.select([df.late == 0, ~df.review_before_delivery], ["On time", "Late · reviewed after delivery"],
                "Late · reviewed BEFORE delivery")
dist = pd.crosstab(grp, df.review_score, normalize="index").mul(100)
dist = dist.reindex(["On time", "Late · reviewed after delivery", "Late · reviewed BEFORE delivery"])
n_grp = pd.Series(grp).value_counts()
colors = ["#dc2626", "#f97316", "#d1d5db", "#93c5fd", "#2563eb"]
fig, ax = plt.subplots(figsize=(10, 3.2))
left = np.zeros(len(dist))
for s, c in zip(range(1, 6), colors):
    ax.barh(dist.index[::-1], dist[s].values[::-1], left=left[::-1], color=c, label=f"{s}★")
    for yi, (l, v) in enumerate(zip(left[::-1], dist[s].values[::-1])):
        if v >= 6:
            ax.text(l + v / 2, yi, f"{v:.0f}%", ha="center", va="center", fontsize=8,
                    color="white" if s in (1, 5) else INK)
    left = left + dist[s].values
ax.set_yticks(range(3), [f"{i}\\n({n_grp[i]:,} orders)" for i in dist.index[::-1]])
ax.set_xlim(0, 100); ax.xaxis.set_major_formatter(mtick.PercentFormatter())
ax.legend(ncol=5, loc="lower center", bbox_to_anchor=(.5, -.42), frameon=False)
ax.set_title("3 in 4 late orders are reviewed before the parcel arrives — and those are the 1-star ones",
             loc="left", color=INK, fontweight="bold")
ax.grid(False)
fig.tight_layout(); fig.savefig(IMG / "04_review_timing.png", bbox_inches="tight"); plt.show()'''),
    ("md", """\
Re-estimate the main model (M4) on orders whose review was written on or after the delivery date only.
If the effect were purely "I haven't got it yet", it would vanish here."""),
    ("code", '''\
rob = []
def add(name, data):
    m = within(specs["M3 + product & basket"], data, "seller_id")
    lo, hi = m.conf_int().loc["late"]
    rob.append({"check": name, "orders": len(data), "late_orders": int(data.late.sum()),
                "effect_stars": m.params["late"], "ci_low": lo, "ci_high": hi})

add("main (M4)", df)
add("reviews written after delivery only", df[~df.review_before_delivery])
add("2017 orders", df[df.yr == 2017])
add("2018 orders", df[df.yr == 2018])
add("single-item, single-seller orders", df[(df.n_items == 1) & (df.n_sellers == 1)])
add("customers outside SP", df[df.cust_state != "SP"])
robust = pd.DataFrame(rob).set_index("check").round(3)
robust'''),
    ("md", """\
**Reading the robustness table.** The effect is stable across years, for simple one-item baskets and
outside São Paulo. It shrinks to well under half when only reviews written after delivery are kept — but
that subset is not a random slice of late orders: they are the *least* late ones (the parcel beat the
survey), as the median days late above shows. So this is a lower bound, not proof that the "real" effect
is smaller. Either way, the operational reading is the same: **most of the damage is done while the
customer is still waiting**, which makes proactive communication (a revised date, an apology before the
survey) a cheap lever alongside faster delivery."""),
    ("md", """\
**(b) Negative control.** Lateness cannot change a product's listing, which was written before the order.
If `late` still "predicts" the number of photos or the description length after the same controls, the
controls are missing something that drives both. A coefficient near zero is reassuring."""),
    ("code", '''\
neg = []
for col in ["photos", "desc_len"]:
    d = df.dropna(subset=[col]).copy()
    d["z"] = (d[col] - d[col].mean()) / d[col].std()
    m = within(specs["M3 + product & basket"].replace("review_score ~", "z ~"), d, "seller_id")
    lo, hi = m.conf_int().loc["late"]
    neg.append({"outcome (standardised)": col, "late_coef_sd": m.params["late"], "ci_low": lo,
                "ci_high": hi, "p": m.pvalues["late"]})
pd.DataFrame(neg).round(3)'''),
    ("md", """\
Both coefficients are close to zero and not significant: late and on-time orders do not differ in
listing quality once the controls are in, which is what we want to see.

## 8. Repeat purchase, revisited with controls and a power check

Day 3 found a 180-day repeat rate of 1.58% after a late first order vs 2.00% on time (p = 0.066). Here
the same comparison is adjusted for the first order's month, state, category, basket value and promised
time — and, because "not significant" is not the same as "no effect", the minimum effect the data could
have detected is computed."""),
    ("code", 'show_sql("09_first_order_repeat_base.sql")'),
    ("code", '''\
rp = run_sql("09_first_order_repeat_base.sql")
rp["log_gmv"] = np.log(rp.gmv)
rc = rp.category.value_counts()
# With a ~2% outcome, a level needs far more customers to contain any repeaters at all (a level with
# none breaks the logistic fit), so pool categories and states with < 1,000 customers here.
rp["cat"] = rp.category.where(rp.category.map(rc) >= 1000, "other (<1,000 customers)")
sn = rp.cust_state.value_counts()
rp["cstate"] = rp.cust_state.where(rp.cust_state.map(sn) >= 1000, "other (<1,000 customers)")
print(f"levels kept: {rp.cat.nunique()} categories, {rp.cstate.nunique()} states")
print(rp.groupby("late").repeat_180d.agg(customers="size", repeat_rate="mean").round(4))
f_rep = "repeat_180d ~ late + C(ym) + C(cstate) + C(cat) + log_gmv + promised_days"
lr = smf.logit(f_rep, data=rp).fit(disp=0, maxiter=200, cov_type="HC1")
assert lr.mle_retvals["converged"]
ame = lr.get_margeff(at="overall").summary_frame().loc["late"]
print(f"adjusted odds ratio: {np.exp(lr.params['late']):.2f} "
      f"(95% CI {np.exp(lr.conf_int().loc['late', 0]):.2f}–{np.exp(lr.conf_int().loc['late', 1]):.2f}), "
      f"p = {lr.pvalues['late']:.3f}")
print(f"average marginal effect: {ame['dy/dx'] * 100:+.2f} pp "
      f"(95% CI {ame.iloc[4] * 100:+.2f} to {ame.iloc[5] * 100:+.2f} pp)")'''),
    ("code", '''\
from statsmodels.stats.power import NormalIndPower
from statsmodels.stats.proportion import proportion_effectsize
n_late, n_on = int(rp.late.sum()), int((rp.late == 0).sum())
base = rp.loc[rp.late == 0, "repeat_180d"].mean()
# Smallest drop in repeat rate that a two-sided 5% test would detect with 80% power at these sample sizes
h = NormalIndPower().solve_power(nobs1=n_late, ratio=n_on / n_late, alpha=0.05, power=0.8)
grid = np.linspace(base, 0, 4001)
p_mde = grid[np.argmin(np.abs(np.abs(proportion_effectsize(grid, base)) - h))]
print(f"on-time base rate {base:.2%}; late group n = {n_late:,}")
print(f"minimum detectable late-group rate at 80% power: {p_mde:.2%} "
      f"(a drop of {(base - p_mde) * 100:.2f} pp, or {(1 - p_mde / base):.0%} relative)")
print(f"customers per group needed to detect the observed gap "
      f"({rp.loc[rp.late == 1, 'repeat_180d'].mean():.2%} vs {base:.2%}) with 80% power: "
      f"{NormalIndPower().solve_power(effect_size=abs(proportion_effectsize(rp.loc[rp.late == 1, 'repeat_180d'].mean(), base)), alpha=0.05, power=0.8):,.0f}")'''),
    ("md", """\
With ~3,900 late first orders, the test could only reliably detect a drop of about 30% in the repeat
rate. The observed gap is smaller than that, so "not significant" here means **under-powered, not
zero**. For Saturday's sizing, the repeat-purchase channel is left out of the headline and shown only as
an upside scenario.

## 9. Findings"""),
    ("code", '''\
m4row = ladder.loc["M4 + seller fixed effects"]
findings = pd.DataFrame([
    ("Raw gap", f"{diff:.2f} stars (bootstrap 95% CI {np.percentile(boot, 2.5):.2f} to {np.percentile(boot, 97.5):.2f})"),
    ("After month, geography, product, basket, promised time and seller fixed effects",
     f"{m4row.late_effect_stars:.2f} stars (95% CI {m4row.ci_low:.2f} to {m4row.ci_high:.2f}) — "
     f"{m4row.share_of_raw_gap_pct:.0f}% of the raw gap"),
    ("Matched comparison (same month × states × category)",
     f"{cem.params['late']:.2f} stars on {int(mt.late.sum()):,} matched late orders"),
    ("Dose-response", f"{dose.loc['1–3 d late', 'effect_stars']:+.2f} stars at 1–3 days late → "
     f"{dose.loc['15+ d late', 'effect_stars']:+.2f} at 15+ days"),
    ("1-star reviews attributable to lateness",
     f"{point:,.0f} of {n1:,} ({point / n1:.1%}), 95% interval {np.percentile(attrib, 2.5):,.0f}–{np.percentile(attrib, 97.5):,.0f}"),
    ("Late reviews written before the parcel arrived", f"{timing.loc['late', 'pct_review_before_delivery']:.1f}%"),
    ("Effect using only reviews written after delivery",
     f"{robust.loc['reviews written after delivery only', 'effect_stars']:.2f} stars"),
    ("Repeat purchase after a late first order (adjusted)",
     f"OR {np.exp(lr.params['late']):.2f}, p = {lr.pvalues['late']:.3f}; detectable drop at 80% power ≈ {(base - p_mde) * 100:.2f} pp"),
], columns=["question", "answer"])
with pd.option_context("display.max_colwidth", 140):
    display(findings)'''),
    ("md", """\
**Next — Friday (dashboard):** one page for the operations team — delivery KPIs and the late-rate trend,
the SP → RJ lane, the seller watchlist and the review penalty from this notebook."""),
]


NB05 = [
    ("md", """\
# 05 · Operations dashboard: marts, tie-outs and what the page shows

**Question for this notebook:** can the operations team trust the dashboard, and what does it show them?

The dashboard is one self-contained HTML file, [`dashboard/olist_ops_dashboard.html`](../dashboard/olist_ops_dashboard.html),
built by `src/dashboard.py` from five small marts:

| Mart | Built in | Grain | Used for |
|---|---|---|---|
| `dash_cube` | `dashboard/marts.sql` | month × customer state × seller state × days-late bucket | Chapter 1; every filter combination |
| `dash_kpis` | `dashboard/marts.sql` | one row | headline KPIs the cube must reproduce |
| `dash_routes` | `dashboard/marts.sql` | seller state → customer state | Chapter 2: route matrix and top lanes |
| `dash_categories` | `dashboard/marts.sql` | main category | Chapter 4: on-time vs late reviews |
| `dash_sellers` | `sql/04_seller_scorecard.sql` | seller (≥ 50 deliveries) | Chapter 3: watchlist |

**Design choice: an additive cube.** The browser re-aggregates the cube every time a filter changes (brushing the timeline, clicking the map or a route), so the
cube holds only *sums and counts* (orders, GMV, deliveries, late, review-score sum, reviews, 1-star …). Rates
and averages are computed after summing — never an average of averages."""),
    ("code", SETUP.replace("con = duckdb.connect()", "import sys\nsys.path.insert(0, str(ROOT / 'src'))\nimport dashboard as dash\nimport numpy as np\ncon = duckdb.connect()")),
    ("md", "## 1. Tie-out checks: the marts against the clean tables and the published numbers"),
    ("code", '''\
m, ties = dash.load()
ties_df = pd.DataFrame(ties, columns=["check", "passes", "value"])
assert ties_df.passes.all(), "a dashboard mart does not tie out"
ties_df'''),
    ("md", "## 2. The cube: size, and proof that slicing then summing is safe"),
    ("code", '''\
cube = m["dash_cube"]
print(f"{len(cube):,} cube rows · {cube.purchase_month.nunique()} months · {cube.customer_state.nunique()} customer states · "
      f"{cube.seller_state.nunique()} seller-state values (incl. multi-seller / no items) · {cube.lateness.nunique()} lateness buckets")
# Re-aggregate one slice from the cube and compare with a direct query on the order-level base
con.execute(dash.MARTS_SQL.read_text())
sl = cube[(cube.seller_state == "SP") & (cube.customer_state == "RJ")]
from_cube = pd.Series({"orders": sl.orders.sum(), "late_rate": sl.late.sum() / sl.deliveries.sum(),
                       "avg_review": sl.review_sum.sum() / sl.reviews.sum(), "one_star_share": sl.one_star.sum() / sl.reviews.sum()})
direct = con.sql("""
SELECT COUNT(*) AS orders,
       AVG(CASE WHEN is_late THEN 1.0 ELSE 0 END) FILTER (WHERE is_late IS NOT NULL) AS late_rate,
       AVG(review_score) FILTER (WHERE is_late IS NOT NULL) AS avg_review,
       AVG(CASE WHEN review_score = 1 THEN 1.0 ELSE 0 END) FILTER (WHERE is_late IS NOT NULL AND review_score IS NOT NULL) AS one_star_share
FROM dash_order_base WHERE seller_state = 'SP' AND customer_state = 'RJ'""").df().iloc[0]
check = pd.DataFrame({"from cube": from_cube, "direct SQL": direct})
assert np.allclose(check["from cube"].astype(float), check["direct SQL"].astype(float), rtol=1e-12)
check'''),
    ("md", """\
The SP → RJ slice the dashboard shows (14.28% late) is the same number notebook 03 found for that lane, and
it equals a direct SQL query on the order-level table to 12 significant digits."""),
    ("md", "## 3. Chapter 1: months with the worst lateness"),
    ("code", '''\
mo = (cube.groupby("purchase_month")[["orders", "deliveries", "late", "reviews", "review_sum", "one_star"]].sum()
      .assign(late_rate=lambda d: d.late / d.deliveries, avg_review=lambda d: d.review_sum / d.reviews,
              one_star_share=lambda d: d.one_star / d.reviews))
mo.index = pd.to_datetime(mo.index).strftime("%Y-%m")
print(f"correlation between monthly late rate and monthly average review: {mo.late_rate.corr(mo.avg_review):.2f}")
mo.sort_values("late_rate", ascending=False).head(5)[["orders", "late_rate", "avg_review", "one_star_share"]].round(4)'''),
    ("md", "## 4. Chapter 2: concentration of late orders"),
    ("code", '''\
rt = m["dash_routes"]
n50 = int((rt.cum_share_of_late < 0.5).sum()) + 1
n80 = int((rt.cum_share_of_late < 0.8).sum()) + 1
print(f"{len(rt)} routes; {n50} routes make 50% of late orders, {n80} make 80%")
rt.head(8)[["seller_state", "customer_state", "deliveries", "late", "late_rate", "share_of_late", "cum_share_of_late", "median_delivery_days"]].round(4)'''),
    ("md", "## 5. Chapter 3: the watchlist in numbers"),
    ("code", '''\
sc = m["dash_sellers"]
wl = sc[sc.watchlist_reason.notna()]
summary = (sc.assign(group=sc.watchlist_reason.fillna("not flagged"))
             .groupby("group").agg(sellers=("seller_id", "size"), deliveries=("delivered", "sum"), gmv=("gmv", "sum"),
                                   late=("late_orders", "sum"), one_star=("one_star", "sum")))
summary["late_rate"] = summary.late / summary.deliveries
summary["gmv_share"] = summary.gmv / summary.gmv.sum()
print(f"watchlist: {len(wl)} sellers, {wl.gmv.sum() / sc.gmv.sum():.1%} of scored GMV; "
      f"{int(sc.nsmallest(5, 'gmv_rank').watchlist_reason.notna().sum())} of the top 5 sellers by GMV are on it")
summary.round(4)'''),
    ("md", "## 6. Chapter 4: low reviews that are *not* about delivery"),
    ("code", '''\
cat = m["dash_categories"]
n80 = int((cat.cum_gmv_share < 0.8).sum()) + 1
print(f"{n80} of {len(cat)} main categories make 80% of GMV")
cat[cat.reviews >= 300].nsmallest(5, "avg_review_on_time")[["category", "orders", "gmv", "late_rate", "avg_review", "avg_review_on_time"]].round(3)'''),
    ("md", """\
Office furniture scores lowest even on orders that arrived on time, so its problem is the product or the
listing (assembly, damage, description), not the carrier — a different owner from the delivery issues.

## 7. The dashboard

Screenshots are rendered from the HTML by `src/screenshot_dashboard.py` (headless Chromium), which also
fails if the page logs any JavaScript error or makes any external request.

![Chapter 1](../images/05_dashboard_overview.png)

![Chapter 2](../images/05_dashboard_routes.png)

![Chapter 3](../images/05_dashboard_sellers.png)

![Chapter 4](../images/05_dashboard_categories.png)

The marts are also written as CSVs to `data/output/dashboard/` so the same report can be rebuilt in
Power BI or Tableau without re-running the SQL.

**Next — Saturday:** R$ impact sizing of the three levers (carrier on SP → RJ and in peak months, seller
handling-time rules, proactive "revised date" messages), the recommendations report and the case study."""),
]


NB06 = [
    ("md", """\
# 06 · What is fixing late delivery worth? Lever sizing in orders, reviews and R$

**Question for this notebook:** of the three levers found this week (sellers missing the shipping limit, the
SP → RJ carrier lane, peak-month capacity) plus a proactive "revised date" message, how much would each one
change, and is that worth money?

**Period.** The last 12 complete months, September 2017 – August 2018, so every total is a real year rather
than an annualised guess.

**Units of value, from most to least certain**

| Unit | How | Certainty |
|---|---|---|
| Late orders avoided | SQL scenario per month × lane × handoff cell ([`sql/11_lever_scenarios.sql`](../sql/11_lever_scenarios.sql)) | counted from data; the target rates are assumptions, stated below |
| 1-star reviews avoided, average rating | × the per-order effect of lateness from Day 4 (logit and seller-fixed-effects model, refit here) | modelled, with intervals |
| R$ GMV delivered on time instead of late; R$ freight paid for late deliveries | × the GMV and freight of the late orders in each cell | arithmetic |
| R$ repeat GMV | × the Day-4 repeat-purchase effect × what a returning customer spends | **upside only**: that effect is not significant |

**What the data cannot give.** Olist's commission, carrier contracts and support costs are not in the public
dataset, so there is no margin figure here. Rather than invent one, the notebook sizes the levers in the
units above and turns the carrier decision into a *break-even* question: how much extra per parcel each
avoided 1-star review would cost.

The calculation lives in [`src/impact.py`](../src/impact.py) and the SQL files; this notebook runs it and
reads the results. Uncertainty: 300 bootstrap draws that re-weight the orders (Poisson weights, so the same
SQL runs every draw) and redraw the model coefficients."""),
    ("code", SETUP.replace("con = duckdb.connect()", "import sys\nsys.path.insert(0, str(ROOT / 'src'))\nimport impact\nimport numpy as np\nfrom IPython.display import Markdown, display\ncon = duckdb.connect()") + '''
SQL = ROOT / "sql"
def show_sql(name):
    display(Markdown(f"`sql/{name}`\\n```sql\\n{(SQL / name).read_text().strip()}\\n```"))

r = impact.run(con)            # ~30 s: models, scenarios, 300 bootstrap draws
base, cells, point, ci = r["base"], r["cells"], r["point"], r["ci"]
ALL, CONS = impact.LEVERS["t_all"], impact.LEVERS["t_all_conservative"]
print(f"late reviewed orders in the window with a modelled 1-star effect: {r['delta_coverage']:.1%} of {r['late_reviewed']:,}")'''),
    ("md", "## 1. The year being sized"),
    ("code", 'show_sql("10_impact_base.sql")'),
    ("code", '''\
rev = base[base.reviewed]
late = base[base.late == 1]
baseline = {
    "delivered orders": len(base),
    "late orders": int(base.late.sum()),
    "late rate": f"{base.late.mean():.2%}",
    "GMV, R$": round(base.gmv.sum(), 2),
    "GMV of late orders, R$": round(late.gmv.sum(), 2),
    "freight paid on late orders, R$": round(late.freight.sum(), 2),
    "reviews": len(rev),
    "1-star reviews": int(rev.one_star.sum()),
    "1-star share": f"{rev.one_star.mean():.2%}",
    "average rating": round(rev.review_score.mean(), 3),
    "late orders that were the customer's first": f"{late.is_first_order.mean():.1%}",
}
pd.Series(baseline, name="Sep 2017 – Aug 2018").to_frame()'''),
    ("md", """\
## 2. The levers and their targets

Every target is a rate this marketplace **already achieves** somewhere in its own data, not an industry
benchmark:

* **A · Seller handoff.** Orders handed to the carrier after the shipping limit get the late rate of orders
  on the same lane in the same month that were handed over on time.
* **B · SP → RJ carrier.** The lane's late rate is scaled down to the median of the other São Paulo
  interstate lanes with at least 1,000 orders a year, keeping its monthly shape.
* **C · Peak capacity.** In peak months (late rate above twice the median month) each lane gets its own
  off-peak late rate. This is a ceiling: it assumes peak volume can be carried as reliably as a normal month.
* **A + B + C.** The cuts are multiplied in each cell, so an order fixed by one lever is not counted again.
  A conservative variant keeps only the single largest cut per cell."""),
    ("code", 'show_sql("11_lever_scenarios.sql")'),
    ("code", '''\
c0 = cells.iloc[0]
months = cells.groupby("ym").agg(orders=("n", "sum"), late=("late", "sum"), peak=("is_peak", "first"))
months["late_rate_pct"] = (months.late / months.orders * 100).round(2)
print(f"peak threshold: 2 × median month = {2 * months.late_rate_pct.median():.2f}% · peak months: "
      f"{', '.join(months.index[months.peak])}")
print(f"SP → RJ: {c0.sprj_rate:.2%} late over the year; benchmark = median of {int(c0.bench_lanes)} SP interstate "
      f"lanes = {c0.bench_rate:.2%}")
months.T'''),
    ("md", "Who misses the shipping limit? If it is a few sellers, lever A is a conversation with them, not a policy change."),
    ("code", '''\
con.register("impact_base", base)
handoff = con.sql("""
WITH s AS (
    SELECT seller_id, COUNT(*) AS orders,
           COUNT(*) FILTER (WHERE missed_ship_limit) AS missed,
           COUNT(*) FILTER (WHERE missed_ship_limit AND late = 1) AS missed_and_late
    FROM impact_base GROUP BY seller_id
),
ranked AS (
    SELECT *,
           ROW_NUMBER() OVER (ORDER BY missed DESC, seller_id)                         AS rnk,
           SUM(missed) OVER (ORDER BY missed DESC, seller_id ROWS UNBOUNDED PRECEDING)
             / SUM(missed) OVER ()                                                     AS cum_share
    FROM s WHERE missed > 0
)
SELECT COUNT(*)                                          AS sellers_with_a_miss,
       (SELECT COUNT(*) FROM s)                          AS sellers_active,
       SUM(missed)                                       AS missed_orders,
       MIN(rnk) FILTER (WHERE cum_share >= 0.5)          AS sellers_for_50pct,
       MIN(rnk) FILTER (WHERE cum_share >= 0.8)          AS sellers_for_80pct,
       ROUND(100.0 * SUM(missed) FILTER (WHERE rnk <= 20) / SUM(missed), 1) AS top20_share_pct
FROM ranked
""").df()
handoff.T'''),
    ("md", "## 3. What each lever is worth (12 months, 95% bootstrap intervals)"),
    ("code", '''\
def fmt(col, f="{:,.0f}"):
    return [f"{f.format(point.loc[l, col])} ({f.format(ci.loc[(l, .025), col])}–{f.format(ci.loc[(l, .975), col])})"
            for l in point.index]
table = pd.DataFrame({
    "late orders avoided": fmt("late_orders_avoided"),
    "% of late orders": fmt("pct_of_late_orders", "{:.1f}"),
    "1-star reviews avoided": fmt("one_star_avoided"),
    "GMV on time instead of late, R$": fmt("gmv_on_time_brl"),
    "freight paid on late orders, R$": fmt("late_freight_brl"),
}, index=point.index)
naive = point.iloc[:3].late_orders_avoided.sum()
print(f"adding the three standalone levers would claim {naive:,.0f} late orders avoided; "
      f"removing the overlap gives {point.loc[ALL, 'late_orders_avoided']:,.0f}")
with pd.option_context("display.max_colwidth", 60):
    display(table)'''),
    ("code", '''\
order = [impact.LEVERS[k] for k in ["t_seller", "t_lane", "t_peak", "t_all"]]
fig, axes = plt.subplots(1, 2, figsize=(11, 3.6), sharey=True)
for ax, col, title in [(axes[0], "late_orders_avoided", "Late orders avoided a year"),
                       (axes[1], "one_star_avoided", "1-star reviews avoided a year")]:
    v = point.loc[order, col].values
    lo = np.array([ci.loc[(l, .025), col] for l in order]); hi = np.array([ci.loc[(l, .975), col] for l in order])
    y = np.arange(len(order))[::-1]
    ax.barh(y, v, color=[ACCENT, ACCENT, ACCENT, INK], height=.6)
    ax.errorbar(v, y, xerr=[v - lo, hi - v], fmt="none", ecolor=MUTED, capsize=3)
    for yi, vi, h in zip(y, v, hi):
        ax.text(h + hi.max() * .02, yi, f"{vi:,.0f}", va="center", fontsize=9, color=INK)
    ax.set_xlim(0, hi.max() * 1.18); ax.set_title(title, loc="left", fontsize=10, color=INK)
    ax.grid(axis="y", visible=False)
axes[0].set_yticks(np.arange(len(order))[::-1], order)
fig.suptitle(f"Peak capacity is the biggest lever; together the three remove "
             f"{point.loc[ALL, 'pct_of_late_orders']:.0f}% of late orders",
             x=.01, ha="left", fontweight="bold", color=INK)
fig.tight_layout(); fig.savefig(IMG / "06_levers.png", bbox_inches="tight"); plt.show()'''),
    ("md", "## 4. The marketplace before and after"),
    ("code", '''\
def after(lever):
    p = point.loc[lever]
    return {"late orders": base.late.sum() - p.late_orders_avoided,
            "late rate %": (base.late.sum() - p.late_orders_avoided) / len(base) * 100,
            "1-star share %": (rev.one_star.sum() - p.one_star_avoided) / len(rev) * 100,
            "average rating": (rev.review_score.sum() + p.rating_points) / len(rev)}
ba = pd.DataFrame({"actual": {"late orders": base.late.sum(), "late rate %": base.late.mean() * 100,
                              "1-star share %": rev.one_star.mean() * 100,
                              "average rating": rev.review_score.mean()},
                   "after A + B + C": after(ALL), "after A + B + C (conservative)": after(CONS)})
ba.round(3)'''),
    ("code", '''\
m = cells.assign(after=cells.n * cells.t_all).groupby("ym")[["n", "late", "after"]].sum()
fig, ax = plt.subplots(figsize=(10, 3.4))
x = np.arange(len(m))
ax.plot(x, m.late / m.n * 100, color=BAD, marker="o", label="actual")
ax.plot(x, m.after / m.n * 100, color=ACCENT, marker="o", label="with levers A + B + C")
ax.fill_between(x, m.after / m.n * 100, m.late / m.n * 100, color=BAD, alpha=.08)
ax.text(x[-1] + .15, (m.late / m.n * 100).iloc[-1], "actual", color=BAD, va="center", fontsize=9)
ax.text(x[-1] + .15, (m.after / m.n * 100).iloc[-1], "with A + B + C", color=ACCENT, va="center", fontsize=9)
ax.set_xticks(x, [pd.Timestamp(i + "-01").strftime("%b %y") for i in m.index])
ax.set_xlim(-.4, len(m) + 1.3)
ax.set_ylim(0, None)
ax.yaxis.set_major_locator(mtick.MultipleLocator(5))
ax.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0)); ax.set_ylabel("late rate")
ax.set_title(f"The levers flatten the peaks: no month would run above {np.ceil((m.after / m.n).max() * 100):.0f}% late",
             loc="left", color=INK, fontweight="bold")
fig.tight_layout(); fig.savefig(IMG / "06_monthly_scenario.png"); plt.show()
print(f"highest monthly late rate after levers: {(m.after / m.n).max():.2%} ({(m.after / m.n).idxmax()})")'''),
    ("md", """\
## 5. Sensitivity: which assumptions move the answer

* **Peak definition.** November 2017 sits close to the 2× line. Drop it from the peak months.
* **Peak ambition.** Closing only half of the gap to off-peak reliability in peak months.
* **Overlap rule.** Multiplied cuts vs the largest single cut per cell (already in the table above)."""),
    ("code", '''\
def avoided(c, t):
    return float((c.late - c.n * c[t]).clip(lower=0).sum())
no_nov = cells.assign(t_peak=np.where(cells.ym == "2017-11", cells.late / cells.n, cells.t_peak))
half = cells.assign(t_peak=cells.late / cells.n - .5 * (cells.late / cells.n - cells.t_peak))
for c_ in (no_nov, half):
    rr = c_.late / c_.n
    c_["t_all"] = np.where(rr > 0, rr * (c_.t_seller / rr.where(rr > 0, 1)) * (c_.t_lane / rr.where(rr > 0, 1))
                           * (c_.t_peak / rr.where(rr > 0, 1)), 0)
sens = pd.DataFrame({
    "C · peak lever, late orders avoided": [avoided(cells, "t_peak"), avoided(no_nov, "t_peak"), avoided(half, "t_peak")],
    "A + B + C, late orders avoided": [avoided(cells, "t_all"), avoided(no_nov, "t_all"), avoided(half, "t_all")],
}, index=["main", "Nov 2017 not a peak month", "peak gap only half closed"]).round(0)
sens["A + B + C, % of late orders"] = (sens.iloc[:, 1] / base.late.sum() * 100).round(1)
sens'''),
    ("md", """\
**A cheaper version of lever C: promise honestly in peak months.** Instead of buying capacity, Olist could
add days to the date it promises at checkout during peak months. Day 4 showed the promise itself matters
(arriving early earns a small bonus over arriving just in time). How many peak-month late orders were only
a few days late, and how many 1-star reviews were attached to them? The cost is unknown here: a longer
promise may lower conversion, which needs a test."""),
    ("code", '''\
peak_months = months.index[months.peak]
pk = base[base.ym.isin(peak_months) & (base.late == 1)].merge(r["delta"], on="order_id", how="left")
pk["delta"] = pk["delta"].fillna(0)
honest = pd.DataFrame([{"days added to the peak promise": k,
                        "late orders that would be on time": int((pk.days_late <= k).sum()),
                        "% of peak late orders": (pk.days_late <= k).mean() * 100,
                        "1-star reviews attributable to lateness on them": pk.loc[pk.days_late <= k, "delta"].sum()}
                       for k in (2, 3, 5, 7)]).round(1)
print(f"peak-month late orders: {len(pk):,} ({', '.join(peak_months)})")
honest'''),
    ("md", """\
## 6. Lever D: a "revised date" message before the review survey

Day 4 found that 74.5% of late orders are reviewed **before the parcel arrives**. A message that gives the
new date before the survey cannot make the parcel faster; what it can do is change how a waiting customer
feels. Its ceiling: if every customer reviewing while waiting rated like a customer of the *same days-late
band* who already had the parcel. Only bands with at least 100 after-delivery reviews have a comparison;
beyond a week late the parcel almost never beats the survey, so those bands are counted as zero."""),
    ("code", '''\
timing = r["timing"]
display(timing.round(3))
ceiling = timing.ceiling_one_star_avoided.sum()
remaining = 1 - point.loc[ALL, "late_orders_avoided"] / base.late.sum()
d = pd.DataFrame({"share of ceiling": [f"{s:.0%}" for s in impact.REVIEW_SHARES],
                  "1-star avoided, alone": [ceiling * s for s in impact.REVIEW_SHARES],
                  "1-star avoided, after A + B + C": [ceiling * s * remaining for s in impact.REVIEW_SHARES]}).round(0)
print(f"ceiling: {ceiling:,.0f} 1-star reviews a year; after A + B + C, {remaining:.1%} of late orders remain "
      "(assumed to keep the same days-late mix)")
d'''),
    ("md", """\
The ceiling is observational (the customers whose parcel beat the survey were the least late), so the
realistic effect is a fraction of it and **has to be measured with an A/B test** before it is counted. It
is still worth testing first: it is a template e-mail, it needs no carrier or seller change, and the test
can read out within weeks.

## 7. Turning it into R$

**(a) GMV and freight.** From the table in section 3: the GMV that would arrive on time instead of late, and
the freight customers paid for a delivery that missed its promise. Neither is new revenue; they show how much
of the business the late experience touches.

**(b) Repeat purchases.** The only direct revenue channel in the data. Day 4's adjusted effect of a late
first order on 180-day repeat purchase, times what a returning customer spends in those 180 days."""),
    ("code", 'show_sql("12_repeat_value.sql")\nr["repeat_value"].round(2)'),
    ("code", '''\
rep, rv = r["repeat"], r["repeat_value"].loc["repeaters", "later_gmv_per_customer"]
first_avoided = point.loc[ALL, "late_first_orders_avoided"]
rep_gmv = {"point": first_avoided * -rep["ame"] * rv,
           "upper (95% CI)": first_avoided * -rep["ame_lo"] * rv,
           "lower (95% CI)": max(0.0, first_avoided * -rep["ame_hi"] * rv)}
print(f"adjusted repeat-rate effect of a late first order: {rep['ame'] * 100:+.2f} pp "
      f"(95% CI {rep['ame_lo'] * 100:+.2f} to {rep['ame_hi'] * 100:+.2f}), p = {rep['p']:.2f}")
print(f"late first orders avoided by A + B + C: {first_avoided:,.0f} · follow-on GMV per returning customer: R${rv:,.2f}")
for k, v in rep_gmv.items():
    print(f"  repeat GMV kept a year, {k}: R${v:,.0f}")'''),
    ("md", """\
Even taking the upper end of the interval and counting every real of GMV as profit, repeat purchases are
worth a few thousand reais a year. **Repeat revenue is not the business case for faster delivery** on this
marketplace; with a ~2% return rate there is almost no second order to protect. The case rests on the
review score itself (it is what the next buyer sees on the listing) and on the operational cost of late
orders that this dataset does not contain.

**(c) The carrier decision as a break-even.** What would it cost to buy lever B from a faster carrier on
SP → RJ? With no carrier price list in the data, the notebook shows the cost per avoided late order and per
avoided 1-star review for a range of per-parcel premiums, next to the lane's own average freight."""),
    ("code", '''\
lane = base[base.lane == "SP->RJ"]
LB = impact.LEVERS["t_lane"]
L_b, S_b = point.loc[LB, "late_orders_avoided"], point.loc[LB, "one_star_avoided"]
rep_b = point.loc[LB, "late_first_orders_avoided"] * -rep["ame"] * rv
prem = pd.DataFrame({"premium per parcel, R$": [0.5, 1, 2, 3, 5]})
prem["% of lane avg freight"] = (prem.iloc[:, 0] / lane.freight.mean() * 100).round(1)
prem["cost a year, R$"] = prem.iloc[:, 0] * len(lane)
prem["R$ per late order avoided"] = (prem["cost a year, R$"] / L_b).round(2)
prem["R$ per 1-star avoided"] = (prem["cost a year, R$"] / S_b).round(2)
print(f"SP → RJ: {len(lane):,} orders a year, average freight R${lane.freight.mean():.2f}; lever B avoids "
      f"{L_b:,.0f} late orders and {S_b:,.0f} 1-star reviews")
print(f"premium that repeat GMV alone would pay for (point estimate, GMV not margin): R${rep_b / len(lane):.3f} per parcel")
prem'''),
    ("code", '''\
pp = np.linspace(0.1, 5, 50)
plt.rcParams["text.parse_math"] = False      # "R$" is currency here, not maths
fig, ax = plt.subplots(figsize=(10, 3.4))
ax.plot(pp, pp * len(lane) / S_b, color=INK)
for p_ in [1, 2, 5]:
    v = p_ * len(lane) / S_b
    ax.plot(p_, v, "o", color=BAD)
    ax.annotate(f"R${p_} a parcel ({p_ / lane.freight.mean():.0%} of freight)\\n= R${v:,.0f} per 1-star avoided",
                (p_, v), xytext=(8, -4), textcoords="offset points", fontsize=8, color=INK, va="top")
ax.set_xlabel("extra paid per SP → RJ parcel for a faster carrier (R$)")
ax.set_ylabel("R$ per 1-star review avoided")
ax.set_title(f"Every R$1 of carrier premium on SP → RJ costs about R${len(lane) / S_b:,.0f} per 1-star review avoided",
             loc="left", color=INK, fontweight="bold")
fig.tight_layout(); fig.savefig(IMG / "06_lane_premium.png"); plt.show()'''),
    ("md", "## 8. Findings"),
    ("code", '''\
pa = point.loc[ALL]
findings = pd.DataFrame([
    ("Year sized", f"Sep 2017 – Aug 2018: {len(base):,} delivered orders, {int(base.late.sum()):,} late ({base.late.mean():.2%})"),
    ("A · sellers hand over on time", f"{point.iloc[0].late_orders_avoided:,.0f} late orders and {point.iloc[0].one_star_avoided:,.0f} 1-star reviews a year; "
     f"{int(handoff.sellers_for_50pct[0])} sellers make half of all missed handoffs"),
    ("B · SP → RJ at the median SP interstate lane", f"{L_b:,.0f} late orders, {S_b:,.0f} 1-star reviews; R$1 a parcel = R${len(lane) / S_b:,.0f} per 1-star avoided"),
    ("C · peak months at off-peak reliability (ceiling)", f"{point.iloc[2].late_orders_avoided:,.0f} late orders, {point.iloc[2].one_star_avoided:,.0f} 1-star reviews"),
    ("A + B + C", f"{pa.late_orders_avoided:,.0f} late orders ({pa.pct_of_late_orders:.1f}%), {pa.one_star_avoided:,.0f} 1-star reviews; "
     f"late rate {ba.loc['late rate %', 'actual']:.2f}% → {ba.loc['late rate %', 'after A + B + C']:.2f}%, rating "
     f"{ba.loc['average rating', 'actual']:.3f} → {ba.loc['average rating', 'after A + B + C']:.3f}"),
    ("D · revised-date message", f"ceiling {ceiling:,.0f} 1-star reviews a year; A/B test before counting it"),
    ("R$", f"R${pa.gmv_on_time_brl / 1e3:,.0f}k GMV on time instead of late; R${pa.late_freight_brl / 1e3:,.1f}k freight paid on late deliveries; "
     f"repeat GMV kept only R${rep_gmv['point']:,.0f} (≤ R${rep_gmv['upper (95% CI)']:,.0f})"),
], columns=["question", "answer"])
with pd.option_context("display.max_colwidth", 170):
    display(findings)'''),
    ("md", """\
**Next — Sunday:** final README, project-level interview Q&A, a fresh-clone rebuild check and the results post.
The ranked recommendations are in [`reports/recommendations.md`](../reports/recommendations.md)."""),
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
    "04_statistics.ipynb": NB04,
    "05_dashboard.ipynb": NB05,
    "06_impact.ipynb": NB06,
}

if __name__ == "__main__":
    import sys
    filt = sys.argv[1] if len(sys.argv) > 1 else ""
    NB.mkdir(exist_ok=True)
    for name, cells in NOTEBOOKS.items():
        if filt in name:
            build(cells, NB / name)
