import os, re, pandas as pd
from sqlalchemy import create_engine, text

DB_URL = os.environ["DB_URL"].replace("postgresql://", "postgresql+psycopg2://", 1)
engine = create_engine(DB_URL)

FILES = {   # staging table name : (file, delimiter)
    "amz_business":    ("amazon_business_orders.csv", ","),
    "amz_personal":    ("amazon_personal_orders.csv", ","),
    "bb_orders":       ("bestbuy_orders.csv", ","),
    "bb_items":        ("bestbuy_order_items.csv", ","),
    "card_statement":  ("card_statement.csv", ","),
    "tracker_acct1":   ("buyer_tracker_acct1.csv", ";"),
    "tracker_acct2":   ("buyer_tracker_acct2.csv", ";"),
    "payments_acct1":  ("buyer_payments_acct1.csv", ";"),
    "payments_acct2":  ("buyer_payments_acct2.csv", ";"),
}

def snake(c):
    return re.sub(r"[^a-z0-9]+", "_", c.strip().lower()).strip("_")

with engine.begin() as con:
    con.execute(text("create schema if not exists staging"))

for table, (path, sep) in FILES.items():
    df = pd.read_csv(path, sep=sep, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    df.columns = [snake(c) for c in df.columns]
    df = df.apply(lambda s: s.str.strip())          # trailing spaces like "$199 "
    df = df.replace({"": None})
    df.to_sql(table, engine, schema="staging", if_exists="replace", index=False)
    print(f"staging.{table}: {len(df)} rows")
