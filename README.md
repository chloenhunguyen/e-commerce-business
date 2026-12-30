# Order Tracker
A personal data project that tracks my e-commerce reselling business end to end: 
  1. purchases from retailers
  2. shipments to buyers
  3. buyer payouts
  4. summarized profit
Built on Supabase (PostgreSQL).

## Why it exists
I placed roughly 50-200 orders a month across several retailers and buyer accounts.
Each retailer order can contain many products and split into multiple tracking numbers
Payouts from buyer arrive days later by ACH after they receive the packages
Keeping straight across spreadsheets, PDFs, invoices, receipts, and websites exports was slow and error-prone
Therefore, this project will help to pull everything into one database so I can answer: 
    * Which orders have been shipped, been received, and been paid?
    * Which payouts are still outstanding?
    * What did I spend, what did I get back, and what's my profit after cash back?
    * What records do I need at tax time? (highest priority) 

## The business workflow: 
Reserve deal from buyers ──► Buy from retailer/vendors ──► Ship to buyer   ──► Buyer confirms   ──► ACH payout 

  1. Reserve a deal on the buying group's site.
  2. Order from a retailer (Amazon, Amazon Business, Best Buy), paid by credit card. (cashback = profit)
  3. Ship to the buyer. Some Best Buy orders go straight to the buyer as scheduled drop-offs (identified by a DO- code instead of a carrier tracking number).
  4. The buyer confirms receipt, and the order status becomes Processed.
  5. The buyer pays by ACH a few days later, and the status becomes Paid.
  6. The payout pays off the card. Cashback is the profit.

## Data source    

| Source | Format | What it provides |
| --- | --- | --- |
| Amazon Business order history | CSV | Order numbers, Items, Retail Prices, Tax |
| Amazon personal order history | CSV | Order numbers, Items, Retail Prices, Tracking number |
| Best Buy orders | PDF Receipts -> CSV | Order numbers, Items, Retail Prices, Tracking/Drop-off/Pick-up code |
| Buying group tracker export (2 accounts) | CSV | Reservations, Tracking numbers, Payout Price, Status |
| Buying group payment history (2 accounts) | CSV | Payout date, Items, Amount |
| Credit card statement (Chase Prime) | CSV | Charges matched to retailer orders, Order numbers, Amount |

*Details on each file's columns and cleaning steps: docs/data-sources.md* 

## File Function:

| File | What it does |
|---|---|
| `schema.sql` | Creates all tables, a private `receipts` storage bucket, and the report views. Run once. |
| `etl.py` | Reads the raw exports, cleans them, links them together, writes `clean/*.csv` + `clean/data_issues.csv`. |
| `load.py` | Replaces all previously imported rows in Supabase with the fresh `clean/` files. Hand-entered rows are kept.|
| `pdf_to_csv.py` | Read BestBuy PDF Files receipts and pull out order number, date, etc into two CSV file (order and order items)|


## Key rules: 

1. Cashback is estimated at a flat 5% for purchases on the Chase Prime and Amazon Amex cards. The rewards statement may be incomplete, so it isn't used as the source of truth.
2. Other cards (used mainly at Best Buy) earn no 5% cashback. Their statements aren't imported; the card name is recorded on the purchase instead.
3. One order can have many items and many tracking numbers. Items and shipments are stored separately from orders.
4. Personal charges on the card statement that don't match an order are flagged, not deleted.

Full list: docs/business-rules.md 

## Database Overview 

| **Table** | **Purpose** |
| --- | --- |
| `vendor_orders`, `vendor_order_items`, `order_payments`, `order_trackings` | what you bought, how you paid, which boxes |
| `card_transactions` | Card statement; Amazon charges are auto-matched to orders by amount + date |
| `cards`, `cashback_rules` | edit these by hand. Cashback is a flat estimate: 5% |
| `buyer_reservations`, `buyer_payments` | what you sold and got paid by ACH payment |

_Note_: 
Column-level data dictionary: docs/schema.md 
Schema changes are tracked as SQL files in supabase/migrations/

## Project structure

```text
order-tracker/
├── README.md
├── CHANGELOG.md
├── docs/
│   ├── data-sources.md
│   ├── schema.md
│   ├── business-rules.md
│   ├── reconciliation.md
│   ├── decisions.md
│   └── devlog.md
├── supabase/
│   └── migrations/
├── scripts/
├── data/
│   ├── raw/        # real exports — never committed
│   └── sample/     # fake sample data for demos
└── .gitignore
```
**Privacy:**
Real order, payment, and card data is never committed to this repo. data/raw/ is listed in .gitignore. 
Anything in data/sample/ is fabricated for demonstration.

## Monthly routine 
1. Download **full** exports (not just the new month) into `raw/`, replacing the old ones:
   Amazon order history (each Amazon login), Amazon Business order report, Best Buy CSVs,
   both BFMR trackers, both BFMR payment exports, Chase statement CSV.
2. **Don't open them in Excel first** – Excel turns long order/tracking numbers into `2,00015E+14` and they're gone.
3. Run the two commands above. Then open `clean/data_issues.csv` (or the `data_issues` table).

## Tech stack
 * Database: Supabase (PostgreSQL)
 * Data Prep: CSV exports, Py scripts for PDF parsing and Cleaning
 * Project Tracking: GitHub


## Author 
Chloe Nguyen 
Data Analytics Student - Northeastern University  | Dec 2026 
Email: chloenguyen121220@gmail.com 
