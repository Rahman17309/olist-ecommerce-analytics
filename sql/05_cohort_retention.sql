-- Monthly acquisition cohorts: share of each cohort that placed another order in month k after the first.
-- People = customer_unique_id; canceled orders excluded. An order within 24 hours of the first purchase
-- is treated as the same shopping session (split basket), not a return visit.
WITH p AS (
    SELECT c.customer_unique_id AS cid, o.order_purchase_timestamp AS ts
    FROM orders o JOIN customers c USING (customer_id)
    WHERE o.in_window AND o.order_status <> 'canceled'
),
first AS (
    SELECT cid, MIN(ts) AS first_ts, DATE_TRUNC('month', MIN(ts)) AS cohort FROM p GROUP BY cid
),
returns AS (
    SELECT DISTINCT f.cid, f.cohort,
           DATE_DIFF('month', f.cohort, DATE_TRUNC('month', p.ts)) AS months_since
    FROM first f JOIN p ON p.cid = f.cid AND p.ts > f.first_ts + INTERVAL 1 DAY
),
size AS (SELECT cohort, COUNT(*) AS cohort_size FROM first GROUP BY cohort)
SELECT s.cohort, s.cohort_size, r.months_since,
       COUNT(r.cid)                                    AS returning_customers,
       ROUND(100.0 * COUNT(r.cid) / s.cohort_size, 3)  AS return_pct
FROM size s JOIN returns r USING (cohort)
WHERE r.months_since BETWEEN 1 AND 12
GROUP BY s.cohort, s.cohort_size, r.months_since
ORDER BY s.cohort, r.months_since;
