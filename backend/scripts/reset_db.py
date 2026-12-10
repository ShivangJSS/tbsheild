"""Drops every table in the given database (local and test use only). Usage: python scripts/reset_db.py [url]"""
import sys

from sqlalchemy import create_engine, text

sys.path.insert(0, ".")
from app.config import settings  # noqa: E402

url = sys.argv[1] if len(sys.argv) > 1 else settings.database_url
assert "127.0.0.1" in url or "localhost" in url, "refusing to reset a database that is not local"
with create_engine(url).begin() as c:
    c.execute(text("SET FOREIGN_KEY_CHECKS=0"))
    for (t,) in c.execute(text("SHOW TABLES")).all():
        c.execute(text(f"DROP TABLE `{t}`"))
    c.execute(text("SET FOREIGN_KEY_CHECKS=1"))
print("all tables dropped")
