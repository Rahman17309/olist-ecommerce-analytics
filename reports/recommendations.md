# Late deliveries: what fixing them is worth, and what to do first

**To:** Head of Marketplace Operations · **From:** Data Analytics · **Period sized:** September 2017 – August 2018 (the last 12 complete months) · **Basis:** [`notebooks/06_impact.ipynb`](../notebooks/06_impact.ipynb), [`sql/10–12`](../sql), [`src/impact.py`](../src/impact.py)

## In one paragraph

In the last 12 months **5,762 of 74,206 delivered orders (7.76%) arrived after the date promised at checkout**. They carried R$855,457 of GMV, and customers paid R$145,653 in freight for them. Lateness is the main cause of 1-star reviews (Day 4: −1.94 stars per late order after controls and seller fixed effects). Three operational levers, each set to a reliability this marketplace **already achieves elsewhere in its own data**, would together remove **3,392 late orders a year (58.9%, 95% interval 57.6–60.6%)** and **1,609 1-star reviews (1,530–1,690)**. The late rate would fall from 7.76% to 3.19%, the 1-star share from 10.38% to 8.19% and the average rating from 4.134 to 4.221. A fourth lever, a "revised date" message before the review survey, costs almost nothing and should be tested first. **What the money is not:** repeat purchases. With a ~2% return rate, the late deliveries avoided would keep only about R$1,579 of repeat GMV a year (at most R$3,883). The case for acting rests on the rating every future buyer sees, not on retention revenue.

![Late orders and 1-star reviews avoided by each lever](../images/06_levers.png)

## What each lever is worth (12 months, 95% bootstrap intervals)

| Lever | Target (taken from Olist's own data) | Late orders avoided | 1-star reviews avoided | GMV on time instead of late |
|---|---|---:|---:|---:|
| **A · Sellers hand over on time** | orders that missed the shipping limit get the late rate of on-time handoffs on the same lane in the same month | 1,182 (1,124–1,278) | 522 (492–563) | R$203,178 |
| **B · SP → RJ carrier** | the lane's 17.59% scaled to the median of the 8 other São Paulo interstate lanes with ≥ 1,000 orders (8.30%) | 574 (480–646) | 294 (244–331) | R$75,003 |
| **C · Peak capacity** (ceiling) | in Nov 2017, Feb 2018 and Mar 2018 (late rate > 2× the median month) each lane runs at its off-peak rate | 2,152 (2,070–2,291) | 1,056 (999–1,130) | R$300,935 |
| **A + B + C** | cuts multiplied per cell, so no order is counted twice | **3,392 (3,270–3,540)** | **1,609 (1,530–1,690)** | **R$503,692** |
| A + B + C, conservative | only the largest single cut per cell | 3,216 (3,110–3,357) | 1,519 (1,449–1,602) | R$478,070 |

How to read it:
- **Late orders avoided** are counted in SQL per month × lane × handoff cell. The targets are the assumptions; every one is a rate some part of the marketplace already hits.
- **1-star reviews avoided** use the Day-4 logit: for each late order, the probability of a 1-star review as it was minus the same order delivered on time. The interval combines order resampling and the model's own uncertainty.
- **GMV on time instead of late** is not new revenue. It is how much of the business the late experience touches.
- **Lever C is a ceiling.** It assumes peak volume can be carried as reliably as a normal month. Two checks: if November 2017 (12.40%, just over the 11.89% peak line) is not treated as a peak, A + B + C still removes 52.7% of late orders; if only half of the peak gap is closed, 44.2%.

![Monthly late rate, actual vs with the three levers](../images/06_monthly_scenario.png)

With all three levers no month would have run above 4.65% late (May 2018); March 2018 was 18.96%.

## Recommendations, in order

Ranked by how soon each can start and how certain its effect is, then by size. Effort is a judgement, not a measured figure.

| # | Recommendation | Owner | Sized effect (12 months) | Effort | Evidence |
|---|---|---|---|---|---|
| 1 | **A/B test a "revised date" message.** When an order is going to miss its date, tell the customer the new date before the review survey goes out. 74.5% of late orders are reviewed before the parcel arrives, and those reviews are mostly 1-star. | CX / CRM | up to **675** 1-star reviews a year (ceiling; 169 at a quarter of it). Count it only after the test reads out | Low (template e-mail) | NB06 §6, NB04 §7 |
| 2 | **Enforce the shipping limit, starting with 69 sellers.** 6,689 orders reached the carrier after the seller's shipping limit; 69 of 1,110 sellers account for half of them. Weekly late-handoff report, then warnings and listing penalties. | Seller operations | **1,182** late orders, **522** 1-star reviews | Low–medium | NB06 §2–3, `sql/11` lever A |
| 3 | **Plan peak months.** First the cheap option: add days to the checkout promise in November and February–March. With +3 days, 769 of the 3,158 peak late orders (24.4%) would have been on time, carrying 376 lateness-attributable 1-star reviews; test the effect on conversion before rolling it out. Then book carrier capacity ahead of the peaks. | Logistics + Marketplace | promise: **769** late orders at +3 days; capacity: up to **2,152** late orders, **1,056** 1-star reviews | Promise: low · capacity: high | NB06 §5 |
| 4 | **Re-tender SP → RJ.** The lane carried 6,179 orders in the year and ran 17.59% late against 8.30% for comparable SP lanes. Ask carriers to quote against that benchmark. Every R$1 of premium per parcel costs R$6,179 a year, about **R$21 per 1-star review avoided** (R$1 is 4.2% of the lane's average freight of R$24.07). | Logistics procurement | **574** late orders, **294** 1-star reviews | Medium | NB06 §7c |
| 5 | **Don't fund delivery fixes from a retention budget.** The adjusted effect of a late first order on 180-day repeat purchase is −0.35 pp (95% CI −0.87 to +0.16, p = 0.18), and a returning customer spends R$135.89 in those 180 days. All three levers together would keep about R$1,579 of repeat GMV a year. | Finance / Growth | R$1,579 (≤ R$3,883) | – | NB06 §7b, NB04 §8 |
| 6 | **Keep product problems separate from delivery problems.** Office furniture scores 3.77★ even when delivered on time (Day 5), so faster carriers will not fix it. Review listings and packaging with those sellers. The 78-seller watchlist from Day 3 is the call list. | Category management | not sized here | Low | NB05, NB03 |

![SP → RJ: cost per 1-star review avoided by carrier premium](../images/06_lane_premium.png)

## Assumptions and limits

- **No margin data.** The public dataset has no commission, carrier rates or support costs, so the report sizes the levers in orders, reviews and GMV and treats the carrier choice as a break-even. Finance can multiply the 1-star and late-order counts by internal costs (support contacts, refunds, vouchers) to get a P&L figure.
- **Observational targets.** Lever A compares late handoffs with on-time handoffs on the same lane in the same month. A seller that misses deadlines may differ in other ways too, so lever A is an upper estimate of what enforcement alone delivers.
- **Avoided late orders are treated as a random slice of each cell's late orders** (same GMV, freight, review and first-order mix).
- **Lever D's ceiling is observational.** Customers whose parcel beat the survey were the least late, and beyond a week late there is almost no after-delivery comparison, so those reviews are counted as zero. Measure it with an A/B test.
- **Ranges** come from 300 bootstrap draws over orders and model coefficients. They measure sampling noise, not the chance that next year's volumes or carriers change.
- **Data:** Olist public dataset (CC BY-NC-SA 4.0), 2017–2018. The method transfers to current data; the reais figures do not.
