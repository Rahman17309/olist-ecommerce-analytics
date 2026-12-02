-- Where do late orders come from? Seller state -> customer state routes, single-seller orders only
-- (98.6% of orders; a multi-seller order has no single route). Routes with >= 300 delivered orders.
WITH single AS (
    SELECT order_id, ANY_VALUE(seller_id) AS seller_id
    FROM order_items GROUP BY order_id HAVING COUNT(DISTINCT seller_id) = 1
),
d AS (
    SELECT s.seller_state || ' → ' || c.customer_state AS route, o.is_late,
           date_diff('second', o.order_delivered_carrier_date, o.order_delivered_customer_date) / 86400.0
                                                        AS transit_days, o.promised_days
    FROM orders o
    JOIN single  USING (order_id)
    JOIN sellers s USING (seller_id)
    JOIN customers c USING (customer_id)
    WHERE o.in_window AND o.is_late IS NOT NULL
),
r AS (
    SELECT route, COUNT(*) AS delivered,
           SUM(CASE WHEN is_late THEN 1 ELSE 0 END) AS late_orders,
           MEDIAN(transit_days)  AS median_transit_days,
           MEDIAN(promised_days) AS median_promised_days
    FROM d GROUP BY route
),
ranked AS (
    SELECT route, delivered, late_orders,
           ROUND(100.0 * late_orders / delivered, 2)                         AS late_pct,
           ROUND(median_transit_days, 1)                                    AS median_transit_days,
           ROUND(median_promised_days, 1)                                   AS median_promised_days,
           -- shares over ALL routes, computed before the >= 300 filter below
           ROUND(100.0 * delivered / SUM(delivered) OVER (), 2)              AS share_of_orders_pct,
           ROUND(100.0 * late_orders / SUM(late_orders) OVER (), 2)          AS share_of_late_pct,
           ROUND(100.0 * SUM(late_orders) OVER (ORDER BY late_orders DESC, route
                                               ROWS UNBOUNDED PRECEDING)
                 / SUM(late_orders) OVER (), 1)                               AS cum_share_of_late_pct,
           DENSE_RANK() OVER (ORDER BY late_orders DESC)                     AS rank_by_late_orders,
           COUNT(*) OVER ()                                                  AS routes_total
    FROM r
)
SELECT * FROM ranked WHERE delivered >= 300 ORDER BY late_orders DESC;
