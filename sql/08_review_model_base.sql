-- One row per reviewed, delivered, in-window order: the analysis table for notebook 04 (statistics).
-- Grain: order. Treatment: is_late (delivered after the date promised at checkout).
-- Controls describe the order *before* it ships, so they cannot be caused by the lateness itself:
-- purchase month, customer and seller state, product category, basket value, freight share, items,
-- number of sellers and the promised delivery time. The "main" seller and category are those of the
-- first line item (ARG_MIN on order_item_id), so a multi-item basket still gets exactly one of each.
WITH items AS (
    SELECT i.order_id,
           COUNT(*)                                  AS n_items,
           COUNT(DISTINCT i.seller_id)               AS n_sellers,
           SUM(i.price)                              AS gmv,
           SUM(i.freight_value)                      AS freight,
           ARG_MIN(i.seller_id, i.order_item_id)     AS seller_id,
           ARG_MIN(p.category, i.order_item_id)      AS category,
           ARG_MIN(p.product_photos_qty, i.order_item_id)         AS photos,
           ARG_MIN(p.product_description_length, i.order_item_id) AS desc_len
    FROM order_items i
    JOIN products p USING (product_id)
    GROUP BY i.order_id
)
SELECT o.order_id,
       r.review_score,
       CASE WHEN r.review_score = 1 THEN 1 ELSE 0 END             AS one_star,
       CASE WHEN o.is_late THEN 1 ELSE 0 END                      AS late,
       o.days_late,
       o.promised_days,
       o.delivery_days,
       strftime(o.purchase_month, '%Y-%m')                        AS ym,
       YEAR(o.purchase_month)                                     AS yr,
       c.customer_state                                           AS cust_state,
       s.seller_state,
       CASE WHEN c.customer_state = s.seller_state THEN 1 ELSE 0 END AS same_state,
       it.n_items, it.n_sellers, it.gmv, it.freight, it.seller_id, it.category,
       it.photos, it.desc_len,   -- not used as controls: kept for a negative-control check
       -- Olist e-mails the review survey around the promised date, so for a late order the review can
       -- exist before the parcel does. Compared on calendar dates: review_creation_date has no time.
       CAST(r.review_creation_date AS DATE) < CAST(o.order_delivered_customer_date AS DATE)
                                                                  AS review_before_delivery
FROM orders o
JOIN order_reviews r USING (order_id)
JOIN customers c     USING (customer_id)
JOIN items it        USING (order_id)
JOIN sellers s       USING (seller_id)
WHERE o.in_window
  AND o.order_status = 'delivered'
  AND o.is_late IS NOT NULL;
