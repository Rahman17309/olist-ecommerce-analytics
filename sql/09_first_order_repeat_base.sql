-- One row per customer (customer_unique_id) whose first order was delivered and placed at least 180 days
-- before the data ends, so everyone has the same follow-up window (same definitions as 06_*.sql).
-- Outcome: another non-canceled order more than 24 hours after the first (split baskets excluded) and
-- within 180 days. Adds pre-delivery controls for the first order so the gap can be adjusted.
WITH items AS (
    SELECT i.order_id, SUM(i.price) AS gmv, ARG_MIN(p.category, i.order_item_id) AS category
    FROM order_items i JOIN products p USING (product_id)
    GROUP BY i.order_id
),
p AS (
    SELECT c.customer_unique_id AS cid, c.customer_state AS cust_state, o.order_id,
           o.order_purchase_timestamp AS ts, o.is_late, o.promised_days,
           strftime(o.purchase_month, '%Y-%m') AS ym, r.review_score,
           ROW_NUMBER() OVER (PARTITION BY c.customer_unique_id
                              ORDER BY o.order_purchase_timestamp, o.order_id) AS nth
    FROM orders o
    JOIN customers c USING (customer_id)
    LEFT JOIN order_reviews r USING (order_id)
    WHERE o.in_window AND o.order_status <> 'canceled'
),
first AS (SELECT * FROM p WHERE nth = 1),
next_visit AS (
    SELECT f.cid, MIN(p.ts) AS next_ts
    FROM first f JOIN p ON p.cid = f.cid AND p.ts > f.ts + INTERVAL 1 DAY
    GROUP BY f.cid
)
SELECT f.cid, f.cust_state, f.ym, f.promised_days, it.gmv, it.category, f.review_score,
       CASE WHEN f.is_late THEN 1 ELSE 0 END                                         AS late,
       CASE WHEN COALESCE(n.next_ts <= f.ts + INTERVAL 180 DAY, FALSE) THEN 1 ELSE 0 END AS repeat_180d
FROM first f
JOIN items it USING (order_id)
LEFT JOIN next_visit n USING (cid)
WHERE f.ts < TIMESTAMP '2018-09-01' - INTERVAL 180 DAY
  AND f.is_late IS NOT NULL;
