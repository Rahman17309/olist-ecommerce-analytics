-- Does a seller missing its shipping deadline predict a late delivery?
-- Each order item carries the seller's shipping_limit_date; the order-level deadline is the latest one.
WITH deadline AS (
    SELECT order_id, MAX(shipping_limit_date) AS ship_limit FROM order_items GROUP BY order_id
),
d AS (
    SELECT o.order_id, o.is_late,
           o.order_delivered_carrier_date > dl.ship_limit AS missed_ship_limit
    FROM orders o JOIN deadline dl USING (order_id)
    WHERE o.in_window AND o.is_late IS NOT NULL AND o.order_delivered_carrier_date IS NOT NULL
)
SELECT CASE WHEN missed_ship_limit THEN 'seller missed shipping limit' ELSE 'seller shipped on time' END
                                                                  AS seller_handoff,
       COUNT(*)                                                    AS delivered,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2)          AS share_of_orders_pct,
       SUM(CASE WHEN is_late THEN 1 ELSE 0 END)                    AS late_orders,
       ROUND(100.0 * AVG(CASE WHEN is_late THEN 1 ELSE 0 END), 2)  AS late_pct,
       ROUND(100.0 * SUM(CASE WHEN is_late THEN 1 ELSE 0 END)
             / SUM(SUM(CASE WHEN is_late THEN 1 ELSE 0 END)) OVER (), 2) AS share_of_late_orders_pct
FROM d GROUP BY 1 ORDER BY 1;
