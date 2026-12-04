-- Dashboard marts: small, pre-aggregated tables the operations dashboard reads.
-- Runs on the clean Parquet views (orders, order_items, order_reviews, products, customers, sellers).
-- Every figure on the dashboard comes from one of these tables, and src/dashboard.py checks that each
-- mart ties back to the clean tables (and to the numbers already published in notebooks 01-04)
-- before it writes any HTML.

-- 0 · One row per in-window order: the grain every other mart is built from.
CREATE OR REPLACE TABLE dash_order_base AS
WITH items AS (
    SELECT order_id,
           SUM(price)                     AS gmv,
           SUM(freight_value)             AS freight,
           COUNT(*)                       AS n_items,
           COUNT(DISTINCT seller_id)      AS n_sellers,
           ANY_VALUE(seller_id)           AS any_seller
    FROM order_items GROUP BY order_id
),
-- main category = category of the order's most expensive line (ties broken by item number)
main_cat AS (
    SELECT order_id, category FROM (
        SELECT i.order_id, p.category,
               ROW_NUMBER() OVER (PARTITION BY i.order_id ORDER BY i.price DESC, i.order_item_id) AS rn
        FROM order_items i JOIN products p USING (product_id)
    ) WHERE rn = 1
)
SELECT o.order_id,
       o.purchase_month,
       c.customer_state,
       CASE WHEN it.n_sellers = 1 THEN s.seller_state
            WHEN it.n_sellers > 1 THEN 'multi-seller'
            ELSE 'no items' END                                       AS seller_state,
       CASE WHEN it.n_sellers = 1 THEN it.any_seller END              AS seller_id,
       COALESCE(mc.category, 'no items')                              AS category,
       COALESCE(it.gmv, 0)                                            AS gmv,
       COALESCE(it.freight, 0)                                        AS freight,
       o.order_status = 'delivered'                                   AS is_delivered,
       o.is_late,                                                     -- NULL when there is no delivery date
       o.days_late,
       o.delivery_days,
       CASE WHEN o.is_late IS NULL   THEN 'no delivery date'
            WHEN o.days_late <= 0    THEN 'on time'
            WHEN o.days_late <= 3    THEN '1–3 d late'
            WHEN o.days_late <= 7    THEN '4–7 d late'
            WHEN o.days_late <= 14   THEN '8–14 d late'
            ELSE                          '15+ d late' END            AS lateness,
       r.review_score,
       CAST(r.review_creation_date AS DATE) < CAST(o.order_delivered_customer_date AS DATE)
                                                                      AS review_before_delivery
FROM orders o
JOIN customers c        USING (customer_id)
LEFT JOIN items it      USING (order_id)
LEFT JOIN sellers s     ON s.seller_id = it.any_seller
LEFT JOIN main_cat mc   USING (order_id)
LEFT JOIN order_reviews r USING (order_id)
WHERE o.in_window;

-- 1 · The slicer cube: month × customer state × seller state × lateness bucket, additive measures only,
--     so the browser can re-aggregate any slicer combination by summing (no averages of averages).
CREATE OR REPLACE TABLE dash_cube AS
SELECT purchase_month, customer_state, seller_state, lateness,
       COUNT(*)                                                         AS orders,
       COUNT(*) FILTER (WHERE gmv > 0)                                  AS orders_with_items,
       SUM(gmv)                                                         AS gmv,
       SUM(freight)                                                     AS freight,
       COUNT(*) FILTER (WHERE is_late IS NOT NULL)                      AS deliveries,     -- has a delivery date
       COUNT(*) FILTER (WHERE is_late)                                  AS late,
       SUM(delivery_days) FILTER (WHERE is_late IS NOT NULL)            AS delivery_days_sum,
       COUNT(review_score) FILTER (WHERE is_late IS NOT NULL)           AS reviews,        -- reviewed deliveries
       SUM(review_score)   FILTER (WHERE is_late IS NOT NULL)           AS review_sum,
       COUNT(*) FILTER (WHERE is_late IS NOT NULL AND review_score = 1) AS one_star,
       COUNT(*) FILTER (WHERE is_late AND review_before_delivery)       AS late_reviewed_before
FROM dash_order_base
GROUP BY ALL;

-- 2 · Headline KPIs over the whole window (the cube must reproduce these).
CREATE OR REPLACE TABLE dash_kpis AS
SELECT COUNT(*)                                                                  AS orders,
       SUM(gmv)                                                                  AS gmv,
       SUM(gmv) / COUNT(*) FILTER (WHERE gmv > 0)                                AS aov,
       AVG(CASE WHEN is_delivered THEN 1.0 ELSE 0 END)                           AS delivered_rate,
       AVG(CASE WHEN is_late THEN 1.0 ELSE 0 END) FILTER (WHERE is_late IS NOT NULL) AS late_rate,
       MEDIAN(delivery_days) FILTER (WHERE is_late IS NOT NULL)                  AS median_delivery_days,
       AVG(review_score) FILTER (WHERE is_late IS NOT NULL)                      AS avg_review,
       AVG(CASE WHEN review_score = 1 THEN 1.0 ELSE 0 END)
           FILTER (WHERE is_late IS NOT NULL AND review_score IS NOT NULL)       AS one_star_rate,
       AVG(CASE WHEN is_late THEN 1.0 ELSE 0 END)
           FILTER (WHERE review_score = 1 AND is_late IS NOT NULL)               AS late_share_of_one_star,
       AVG(CASE WHEN review_before_delivery THEN 1.0 ELSE 0 END)
           FILTER (WHERE is_late AND review_score IS NOT NULL)                   AS late_reviewed_before_rate
FROM dash_order_base;

-- 3 · Routes: seller state → customer state for single-seller deliveries, with each route's share of
--     all late orders and a running cumulative share (largest contributors first).
CREATE OR REPLACE TABLE dash_routes AS
WITH r AS (
    SELECT seller_state, customer_state,
           COUNT(*)                                   AS deliveries,
           COUNT(*) FILTER (WHERE is_late)            AS late,
           MEDIAN(delivery_days)                      AS median_delivery_days
    FROM dash_order_base
    WHERE is_late IS NOT NULL AND seller_id IS NOT NULL
    GROUP BY ALL
)
SELECT *, late / deliveries::DOUBLE                                   AS late_rate,
       late / SUM(late) OVER ()::DOUBLE                               AS share_of_late,
       SUM(late) OVER (ORDER BY late DESC, deliveries DESC
                       ROWS UNBOUNDED PRECEDING) / SUM(late) OVER ()::DOUBLE AS cum_share_of_late,
       RANK() OVER (ORDER BY late DESC)                               AS late_rank
FROM r
ORDER BY late DESC;

-- 4 · Category view: GMV, lateness and reviews by main category, with a GMV Pareto.
CREATE OR REPLACE TABLE dash_categories AS
WITH c AS (
    SELECT category,
           COUNT(*)                                                       AS orders,
           SUM(gmv)                                                       AS gmv,
           COUNT(*) FILTER (WHERE is_late IS NOT NULL)                    AS deliveries,
           COUNT(*) FILTER (WHERE is_late)                                AS late,
           COUNT(review_score) FILTER (WHERE is_late IS NOT NULL)         AS reviews,
           AVG(review_score) FILTER (WHERE is_late IS NOT NULL)           AS avg_review,
           AVG(review_score) FILTER (WHERE is_late = FALSE)               AS avg_review_on_time,
           AVG(review_score) FILTER (WHERE is_late)                       AS avg_review_late,
           COUNT(review_score) FILTER (WHERE is_late)                     AS reviews_late,
           COUNT(*) FILTER (WHERE is_late IS NOT NULL AND review_score = 1) AS one_star
    FROM dash_order_base WHERE category <> 'no items'
    GROUP BY category
)
SELECT *, late / NULLIF(deliveries, 0)::DOUBLE                         AS late_rate,
       gmv / SUM(gmv) OVER ()                                           AS gmv_share,
       SUM(gmv) OVER (ORDER BY gmv DESC ROWS UNBOUNDED PRECEDING) / SUM(gmv) OVER () AS cum_gmv_share,
       ROW_NUMBER() OVER (ORDER BY gmv DESC)                            AS gmv_rank
FROM c
ORDER BY gmv DESC;
