-- Lever scenarios (notebook 06). Reads `impact_w`: the rows of 10_impact_base.sql plus a weight column
-- `w` (1 for the point estimate; Poisson(1) draws for the bootstrap, so the same SQL gives the intervals).
-- Grain of the output: cell = purchase month x lane (seller state -> customer state) x missed_ship_limit.
-- For each cell: orders, late orders, and the late rate each lever would bring it down to (target).
--
--   Lever A, seller handoff: orders that missed the shipping limit get the late rate of orders on the
--            SAME lane in the SAME month that were handed over on time (fallbacks: the lane's on-time-
--            handoff rate over the year if the cell has < 30 such orders, then the month's).
--   Lever B, SP->RJ carrier: the lane's rate is scaled down to the median late rate of the other São
--            Paulo interstate lanes with >= 1,000 orders a year, keeping its monthly shape.
--   Lever C, peak capacity: in peak months (marketplace late rate > 2x the median month) every cell
--            gets its lane x handoff late rate from the off-peak months (fallback when < 100 orders:
--            the off-peak rate of all lanes with the same handoff flag).
--   All three: the relative cuts are multiplied (independent, proportional effects). A conservative
--            variant keeps only the largest single cut in each cell, so the overlap is shown as a range.
-- A target can only lower a rate: LEAST(rate, target).
WITH cells AS (
    SELECT ym, lane, seller_state, cust_state, missed_ship_limit AS missed,
           COUNT(*)                                 AS n_obs,      -- unweighted
           SUM(late)                                AS late_obs,   -- unweighted
           SUM(w)                                   AS n,
           SUM(w * late)                            AS late,
           SUM(w * late * CAST(reviewed AS INT))    AS late_reviewed,
           SUM(w * late * gmv)                      AS late_gmv,
           SUM(w * late * freight)                  AS late_freight,
           SUM(w * late * CAST(is_first_order AS INT)) AS late_first
    FROM impact_w
    GROUP BY ALL
    HAVING SUM(w) > 0          -- a bootstrap draw can leave a tiny cell empty
),
-- Peak months are fixed by the observed (unweighted) data, so the bootstrap measures noise in the rates,
-- not in which months count as peak (Nov 2017 sits close to the 2x line; notebook 06 tests without it).
months AS (
    SELECT ym, SUM(late_obs) / SUM(n_obs) AS month_rate
    FROM cells GROUP BY ym
),
peak AS (
    SELECT ym, month_rate,
           month_rate > 2 * MEDIAN(month_rate) OVER () AS is_peak
    FROM months
),
-- Lever A: same month x lane, on-time handoff only
handoff_cell AS (
    SELECT ym, lane,
           SUM(n) FILTER (WHERE NOT missed)                         AS n_ok,
           SUM(late) FILTER (WHERE NOT missed) / SUM(n) FILTER (WHERE NOT missed) AS rate_ok
    FROM cells GROUP BY ym, lane
),
handoff_lane AS (
    SELECT lane,
           SUM(n) FILTER (WHERE NOT missed)                         AS n_ok_lane,
           SUM(late) FILTER (WHERE NOT missed) / SUM(n) FILTER (WHERE NOT missed) AS rate_ok_lane
    FROM cells GROUP BY lane
),
handoff_month AS (
    SELECT ym, SUM(late) FILTER (WHERE NOT missed) / SUM(n) FILTER (WHERE NOT missed) AS rate_ok_month
    FROM cells GROUP BY ym
),
-- Lever B: SP -> RJ against the median SP interstate lane
lanes_year AS (
    SELECT lane, seller_state, cust_state, SUM(n) AS n_year, SUM(late) / SUM(n) AS rate_year
    FROM cells GROUP BY lane, seller_state, cust_state
),
lane_bench AS (
    SELECT MEDIAN(rate_year) FILTER (WHERE seller_state = 'SP' AND cust_state NOT IN ('SP', 'RJ')
                                       AND n_year >= 1000)                     AS bench_rate,
           COUNT(*)          FILTER (WHERE seller_state = 'SP' AND cust_state NOT IN ('SP', 'RJ')
                                       AND n_year >= 1000)                     AS bench_lanes,
           MAX(rate_year)    FILTER (WHERE lane = 'SP->RJ')                    AS sprj_rate
    FROM lanes_year
),
-- Lever C: off-peak rate by lane x handoff flag
offpeak AS (
    SELECT c.lane, c.missed, SUM(c.n) AS n_off, SUM(c.late) / SUM(c.n) AS rate_off
    FROM cells c JOIN peak p USING (ym)
    WHERE NOT p.is_peak
    GROUP BY c.lane, c.missed
),
offpeak_all AS (
    SELECT c.missed, SUM(c.late) / SUM(c.n) AS rate_off_all
    FROM cells c JOIN peak p USING (ym)
    WHERE NOT p.is_peak
    GROUP BY c.missed
),
targets AS (
    SELECT c.*,
           p.is_peak,
           c.late / c.n AS rate,
           -- A
           CASE WHEN c.missed THEN LEAST(c.late / c.n,
                    CASE WHEN hc.n_ok >= 30 THEN hc.rate_ok
                         WHEN hl.n_ok_lane >= 30 THEN hl.rate_ok_lane
                         ELSE hm.rate_ok_month END)
                ELSE c.late / c.n END                                         AS t_seller,
           -- B
           CASE WHEN c.lane = 'SP->RJ' THEN LEAST(c.late / c.n, c.late / c.n * lb.bench_rate / lb.sprj_rate)
                ELSE c.late / c.n END                                         AS t_lane,
           -- C
           CASE WHEN p.is_peak THEN LEAST(c.late / c.n,
                    CASE WHEN op.n_off >= 100 THEN op.rate_off ELSE opa.rate_off_all END)
                ELSE c.late / c.n END                                         AS t_peak,
           lb.bench_rate, lb.bench_lanes, lb.sprj_rate
    FROM cells c
    JOIN peak p            USING (ym)
    JOIN handoff_cell hc   USING (ym, lane)
    JOIN handoff_lane hl   USING (lane)
    JOIN handoff_month hm  USING (ym)
    CROSS JOIN lane_bench lb
    LEFT JOIN offpeak op   ON op.lane = c.lane AND op.missed = c.missed
    JOIN offpeak_all opa   ON opa.missed = c.missed
)
SELECT *,
       -- relative cuts multiplied: rate * (tA/rate) * (tB/rate) * (tC/rate)
       CASE WHEN rate = 0 THEN 0
            ELSE rate * (t_seller / rate) * (t_lane / rate) * (t_peak / rate) END AS t_all,
       LEAST(t_seller, t_lane, t_peak)                                             AS t_all_conservative
FROM targets
ORDER BY ym, lane, missed;
