"""Local only: prepares the sample data for the review site (called by review_site.sh on a fresh review database).
The password is taken from REVIEW_PASSWORD, so it is never written in the code."""
import os
import sys

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, ".")
from app import models as m  # noqa: E402
from app.security import hash_password  # noqa: E402

url = sys.argv[1]
assert ("127.0.0.1" in url or "localhost" in url) and "/tbshield_review" in url, "only for the local review database"
with Session(create_engine(url)) as db:
    for u in db.scalars(select(m.AppUser).where(m.AppUser.username.in_(("sadhana", "hashita", "jothi", "ramesh.lab", "divya.lab")))):
        u.password_hash, u.must_change_password, u.status = hash_password(os.environ["REVIEW_PASSWORD"]), False, "Active"
        if u.username == "hashita": u.facility_id = "F01"                  # has a clinic, so the form is filled in
    for lab_id, tests in {"L01": ["CXR"], "L02": ["IGRA", "TST"], "L10": ["IGRA"]}.items():
        for t in tests:
            if lt := db.get(m.LabTest, (lab_id, t)): lt.home_visit = True
    db.commit()
print("review data ready")
