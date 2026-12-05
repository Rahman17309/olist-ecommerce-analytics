-- Impact sizing base (notebook 06): one row per delivered order in the last 12 complete months
-- (Sep 2017 - Aug 2018), so totals are a real year, not an annualised guess.
-- Grain: order. A multi-seller basket is assigned to the seller of its first line item (ARG_MIN), the
-- same rule as sql/08, so every order sits on exactly one seller-state -> customer-state lane.
-- missed_ship_limit: the order reached the carrier after the latest shipping_limit_date of its items.
-- The 166 orders whose carrier date was nulled on Day 1 (before purchase) count as "not missed".
-- is_first_order: the customer's (customer_unique_id) first non-canceled in-window order, needed for
-- the repeat-purchase channel.
WITH it AS (
    SELECT order_id,
           SUM(price)                              AS gmv,
           SUM(freight_value)                      AS freight,
           MAX(shipping_limit_date)                AS ship_limit,
           ARG_MIN(seller_id, order_item_id)       AS seller_id
    FROM order_items
    GROUP BY order_id
),
nth AS (
    SELECT o.order_id,
           ROW_NUMBER() OVER (PARTITION BY c.customer_unique_id
                              ORDER BY o.order_purchase_timestamp, o.order_id) AS nth_order
    FROM orders o JOIN customers c USING (customer_id)
    WHERE o.in_window AND o.order_status <> 'canceled'
)
SELECT o.order_id,
       strftime(o.purchase_month, '%Y-%m')                               AS ym,
       it.seller_id,
       s.seller_state,
       c.customer_state                                                  AS cust_state,
       s.seller_state || '->' || c.customer_state                       AS lane,
       CASE WHEN o.is_late THEN 1 ELSE 0 END                             AS late,
       o.days_late,
       it.gmv,
       it.freight,
       COALESCE(o.order_delivered_carrier_date > it.ship_limit, FALSE)   AS missed_ship_limit,
       nth.nth_order = 1                                                 AS is_first_order,
       r.review_score IS NOT NULL                                        AS reviewed,
       CASE WHEN r.review_score = 1 THEN 1 ELSE 0 END                    AS one_star,
       r.review_score,
       CAST(r.review_creation_date AS DATE) < CAST(o.order_delivered_customer_date AS DATE)
                                                                         AS review_before_delivery
FROM orders o
JOIN it              USING (order_id)
JOIN customers c     USING (customer_id)
JOIN sellers s       USING (seller_id)
JOIN nth             USING (order_id)
LEFT JOIN order_reviews r USING (order_id)
WHERE o.in_window
  AND o.order_status = 'delivered'
  AND o.is_late IS NOT NULL
  AND o.purchase_month >= TIMESTAMP '2017-09-01';
