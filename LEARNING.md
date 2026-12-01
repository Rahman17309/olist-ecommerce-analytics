# Learning log — Olist E-commerce Analytics

What I built each day, the concepts behind it, and the interview questions it prepares me for
(with the answers I would give).

## Day 1 (Mon 30 Nov 2026) — problem, data and data quality

### What I did
- Framed the business problem as five questions from a Head of Marketplace Operations (growth,
  delivery, satisfaction, sellers, retention) so every later chart answers one of them.
- Wrote `src/download_data.py`: pulls the nine Olist CSVs from a mirror pinned to one commit and checks
  each against a SHA-256 hash and byte size.
- Wrote `src/clean.py`: 32 logged rules, a quarantine table, 23 validation checks, Parquet output.
- Notebook 01 re-derives the key counts with DuckDB SQL instead of trusting the pipeline's own log, and
  explains the analysis window with a window-function query (MoM % and cumulative share).
- Wrote the data dictionary with a join map and the grain traps.

### Key concepts
- **Grain.** Know what one row means before joining. `orders` is one row per order, `order_items` one
  per item, `payments` one per instrument, `reviews` can be several per order. Joining orders to items
  and payments in one step multiplies rows and double-counts money; aggregate each to order level first.
- **`customer_id` vs `customer_unique_id`.** Olist creates a new `customer_id` for every order. Counting
  `customer_id` would show almost no repeat buyers; the person is `customer_unique_id`
  (96,096 people behind 99,441 ids).
- **Flag, don't drop.** Deleting messy rows hides the problem and changes totals without anyone
  noticing. Flags let each analysis choose, and the choice is visible in code.
- **Reconcile across tables.** Paid value vs item value exposed 232 orders paying more than the basket.
  All were card payments with 6.6 instalments on average vs 2.9 for orders where payment and basket matched: instalment
  interest, not an error. So GMV is measured on item prices.
- **Complete periods only.** Partial months at the start and end (349 orders) would distort growth rates;
  trends use Jan 2017 – Aug 2018.
- **Reproducibility.** Pinned source + hash check + one script per step + executed notebooks means anyone
  gets the same numbers.

### Interview Q&A

**Q: You receive a new dataset with nine tables. What do you do before any analysis?**
A: Establish the grain and keys of each table and test them (uniqueness, foreign keys resolve), profile
nulls and duplicates, check value ranges and timestamp ordering, and reconcile totals across tables
(here payments vs items). I log every fix with the number of rows it touched, and keep anything removed
in a quarantine table so the totals still add up.

**Q: Why not just drop rows with bad timestamps?**
A: Because the row is still a real order with real revenue. In this data 166 orders show a carrier
hand-off before the purchase time. The order and its delivery date are fine; only that one timestamp is
wrong, so I null that field and flag the row. Dropping it would understate GMV and bias delivery metrics.

**Q: How would you count repeat customers in Olist?**
A: On `customer_unique_id`, not `customer_id`, because `customer_id` is regenerated per order. Then count
people with two or more distinct orders in the window, and check the result by cohort month since the
latest cohorts have had less time to come back.

**Q: Paid amount and order value don't match for some orders. How do you decide what's right?**
A: Look at the pattern before deciding. Here the gaps were almost all positive, all on credit cards and
with many more instalments, which points to instalment interest. That means payment value includes
financing, so for sales performance I use item prices, and keep the gap as a flag.

**Q: Why did you choose Jan 2017 – Aug 2018 as the analysis window?**
A: A month-over-month query showed 2016 had only 329 orders with a missing month, and Sep–Oct 2018 had 20
orders because the export stops. Including them would make growth and averages meaningless, so I kept
only complete, well-populated months — 99,092 of 99,441 orders.

**Q: How do you make an analysis reproducible?**
A: Pin the exact input (here a commit hash plus SHA-256 per file), keep every transformation in a
script, never edit data by hand, execute notebooks end to end so outputs are real, and provide one
command (`run_all.sh`) that rebuilds everything.

## Day 2 (Tue 1 Dec 2026) — exploratory analysis

### What I did
- Notebook 02 answers each of the five business questions with a first descriptive cut, all in DuckDB SQL
  with window functions (`LAG(…, 12)` for YoY, rolling 3-month average, running share for a Pareto,
  `RANK()`), and saves six charts.
- Compared like with like for growth: Jan–Aug 2018 vs Jan–Aug 2017 instead of full years.
- Broke lateness down by month and state, and review score by *how* late (on time, 1–3, 4–7, 8–14, 15+ days).
- Measured seller concentration with a Lorenz curve and Gini coefficient, and the repeat-purchase rate
  on `customer_unique_id`.
- Checked every sentence in the notebook against a printed number; two claims (SP's share of sellers,
  longer promises for distant states) were added to the query output so they are backed by code.

### Key concepts
- **Decompose growth.** GMV = orders × AOV. Orders +135% with AOV flat says growth was acquisition, not
  basket size — a different action plan than if AOV had risen.
- **Year-over-year on comparable periods.** A partial year compared with a full year is meaningless; a
  YoY rate also shrinks as the base grows, so falling YoY is not the same as falling demand.
- **Dose-response.** Not just "late vs on time": the more days late, the worse the score, until it
  flattens around 1.7★ after a week. A gradient is stronger evidence than a single split (still not proof).
- **Share of total vs rate.** Late orders are 6.68% of deliveries but 36.82% of 1-star reviews — a
  framing operations teams understand instantly.
- **Window function after HAVING.** `SUM(COUNT(*)) OVER ()` is computed on the rows left after `HAVING`,
  so a "share of total" silently became share of the filtered states (43.1% instead of 42.0% for SP).
  Fixed with a scalar subquery over the unfiltered CTE.
- **Concentration metrics.** Top-k share is easy to explain; Gini (0 = equal, 1 = one seller has
  everything) summarises the whole curve in one number.

### Interview Q&A

**Q: Revenue more than doubled. How do you explain where the growth came from?**
A: Split revenue into its drivers: number of orders and average order value (and if needed, customers ×
orders per customer). Here orders rose 135% and AOV stayed at R$137, so growth was volume. I compared
Jan–Aug of each year because 2018 data stops in August.

**Q: Your late-delivery chart shows a strong effect on reviews. Can you say lateness causes bad reviews?**
A: Not yet. Late orders could differ in other ways — distant states, heavy categories, weaker sellers —
that also lower scores. The dose-response pattern is supportive, but I would test it with controls:
compare within the same category, state and seller, or fit a regression with those as covariates, and
report the effect with a confidence interval.

**Q: Why break lateness into buckets instead of a late / on-time flag?**
A: Because the business decision depends on the shape. 1–3 days late already costs a full star, which
means even small slips matter; and the score bottoms out after about a week, so the priority is
preventing lateness, not shortening very late deliveries.

**Q: What's a common bug with window functions and aggregation?**
A: Mixing them with `HAVING` or `WHERE` and assuming the window sees all rows. Windows are computed
after `WHERE`, `GROUP BY` and `HAVING`, so `SUM(COUNT(*)) OVER ()` gives a share of the filtered set. I hit
this today and fixed it with a subquery over the full CTE.

**Q: How would you measure how dependent the marketplace is on a few sellers?**
A: Rank sellers by GMV and report the top 1% and top 10% share (26.1% and 67.4% here), plus a Lorenz
curve and Gini coefficient (0.79). Then check whether the big sellers are also the reliable ones — that is
Wednesday's seller scorecard.

**Q: Only 3% of customers buy again. What does that change?**
A: Lifetime value is mostly one order, so acquisition cost has to be recovered on the first purchase,
and the first delivery experience is the only chance to earn a second order. It also means cohort
retention curves will be flat, so I would look at reasons (category type, bad first experience) rather
than expecting a classic retention curve.
