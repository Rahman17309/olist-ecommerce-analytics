-- Which leg of the delivery makes an order late?
-- Grain: one row per delivery leg. Population: in-window delivered orders with all three timestamps
-- and no negative leg (data quirks are counted in 01b, not silently dropped).
-- Legs: approval (purchase -> payment approved), seller handoff (approved -> handed to carrier),
-- carrier transit (carrier -> customer). The three legs add up to the total delivery time, so the
-- difference in MEANS between late and on-time orders decomposes exactly into the legs.
WITH legs AS (
    SELECT order_id, is_late,
           date_diff('second', order_purchase_timestamp, order_approved_at) / 86400.0           AS approval,
           date_diff('second', order_approved_at, order_delivered_carrier_date) / 86400.0       AS seller_handoff,
           date_diff('second', order_delivered_carrier_date, order_delivered_customer_date) / 86400.0
                                                                                             AS carrier_transit
    FROM orders
    WHERE in_window AND is_late IS NOT NULL
      AND order_approved_at IS NOT NULL AND order_delivered_carrier_date IS NOT NULL
),
clean_legs AS (
    SELECT * FROM legs WHERE approval >= 0 AND seller_handoff >= 0 AND carrier_transit >= 0
),
long AS (
    UNPIVOT clean_legs ON approval, seller_handoff, carrier_transit INTO NAME leg VALUE days
),
by_outcome AS (
    SELECT leg,
           AVG(days) FILTER (WHERE NOT is_late)    AS on_time_mean,
           AVG(days) FILTER (WHERE is_late)        AS late_mean,
           MEDIAN(days) FILTER (WHERE NOT is_late) AS on_time_median,
           MEDIAN(days) FILTER (WHERE is_late)     AS late_median
    FROM long GROUP BY leg
)
SELECT leg,
       ROUND(on_time_mean, 2)                AS on_time_mean_days,
       ROUND(late_mean, 2)                   AS late_mean_days,
       ROUND(on_time_median, 2)              AS on_time_median_days,
       ROUND(late_median, 2)                 AS late_median_days,
       ROUND(late_mean - on_time_mean, 2)    AS excess_days,
       ROUND(100.0 * (late_mean - on_time_mean) / SUM(late_mean - on_time_mean) OVER (), 1)
                                             AS share_of_excess_pct,
       (SELECT COUNT(*) FROM clean_legs)     AS orders_used,
       (SELECT COUNT(*) FROM legs) - (SELECT COUNT(*) FROM clean_legs) AS orders_with_negative_leg
FROM by_outcome
ORDER BY CASE leg WHEN 'approval' THEN 1 WHEN 'seller_handoff' THEN 2 ELSE 3 END;
