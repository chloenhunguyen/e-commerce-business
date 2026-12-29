# Changelog: Reselling Order Tracking System

## GitHub publication
### Added
- Public GitHub repo and a GitHub Project board for task tracking.
- Published `README.md`

##  Best Buy PDF ingestion
### Added
- `pdf.py` parses monthly Best Buy "Order Details" PDFs into two tables:
  - `bestbuy_orders.csv`: 46 orders (Jan 16 – Nov 27, 2026), with
    product total, sales tax, credits, split payments (e.g. Amex +
    gift card), order status, and source PDF filename.
  - `bestbuy_order_items.csv`: 314 line items with model, SKU, qty,
    price, tax, status, and fulfillment type.
- Validation column `items_match_total`: all 46 orders pass (line
  items sum to the order total).
- Fulfillment captured per line: 298 Store Pickup, 13 Shipping,
  3 Alternate Pickup.
- Line status captured: 274 Picked Up, 21 Canceled, 13 Delivered,
  3 Returned, 3 Return Pending.
### Design decisions
- Scheduled drop-off orders delivered directly to the buyer are
  identified by a `DO-` code in place of a carrier tracking number.
- Card used is recorded on the purchase as a payment label. Only the
  Chase statement is imported; other cards (used at Best Buy for
  points toward award flights) are not.

##  Supabase database + initial imports
### Added
- Supabase project as the backend.
- Imported Amazon Business orders: 206 rows / 183 orders
  (Jan 27 – Dec 19, 2026).
- Imported Amazon personal order history: 546 item rows / 398 orders
  (Sep 22, 2025 – Dec 7, 2026).
- Imported BFMR payments for two accounts (semicolon-delimited):
  - business account: 294 payment rows (Dec 29, 2025 – Dec 23, 2026)
  - personal account: 316 payment rows (Oct 1, 2025 – Dec 21, 2026)
- Imported BFMR tracker exports for both accounts:
  - business account: 403 rows (305 paid, 45 cancelled, 34 Not Received,
    8 returned, 6 deadline, 5 closed, 1 "return")
  - personal account: 228 rows (193 paid, 20 cancelled, 5 closed,
    4 returned, 3 shipped, plus 1 each of Not Received / purchased /
    set_aside / deadline)
- Imported credit card activity: 575 transactions (Dec 31, 2025 –
  Dec 20, 2026): 342 Sale, 135 Payment, 69 Adjustment, 29 Return.
  
### Design decisions
- Scheduled drop-off orders delivered directly to the buyer are
  identified by a `DO-` code in place of a carrier tracking number.
- Card used is recorded on the purchase as a payment label. Only the
  personal credit statement is imported; other cards (used at Best Buy for
  points toward award flights) are not.

## Project scope
### Added
- Goals: auto-collect purchases and payouts for taxes, store
  invoices/receipts, and keep an order-status table.
- Volume target: about 50–200 orders/month.
