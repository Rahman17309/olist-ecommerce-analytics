-- Seller scorecard: delivery reliability and customer satisfaction for every seller with >= 50
-- delivered, single-seller orders in the window (reviews are per order, so multi-seller orders cannot
-- be attributed to one seller and are left out).
-- Two small-sample guards:
--   * late rate: Wilson 95% lower bound. A seller is flagged only if even the optimistic end of its
--     interval is worse than the marketplace average — not because of a few unlucky orders.
--   * review score: Bayesian average, shrunk toward the marketplace mean with a prior weight of 50 reviews.
WITH single AS (
    SELECT order_id, ANY_VALUE(seller_id) AS seller_id, SUM(price) AS gmv,
           MAX(shipping_limit_date) AS ship_limit
    FROM order_items GROUP BY order_id HAVING COUNT(DISTINCT seller_id) = 1
),
d AS (
    SELECT s.seller_id, s.gmv,
           CASE WHEN o.is_late THEN 1 ELSE 0 END AS late,
           CASE WHEN o.order_delivered_carrier_date > s.ship_limit THEN 1 ELSE 0 END AS missed_ship_limit,
           r.review_score
    FROM orders o JOIN single s USING (order_id) LEFT JOIN order_reviews r USING (order_id)
    WHERE o.in_window AND o.is_late IS NOT NULL
),
market AS (
    SELECT AVG(late) AS late_rate, AVG(review_score) AS review_mean FROM d
),
per_seller AS (
    SELECT seller_id,
           COUNT(*) AS delivered, SUM(gmv) AS gmv, SUM(late) AS late_orders,
           AVG(late) AS late_rate, AVG(missed_ship_limit) AS missed_limit_rate,
           COUNT(review_score) AS reviews, AVG(review_score) AS avg_review,
           SUM(CASE WHEN review_score = 1 THEN 1 ELSE 0 END) AS one_star
    FROM d GROUP BY seller_id
),
scored AS (
    SELECT p.*,
           (p.late_rate + 1.96 ^ 2 / (2 * p.delivered)
              - 1.96 * SQRT(p.late_rate * (1 - p.late_rate) / p.delivered
                            + 1.96 ^ 2 / (4 * p.delivered ^ 2)))
             / (1 + 1.96 ^ 2 / p.delivered)                          AS late_wilson_low,
           (p.reviews * p.avg_review + 50 * m.review_mean) / (p.reviews + 50) AS review_bayes,
           m.late_rate AS market_late_rate
    FROM per_seller p CROSS JOIN market m
    WHERE p.delivered >= 50
),
ranked AS (
    SELECT *,
           RANK() OVER (ORDER BY gmv DESC)                               AS gmv_rank,
           ROUND(100 * PERCENT_RANK() OVER (ORDER BY late_rate), 1)      AS late_rate_pctile,
           NTILE(10) OVER (ORDER BY review_bayes)                        AS review_decile,  -- 1 = worst
           QUANTILE_CONT(review_bayes, 0.10) OVER ()                     AS review_p10
    FROM scored
)
SELECT seller_id, delivered, ROUND(gmv, 2) AS gmv, gmv_rank, late_orders,
       ROUND(100 * late_rate, 2)          AS late_pct,
       ROUND(100 * late_wilson_low, 2)    AS late_pct_wilson_low,
       late_rate_pctile,
       ROUND(100 * missed_limit_rate, 2)  AS missed_ship_limit_pct,
       reviews, ROUND(avg_review, 3) AS avg_review, ROUND(review_bayes, 3) AS review_bayes,
       review_decile, one_star,
       CASE WHEN late_wilson_low > market_late_rate AND review_bayes <= review_p10 THEN 'late + low reviews'
            WHEN late_wilson_low > market_late_rate                            THEN 'late'
            WHEN review_bayes <= review_p10                                    THEN 'low reviews'
       END AS watchlist_reason,
       ROUND(100 * market_late_rate, 2) AS market_late_pct,
       ROUND(review_p10, 3)             AS review_p10
FROM ranked
ORDER BY gmv DESC;
