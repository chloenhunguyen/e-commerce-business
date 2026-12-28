#install pdfplumber 
# pip install pdfplumber 
"""
Best Buy receipt PDFs  ->  two CSV files for Supabase

  bestbuy_orders.csv       one row per order
  bestbuy_order_items.csv  one row per item (linked by order_number)

Needs only pypdf (no compiled parts):  python3 -m pip install pypdf
Put the PDFs in the "pdf" folder next to this file, then run:
  python3 pdf_to_csv.py
"""
import csv
import re
from datetime import datetime
from pathlib import Path

from pypdf import PdfReader

SKIP_FREE_DIGITAL_ITEMS = True  # skip $0 digital freebies (fubo, Apple Music trials...)

HERE = Path(__file__).parent
PDF_FOLDER = HERE / "pdf"
ORDERS_CSV = HERE / "bestbuy_orders.csv"
ITEMS_CSV = HERE / "bestbuy_order_items.csv"

PAY_METHODS = (r"American Express|Visa|Mastercard|Discover|Gift Card|"
               r"Best Buy Credit Card|My Best Buy[^$]*?|PayPal|Apple Pay|"
               r"Google Pay|Store Credit|Reward Certificate")

# Status lines on the receipt -> short status label
STATUSES = [
    (r"^Canceled on (\w{3} \d{1,2}, \d{4})", "Canceled"),
    (r"^Return Pending", "Return Pending"),
    (r"^Returned(?: on)? ?(\w{3} \d{1,2}, \d{4})?", "Returned"),
    (r"^Delivered on (\w{3} \d{1,2}, \d{4})", "Delivered"),
    (r"^Picked up on (\w{3} \d{1,2}, \d{4})", "Picked Up"),
    (r"^Ready for pickup", "Ready for Pickup"),
    (r"^Shipped(?: on)? ?(\w{3} \d{1,2}, \d{4})?", "Shipped"),
    (r"^Arriving", "Arriving"),
]
# Section headings that say how the item is fulfilled
FULFILLMENT = {"Digital Delivery": "Digital", "Store Pickup": "Store Pickup",
               "Shipping Address": "Shipping", "Alternate Pickup": "Alternate Pickup"}
# Lines that are never part of a product name
NAME_STOPPERS = ("Write a Review", "Show Item", "@", "Digital Delivery", "Shipping Address",
                 "Ready to Redeem", "Get Product Support", "Pickup Person", "Visit FedEx",
                 "support.", "Canceled", "Delivered on", "Picked up", "Tracking", " US", "Copy")


def money(text):
    """'$1,596.00' or '-$0.00' -> number; anything else (e.g. 'Not Calculated') -> empty"""
    m = re.match(r"^-?\$[\d,]+\.\d\d$", text or "")
    return float(text.replace("$", "").replace(",", "")) if m else None


def to_date(text):
    try:
        return datetime.strptime(text.strip(), "%b %d, %Y").strftime("%Y-%m-%d")
    except (ValueError, AttributeError):
        return None


def find(pattern, text):
    m = re.search(pattern, text)
    return m.group(1).strip() if m and m.group(1) else None


def read_lines(pdf_path):
    reader = PdfReader(pdf_path)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    text = text.replace("\xa0", " ")  # non-breaking spaces -> normal spaces
    # drop the browser header/footer lines added when printing
    return [l.strip() for l in text.splitlines()
            if l.strip() and "bestbuy.com/profile" not in l
            and not l.endswith("Best Buy Order Details")]


def parse_payments(lines):
    payments = []
    for i, line in enumerate(lines):
        if line.startswith("Order Summary"):
            break
        m = re.match(rf"^({PAY_METHODS})\b", line)
        if m:
            last4 = find(r"\*{4}(\d{4})", "\n".join(lines[i:i + 3]))
            amount = None
            for nxt in lines[i + 1:i + 9]:  # amount sits a few lines below
                if re.match(rf"^({PAY_METHODS})\b", nxt):
                    break
                if money(nxt) is not None:
                    amount = nxt
                    break
            note = " (awaiting authorization)" if "Awaiting" in "\n".join(lines[i:i + 10]) else ""
            payments.append(f"{m.group(1)} {('*' + last4) if last4 else ''} {amount or ''}{note}".strip())
    return "; ".join(payments)


def item_name(lines, model_idx):
    parts = []
    for j in range(model_idx - 1, max(-1, model_idx - 4), -1):
        line = lines[j]
        if any(s in line for s in NAME_STOPPERS) or (j > 0 and lines[j - 1] == "Pickup Person"):
            break
        parts.insert(0, line)
    return " ".join(parts)


def tax_value(text):
    """Tax after 'Sales Tax, Fees & Surcharges:' -> (amount, note)"""
    raw = find(r"Sales Tax, Fees &\s*Surcharges:\s*(\S[^\n]*)", text)
    if raw and raw.startswith("Not Calculated"):
        return None, "Not Calculated"
    return money(raw), None


def parse_pdf(pdf_path):
    lines = read_lines(pdf_path)
    text = "\n".join(lines)
    summary = text.split("Order Summary", 1)[-1]
    order_tax, order_tax_note = tax_value(summary)

    order = {
        "order_number": find(r"Order Number:\s*(\S+)", text),
        "purchase_date": to_date(find(r"Purchase Date:\s*(\w{3} \d{1,2}, \d{4})", text)),
        "product_total": money(find(r"Product Total:\s*(\S+)", summary)),
        "sales_tax": order_tax,
        "tax_note": order_tax_note,
        "order_total": money(find(r"Order Total\s*(\S+)", summary)),
        "credit": money(find(r"\nCredit\s*(\S+)", summary)),
        "pending_credit": money(find(r"Pending credit\s*(\S+)", summary)),
        "payments": parse_payments(lines),
        "order_status": None,  # filled in below from the items
        "source_file": pdf_path.name,
    }

    items = []
    status = status_date = fulfillment = tracking = None
    model_idxs = [i for i, l in enumerate(lines) if l.startswith("Model:")]
    prev = 0
    for n, idx in enumerate(model_idxs):
        # read headings between the previous item and this one: status, fulfillment, tracking
        for k in range(prev, idx):
            line = lines[k]
            for pattern, label in STATUSES:
                m = re.match(pattern, line)
                if m:
                    status = label
                    status_date = to_date(m.group(1)) if m.groups() and m.group(1) else None
                    break
            for key, label in FULFILLMENT.items():
                if key in line:
                    fulfillment = label
            if "Tracking Number:" in line:
                tracking = find(r"Tracking Number:\s*(\S+)", line) or lines[k + 1].strip()
            if line.startswith("DO-") or " DO-" in line:
                tracking = find(r"(DO-[A-Z0-9-]+)", line)

        end = model_idxs[n + 1] if n + 1 < len(model_idxs) else len(lines)
        block = "\n".join(lines[idx:end])
        prev = idx + 1
        if "Tracking Number:" in block:  # tracking printed just below this item
            tracking = find(r"Tracking Number:\s*\n?\s*(\S+)", block)

        model = find(r"^Model:\s*(.+)$", lines[idx])
        if not model:  # model printed on the next line(s)
            model = lines[idx + 1]
            if not lines[idx + 2].startswith("SKU"):
                model += lines[idx + 2]

        item_total = money(find(r"Item Total:\s*(\S+)", block))
        is_free_digital = fulfillment == "Digital" and not item_total
        if SKIP_FREE_DIGITAL_ITEMS and is_free_digital:
            continue

        item_tax, item_tax_note = tax_value(block)
        items.append({
            "order_number": order["order_number"],
            "line_no": len(items) + 1,
            "product_name": item_name(lines, idx),
            "model": model,
            "sku": find(r"SKU:\s*(\d+)", block),
            "quantity": int(find(r"Quantity:\s*(\d+)", block) or 0),
            "product_price": money(find(r"Product Price:\s*(\S+)", block)),
            "item_tax": item_tax,
            "tax_note": item_tax_note,
            "item_total": item_total,
            "status": status,
            "status_date": status_date,
            "fulfillment": fulfillment,
            "tracking": tracking,
        })

    # order status: one label if all items agree, otherwise "Mixed: A, B"
    found = sorted({i["status"] for i in items if i["status"]})
    order["order_status"] = found[0] if len(found) == 1 else ("Mixed: " + ", ".join(found) if found else None)

    # sanity check: items should add up to the product total
    items_sum = round(sum(i["item_total"] or 0 for i in items), 2)
    order["items_match_total"] = items_sum == (order["product_total"] or 0)
    return order, items


def write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def main():
    pdfs = sorted(p for p in PDF_FOLDER.iterdir() if p.suffix.lower() == ".pdf")
    if not pdfs:
        print(f"No PDFs found in {PDF_FOLDER}")
        return

    orders, items, seen = [], [], set()
    for pdf_path in pdfs:
        try:
            order, order_items = parse_pdf(pdf_path)
        except Exception as e:
            print(f"FAILED  {pdf_path.name}: {e}")
            continue
        if not order["order_number"]:
            print(f"SKIPPED {pdf_path.name}: no order number found")
            continue
        if order["order_number"] in seen:
            print(f"DUPLICATE {pdf_path.name}: {order['order_number']} already read")
            continue
        seen.add(order["order_number"])
        orders.append(order)
        items.extend(order_items)
        flag = "" if order["items_match_total"] else "   <-- items don't add up, check this one"
        print(f"OK  {pdf_path.name}: {order['order_number']}, {len(order_items)} items, "
              f"${order['order_total']}, {order['order_status']}{flag}")

    write_csv(ORDERS_CSV, orders)
    write_csv(ITEMS_CSV, items)
    print(f"\nDone: {len(orders)} orders, {len(items)} items")
    print(f"Saved {ORDERS_CSV.name} and {ITEMS_CSV.name} in {HERE}")


if __name__ == "__main__":
    main()