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
Reserve deal       ──► Buy from retailer     ──► Ship to buyer   ──► Buyer confirms   ──► ACH payout
(buyers post deals)     (by credit card)        (tracking no.)       ("Processed")         ("Paid")
                               │
                               └──► Card cashback (estimated) = profit

