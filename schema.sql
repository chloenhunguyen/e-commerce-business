-- =====================================================================
-- Reselling order tracker  -  Supabase / Postgres schema
-- Run once in Supabase: SQL Editor -> New query -> paste -> Run.
-- WARNING: the first block drops the old tables so you start clean.
-- =====================================================================

drop view if exists v_yearly_summary, v_monthly_summary, v_unmatched_card_charges,
  v_payment_check, v_open_reservations, v_order_pnl, v_order_payouts, v_order_cashback,
  v_order_cost cascade;
drop table if exists documents, card_transactions, buyer_payments, buyer_reservations,
  order_trackings, order_payments, vendor_order_items, vendor_orders, buyer_accounts,
  cashback_rules, cards, data_issues cascade;

-- ---------------------------------------------------------------------
-- Reference tables (you edit these by hand; imports never wipe them)
-- ---------------------------------------------------------------------
create table cards (
  card_id            text primary key,          -- e.g. VISA-4596, AMEX-1007, GIFTCARD
  nickname           text,                      -- e.g. 'Chase Prime Visa'
  imports_statement  boolean not null default false,
  notes              text
);

-- Cashback rate per card *per vendor* (Amazon cards only earn 5% at Amazon).
create table cashback_rules (
  card_id  text not null references cards on update cascade,
  vendor   text not null check (vendor in ('amazon','amazon_business','bestbuy','walmart','other')),
  rate     numeric(5,4) not null check (rate between 0 and 1),
  primary key (card_id, vendor)
);

create table buyer_accounts (
  account_id    text primary key,              -- BFMR username
  platform      text not null default 'BFMR',
  display_name  text
);

-- ---------------------------------------------------------------------
-- Purchases from vendors
-- ---------------------------------------------------------------------
create table vendor_orders (
  order_no            text primary key,         -- 112-..., BBY01-..., W...
  vendor              text not null check (vendor in ('amazon','amazon_business','bestbuy','walmart','other')),
  order_date          date,
  order_total         numeric(12,2),            -- total of items NOT cancelled
  tax                 numeric(12,2),
  shipping            numeric(12,2),
  discount            numeric(12,2),
  status              text,
  payment_method_raw  text,                     -- exactly as the vendor shows it
  ship_to             text,                     -- city/state/zip only
  source              text not null default 'manual',  -- file name, or 'manual' for hand entry
  notes               text,
  imported_at         timestamptz not null default now()
);

create table vendor_order_items (
  item_id       bigint generated always as identity primary key,
  order_no      text not null references vendor_orders on delete cascade,
  line_no       int  not null,
  product_name  text,
  asin          text,
  sku           text,
  model         text,
  quantity      int,
  unit_price    numeric(12,2),
  line_total    numeric(12,2),                  -- incl. tax when the vendor charged it
  status        text,
  is_active     boolean not null default true,  -- false = cancelled / returned
  fulfillment   text,                           -- ship / store_pickup
  ship_date     date,
  tracking      text,                           -- ';'-separated when several
  source        text not null default 'manual',
  unique (order_no, line_no)
);

-- How each order was paid; drives the cashback estimate.
create table order_payments (
  payment_id      bigint generated always as identity primary key,
  order_no        text not null references vendor_orders on delete cascade,
  instrument_raw  text,
  card_id         text references cards on update cascade,
  amount          numeric(12,2),
  is_estimate     boolean not null default false,  -- true when card/gift-card split unknown
  source          text not null default 'manual'
);

-- Order number <-> tracking number (one order can ship in many boxes).
create table order_trackings (
  order_no  text not null,      -- no FK: tracker can mention orders you haven't imported
  tracking  text not null,
  carrier   text,
  source    text not null,      -- amazon / bestbuy / tracker / manual
  primary key (order_no, tracking)
);

-- ---------------------------------------------------------------------
-- Sales to the buying group
-- ---------------------------------------------------------------------
create table buyer_reservations (            -- one row per line of the BFMR tracker
  reservation_id     bigint generated always as identity primary key,
  account_id         text not null references buyer_accounts,
  status             text not null check (status in ('purchased','shipped','paid','cancelled','closed',
                                                      'returned','not_received','set_aside','deadline','other')),
  status_raw         text,
  item_name          text,
  model              text,
  qty_reserved       int,
  qty_received       int,
  unit_payout        numeric(12,2),
  expected_payout    numeric(12,2),             -- BFMR "Subtotal"
  amount_paid        numeric(12,2) not null default 0,
  order_no           text,                      -- as typed on BFMR (cleaned)
  order_no_raw       text,
  vendor_order_no    text,                      -- resolved link to vendor_orders (by order no or tracking)
  vendor             text,
  tracking           text,
  tracking_raw       text,
  insurance_required boolean,
  reserved_at        timestamptz,
  processed_at       timestamptz,
  paid_at            timestamptz,
  delivery_date      date,
  is_bonus           boolean not null default false,   -- referral bonus / payment correction
  notes              text,
  source             text not null default 'manual'
);

create table buyer_payments (                -- BFMR payments export (ACH deposits)
  payment_id       bigint generated always as identity primary key,
  account_id       text not null references buyer_accounts,
  paid_date        date not null,
  payment_type     text,
  deposit_account  text,                      -- last 4 of receiving bank account
  tracking         text,
  tracking_raw     text,
  item_name        text,
  upc              text,
  asin             text,
  quantity         int,
  unit_price       numeric(12,2),
  total            numeric(12,2) not null,
  is_bonus         boolean not null default false,
  source           text not null default 'manual'
);

-- ---------------------------------------------------------------------
-- Credit card statement (Chase Prime only)
-- ---------------------------------------------------------------------
create table card_transactions (
  txn_id            bigint generated always as identity primary key,
  card_id           text not null references cards on update cascade,
  txn_date          date not null,
  post_date         date,
  description       text,
  merchant_ref      text,                     -- the code after '*' in the description
  category          text,
  txn_type          text,                     -- Sale / Return / Payment / Adjustment
  amount            numeric(12,2) not null,   -- negative = charge
  dup_seq           int not null default 1,   -- 2nd identical line on the same day = 2
  matched_order_no  text,
  match_method      text,
  source            text not null default 'manual',
  unique (card_id, txn_date, description, amount, dup_seq)
);

-- ---------------------------------------------------------------------
-- Receipts / invoices (files live in Supabase Storage bucket 'receipts')
-- ---------------------------------------------------------------------
create table documents (
  document_id        bigint generated always as identity primary key,
  order_no           text,                    -- no FK so a receipt can be stored before the order is imported
  doc_type           text not null default 'receipt'
                     check (doc_type in ('receipt','invoice','return_label','packing_slip','other')),
  storage_path       text not null unique,    -- e.g. bestbuy/2026/BBY01-807135733685.pdf
  original_filename  text,
  uploaded_at        timestamptz not null default now(),
  notes              text
);

create table data_issues (                   -- written by every import, review then fix at the source
  issue_id  bigint generated always as identity primary key,
  source    text, row int, field text, value text, issue text
);

-- ---------------------------------------------------------------------
-- Indexes for the joins the views use
-- ---------------------------------------------------------------------
create index on vendor_orders (vendor, order_date);
create index on order_trackings (tracking);
create index on buyer_reservations (vendor_order_no);
create index on buyer_reservations (tracking);
create index on buyer_reservations (account_id, status);
create index on buyer_payments (tracking);
create index on buyer_payments (paid_date);
create index on card_transactions (txn_date);
create index on documents (order_no);

-- ---------------------------------------------------------------------
-- Security: lock tables away from the public API key.
-- The SQL editor, Table editor and load.py (direct DB connection) still work.
-- ---------------------------------------------------------------------
do $$
declare t text;
begin
  foreach t in array array['cards','cashback_rules','buyer_accounts','vendor_orders','vendor_order_items',
    'order_payments','order_trackings','buyer_reservations','buyer_payments','card_transactions',
    'documents','data_issues'] loop
    execute format('alter table %I enable row level security', t);
  end loop;
end $$;

-- Private storage bucket for receipt PDFs (skipped automatically outside Supabase)
do $$
begin
  if to_regclass('storage.buckets') is not null then
    insert into storage.buckets (id, name, public) values ('receipts', 'receipts', false)
    on conflict (id) do nothing;
  end if;
end $$;

-- ---------------------------------------------------------------------
-- Starting reference data - edit freely
-- ---------------------------------------------------------------------
insert into buyer_accounts (account_id, display_name) values
  ('nguyenhuynhnhu', 'BFMR - Nhu'),
  ('chloeretailer',  'BFMR - chloeretailer');

insert into cards (card_id, nickname, imports_statement) values
  ('VISA-4596', 'Chase Prime Visa', true),
  ('AMEX-1007', 'Amazon Business Prime Amex', false),
  ('GIFTCARD',  'Gift cards', false);

-- Only the two Amazon cards earn 5%, and only at Amazon (flat-5% estimate).
insert into cashback_rules (card_id, vendor, rate) values
  ('VISA-4596', 'amazon', 0.05), ('VISA-4596', 'amazon_business', 0.05),
  ('AMEX-1007', 'amazon', 0.05), ('AMEX-1007', 'amazon_business', 0.05);

-- =====================================================================
-- Views (read-only reports - query them like tables)
-- =====================================================================

-- What each order really cost (cancelled/returned lines excluded)
create view v_order_cost as
select o.order_no, o.vendor, o.order_date, o.status,
       (case when count(i.item_id) = 0 then coalesce(o.order_total, 0)          -- order entered without lines
             else coalesce(sum(i.line_total) filter (where i.is_active), 0) end)::numeric(12,2) as net_cost,
       coalesce(sum(i.quantity)   filter (where i.is_active), 0)                               as units
from vendor_orders o
left join vendor_order_items i using (order_no)
group by o.order_no;

-- Estimated cashback: card payments x card/vendor rate, scaled down if part of the order was cancelled
create view v_order_cashback as
with pay as (
  select p.order_no,
         sum(p.amount)                                  as paid_total,
         sum(p.amount * coalesce(r.rate, 0))            as cashback_gross,
         string_agg(distinct p.card_id, ', ')           as cards
  from order_payments p
  join vendor_orders o using (order_no)
  left join cashback_rules r on r.card_id = p.card_id and r.vendor = o.vendor
  group by p.order_no
)
select c.*, pay.cards,
       round(case when pay.paid_total > 0
                  then pay.cashback_gross * least(c.net_cost / pay.paid_total, 1) else 0 end, 2) as est_cashback
from v_order_cost c
left join pay using (order_no);

-- What the buying group owes / paid for each vendor order
create view v_order_payouts as
select vendor_order_no                                                     as order_no,
       string_agg(distinct account_id, ', ')                               as accounts,
       sum(qty_received)                                                   as units_received,
       sum(expected_payout) filter (where status not in ('cancelled','closed','returned')) as expected_payout,
       sum(amount_paid)                                                    as payout_received,
       count(*) filter (where status <> 'cancelled')                      as live_reservations,
       count(*) filter (where status = 'paid')                            as paid_reservations,
       bool_and(status in ('paid','cancelled','closed','returned'))        as all_settled,
       max(paid_at)                                                        as last_paid_at
from buyer_reservations
where vendor_order_no is not null and not is_bonus
group by vendor_order_no;

-- Profit per order:  payout - cost + cashback
create view v_order_pnl as
select c.order_no, c.vendor, c.order_date, c.status, c.cards, c.units,
       c.net_cost, c.est_cashback,
       coalesce(p.payout_received, 0)                                      as payout_received,
       p.expected_payout,
       (coalesce(p.payout_received, 0) - c.net_cost + c.est_cashback)::numeric(12,2) as est_profit,
       case when c.net_cost = 0                then 'cancelled'
            when p.order_no is null            then 'no buyer reservation (personal?)'
            when p.live_reservations = 0       then 'reservation cancelled - check'
            when p.all_settled and p.paid_reservations = 0 then 'returned/closed, no payout - check'
            when p.all_settled                 then 'settled'
            else 'awaiting payment' end                                    as payout_status,
       p.accounts
from v_order_cashback c
left join v_order_payouts p using (order_no);

-- Everything still waiting on the buying group, oldest first
create view v_open_reservations as
select r.account_id, r.status, r.item_name, r.qty_reserved, r.qty_received,
       r.expected_payout, r.amount_paid, r.order_no, r.tracking, r.vendor,
       r.reserved_at::date as reserved_on, r.processed_at::date as processed_on,
       (current_date - r.reserved_at::date) as days_open
from buyer_reservations r
where r.status in ('purchased','shipped','not_received','set_aside','deadline')
order by r.reserved_at;

-- Do the ACH deposits match what the tracker says was paid? (per tracking number)
create view v_payment_check as
with dep as (
  select account_id, tracking, sum(total) as deposited, min(paid_date) as first_paid, max(paid_date) as last_paid
  from buyer_payments where tracking is not null group by 1, 2
), trk as (
  select account_id, tracking, sum(amount_paid) as tracker_paid
  from buyer_reservations where tracking is not null group by 1, 2
)
select coalesce(d.account_id, t.account_id) as account_id,
       coalesce(d.tracking, t.tracking)     as tracking,
       d.deposited, t.tracker_paid,
       coalesce(d.deposited, 0) - coalesce(t.tracker_paid, 0) as difference,
       d.first_paid, d.last_paid,
       case when t.tracking is null then 'deposit not in tracker export (older than export, or tracking typo)'
            when d.tracking is null then 'tracker says paid but no deposit found'
            else 'amounts differ' end as reason
from dep d full join trk t on t.account_id = d.account_id and t.tracking = d.tracking
where coalesce(d.deposited, 0) <> coalesce(t.tracker_paid, 0);

-- Amazon charges on the Chase card that weren't tied to an order
create view v_unmatched_card_charges as
select txn_date, description, amount
from card_transactions
where txn_type = 'Sale' and matched_order_no is null
  and (description ilike 'amazon.com%' or description ilike 'amazon mktpl%')
order by txn_date;

-- Month by month. Spend & cashback by order month; income by deposit month.
create view v_monthly_summary as
with spend as (
  select date_trunc('month', order_date)::date as month,
         sum(net_cost) as spend_on_resale_orders, sum(est_cashback) as est_cashback, count(*) as orders
  from v_order_pnl where payout_status in ('settled','awaiting payment') group by 1
), income as (
  select date_trunc('month', paid_date)::date as month,
         sum(total) filter (where not is_bonus) as buyer_payouts,
         sum(total) filter (where is_bonus)     as bonuses
  from buyer_payments group by 1
)
select coalesce(s.month, i.month) as month,
       coalesce(s.orders, 0)                     as resale_orders,
       coalesce(s.spend_on_resale_orders, 0)     as spend_on_resale_orders,
       coalesce(i.buyer_payouts, 0)              as buyer_payouts,
       coalesce(i.bonuses, 0)                    as bonuses,
       coalesce(s.est_cashback, 0)               as est_cashback
from spend s full join income i using (month)
order by month;

-- Yearly totals to hand to whoever prepares your taxes
create view v_yearly_summary as
select extract(year from month)::int    as year,
       sum(buyer_payouts)                as gross_receipts_from_buyer,
       sum(bonuses)                      as referral_bonuses,
       sum(spend_on_resale_orders)       as cost_of_resale_orders,
       sum(est_cashback)                 as est_cashback
from v_monthly_summary
group by 1 order by 1;
