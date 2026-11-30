# Data dictionary

Source: **Brazilian E-Commerce Public Dataset by Olist** (Kaggle `olistbr/brazilian-ecommerce`, CC BY-NC-SA 4.0).
~100k real, anonymised orders placed on Olist between Sep 2016 and Oct 2018. Company and partner names in
review text were replaced by Game of Thrones house names by Olist. Money is in **Brazilian reais (BRL, R$)**.
Timestamps are local Brazil time with no time zone in the source.

`src/download_data.py` fetches the nine raw CSVs and checks each against a pinned SHA-256 hash.
`src/clean.py` turns them into the Parquet tables below (`data/clean/`). Rule IDs (R01…) refer to
`data/clean/dq_log.csv`.

## How the tables join

```
customers (customer_id) 1──1 orders (order_id) 1──* order_items *──1 products (product_id)
                                   │                      └──────*──1 sellers (seller_id)
                                   ├──* payments
                                   └──* reviews  (order_reviews = one latest review per order)
customers.customer_zip_code_prefix / sellers.seller_zip_code_prefix ──> zip_geo.zip_code_prefix
```

**Grain traps:** `customer_id` is created per order, so it is *not* a person — use `customer_unique_id`
for repeat-purchase analysis (R29). One order can have several items, several sellers, several payment
rows and (rarely) several reviews.

## orders — 99,441 rows, one per order

| Column | Type | Meaning |
|---|---|---|
| order_id | str | Order key |
| customer_id | str | Per-order customer key → `customers` |
| order_status | str | delivered, shipped, canceled, unavailable, invoiced, processing, created, approved |
| order_purchase_timestamp | datetime | When the customer placed the order |
| order_approved_at | datetime | Payment approved |
| order_delivered_carrier_date | datetime | Handed to the logistics partner (nulled where before purchase, R02) |
| order_delivered_customer_date | datetime | Delivered to the customer |
| order_estimated_delivery_date | datetime | Delivery date promised at purchase (date only) |
| purchase_month | datetime | First day of the purchase month |
| in_window | bool | Purchase between 1 Jan 2017 and 31 Aug 2018 — the complete months used for trends (R06) |
| delivery_days | float | Purchase → delivery, in days (delivered orders with a date) |
| promised_days | float | Purchase → promised date, in days |
| days_late | float | Delivery calendar date minus promised date; > 0 means late |
| is_late | boolean | `days_late > 0`; null when there is no delivery date |
| items_value | float | Σ (price + freight) of the order's items |
| paid_value | float | Σ payment_value |
| payment_gap | float | paid_value − items_value (R$) |
| flag_payment_mismatch | bool | \|payment_gap\| > R$1 (R16, R17) |
| flag_carrier_before_purchase, flag_delivered_before_carrier, flag_delivered_no_date, flag_date_status_mismatch | bool | Timestamp-quality flags (R02–R05) |

## order_items — 112,650 rows, one per item in an order

| Column | Type | Meaning |
|---|---|---|
| order_id, order_item_id | str, int | Key (item sequence within the order) |
| product_id, seller_id | str | → `products`, `sellers` |
| shipping_limit_date | datetime | Deadline for the seller to hand the item to the carrier |
| price | float | Item price, R$ — **GMV is the sum of this** |
| freight_value | float | Freight charged for the item, R$ (0 for free-shipping promotions, R09) |

## payments — 103,886 rows, one per payment instrument per order

| Column | Type | Meaning |
|---|---|---|
| order_id, payment_sequential | str, int | Key |
| payment_type | str | credit_card, boleto (bank slip), voucher, debit_card, not_defined |
| payment_installments | int | Number of instalments (min 1, R12) |
| payment_value | float | Amount, R$ |

## reviews — 99,224 rows · order_reviews — 98,673 rows (one per order)

| Column | Type | Meaning |
|---|---|---|
| review_id, order_id | str | Key (a review_id can cover several orders, R19) |
| review_score | int | 1–5 satisfaction score |
| review_comment_title, review_comment_message | str | Free text in Portuguese (often empty) |
| has_comment | bool | Message present |
| review_creation_date | datetime | Survey sent to the customer |
| review_answer_timestamp | datetime | Customer answered |

## products — 32,951 rows

| Column | Type | Meaning |
|---|---|---|
| product_id | str | Key |
| product_category_name | str | Portuguese category ('sem_categoria' where missing, R25) |
| category | str | English category (Olist translation + 2 manual translations, R26) |
| product_name_length, product_description_length, product_photos_qty | float | Listing quality attributes (source columns were misspelt `*_lenght`, R22) |
| product_weight_g, product_length_cm, product_height_cm, product_width_cm | float | Package size (0 g set to null, R23) |

## customers — 99,441 rows · sellers — 3,095 rows

| Column | Type | Meaning |
|---|---|---|
| customer_id / seller_id | str | Key |
| customer_unique_id | str | The actual person (96,096 people) |
| *_zip_code_prefix | str | First 5 digits of the CEP (zero-padded) |
| *_city | str | Lower-case, accents removed (R27, R28) |
| *_state | str | Two-letter state code (SP, RJ, MG …) |

## zip_geo — 19,011 rows, one per zip prefix

Built from the 1,000,163-row geolocation file: 261,831 exact duplicates dropped (R30), 27 points outside
Brazil quarantined (R31), then the median latitude/longitude per zip prefix (R32).

| Column | Type | Meaning |
|---|---|---|
| zip_code_prefix | str | Key |
| lat, lng | float | Median coordinates |
| state | str | Most common state for the prefix |
| n_points | int | Raw points behind the median |
