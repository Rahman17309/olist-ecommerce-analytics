-- How many "repeat customers" only placed several orders in one sitting?
-- Day 2 counted 3.06% repeat customers (>= 2 non-canceled orders). Split them by the gap between first
-- and last order.
WITH p AS (
    SELECT c.customer_unique_id AS cid, o.order_purchase_timestamp AS ts
    FROM orders o JOIN customers c USING (customer_id)
    WHERE o.in_window AND o.order_status <> 'canceled'
),
multi AS (
    SELECT cid, COUNT(*) AS n_orders,
           DATE_DIFF('second', MIN(ts), MAX(ts)) / 3600.0 AS span_hours
    FROM p GROUP BY cid HAVING COUNT(*) >= 2
)
SELECT CASE WHEN span_hours <= 1  THEN '1 · all orders within 1 hour'
            WHEN span_hours <= 24 THEN '2 · within 24 hours'
            ELSE                       '3 · came back after > 24 hours' END AS pattern,
       COUNT(*) AS customers,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS share_of_multi_order_pct,
       (SELECT COUNT(DISTINCT cid) FROM p) AS all_customers,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(DISTINCT cid) FROM p), 2) AS pct_of_all_customers
FROM multi GROUP BY 1 ORDER BY 1;
