import os, re, pandas as pd
from sqlalchemy import create_engine, text

DB_URL = os.environ["DB_URL"].replace("postgresql://", "postgresql+psycopg2://", 1)
engine = create_engine(DB_URL)

FILES = {   # staging table name : (file, delimiter)
    "amz_business":   ("orders_from_20260101_to_20261224_20261224_2240.csv", ","),
    "amz_personal":   ("amazon_personal_orders.csv", ","),
    "bb_orders":      ("bestbuy_orders.csv", ","),
    "bb_items":       ("bestbuy_order_items.csv", ","),
    "chase":          ("Chase4596_Activity_2026.csv", ","),
    "tracker_chloe":  ("tracker_data (chloeretailer).csv", ";"),
    "tracker_nhu":    ("tracker_data (nguyenhuynhnhu).csv", ";"),
    "pay_chloe":      ("BFMR-chloeretailer6863-payments-all.csv", ";"),
    "pay_nhu":        ("BFMR-Nhu-payments-all.csv", ";"),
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
