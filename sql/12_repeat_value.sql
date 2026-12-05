-- What is a returning customer worth in the following 180 days? (notebook 06, repeat-purchase channel)
-- Same population and definitions as 09_first_order_repeat_base.sql: a customer's first non-canceled
-- in-window order, placed at least 180 days before the data ends. Follow-on GMV = item value of the
-- customer's later non-canceled orders placed more than 24 hours (split baskets excluded) and at most
-- 180 days after the first. One row per customer group (repeaters / everyone).
WITH gmv AS (SELECT order_id, SUM(price) AS gmv FROM order_items GROUP BY order_id),
p AS (
    SELECT c.customer_unique_id AS cid, o.order_id, o.order_purchase_timestamp AS ts, o.is_late,
           g.gmv,
           ROW_NUMBER() OVER (PARTITION BY c.customer_unique_id
                              ORDER BY o.order_purchase_timestamp, o.order_id) AS nth
    FROM orders o
    JOIN customers c USING (customer_id)
    LEFT JOIN gmv g  USING (order_id)
    WHERE o.in_window AND o.order_status <> 'canceled'
),
first AS (
    SELECT * FROM p
    WHERE nth = 1 AND ts < TIMESTAMP '2018-09-01' - INTERVAL 180 DAY AND is_late IS NOT NULL
),
follow AS (
    SELECT f.cid,
           COUNT(p.order_id)          AS later_orders,
           COALESCE(SUM(p.gmv), 0)    AS later_gmv
    FROM first f
    LEFT JOIN p ON p.cid = f.cid
               AND p.ts >  f.ts + INTERVAL 1 DAY
               AND p.ts <= f.ts + INTERVAL 180 DAY
    GROUP BY f.cid
)
SELECT 'repeaters'                       AS customers,
       COUNT(*)                          AS n,
       AVG(later_orders)                 AS later_orders_per_customer,
       AVG(later_gmv)                    AS later_gmv_per_customer,
       MEDIAN(later_gmv)                 AS median_later_gmv
FROM follow WHERE later_orders > 0
UNION ALL
SELECT 'all first-time customers', COUNT(*), AVG(later_orders), AVG(later_gmv), MEDIAN(later_gmv)
FROM follow;
