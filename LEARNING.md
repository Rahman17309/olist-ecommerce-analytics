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

## Day 3 (Wed 2 Dec 2026) — SQL deep-dive

### What I did
- Moved the analysis SQL into seven commented files in `sql/`, and built notebook 03 to print each query,
  run it on DuckDB and read the result. Five new charts.
- Split every delivered order into three legs (payment approval, seller → carrier, carrier transit) with
  `UNPIVOT`, and decomposed the extra time of late orders by leg. A validation cell checks that the leg
  means add up to the total delivery time (11.02 vs 11.03 days on time, 33.94 vs 33.94 late).
- Compared orders where the seller missed its shipping limit with those shipped on time, and ranked 408
  seller-state → customer-state routes by late orders with a running cumulative share.
- Built a seller scorecard for the 412 sellers with ≥ 50 single-seller orders: GMV rank, late rate with a
  Wilson 95% lower bound, Bayesian-shrunk review score, `PERCENT_RANK` and `NTILE` deciles, and a
  watchlist reason. 78 sellers were flagged.
- Found that 29.4% of "repeat customers" from Day 2 only ordered within the same 24 hours, redefined a
  return as an order more than 24 hours later, built a monthly cohort heatmap and tested whether a late or
  badly reviewed first order lowers 180-day repeat purchase (two-proportion z-test, chi-square, Wilson CIs).
- Corrected my own first draft: I had written that a late first order "lowers" repeat purchase, but the
  test gives p = 0.066, so the README now calls it borderline.

### Key concepts
- **Decompose with means, describe with medians.** Means add up across legs (approval + handoff + transit
  = total), so "87% of the extra time is transit" is an exact decomposition. Medians don't add up, but are
  better for describing a typical order; I report both.
- **Wilson lower bound for rates.** A seller with 3 late out of 20 has a 15% late rate but a very wide
  interval. Flagging only when the *lower* bound of the 95% interval is above the market rate keeps
  noisy small sellers off the list without an arbitrary volume cut-off.
- **Bayesian (shrunk) average for ratings.** (n·mean + m·market_mean) / (n + m) pulls small samples
  toward the market mean; with m = 50, a seller needs many reviews to move far from 4.1. Same idea as
  IMDb's weighted rating.
- **Grain and attribution.** Reviews are per order, but an order can have several sellers. The scorecard
  uses single-seller orders only, otherwise a bad review would be charged to every seller in the basket.
- **Define the event before measuring it.** "Ordered twice" included split baskets placed minutes apart.
  Changing the definition of a return (> 24 hours later) moved the repeat rate from 3.06% to 2.16%.
- **Equal follow-up windows.** Repeat rates are only comparable if every customer had the same time to
  come back, so the test only uses first orders at least 180 days before the data ends.
- **Pooled test vs unpooled CI.** The pooled z-test (p = 0.066) and the unpooled 95% CI (−0.83 to −0.01 pp)
  disagree at the edge. When two reasonable methods disagree, the honest summary is "borderline".

### Interview Q&A

**Q: How did you find out which part of the delivery process causes late orders?**
A: I split each order's time into three legs using the four timestamps — purchase → approval, approval →
handed to carrier, carrier → customer — and compared the mean of each leg for late and on-time orders.
Because the means add up to the total, the differences decompose the extra time exactly: 87% was carrier
transit, 13% the seller handoff, under 1% payment approval. I checked the sum against the total delivery
time in a separate query, and counted the 1,204 orders with a negative leg instead of silently dropping
them.

**Q: Why not just rank sellers by late rate?**
A: Because small sellers dominate the extremes by chance: 2 late out of 10 is 20%. I required 50 orders,
then flagged a seller only if the Wilson 95% lower bound of its late rate was still above the market rate,
and used a Bayesian-shrunk review score. That gave 78 sellers who carry 31.4% of late orders on 20.4% of
deliveries — and 4 of the top 5 sellers by GMV, which a naive ranking would have hidden behind small sellers.

**Q: What is the difference between `RANK`, `DENSE_RANK`, `ROW_NUMBER` and `NTILE`?**
A: `ROW_NUMBER` gives unique numbers even for ties (I used it to pick each customer's first order, with
order_id as a tie-breaker so it's deterministic). `RANK` gives ties the same rank and skips the next ones
(1, 1, 3); `DENSE_RANK` doesn't skip (1, 1, 2). `NTILE(10)` splits ordered rows into ten equal-sized
buckets — I used it for review deciles.

**Q: How do you compute a running cumulative share in SQL?**
A: `SUM(x) OVER (ORDER BY x DESC ROWS UNBOUNDED PRECEDING) / SUM(x) OVER ()`. Two details: add a
tie-breaker column to the `ORDER BY` so ties don't share a running total, and compute shares *before*
filtering (I kept the ≥ 300-order filter in an outer query) so the denominator is all routes, not only the
ones shown.

**Q: Your repeat-purchase test had p = 0.066. What do you tell the business?**
A: That the direction is consistent (late first orders and 1–2★ first reviews both come back less often)
but the evidence on lateness alone is borderline, and the absolute effect is small: 0.42 percentage points
on a 2% base. I would not put an R$ figure on lost repeat revenue from this; the stronger, well-measured
cost of lateness is the review score, which is where I would size impact.

**Q: How would you build a cohort retention table in SQL?**
A: Find each customer's first purchase month with `MIN(ts)` grouped by customer, join back to all their
orders, compute `DATE_DIFF('month', cohort, order_month)`, count distinct customers per cohort and month
offset, and divide by cohort size. Then mask the cells the data can't observe yet (cohort + k beyond the
last month) so they aren't read as zero retention.

**Q: What surprised you in the data today?**
A: That 29% of "repeat customers" were split baskets — several orders within an hour, usually one per
seller. It is a definition problem, not a behaviour, and it would have inflated any loyalty or CLV
analysis by about 40% (3.06% vs 2.16%).

## Day 4 (Thu 3 Dec 2026) — statistics: is it really the lateness?

### What I did
- Built an order-level analysis table in SQL (`sql/08_review_model_base.sql`): 95,560 reviewed, delivered
  orders with only *pre-shipment* controls — month, customer and seller state, category, basket value,
  freight share, items, sellers, promised days.
- Checked balance first: late orders are very different before they ship (peak months SMD 0.63, São Paulo
  −0.32, Rio +0.29), so the raw 2-star gap needed adjusting.
- Ran a regression ladder (raw → month → geography → product & basket → seller fixed effects) with
  seller-clustered standard errors. The effect moved from −2.02 to −1.94 stars: 96% of the gap survives.
- Cross-checked with coarsened exact matching (same month × customer state × seller state × category):
  −1.92 stars on 85% of late orders.
- Estimated a dose-response curve with the same controls, and used a logistic model with counterfactual
  prediction to count the 1-star reviews caused by lateness: 2,984 of 9,313 (32.0%), with an interval from
  1,000 draws of the coefficients.
- Found that 74.5% of late orders were reviewed before the parcel arrived, and tested robustness by year,
  basket type, region and review timing, plus a negative-control outcome (listing photos/description).
- Re-tested Day 3's repeat-purchase gap with controls (OR 0.83, p = 0.18) and ran a power analysis: the
  test could only detect a ~30% relative drop.
- Two fixes along the way: rare states and categories made the logistic models fail to converge (a seller
  state with 8 orders and zero 1-star reviews → perfect separation), so I pooled levels below a size
  threshold and added `assert converged` so a silent non-convergence can't reach the README.

### Key concepts
- **Confounding and balance.** A confounder affects both the "treatment" (late) and the outcome (stars).
  Standardised mean differences (|SMD| > 0.1 = imbalanced) show *which* variables need adjusting, in a
  unit-free way that, unlike a p-value, doesn't depend on sample size.
- **Only control for pre-treatment variables.** Delivery time or carrier date are *consequences* of
  lateness; controlling for them would "explain away" the effect (bad control / post-treatment bias).
- **Fixed effects.** Seller fixed effects compare each seller with itself, removing everything stable
  about the seller (product quality, packaging, listing accuracy). Estimated by demeaning within seller
  (Frisch–Waugh–Lovell theorem) instead of building 2,900 dummy columns.
- **Clustered standard errors.** Orders from one seller are correlated; treating them as independent
  understates uncertainty. Clustering by seller fixes the standard errors, not the coefficient.
- **Coarsened exact matching / ATT.** Compare late orders only with on-time orders in the same cell; weight
  controls by n_late / n_on per cell. Makes no linearity assumption, but can't match on everything — so
  check balance on what wasn't matched (promised days stayed ~2 days apart).
- **Dose-response** is one of the classic signs of a causal effect (Bradford Hill): the more late, the
  worse — until a floor effect at 1 star.
- **Attributable cases via counterfactual prediction.** Predict P(1★) for each late order as is, and with
  late = 0; the summed difference is the number of 1-star reviews lateness accounts for. Odds ratios
  (17.1 here) are hard to explain to a business; counts are not.
- **Negative-control outcome.** Something the treatment cannot affect (listing photos). A non-zero
  "effect" would reveal hidden confounding; a zero is reassuring (not proof).
- **Selection in robustness checks.** "Reviews written after delivery only" isn't a random subset of late
  orders — they're the least late (median 2 vs 9 days) — so it gives a lower bound, not the true effect.
- **Power and minimum detectable effect.** A non-significant result only means "no effect" if the test
  could have seen one. Here the MDE was 0.60 pp on a 2.00% base, larger than the gap observed.

### Interview Q&A

**Q: Late orders get 2 stars less. How do you know it's the lateness and not something else?**
A: I listed what else differs between late and on-time orders *before* shipping — month, destination,
seller, category, basket — checked balance with standardised mean differences, then controlled for all of
it in a regression with seller fixed effects and seller-clustered standard errors. The effect only moved
from −2.02 to −1.94 stars. A matched comparison gave −1.92, there's a clear dose-response, it holds in both
years and outside São Paulo, and a negative-control outcome showed no hidden product-quality difference.
It's still observational, so I'd call it strong evidence rather than proof; an experiment (e.g. proactive
delay messages to a random half of at-risk orders) would settle the communication part.

**Q: Why not control for delivery time as well?**
A: Because delivery time is part of *how* an order becomes late — it's on the causal path. Controlling for
it would compare late and on-time orders with the same delivery time, which removes most of the effect
I'm trying to measure. Controls should be things fixed before the treatment happens.

**Q: What are fixed effects and why cluster standard errors?**
A: Seller fixed effects give every seller its own intercept, so the late coefficient is estimated only from
variation *within* a seller: its late orders vs its own on-time orders. That rules out "bad sellers are
both slow and get bad reviews". Clustering is separate: it corrects the standard errors for orders from
the same seller being correlated. Without it, the confidence interval would be too narrow.

**Q: How would you explain the effect to an operations manager?**
A: Not as an odds ratio. "About a third of all our 1-star reviews — roughly 3,000 out of 9,300 — would not
have happened if those orders had arrived on time. One to three days late already costs most of a star."
Then the practical twist: three in four late orders are reviewed before the parcel arrives, so warning the
customer before the survey is a cheap fix to test.

**Q: Your repeat-purchase effect isn't significant. Does lateness not affect loyalty?**
A: I can't say that. A power analysis showed that with 3,924 late first orders the test could only detect
a drop of about 30% in a 2% repeat rate; the observed gap was about 21%. Detecting it would need ~15,400
customers per group. So the honest answer is "under-powered": I leave it out of the headline business case
and show it as an upside scenario.

**Q: Your logistic model didn't converge at first. What happened?**
A: Perfect separation: a seller state with 8 orders and no 1-star reviews, so its coefficient ran towards
minus infinity. I pooled levels with fewer than 100 orders (1,000 customers for the 2% repeat outcome) into
"other", and added an assertion on convergence so a silent failure can't produce numbers in the report.

**Q: When would you use matching instead of regression?**
A: Matching is more transparent and doesn't assume a linear, additive model; regression handles many
continuous controls at once. I use one as the main estimate and the other as a check. Here they agreed
(−1.94 vs −1.92); if they had disagreed, that would have told me the model's functional form mattered.

## Day 5 (Fri 4 Dec 2026) — operations dashboard

### What I did
- Wrote `dashboard/marts.sql`: one order-level base table (in-window orders with customer state, seller
  state or "multi-seller", main category via `ROW_NUMBER`, lateness bucket, review and review timing),
  then four small marts — an additive slicer cube, headline KPIs, routes with a running Pareto share
  (`SUM … OVER (ORDER BY late DESC ROWS UNBOUNDED PRECEDING)`) and categories.
- Built `src/dashboard.py`: a four-page, Power BI-style report in one self-contained HTML file (Overview
  with month / customer-state / seller-state slicers, Routes, Sellers, Categories), with plotly.js charts
  drawn in the browser from the marts.
- Added 9 tie-out checks that must pass before the page is written: orders and GMV against the clean
  tables, plus the numbers already published in notebooks 01–03 (6.79% late, 36.82% of 1-stars, 39.4% on
  the top two routes, 78 watchlist sellers).
- Wrote `src/screenshot_dashboard.py` (headless Chromium) for the README images; it fails on any
  JavaScript error and also exercises the slicers (SP → RJ).
- Notebook 05 re-checks one cube slice against a direct SQL query and pulls out what each page shows:
  monthly late rate and monthly review correlate at −0.92, 4 of 408 routes make half of late orders, and
  office furniture scores 3.77★ even when on time.
- Checked the page with the exact plotly.js version the live site loads (2.35.2) and at phone width
  (no horizontal scroll at 390 px).
- Redesigned the first version, which reused last week's dashboard template and looked generic. The new page
  is an editorial-style report built in d3: a brushable timeline, a Brazil tile map and a route matrix you click
  to filter, a quadrant scatter for sellers and a dumbbell chart for categories. Its fonts and palette are its
  own, and d3 and the fonts are inlined, so it is one file with no external requests.
- One fix along the way: the first AOV card divided GMV by *all* orders, including the 739 in-window orders with no items, so it
  would not have matched the R$137.68 in notebook 01. I added an `orders_with_items` count to the cube and a
  tie-out for AOV.

### Key concepts
- **Additive measures.** Counts and sums can be added across any slice; rates, averages and medians
  cannot. A dashboard that pre-computes "late rate per state per month" and then averages those rates
  gives wrong answers when a slicer combines rows (Simpson's-paradox territory). Store numerator and
  denominator, divide last.
- **Grain of a cube.** The cube's grain (month × customer state × seller state × lateness bucket) decides
  what the slicers can do. A median (delivery days) is not additive, so the dashboard shows the *mean*
  from a stored sum, and says so on the card.
- **Tie-outs / reconciliation of a report.** A dashboard is a second implementation of the same numbers;
  checking it against the source tables and the published analysis catches join fan-out, filter
  mismatches and definition drift before a stakeholder does.
- **Pareto with window functions.** A running sum ordered by contribution, divided by the total, gives
  the cumulative share; the count of rows below 50% / 80% is the concentration in one number.
- **Main-category attribution.** An order can hold items from several categories; assigning it to the
  most expensive item's category keeps one row per order, so category totals still add up to total GMV.
- **Separate delivery from product problems.** Comparing review scores on on-time orders only isolates
  issues that have nothing to do with the carrier.

### Interview Q&A

**Q: How do you make sure the numbers on your dashboard are right?**
A: I treat the dashboard as a second implementation of the analysis and reconcile it. Before the HTML is
written, the build script checks the marts against the clean tables (99,092 orders, GMV to the centavo)
and against the numbers already published — the 6.79% late rate, 36.82% of 1-star reviews from late
orders, the 78-seller watchlist. If any check fails, the page is not built. I also compare one slicer
combination with a direct SQL query.

**Q: Your slicers recompute everything in the browser. Why not pre-compute every rate?**
A: Because rates don't add up. If I stored the late rate per state and month, any selection covering
several rows would need a weighted average, and it's easy to get wrong. The cube stores only counts and
sums — orders, deliveries, late orders, review-score sum, number of reviews — and every rate is calculated
after summing. That makes every slicer combination exact. In Power BI the same idea is writing measures as
`DIVIDE(SUM(late), SUM(deliveries))` instead of averaging a rate column.

**Q: What would you put on the first screen for an operations head, and why?**
A: The few numbers they own and can act on: late-delivery rate, review score, and the share of 1-star
reviews coming from late orders (36.8%), with the monthly trend so peaks are obvious (March 2018 hit
18.96% late). Then the slicers let them go straight to their problem lane, SP → RJ, where 14.28% of orders
are late. The diagnosis — routes, sellers, categories — sits on the next pages.

**Q: The Categories page shows office furniture scores low. Is that a delivery problem?**
A: Not mainly. It scores 3.77★ even on orders that arrived on time, the lowest of categories with at least
300 reviews, so the issue is the product or listing (assembly, damage, description). That goes to
category management, not logistics. Splitting by on-time orders is a simple way to separate the two.

**Q: Why build the charts by hand in d3 instead of using a charting library's defaults?**
A: Defaults make every dashboard look the same, and they decide things a reader should not have to work around,
such as dual axes and legends far from the data. Drawing the charts myself let me put labels on the data, add
the interactions this audience needs (brush a period, click a state or a route), and design the page around the
story: promise, where it breaks, who to call, and what is not a delivery problem. The numbers still come from
the same SQL marts and tie-out checks, so the look changed but the logic did not.

**Q: How would you move this into Power BI?**
A: The marts are already exported as CSVs at the right grain. I'd load the cube as the fact table with
month, state and lateness dimensions, write the KPIs as DIVIDE measures over the summed columns, use the
routes and seller tables for the drill-through pages, and keep the tie-out checks in the SQL layer so the
report and the analysis can't drift apart.

## Day 6 (Sat 5 Dec 2026) — what fixing late delivery is worth

### What I did
- Sized on the last 12 complete months (Sep 2017 – Aug 2018) instead of annualising 20 months, so every
  total is a real year: 74,206 delivered orders, 5,762 late (7.76%).
- Wrote `sql/10_impact_base.sql` (order-level base with lane, handoff flag, review and first-order flag via
  `ROW_NUMBER`) and `sql/11_lever_scenarios.sql`, which gives every month × lane × handoff cell a target late
  rate for each lever. Targets come from the marketplace's own data: on-time handoffs on the same lane and
  month (A), the median of 8 comparable São Paulo interstate lanes for SP → RJ (B), each lane's off-peak rate
  in peak months (C). Peak months are found with a window: late rate above `2 * MEDIAN(rate) OVER ()`.
- Combined the levers per cell by multiplying their relative cuts, so an order fixed by two levers is
  counted once (3,392 late orders avoided), and showed a conservative variant (largest single cut, 3,216).
- Turned late orders into 1-star reviews by refitting the Day-4 logit and taking, for each late order,
  P(1-star | late) − P(1-star | same order on time). Total: 1,609 1-star reviews a year; rating 4.134 → 4.221.
- Uncertainty: 300 bootstrap draws. Each draw gives every order a Poisson(1) weight (so the same SQL runs on
  every draw) and redraws the model coefficients. I fixed the peak months from the observed data first: when
  the bootstrap was allowed to re-pick them, November 2017 (12.40% vs an 11.89% line) dropped in and out and
  made the interval bimodal. Its effect is now a separate sensitivity check (52.7% instead of 58.9%).
- Repeat revenue: the Day-4 adjusted effect (−0.35 pp, not significant) × R$135.89 of follow-on GMV per
  returning customer gives about R$1,579 a year. Small enough to say plainly that retention is not the case.
- The data has no margin or carrier prices, so the SP → RJ decision is framed as a break-even: R$1 per
  parcel ≈ R$21 per 1-star review avoided.
- Wrote `reports/recommendations.md` with six ranked actions, owners, effort and evidence.
- Fixed one reproducibility issue: DuckDB sums in parallel, so float totals differed in the last digits between
  runs. The CSV outputs are now written at 6 decimals and a rerun gives identical files.

### Key concepts
- **Counterfactual target rates.** An impact estimate is "actual minus what would have happened". The
  defensible "what would have happened" is a rate the business already achieves in a comparable slice
  (same lane, same month, off-peak), not an industry benchmark.
- **Overlap between levers.** Adding standalone effects double-counts orders that two levers would both fix.
  Multiplying relative reductions within each cell (rate × Π target/rate) assumes independent, proportional
  effects; the largest-single-cut variant is the conservative bound.
- **Poisson bootstrap.** Weighting each row by a Poisson(1) draw approximates resampling with replacement and
  lets a SQL pipeline be bootstrapped by changing `COUNT(*)` to `SUM(w)`.
- **Combining sampling and model uncertainty.** Each draw also samples the regression coefficients from their
  estimated (seller-clustered) covariance, so the interval reflects both.
- **Fixed definitions inside a bootstrap.** A threshold-based definition (peak month) should be fixed before
  resampling; otherwise the interval mixes noise in the rates with flips in the definition. Report the
  definition's effect as a sensitivity.
- **Attributable outcomes.** For each treated unit, predicted outcome with treatment minus predicted
  outcome without it; summing gives the number of events the treatment caused.
- **Break-even instead of invented ROI.** When the value side is unknown, express the cost per unit of
  outcome (R$ per 1-star avoided) and let the business plug in its own value.
- **Ceilings vs estimates.** The revised-date lever compares customers whose parcel beat the survey with
  those still waiting; it is selected (the least late), so it is a ceiling to test, not an effect to bank.

### Interview Q&A

**Q: You had no margin data. How did you put a value on fixing deliveries?**
A: I sized in the units the data supports, in order of certainty: late orders avoided (counted), 1-star
reviews avoided (from the Day-4 model), and GMV and freight touched by those orders. For the one channel that
is real money, repeat purchases, I multiplied the adjusted repeat effect by what a returning customer spends,
and it came to about R$1,579 a year. For the carrier I gave a break-even: each R$1 per parcel on SP → RJ
costs about R$21 per 1-star review avoided. Finance can plug in its own cost per complaint or refund. I would
rather do that than make up a margin.

**Q: Where did the targets come from? Isn't "bring SP → RJ to 8.3%" arbitrary?**
A: Every target is a rate the marketplace already hits: the median of eight São Paulo interstate lanes with
at least 1,000 orders, on-time handoffs on the same lane in the same month, each lane's own off-peak rate.
That makes the target achievable by definition and easy to explain. I still tested the most aggressive one:
if peak months only close half their gap, the combined effect falls from 58.9% to 44.2% of late orders.

**Q: How did you avoid double counting across levers?**
A: The levers overlap. A late SP → RJ order in March from a seller who missed the shipping limit could be
fixed by any of them. So I applied them inside each month × lane × handoff cell and multiplied the relative
cuts, which assumes independent proportional effects: 3,392 avoided against 3,908 if you simply add the
three standalone numbers. The conservative version keeps only the biggest cut per cell: 3,216.

**Q: How did you get confidence intervals on a SQL scenario?**
A: With a Poisson bootstrap. I add a weight column w ~ Poisson(1) to the order table and the SQL uses SUM(w)
instead of COUNT(*), so the same query runs 300 times. Each draw also samples the logit and fixed-effects
coefficients from their clustered covariance. One lesson: I first let the bootstrap re-decide which months
were peaks, and November flipped in and out, which gave a two-humped interval. A definition should be fixed
before resampling, and its effect reported as a sensitivity.

**Q: Your repeat-purchase effect wasn't significant. Why include it at all?**
A: Because "not significant" was under-powered, not zero, and the business will ask about lifetime value.
Using the point estimate and even the upper end of its interval, it is at most a few thousand reais a year.
So I can say with numbers that retention is not the reason to fix deliveries, and the case rests on ratings.

**Q: Which recommendation would you start with and why?**
A: The revised-date message as an A/B test. It costs a template e-mail, it reads out in weeks, and 74.5% of
late orders are reviewed before the parcel arrives, so it targets exactly where the damage happens. Its
ceiling is 675 1-star reviews a year, but that is observational, which is why it gets tested before it is
counted. In parallel I'd start the seller conversation: 69 sellers account for half the missed shipping
limits.
