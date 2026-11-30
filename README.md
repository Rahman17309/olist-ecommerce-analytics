# Olist E-commerce Analytics

End-to-end analysis of **~100k real marketplace orders** from Olist, Brazil's largest department-store
marketplace: sales growth, delivery performance, customer reviews and seller quality — built with Python,
DuckDB SQL and reproducible, executed notebooks.

> Status: **in progress — Day 1 of 7 (30 Nov 2026): problem statement, data dictionary, verified download
> and data-quality pipeline done.** Next: exploratory analysis and first findings.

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

## Project structure

```
src/download_data.py    pinned, hash-verified download of the raw CSVs
src/clean.py            32 DQ rules -> data/clean/*.parquet, dq_log.csv, validation_report.csv, quarantine
src/build_notebooks.py  writes the notebooks from source cells
src/run_notebooks.py    executes every notebook with nbclient (outputs are real)
notebooks/01_data_quality.ipynb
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
| Tue | EDA and first findings | |
| Wed | SQL deep-dive: seller scorecard, cohorts, delivery funnel (CTEs + window functions) | |
| Thu | Statistics: effect of late delivery on review score, with proper tests and controls | |
| Fri | Dashboard | |
| Sat | R$ impact sizing, recommendations, case study | |
| Sun | Final write-up, interview Q&A, fresh-clone check | |

Notes on learning and interview preparation: [LEARNING.md](LEARNING.md).
