# Olist E-commerce Analytics

End-to-end analysis of **~100k real marketplace orders** from Olist, Brazil's largest department-store
marketplace: sales growth, delivery performance, customer reviews and seller quality — built with Python,
DuckDB SQL and reproducible, executed notebooks.

> Status: **in progress — Day 6 of 7 (5 Dec 2026): data quality, EDA, SQL deep-dive, statistics, the operations dashboard and the impact sizing done.**
> Next: final write-up, interview Q&A and a fresh-clone check.
>
> **[Open the live dashboard ↗](https://rahman17309.github.io/work/olist-dashboard.html)** ·
> **[Read the recommendations ↗](reports/recommendations.md)** ·
> **[Case study ↗](https://rahman17309.github.io/work/olist-ecommerce-analytics.html)**

## The business problem

Olist lets small Brazilian sellers list their products on the big marketplaces through one contract,
and handles the storefront, payments and the logistics partners. Between January 2017 and August 2018
monthly orders grew from 800 to more than 6,000. The Head of Marketplace Operations wants to know whether
the customer experience kept up with that growth, and where to act first:

1. **Growth:** how did orders, GMV and average order value develop, once partial months are excluded?
2. **Delivery:** how often do orders arrive after the date promised at checkout, and where does lateness
   concentrate — by customer state, seller and product category?
3. **Satisfaction:** how much does a late delivery cost in review score and in the share of 1-star
   reviews? Is it the biggest driver, or are product and seller issues as important?
4. **Sellers:** how concentrated is revenue across sellers, and which high-volume sellers drag
   satisfaction down? (seller scorecard)
5. **Retention:** how many customers buy a second time, and does a bad first experience reduce that?

The deliverable is a set of prioritised, R$-sized recommendations for the operations team.

## Data

Public dataset: [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)
(CC BY-NC-SA 4.0). Nine related tables: orders, items, payments, reviews, products, customers, sellers,
geolocation and a category translation. Money is in Brazilian reais (R$).

`src/download_data.py` downloads the nine CSVs (121 MB, not committed) from a mirror pinned to one commit
and **verifies each file against a SHA-256 hash**, so the analysis cannot silently run on different data.
Full column reference and join map: [`docs/data_dictionary.md`](docs/data_dictionary.md).

| Table | Raw rows | Notes |
|---|---:|---|
| orders | 99,441 | 8 statuses, 5 timestamps per order |
| order_items | 112,650 | GMV = Σ item price; freight separate |
| payments | 103,886 | card, boleto, voucher, debit; instalments |
| reviews | 99,224 | 1–5 score, optional Portuguese comment |
| products | 32,951 | 73 named categories + `unknown` after translation |
| customers / sellers | 99,441 / 3,095 | 96,096 unique people behind the 99,441 customer ids |
| geolocation | 1,000,163 | collapsed to 19,011 zip prefixes |

## Data-quality pipeline (Day 1)

`src/clean.py` applies **32 logged rules** and writes typed Parquet tables to `data/clean/`. The principle
is *flag, don't drop*: no order is deleted; impossible values are nulled or flagged so each later analysis
decides what to include, and the decision is visible. **23 validation checks** (keys, joins, ranges,
row counts) all pass, and notebook 01 re-derives the key counts in SQL to confirm the log.

What it found in real data:

| Issue | Rows | Handling |
|---|---:|---|
| Geolocation exact duplicates | 261,831 | dropped, then one median point per zip prefix |
| `customer_id` is per order, not per person | 3,345 extra ids | repeat analysis uses `customer_unique_id` |
| Orders with no line items (mostly unavailable/canceled) | 775 | kept; no GMV |
| Products with no category | 610 | `unknown` |
| Orders outside complete months (2016 ramp-up, Sep–Oct 2018 cut-off) | 349 | `in_window = False` |
| Paid more than items + freight by > R$1 | 232 | flagged — 100% card payments, 6.6 instalments on average vs 2.9 elsewhere: instalment interest |
| Handed to carrier before the order was placed | 166 | carrier date nulled |
| Delivered before handed to carrier | 23 | flagged |
| Categories missing from Olist's own translation file | 2 (13 products) | translated manually |
| Coordinates outside Brazil | 27 | quarantined |

![What the pipeline did](images/01_dq_rules.png)

**Analysis window.** Trends use January 2017 – August 2018, the complete and well-populated months
(99,092 of 99,441 orders).

![Orders per month and the analysis window](images/01_orders_per_month_window.png)

**Baseline (in-window orders, from notebook 01):** 99,092 orders from 95,774 customers, R$13.54 M GMV
plus R$2.24 M freight; 97.09% delivered; 6.79% of delivered orders arrived after the promised date;
median delivery time 10.2 days.

## First findings (Day 2 — exploratory analysis)

From [`notebooks/02_eda.ipynb`](notebooks/02_eda.ipynb). Descriptive only; the causal question is tested on Thursday.

| Area | Finding |
|---|---|
| Growth | Jan–Aug 2018 vs Jan–Aug 2017: orders +135%, GMV +138%, average order value flat at R$137 |
| Mix | 18 of 74 categories make 80% of GMV; health & beauty and watches & gifts lead |
| Delivery | 6.79% of delivered orders arrive late; peaks of 12.4% (Nov 2017) and 19.0% (Mar 2018) |
| Geography | SP 4.5% late vs MA 17.5%, CE 13.8%, RJ 12.1% — even though distant states get longer promises |
| Satisfaction | on time: 4.29★ and 6.6% 1-star · 1–3 days late: 3.29★ · 8–14 days late: 1.67★ and 70.6% 1-star |
| Share of pain | late orders are 6.68% of reviewed deliveries but 36.82% of all 1-star reviews |
| Sellers | top 10% of 3,068 sellers make 67.4% of GMV (Gini 0.79); 58.7% have fewer than 10 orders |
| Retention | only 3.06% of customers ordered more than once |

![Review score by days late](images/02_review_by_lateness.png)

Late deliveries cluster in peak months, when median delivery time also rose:

![Late-delivery rate by month](images/02_late_rate_by_month.png)

…and in states far from São Paulo, where 60% of sellers are based:

![Late-delivery rate by state](images/02_late_rate_by_state.png)

Growth came from more orders, not bigger baskets:

![Monthly GMV and AOV](images/02_monthly_growth.png)

**What this means for the rest of the week:** lateness looks like the main lever on satisfaction, and it
is concentrated in time (peaks), place (North-East and RJ) and — to be checked — in a minority of sellers.
With a 3% repeat rate the first delivery is nearly the whole customer relationship.

## SQL deep-dive (Day 3)

From [`notebooks/03_sql_deep_dive.ipynb`](notebooks/03_sql_deep_dive.ipynb). The logic lives in seven
commented DuckDB files in [`sql/`](sql) — CTEs, window functions (`RANK`, `PERCENT_RANK`, `NTILE`,
running `SUM … OVER`, `ROW_NUMBER`), `UNPIVOT`, `FILTER` and `QUANTILE_CONT` — so each query can be
reviewed and reused outside the notebook.

| Question | Answer |
|---|---|
| Which leg makes an order late? | **Carrier transit.** Late orders take 33.9 days on average vs 11.0; 87% of the extra time is transit (median 26.2 vs 7.0 days), 13% the seller handoff, <1% payment approval |
| Do sellers' missed deadlines matter? | Orders handed to the carrier after the seller's shipping limit are late 21.1% of the time vs 5.4% (3.9×). They are 8.9% of orders and 27.7% of late ones — a real lever, but 72% of late orders were shipped on time |
| Where are late orders made? | 2 of 408 seller→customer state routes make 39.4% of late orders. **SP → RJ** is the problem lane: 8.5% of orders, 14.3% late, 17.6% of all late orders, median transit 9.1 days vs 3.6 within SP |
| Which sellers? | A scorecard of the 412 sellers with ≥ 50 orders flags **78** whose late rate is above the market even at the low end of a 95% Wilson interval, or whose shrunk (Bayesian) review score is in the bottom 10%. They handle 20.4% of deliveries but 31.4% of late orders and 29.9% of 1-star reviews. **4 of the top 5 sellers by GMV** are on it |
| Is "3% repeat" real? | 29.4% of multi-order customers only ordered within the same 24 hours (split baskets). The true return rate is 2.16% |
| Does a bad first order cost the second? | 180-day repeat: 1.58% after a late first order vs 2.00% on time (p = 0.066, borderline); 1.68% after a 1–2★ review vs 2.03% after 4–5★ (p = 0.045). Small in absolute terms on a ~2% base |

![Delivery legs: late vs on-time orders](images/03_delivery_legs.png)

![Top routes by late orders](images/03_late_routes.png)

![Seller scorecard](images/03_seller_scorecard.png)

Monthly cohorts confirm there is no retention curve to manage — a few tenths of a percent of each cohort
come back in any later month:

![Cohort retention heatmap](images/03_cohort_retention.png)

**What changes for the recommendations:** the biggest lever is the carrier (start with the SP → RJ lane
and peak-season capacity), then seller handling-time rules for the "late" part of the watchlist, then
listing and product quality for the "low reviews" sellers. Repeat-purchase revenue is too small and the
effect too uncertain to be the headline.

## Statistics: is it really the lateness? (Day 4)

From [`notebooks/04_statistics.ipynb`](notebooks/04_statistics.ipynb), on 95,560 reviewed, delivered
orders ([`sql/08_review_model_base.sql`](sql/08_review_model_base.sql)). Late orders differ from on-time
ones before they ship — 55% vs 25% placed in peak months, 28% vs 43% bound for São Paulo, more often
crossing state lines — so the raw 2-star gap could partly reflect *where and when* they were bought.
Every control below describes the order before it ships, so none can be a consequence of the lateness.

| Check | Result |
|---|---|
| Raw gap | −2.02 stars (bootstrap 95% CI −2.06 to −1.98); Welch and Mann-Whitney both p < 0.001 |
| + month, customer & seller state, category, basket value, freight share, items, promised time | −1.98 stars |
| + **seller fixed effects** (each seller compared with itself), seller-clustered SEs | **−1.94 stars (95% CI −1.99 to −1.89) — 96% of the raw gap survives** |
| Matched comparison: same month × customer state × seller state × category | −1.92 stars on the 85% of late orders with a match |
| Dose-response (same controls) | −0.82 stars at 1–3 days late, −1.99 at 4–7, −2.38 at 8–14; early delivery earns +0.17 to +0.30 |
| 1-star reviews caused by lateness (logit, counterfactual prediction) | **2,984 of 9,313 — 32.0%** (95% interval 2,885–3,071); odds ratio 17.1 |
| Stable across 2017 / 2018, single-item orders, customers outside SP | −1.88 (2017) to −2.015 (outside SP) stars |
| Negative control: does "late" predict listing photos or description length? | No (p = 0.81 and 0.21) — no sign of a missed product-quality confounder |

**The finding nobody asked for:** 74.5% of late orders were reviewed **before the parcel arrived** —
Olist's survey goes out around the promised date. Those reviews are 66% 1-star; late orders reviewed after
delivery are 19% 1-star. Using only after-delivery reviews the effect is −0.74 stars, but those are the
least-late orders (median 2 days vs 9), so it is a lower bound. Most of the damage is done while the
customer is waiting — which makes a proactive "revised date" message before the survey a cheap lever next
to faster carriers.

![Effect of a late delivery, model by model](images/04_effect_ladder.png)

![Dose-response after controls](images/04_dose_response.png)

![Review timing for late orders](images/04_review_timing.png)

**Repeat purchase, re-tested with controls** ([`sql/09_first_order_repeat_base.sql`](sql/09_first_order_repeat_base.sql)):
adjusted odds ratio 0.83 (95% CI 0.64–1.09, p = 0.18). With 3,924 late first orders the test could only
detect a drop of about 0.60 pp (30%) at 80% power; detecting the observed 1.58% vs 2.00% gap would need
about 15,400 customers per group. So: under-powered, not "no effect" — it stays out of Saturday's headline
sizing and appears only as an upside scenario.

## Operations dashboard (Day 5)

**[Live dashboard ↗](https://rahman17309.github.io/work/olist-dashboard.html)** · source:
[`dashboard/olist_ops_dashboard.html`](dashboard/olist_ops_dashboard.html) (one self-contained file) ·
walk-through: [`notebooks/05_dashboard.ipynb`](notebooks/05_dashboard.ipynb)

One scrolling report in four chapters, written for the Head of Marketplace Operations. Filtering is done by
clicking the charts rather than with dropdowns:

| Chapter | What it answers | How you interact |
|---|---|---|
| **1 · The delivery promise** | Six KPIs with the gap to the whole marketplace, orders and late rate by month, a Brazil tile map of late rates, and the review "staircase" by days late | Drag across the timeline to pick months; click a state on the map (where orders went, or where they shipped from) |
| **2 · Where it breaks** | Seller state × customer state late-rate matrix and the 12 lanes with the most late orders | Click a cell or lane to open that route in chapter 1 |
| **3 · Sellers to call this week** | The Day-3 scorecard as a quadrant scatter (late rate vs shrunk review, bubble = GMV) and the watchlist table | Filter by flag, search a seller id, download the CSV |
| **4 · Not every bad review is the carrier's fault** | Review score on on-time vs late orders for the 15 biggest categories | Hover for detail; the full 74-category table is underneath |

The charts are hand-built in d3 (v7.9.0). d3 and the two typefaces (Fraunces and IBM Plex Sans, SIL OFL) are
inlined from `dashboard/vendor/`, so the page is a single file with no external requests. It works on a phone
(checked at 390 px: no sideways scrolling).

**How it is built.** [`dashboard/marts.sql`](dashboard/marts.sql) builds an order-level base and four marts
(CTEs, `ROW_NUMBER` for each order's main category, running `SUM … OVER` for the Pareto shares, `RANK`).
Chapter 1 re-aggregates a 6,592-row **additive cube** (month × customer state × seller state ×
days-late bucket) in the browser. The cube stores only sums and counts, and every rate is computed after
summing, so any filter combination gives the same answer as a direct SQL query. Notebook 05 checks this on
the SP → RJ slice to 12 significant digits.

**Tie-outs before publishing.** `src/dashboard.py` will not write the page unless all 9 checks pass. They
cover orders (99,092) and GMV (R$13,541,712.78) against the clean tables, the 6.79% late rate (notebook 01),
the 36.82% share of 1-star reviews from late orders (notebook 02), the 39.4% of late orders on the top two
routes and the 78-seller watchlist (notebook 03), AOV, route coverage and category totals. The marts are
also exported to `data/output/dashboard/*.csv` so the report can be rebuilt in Power BI.

What the dashboard makes visible (from notebook 05):

| Finding | Number |
|---|---|
| Monthly late rate vs monthly average review | correlation −0.92 over 20 months |
| Worst month | Mar 2018: 18.96% late, 3.81★, 17.5% 1-star (Feb 2018: 14.1%; Nov 2017: 12.4%) |
| Concentration | 4 of 408 routes make 50% of late orders; 21 make 80% |
| SP → RJ slice | 8,296 orders, 14.28% late, 3.90★, and 58.2% of its 1-star reviews come from late orders |
| Seller watchlist | 78 sellers, 27.6% of scored sellers' GMV; 4 of the top 5 sellers by GMV |
| Not a delivery problem | office furniture scores 3.77★ even on on-time orders (lowest of categories with ≥ 300 reviews) |

![Dashboard: chapter 1, the delivery promise](images/05_dashboard_overview.png)

![Dashboard: chapter 2, routes](images/05_dashboard_routes.png)

![Dashboard: chapter 3, seller watchlist](images/05_dashboard_sellers.png)

![Dashboard: chapter 4, categories](images/05_dashboard_categories.png)

## What fixing late delivery is worth (Day 6)

From [`notebooks/06_impact.ipynb`](notebooks/06_impact.ipynb), sized on the last 12 complete months
(Sep 2017 – Aug 2018) so totals are a real year. Report for the operations head:
**[`reports/recommendations.md`](reports/recommendations.md)**.

In that year 5,762 of 74,206 delivered orders (7.76%) were late, carrying R$855,457 of GMV and R$145,653 of
freight. Each lever's target is a rate Olist **already achieves somewhere in its own data**, and the levers
are combined per month × lane × handoff cell so no late order is counted twice
([`sql/11_lever_scenarios.sql`](sql/11_lever_scenarios.sql)). Ranges are 95% intervals from 300 bootstrap
draws over orders and model coefficients ([`src/impact.py`](src/impact.py)).

| Lever | Late orders avoided / year | 1-star reviews avoided |
|---|---:|---:|
| A · sellers hand over by the shipping limit (same lane, same month) | 1,182 (1,124–1,278) | 522 (492–563) |
| B · SP → RJ at the median SP interstate lane (17.59% → 8.30%) | 574 (480–646) | 294 (244–331) |
| C · peak months (Nov, Feb, Mar) at off-peak reliability, a ceiling | 2,152 (2,070–2,291) | 1,056 (999–1,130) |
| **A + B + C** | **3,392 (58.9% of late orders)** | **1,609 (1,530–1,690)** |

Together: late rate 7.76% → 3.19%, 1-star share 10.38% → 8.19%, average rating 4.134 → 4.221, and
R$503,692 of GMV delivered on time instead of late. Checks: without November as a peak month the three
levers still remove 52.7% of late orders; closing only half the peak gap, 44.2%.

![Late orders and 1-star reviews avoided by lever](images/06_levers.png)

![Monthly late rate with the levers](images/06_monthly_scenario.png)

What else the sizing showed:

- **Half of all missed shipping limits come from 69 sellers** (of 1,110 who missed one), so lever A starts as
  a call list, not a policy.
- **A cheaper peak option:** adding 3 days to the checkout promise in peak months would have made 769 of
  3,158 peak late orders (24.4%) on time. Its cost to conversion is unknown, so it needs a test.
- **Revised-date message (lever D):** if customers reviewing while they wait rated like customers of the same
  days-late band who already had the parcel, up to 675 1-star reviews a year would go. That is an observational
  ceiling, so the report asks for an A/B test before counting any of it.
- **Repeat revenue is not the business case.** The adjusted repeat-rate effect is −0.35 pp (95% CI −0.87 to
  +0.16) and a returning customer spends R$135.89 in 180 days, so the three levers keep about R$1,579 of
  repeat GMV a year (at most R$3,883).
- **The carrier decision as a break-even:** on SP → RJ (6,179 orders a year, R$24.07 average freight) every
  R$1 of premium per parcel costs about R$21 per 1-star review avoided. The public data has no margin or
  carrier prices, so the report gives the break-even rather than an invented profit figure.

![SP → RJ: cost per 1-star review avoided](images/06_lane_premium.png)

**Ranked recommendations** (owners and evidence in the report): 1) A/B test the revised-date message,
2) enforce the shipping limit starting with the 69 sellers, 3) plan peak months (longer promise first, then
carrier capacity), 4) re-tender SP → RJ against the 8.30% benchmark, 5) don't fund delivery fixes from a
retention budget, 6) treat product problems such as office furniture (3.77★ on time) separately.

## Project structure

```
src/download_data.py    pinned, hash-verified download of the raw CSVs
src/clean.py            32 DQ rules -> data/clean/*.parquet, dq_log.csv, validation_report.csv, quarantine
src/build_notebooks.py  writes the notebooks from source cells
src/run_notebooks.py    executes every notebook with nbclient (outputs are real)
sql/                    12 commented DuckDB queries used by notebooks 03, 04 and 06
dashboard/marts.sql     order-level base + additive cube, KPI, route and category marts
src/dashboard.py        marts -> 9 tie-out checks -> dashboard/olist_ops_dashboard.html (+ data/output/dashboard/*.csv)
src/screenshot_dashboard.py  images/05_dashboard_*.png (headless Chromium; fails on any JS error or external request)
src/impact.py           lever sizing: scenarios (sql/10-12), refit Day-4 models, 300 bootstrap draws -> data/output/impact/*.csv
notebooks/01_data_quality.ipynb
notebooks/02_eda.ipynb  growth, category mix, delivery by month/state, reviews vs lateness, sellers, retention
notebooks/03_sql_deep_dive.ipynb  delivery legs, routes, seller scorecard, cohorts, repeat vs first experience
notebooks/04_statistics.ipynb     effect of lateness on reviews: controls, seller FE, matching, dose-response, robustness, power
notebooks/05_dashboard.ipynb      dashboard marts: tie-outs, cube-vs-SQL check, what each page shows
notebooks/06_impact.ipynb         lever sizing in late orders, 1-star reviews and R$; sensitivity; break-even
reports/recommendations.md        ranked recommendations for the operations head
docs/data_dictionary.md
images/                 charts saved by the notebooks
run_all.sh              one-command rebuild
```

## Reproduce

```bash
pip install -r requirements.txt
./run_all.sh
```

## Week plan

| Day | Focus | Status |
|---|---|---|
| Mon | Problem, data dictionary, verified download, data-quality pipeline | ✅ |
| Tue | EDA and first findings | ✅ |
| Wed | SQL deep-dive: delivery legs, routes, seller scorecard, cohorts (CTEs + window functions) | ✅ |
| Thu | Statistics: effect of late delivery on review score, with proper tests and controls | ✅ |
| Fri | Interactive operations report (d3): click-to-filter cube, routes, seller watchlist, categories, tie-out checks | ✅ |
| Sat | R$ impact sizing, recommendations, case study | ✅ |
| Sun | Final write-up, interview Q&A, fresh-clone check | |

Notes on learning and interview preparation: [LEARNING.md](LEARNING.md).
