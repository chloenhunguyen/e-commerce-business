"""
etl.py  -  turn raw exports into clean, table-ready CSVs for Supabase.

Usage:
    python etl.py --raw ./raw --out ./clean

Put these files in the --raw folder (names can keep their dates; matched by pattern):
    Order_History*.csv              Amazon personal order history
    orders_from_*.csv               Amazon Business order report
    bestbuy_orders.csv              Best Buy order headers (from the PDF receipts)
    bestbuy_order_items.csv         Best Buy order lines
    tracker_data_<account>*.csv     BFMR tracker export, one per BFMR account
    BFMR-<account>-payments*.csv    BFMR payments export, one per BFMR account
    Chase*_Activity*.csv            Chase Prime Visa statement

Every run rebuilds everything from scratch, so the monthly routine is simply:
download fresh full exports -> drop them in raw/ -> run etl.py -> run load.py.
"""
import argparse, glob, os, re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd

ET = ZoneInfo("America/New_York")

# BFMR file names use different handles for the same account; map them to one id.
ACCOUNT_ALIASES = {
    "nhu": "nguyenhuynhnhu",
    "nguyenhuynhnhu": "nguyenhuynhnhu",
    "chloeretailer": "chloeretailer",
    "chloeretailer6863": "chloeretailer",
}

STATUS_MAP = {
    "paid": "paid", "shipped": "shipped", "cancelled": "cancelled", "closed": "closed",
    "returned": "returned", "return": "returned", "not received": "not_received",
    "purchased": "purchased", "set_aside": "set_aside", "deadline": "deadline",
}

ISSUES = []  # (source, row, field, value, issue)


def issue(source, row, field, value, text):
    ISSUES.append({"source": source, "row": row, "field": field, "value": value, "issue": text})


# ---------------------------------------------------------------- cleaners
INVISIBLE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
EXCEL_SCI = re.compile(r"^\d,\d+E\+\d+$", re.I)


def clean_text(s):
    if s is None or (isinstance(s, float) and pd.isna(s)):
        return None
    s = INVISIBLE.sub("", str(s)).replace("\u00a0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def money(s):
    """'$1.160 ' -> 1160.00, '$0.00' -> 0, '2,359.98' -> 2359.98, "'-0.7'" -> -0.7"""
    s = clean_text(s)
    if s is None or s in ("N/A", "Not Available"):
        return None
    s = s.replace("$", "").replace(" ", "").strip("'\"").lstrip("=")
    neg = s.startswith("-")
    s = s.lstrip("-")
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):        # 1.160 = one thousand one hundred sixty
        s = s.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", s):  # 2,359.98
        s = s.replace(",", "")
    elif re.fullmatch(r"\d+,\d{1,2}", s):              # 12,50 (decimal comma)
        s = s.replace(",", ".")
    try:
        v = round(float(s), 2)
    except ValueError:
        return None
    return -v if neg else v


def excel_mangled(s):
    return bool(s) and bool(EXCEL_SCI.match(s))


def model_from_name(name):
    """BFMR item names end in ' - MODEL' (e.g. '... - MKFW4LL/A')."""
    if not name or " - " not in name:
        return None
    last = name.rsplit(" - ", 1)[1].strip()
    return last if re.fullmatch(r"[A-Z0-9][A-Z0-9/\-]{3,}", last) else None


def vendor_from_order_no(order_no, amazon_personal, amazon_business):
    if not order_no:
        return None
    if order_no in amazon_business:
        return "amazon_business"
    if order_no in amazon_personal:
        return "amazon"
    if re.fullmatch(r"\d{3}-\d{7}-\d{7}", order_no):
        return "amazon"
    if order_no.startswith("BBY01-"):
        return "bestbuy"
    if re.fullmatch(r"W\d{9,}", order_no):
        return "walmart"
    return "other"


def card_id(issuer, last4):
    issuer = (issuer or "").lower().replace(" ", "")
    prefix = {"visa": "VISA", "americanexpress": "AMEX", "mastercard": "MC",
              "amazonplcc": "AMZSTORE", "rewardsaccount": "POINTS",
              "businesscreditaccount": "AMZBIZLINE", "giftcard": "GIFTCARD",
              "giftcertificate/card": "GIFTCARD"}.get(issuer)
    if prefix is None:
        return None
    return prefix if prefix == "GIFTCARD" or not last4 else f"{prefix}-{last4}"


def et_ts(s, fmt):
    s = clean_text(s)
    if not s:
        return None
    s = s.replace(" ET", "")
    return datetime.strptime(s, fmt).replace(tzinfo=ET).isoformat()


def utc_to_et_date(s):
    s = clean_text(s)
    if not s or s == "Not Available":
        return None
    s = s.split(" and ")[0]  # multi-shipment rows list several dates; keep the first
    return pd.Timestamp(s).tz_convert(ET).date().isoformat()


def find(raw, pattern, required=True):
    hits = sorted(glob.glob(os.path.join(raw, pattern)))
    if required and not hits:
        raise SystemExit(f"Missing raw file matching {pattern}")
    return hits


def read_semicolon(path):
    return pd.read_csv(path, sep=";", dtype=str, encoding="utf-8-sig", keep_default_na=False)


# ---------------------------------------------------------------- Amazon personal
def amazon_personal(raw):
    path = find(raw, "Order_History*.csv")[0]
    src = os.path.basename(path)
    d = pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    orders, items, pays, tracks = [], [], [], []
    for oid, g in d.groupby("Order ID", sort=False):
        first = g.iloc[0]
        active = g["Order Status"] != "Cancelled"
        line_totals = g["Total Amount"].map(money)
        statuses = set(g["Order Status"])
        pm = clean_text(first["Payment Method Type"])
        ship = re.search(r"([A-Za-z .]+ [A-Z]{2} \d{5}(?:-\d{4})?) United States$", first["Shipping Address"] or "")
        orders.append({
            "order_no": oid, "vendor": "amazon",
            "order_date": utc_to_et_date(first["Order Date"]),
            "order_total": round(line_totals[active].sum(), 2),
            "tax": round(sum(money(x) or 0 for x in g.loc[active, "Shipment Item Subtotal Tax"]), 2),
            "shipping": round(sum(float(x or 0) for x in g.loc[active, "Shipping Charge"]), 2),
            "discount": round(sum(money(x) or 0 for x in g.loc[active, "Total Discounts"]), 2),
            "status": "Cancelled" if statuses == {"Cancelled"} else ("Partly cancelled" if "Cancelled" in statuses else first["Order Status"]),
            "payment_method_raw": pm, "ship_to": ship.group(1).upper() if ship else None, "source": src,
        })
        for n, (_, r) in enumerate(g.iterrows(), start=1):
            trk = re.findall(r"([A-Za-z_0-9]+)\(([^)]+)\)", r["Carrier Name & Tracking Number"] or "")
            items.append({
                "order_no": oid, "line_no": n, "product_name": clean_text(r["Product Name"]),
                "asin": clean_text(r["ASIN"]), "sku": None, "model": None,
                "quantity": int(r["Original Quantity"] or 0), "unit_price": money(r["Unit Price"]),
                "line_total": money(r["Total Amount"]), "status": r["Order Status"],
                "is_active": r["Order Status"] != "Cancelled", "fulfillment": "ship",
                "ship_date": utc_to_et_date(r["Ship Date"]),
                "tracking": ";".join(t for _, t in trk) or None, "source": src,
            })
            for carrier, t in trk:
                tracks.append({"order_no": oid, "tracking": t.upper(), "carrier": carrier, "source": "amazon"})
        # Payment: Amazon doesn't split card vs gift card, so the card gets the whole amount (flagged estimate).
        total = orders[-1]["order_total"]
        if pm and pm != "Not Available" and total:
            parts = [p.strip() for p in pm.split(" and ")]
            card_parts = [p for p in parts if " - " in p]
            for p in card_parts:
                iss, last4 = [x.strip() for x in p.split(" - ")]
                pays.append({"order_no": oid, "instrument_raw": p, "card_id": card_id(iss, last4),
                             "amount": round(total / len(card_parts), 2),
                             "is_estimate": len(parts) > 1 or len(card_parts) > 1, "source": src})
            if not card_parts:
                pays.append({"order_no": oid, "instrument_raw": pm, "card_id": "GIFTCARD",
                             "amount": total, "is_estimate": False, "source": src})
    return orders, items, pays, tracks


# ---------------------------------------------------------------- Amazon Business
def amazon_business(raw):
    path = find(raw, "orders_from_*.csv")[0]
    src = os.path.basename(path)
    d = pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    strip_eq = lambda s: (s or "").replace('="', "").replace('"', "").strip()
    orders, items, pays = [], [], []
    # The report repeats each item once per payment, so items and payments are de-duplicated separately.
    for oid, g in d.groupby("Order ID", sort=False):
        first = g.iloc[0]
        item_rows = g.drop_duplicates(["ASIN", "Item Quantity", "Item Net Total", "Title"])
        pay_rows = g[g["Payment Reference ID"] != "N/A"].drop_duplicates(["Payment Reference ID", "Payment Amount"])
        cancelled = first["Order Status"] == "Cancelled"
        orders.append({
            "order_no": oid, "vendor": "amazon_business",
            "order_date": datetime.strptime(first["Order Date"], "%m/%d/%Y").date().isoformat(),
            "order_total": 0.0 if cancelled else money(first["Order Net Total"]),
            "tax": money(first["Order Tax"]), "shipping": money(first["Order Shipping & Handling"]),
            "discount": money(first["Order Promotion"]), "status": first["Order Status"],
            "payment_method_raw": "; ".join(
                f'{r["Payment Instrument Type"]} {strip_eq(r["Payment Identifier"])}' for _, r in pay_rows.iterrows()) or None,
            "ship_to": None, "source": src,
        })
        for n, (_, r) in enumerate(item_rows.iterrows(), start=1):
            items.append({
                "order_no": oid, "line_no": n, "product_name": clean_text(r["Title"]),
                "asin": clean_text(r["ASIN"]), "sku": None, "model": clean_text(r["Item model number"]),
                "quantity": int(r["Item Quantity"] or 0), "unit_price": money(r["Purchase PPU"]),
                "line_total": money(r["Item Net Total"]), "status": r["Order Status"],
                "is_active": not cancelled, "fulfillment": "ship", "ship_date": None,
                "tracking": None, "source": src,
            })
        if not cancelled:
            for _, r in pay_rows.iterrows():
                pays.append({"order_no": oid,
                             "instrument_raw": f'{r["Payment Instrument Type"]} {strip_eq(r["Payment Identifier"])}',
                             "card_id": card_id(r["Payment Instrument Type"], strip_eq(r["Payment Identifier"])),
                             "amount": money(r["Payment Amount"]), "is_estimate": False, "source": src})
    return orders, items, pays


# ---------------------------------------------------------------- Best Buy
def bestbuy(raw):
    hp, ip = find(raw, "bestbuy_orders*.csv")[0], find(raw, "bestbuy_order_items*.csv")[0]
    h = pd.read_csv(hp, dtype=str, keep_default_na=False)
    it = pd.read_csv(ip, dtype=str, keep_default_na=False)
    orders, items, pays, tracks = [], [], [], []
    inactive = {"Canceled", "Returned", "Return Pending"}
    for _, r in it.iterrows():
        items.append({
            "order_no": r["order_number"], "line_no": int(r["line_no"]), "product_name": clean_text(r["product_name"]),
            "asin": None, "sku": r["sku"] or None, "model": clean_text(r["model"]),
            "quantity": int(r["quantity"] or 0), "unit_price": money(r["product_price"]),
            "line_total": money(r["item_total"]), "status": r["status"],
            "is_active": r["status"] not in inactive,
            "fulfillment": {"Store Pickup": "store_pickup", "Alternate Pickup": "store_pickup",
                            "Shipping": "ship"}.get(r["fulfillment"], r["fulfillment"] or None),
            "ship_date": r["status_date"] or None, "tracking": r["tracking"] or None, "source": os.path.basename(ip),
        })
        if r["tracking"]:
            tracks.append({"order_no": r["order_number"], "tracking": r["tracking"], "carrier": None, "source": "bestbuy"})
    for _, r in h.iterrows():
        orders.append({
            "order_no": r["order_number"], "vendor": "bestbuy", "order_date": r["purchase_date"],
            "order_total": money(r["order_total"]), "tax": money(r["sales_tax"]), "shipping": 0.0,
            "discount": money(r["credit"]), "status": r["order_status"], "payment_method_raw": r["payments"],
            "ship_to": None, "source": r["source_file"] or os.path.basename(hp),
        })
        for part in (r["payments"] or "").split(";"):
            m = re.match(r"\s*(.+?)\s*\*(\d{4})\s+\$([\d,\.]+)", part)
            if m:
                pays.append({"order_no": r["order_number"], "instrument_raw": part.strip(),
                             "card_id": card_id(m.group(1), m.group(2)), "amount": money(m.group(3)),
                             "is_estimate": False, "source": os.path.basename(hp)})
    return orders, items, pays, tracks


# ---------------------------------------------------------------- BFMR tracker + payments
def bfmr(raw, amazon_personal_ids, amazon_business_ids):
    reservations, payments, tracks = [], [], []
    for path in find(raw, "tracker_data*.csv"):
        handle = re.sub(r"^tracker_data[_ ]?", "", os.path.basename(path)).rsplit(".", 1)[0].split("_")[0].lower()
        acct = ACCOUNT_ALIASES.get(handle, handle)
        src = os.path.basename(path)
        d = read_semicolon(path)
        for i, r in d.iterrows():
            row = i + 2
            item = clean_text(r["Items"])
            status_raw = clean_text(r["Status"])
            order_raw, trk_raw = clean_text(r["Order No."]), clean_text(r["Tracking"])
            order_no, trk = order_raw, trk_raw
            if excel_mangled(order_raw):
                issue(src, row, "Order No.", order_raw, "Excel turned this order number into scientific notation; the real number is lost - re-export without opening in Excel or fix by hand")
                order_no = None
            if excel_mangled(trk_raw):
                issue(src, row, "Tracking", trk_raw, "Excel turned this tracking number into scientific notation")
                trk = None
            is_bonus = (item or "").lower() in ("referral bonus", "payment correction")
            if trk in ("Not Submitted", "Referral Bonus"):
                trk = None
            if trk:
                trk = trk.upper()
            status = STATUS_MAP.get((status_raw or "").lower())
            if status is None:
                issue(src, row, "Status", status_raw, "Unknown status, stored as 'other'")
                status = "other"
            delivery = clean_text(r.get("Delivery Date", ""))
            reservations.append({
                "account_id": acct, "status": status, "status_raw": status_raw, "item_name": item,
                "model": model_from_name(item), "qty_reserved": int(r["Reserved"] or 0),
                "qty_received": int(r["Received"] or 0), "unit_payout": money(r["Payout"]),
                "expected_payout": money(r["Subtotal"]), "amount_paid": money(r["Amount Paid"]) or 0.0,
                "order_no": order_no, "order_no_raw": order_raw, "vendor_order_no": None,
                "vendor": vendor_from_order_no(order_no, amazon_personal_ids, amazon_business_ids),
                "tracking": trk, "tracking_raw": trk_raw,
                "insurance_required": (r["Insurance"] or "").strip() == "Insurance Required",
                "reserved_at": et_ts(r["Date Reserved"], "%m-%d-%Y %I:%M %p"),
                "processed_at": et_ts(r["Date Processed"], "%m-%d-%Y %I:%M %p"),
                "paid_at": et_ts(r["Date Paid"], "%m-%d-%Y %I:%M %p"),
                "delivery_date": delivery or None, "is_bonus": is_bonus,
                "notes": clean_text(r["Notes"]), "source": src,
            })
            if order_no and trk:
                tracks.append({"order_no": order_no, "tracking": trk, "carrier": None, "source": "tracker"})
    for path in find(raw, "BFMR-*payments*.csv"):
        handle = os.path.basename(path).split("-")[1].lower()
        acct = ACCOUNT_ALIASES.get(handle, handle)
        src = os.path.basename(path)
        d = read_semicolon(path)
        for i, r in d.iterrows():
            trk_raw = clean_text(r["TRACKING"])
            trk = trk_raw
            is_bonus = (trk_raw or "").upper() == "REFERRAL BONUS"
            if is_bonus:
                trk = None
            elif excel_mangled(trk_raw):
                issue(src, i + 2, "TRACKING", trk_raw, "Excel turned this tracking number into scientific notation")
                trk = None
            payments.append({
                "account_id": acct, "paid_date": datetime.strptime(r["PAID AT"], "%m/%d/%y").date().isoformat(),
                "payment_type": clean_text(r["PAYMENT TYPE"]),
                "deposit_account": (r["ACCOUNT NO./WALLET"] or "")[-4:] or None,
                "tracking": trk.upper() if trk else None, "tracking_raw": trk_raw,
                "item_name": clean_text(r["ITEM"]), "upc": clean_text(r["UPC"]), "asin": clean_text(r["ASIN"]),
                "quantity": int(r["QTY"] or 0), "unit_price": money(r["UNIT PRICE"]), "total": money(r["TOTAL"]),
                "is_bonus": is_bonus, "source": src,
            })
    return reservations, payments, tracks


# ---------------------------------------------------------------- Chase statement
def chase(raw, ap_orders, ap_items):
    path = find(raw, "Chase*Activity*.csv")[0]
    src = os.path.basename(path)
    last4 = (re.search(r"Chase(\d{4})", src) or [None, "4596"])[1]
    cid = f"VISA-{last4}"
    d = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows = []
    seq = {}
    for _, r in d.iterrows():
        txn = datetime.strptime(r["Transaction Date"], "%m/%d/%Y").date()
        key = (r["Transaction Date"], r["Description"], r["Amount"])
        seq[key] = seq.get(key, 0) + 1
        ref = r["Description"].split("*", 1)[1].strip() if "*" in r["Description"] else None
        rows.append({
            "card_id": cid, "txn_date": txn.isoformat(),
            "post_date": datetime.strptime(r["Post Date"], "%m/%d/%Y").date().isoformat(),
            "description": r["Description"], "merchant_ref": ref, "category": r["Category"] or None,
            "txn_type": r["Type"], "amount": float(r["Amount"]), "dup_seq": seq[key],
            "matched_order_no": None, "match_method": None, "source": src,
        })

    # Match Amazon charges to personal Amazon orders paid with this card.
    # Amazon charges per shipment, so try shipment totals first, then whole-order totals.
    paid_with_card = {o["order_no"]: o for o in ap_orders
                      if o["payment_method_raw"] and last4 in o["payment_method_raw"] and o["order_total"]}
    cands = []
    it = pd.DataFrame([i for i in ap_items if i["order_no"] in paid_with_card and i["is_active"]])
    if not it.empty:
        it["tracking"] = it["tracking"].fillna("none")
        for (oid, trk), g in it.groupby(["order_no", "tracking"]):
            cands.append(("shipment", oid, round(g["line_total"].sum(), 2), paid_with_card[oid]["order_date"]))
    for oid, o in paid_with_card.items():
        cands.append(("order", oid, o["order_total"], o["order_date"]))
    used = set()
    for row in sorted(rows, key=lambda x: x["txn_date"]):
        if row["txn_type"] != "Sale" or "amazon" not in row["description"].lower() or "PRIME" in row["description"].upper():
            continue
        amt, td = -row["amount"], datetime.fromisoformat(row["txn_date"]).date()
        best = None
        for kind, oid, total, odate in cands:
            if (kind, oid, total) in used or abs(total - amt) > 0.01 or not odate:
                continue
            lag = (td - datetime.fromisoformat(odate).date()).days
            if -1 <= lag <= 30 and (best is None or (kind == "shipment", -abs(lag)) > (best[0] == "shipment", -abs(best[4]))):
                best = (kind, oid, total, odate, lag)
        if best:
            used.add(best[:3])
            row["matched_order_no"], row["match_method"] = best[1], f"amount+date ({best[0]})"
    return rows


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="raw")
    ap.add_argument("--out", default="clean")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    ap_o, ap_i, ap_p, ap_t = amazon_personal(a.raw)
    ab_o, ab_i, ab_p = amazon_business(a.raw)
    bb_o, bb_i, bb_p, bb_t = bestbuy(a.raw)
    res, pay, tr_t = bfmr(a.raw, {o["order_no"] for o in ap_o}, {o["order_no"] for o in ab_o})
    cc = chase(a.raw, ap_o, ap_i)

    orders = pd.DataFrame(ap_o + ab_o + bb_o)
    dupes = orders[orders.order_no.duplicated(keep=False)]
    for oid in dupes.order_no.unique():
        issue("orders", None, "order_no", oid, "Order appears in more than one vendor file; kept the first")
    orders = orders.drop_duplicates("order_no")
    known = set(orders.order_no)

    tracks = pd.DataFrame(ap_t + bb_t + tr_t).drop_duplicates(["order_no", "tracking"])
    # Resolve each reservation to a vendor order: use its order number, else look its tracking up.
    trk_to_order = (tracks[tracks.order_no.isin(known)].drop_duplicates("tracking")
                    .set_index("tracking")["order_no"].to_dict())
    for r in res:
        if r["order_no"] in known:
            r["vendor_order_no"] = r["order_no"]
        elif r["tracking"] in trk_to_order:
            r["vendor_order_no"] = trk_to_order[r["tracking"]]
            r["vendor"] = orders.set_index("order_no").at[r["vendor_order_no"], "vendor"]
        if r["vendor_order_no"] is None and not r["is_bonus"] and r["status"] not in ("cancelled",):
            issue(r["source"], None, "Order No.", r["order_no_raw"],
                  f"No matching vendor order for '{(r['item_name'] or '')[:50]}' (tracking {r['tracking_raw']}) - "
                  "the order is from a vendor you don't import (Walmart/other) or its file is missing")

    cards = sorted({p["card_id"] for p in ap_p + ab_p + bb_p if p["card_id"]} | {c["card_id"] for c in cc})

    out = {
        "cards": pd.DataFrame({"card_id": cards}),
        "vendor_orders": orders,
        "vendor_order_items": pd.DataFrame(ap_i + ab_i + bb_i),
        "order_payments": pd.DataFrame(ap_p + ab_p + bb_p),
        "order_trackings": tracks,
        "buyer_reservations": pd.DataFrame(res),
        "buyer_payments": pd.DataFrame(pay),
        "card_transactions": pd.DataFrame(cc),
        "data_issues": pd.DataFrame(ISSUES, columns=["source", "row", "field", "value", "issue"]),
    }
    int_cols = {"row", "line_no", "quantity", "qty_reserved", "qty_received", "dup_seq"}
    for name, df in out.items():
        for c in int_cols & set(df.columns):
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
        df.to_csv(os.path.join(a.out, f"{name}.csv"), index=False)
        print(f"{name:22s} {len(df):5d} rows")

    amz_sales = out["card_transactions"].query("txn_type == 'Sale' and description.str.contains('Amazon.com|AMAZON MKTPL', case=False)", engine="python")
    print(f"\nChase Amazon charges matched to an order: {amz_sales.matched_order_no.notna().sum()} of {len(amz_sales)}")
    r = out["buyer_reservations"]
    live = r[(r.status != "cancelled") & (~r.is_bonus)]
    print(f"Reservations linked to a vendor order:  {live.vendor_order_no.notna().sum()} of {len(live)}")
    print(f"Data issues written to data_issues.csv: {len(ISSUES)}")


if __name__ == "__main__":
    main()
