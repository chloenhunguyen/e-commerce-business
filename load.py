"""
load.py  -  push the clean CSVs from etl.py into Supabase.

    pip install "psycopg[binary]"
    export DATABASE_URL="postgresql://postgres.<project-ref>:<password>@<host>:5432/postgres"
    python load.py --clean ./clean

Get DATABASE_URL in Supabase: Project -> Connect -> "Session pooler" connection string.

Safe to re-run every month: everything that came from an import (source <> 'manual') is
replaced with the fresh files. Rows you typed by hand (source = 'manual'), your cards,
cashback rules and documents are kept.
"""
import argparse, csv, os, sys
import psycopg

# table -> clean csv; loaded in this order (parents before children)
TABLES = ["vendor_orders", "vendor_order_items", "order_payments", "order_trackings",
          "buyer_reservations", "buyer_payments", "card_transactions", "data_issues"]


def header(path):
    with open(path, newline="", encoding="utf-8") as f:
        return next(csv.reader(f))


def copy_into(cur, table, path):
    cols = header(path)
    collist = ", ".join(f'"{c}"' for c in cols)
    cur.execute(f"create temp table tmp_{table} on commit drop as select * from {table} with no data")
    # identity columns aren't in the CSV; temp copies have no identity so that's fine
    with open(path, "rb") as f, cur.copy(
            f"copy tmp_{table} ({collist}) from stdin with (format csv, header true)") as cp:
        while chunk := f.read(1 << 16):
            cp.write(chunk)
    return collist


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clean", default="clean")
    a = ap.parse_args()
    url = os.environ.get("DATABASE_URL") or sys.exit("Set DATABASE_URL first (see top of this file).")
    p = lambda t: os.path.join(a.clean, f"{t}.csv")

    with psycopg.connect(url) as conn, conn.cursor() as cur:
        # 1. reference rows that imports may need (never overwrites your edits)
        for (cid,) in csv.reader(open(p("cards"), encoding="utf-8")):
            if cid != "card_id":
                cur.execute("insert into cards (card_id) values (%s) on conflict do nothing", (cid,))
        accts = {r["account_id"] for f in ("buyer_reservations", "buyer_payments")
                 for r in csv.DictReader(open(p(f), encoding="utf-8"))}
        for acc in accts:
            cur.execute("insert into buyer_accounts (account_id) values (%s) on conflict do nothing", (acc,))

        # 2. stage every file in temp tables
        cols = {t: copy_into(cur, t, p(t)) for t in TABLES}

        # 3. remove previously imported rows (children first), plus manual orders now covered by an import
        cur.execute("delete from data_issues")
        for t in ["card_transactions", "buyer_payments", "buyer_reservations", "order_trackings"]:
            cur.execute(f"delete from {t} where source <> 'manual'")
        cur.execute("""delete from vendor_orders
                       where source <> 'manual' or order_no in (select order_no from tmp_vendor_orders)""")

        # 4. insert fresh rows
        for t in TABLES:
            extra = " on conflict do nothing" if t in ("order_trackings", "card_transactions") else ""
            cur.execute(f"insert into {t} ({cols[t]}) select {cols[t]} from tmp_{t}{extra}")
            print(f"{t:22s} {cur.rowcount:5d} rows")
        conn.commit()
    print("Done.")


if __name__ == "__main__":
    main()
