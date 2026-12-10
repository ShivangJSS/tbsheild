"""Copies every TB Shield table from one database to another (for example staging MariaDB -> MySQL 8.4).

The target must already have the schema (run `alembic upgrade head` against it first); its tables are emptied and refilled.
Rows are copied in foreign-key order, then the row count of every table is compared.

Run on the server, from the backend folder, with the API stopped:
  SOURCE_URL=mysql+pymysql://...:3317/tbshield TARGET_URL=mysql+pymysql://...:3318/tbshield .venv/bin/python ../deploy/copy_db.py
(or pass the two URLs in the environment some other way; they are never printed.)
"""
import os
import sys

from sqlalchemy import create_engine, func, select, text

sys.path.insert(0, os.getcwd())
from app.models import Base  # noqa: E402

source = create_engine(os.environ["SOURCE_URL"])
target = create_engine(os.environ["TARGET_URL"])
tables = Base.metadata.sorted_tables          # parents before children

with target.begin() as t:
    t.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
    for table in reversed(tables):
        t.execute(table.delete())
    t.execute(text("SET FOREIGN_KEY_CHECKS = 1"))

with source.connect() as s, target.begin() as t:
    t.execute(text("SET FOREIGN_KEY_CHECKS = 0"))     # some tables refer to each other both ways
    for table in tables:
        rows = s.execute(select(table)).mappings()
        batch = []
        for row in rows:
            batch.append(dict(row))
            if len(batch) == 1000:
                t.execute(table.insert(), batch)
                batch = []
        if batch:
            t.execute(table.insert(), batch)
    t.execute(text("SET FOREIGN_KEY_CHECKS = 1"))

bad = []
with source.connect() as s, target.connect() as t:
    for table in tables:
        a = s.execute(select(func.count()).select_from(table)).scalar_one()
        b = t.execute(select(func.count()).select_from(table)).scalar_one()
        print(f"{table.name:32} {a:7} -> {b:7}{'' if a == b else '   MISMATCH'}")
        if a != b:
            bad.append(table.name)
print("ALL TABLES MATCH" if not bad else f"MISMATCH in {bad}")
sys.exit(1 if bad else 0)
