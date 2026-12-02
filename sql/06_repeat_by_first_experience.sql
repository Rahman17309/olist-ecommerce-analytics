-- Does a bad first order reduce the chance of a second one?
-- First orders placed at least 180 days before the end of the data (31 Aug 2018), so every customer has
-- the same 180-day follow-up. A repeat = another non-canceled order more than 24 hours after the first.
WITH p AS (
    SELECT c.customer_unique_id AS cid, o.order_id, o.order_purchase_timestamp AS ts, o.is_late,
           r.review_score,
           ROW_NUMBER() OVER (PARTITION BY c.customer_unique_id
                              ORDER BY o.order_purchase_timestamp, o.order_id) AS nth
    FROM orders o JOIN customers c USING (customer_id) LEFT JOIN order_reviews r USING (order_id)
    WHERE o.in_window AND o.order_status <> 'canceled'
),
first AS (SELECT * FROM p WHERE nth = 1),
next_visit AS (
    SELECT f.cid, MIN(p.ts) AS next_ts
    FROM first f JOIN p ON p.cid = f.cid AND p.ts > f.ts + INTERVAL 1 DAY
    GROUP BY f.cid
),
f AS (
    SELECT first.*, n.next_ts,
           COALESCE(n.next_ts <= first.ts + INTERVAL 180 DAY, FALSE) AS repeat_180d
    FROM first LEFT JOIN next_visit n USING (cid)
    WHERE first.ts < TIMESTAMP '2018-09-01' - INTERVAL 180 DAY
      AND first.is_late IS NOT NULL                       -- first order was delivered
)
SELECT 'delivery' AS dimension,
       CASE WHEN is_late THEN 'late' ELSE 'on time' END AS first_experience,
       COUNT(*) AS customers, SUM(CASE WHEN repeat_180d THEN 1 ELSE 0 END) AS repeaters
FROM f GROUP BY ALL
UNION ALL
SELECT 'review',
       CASE WHEN review_score IS NULL THEN 'no review'
            WHEN review_score <= 2 THEN '1–2 stars'
            WHEN review_score = 3  THEN '3 stars' ELSE '4–5 stars' END,
       COUNT(*), SUM(CASE WHEN repeat_180d THEN 1 ELSE 0 END)
FROM f GROUP BY ALL
ORDER BY 1, 2;
