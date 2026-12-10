"""The database itself must refuse bad data: these tests try to break each rule."""
from datetime import date, datetime

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError, OperationalError

from app import models as m

REFUSED = (IntegrityError, OperationalError)  # MySQL reports CHECK failures as OperationalError 3819


def test_every_table_has_a_primary_key_and_innodb(engine):
    insp = inspect(engine)
    tables = [t for t in insp.get_table_names() if t != "alembic_version"]
    assert len(tables) == len(m.Base.metadata.tables) == 47
    for t in tables:
        assert insp.get_pk_constraint(t)["constrained_columns"], f"{t} has no primary key"
    with engine.connect() as c:
        engines = {r[0] for r in c.execute(text("select engine from information_schema.tables where table_schema = database()"))}
    assert engines == {"InnoDB"}


def test_every_reference_is_a_real_foreign_key(engine):
    """Any column named like another table's key must be declared as a foreign key."""
    insp = inspect(engine)
    pks = {}
    for t in m.Base.metadata.tables.values():
        cols = [c.name for c in t.primary_key.columns]
        # client_uuid is the phone's own id for a row; it matches sync_receipt by value, not by a key (the receipt is written afterwards)
        if len(cols) == 1 and cols[0] != "client_uuid":
            pks[cols[0]] = t.name
    missing = []
    for t in m.Base.metadata.tables.values():
        fk_cols = {c for f in insp.get_foreign_keys(t.name) for c in f["constrained_columns"]}
        for c in t.columns:
            if c.name in pks and pks[c.name] != t.name and c.name not in fk_cols:
                missing.append(f"{t.name}.{c.name}")
    assert not missing, missing


def test_sample_data_loaded(db):
    count = lambda model: db.scalar(select(m.func.count()).select_from(model))  # noqa: E731
    assert count(m.Beneficiary) == 30 and count(m.Voucher) == 60 and count(m.AppUser) == 11
    assert count(m.LabResult) == 31 and count(m.ResultCorrection) == 1
    assert db.scalar(select(m.LabTest.doing_now).where(m.LabTest.lab_id == "L02", m.LabTest.test_id == "CYTB")) is False


def new_ben(**kw):
    base = dict(beneficiary_id="BEN-9001", facility_id="F01", name="Test Person", age=30, gender="F", mobile="9840999001", ben_type="HR", enrolled_on=date(2026, 11, 8))
    return m.Beneficiary(**{**base, **kw})


def refused(db, obj):
    db.add(obj)
    with pytest.raises(REFUSED):
        db.flush()
    db.rollback()


def test_beneficiary_rules(db):
    refused(db, new_ben(mobile="12345"))                       # mobile must be 10 digits starting 6-9
    refused(db, new_ben(age=200))                              # age range
    refused(db, new_ben(gender="X"))                           # allowed values
    refused(db, new_ben(status="Whatever"))
    refused(db, new_ben(facility_id="F99"))                    # facility must exist
    refused(db, new_ben(name="Kavitha M", mobile="9840123401", ben_type="HHC"))  # same name + mobile + type already registered


def test_same_mobile_different_name_is_allowed(db):
    db.add(new_ben(name="Someone Else", mobile="9840123401")); db.flush()


def test_same_name_and_mobile_as_other_type_is_allowed(db):
    db.add(new_ben(name="Kavitha M", mobile="9840123401", ben_type="HR")); db.flush()   # Kavitha M is a household contact


def test_voucher_rules(db):
    v = dict(voucher_id="VCH-26-9001", beneficiary_id="BEN-0001", test_id="CXR", lab_id="L01", qr_token="t" * 32, issued_on=date(2026, 11, 8), valid_till=date(2026, 11, 23))
    refused(db, m.Voucher(**{**v, "lab_id": "L02"}))            # L02 is not registered for chest X-ray
    refused(db, m.Voucher(**{**v, "beneficiary_id": "BEN-9999"}))
    refused(db, m.Voucher(**{**v, "valid_till": date(2026, 11, 1)}))
    refused(db, m.Voucher(**{**v, "status": "Half used"}))
    existing = db.scalar(select(m.Voucher.qr_token).limit(1))
    refused(db, m.Voucher(**{**v, "qr_token": existing}))       # QR token is unique
    db.add(m.Voucher(**v)); db.flush()                          # the valid one is accepted


def test_one_result_per_voucher_and_result_rules(db):
    used = db.scalar(select(m.LabResult).where(m.LabResult.status == "Complete").limit(1))
    refused(db, m.LabResult(voucher_id=used.voucher_id, lab_id=used.lab_id, test_done_on=date(2026, 11, 8)))   # second result for the same voucher
    issued = db.scalar(select(m.Voucher).where(m.Voucher.status == "Issued").limit(1))
    r = dict(voucher_id=issued.voucher_id, lab_id=issued.lab_id, test_done_on=date(2026, 11, 8))
    refused(db, m.LabResult(**r, status="Complete"))            # a completed result needs an outcome and a report date
    refused(db, m.LabResult(**r, status="Pending", reading_mm=150))
    opt = db.scalar(select(m.TestResultOption.option_id).where(m.TestResultOption.test_id == issued.test_id).limit(1))
    refused(db, m.LabResult(**r, status="Complete", option_id=opt, reported_on=date(2026, 11, 1)))   # report before the test
    db.add(m.LabResult(**r, status="Complete", option_id=opt, reported_on=date(2026, 11, 8))); db.flush()


def test_correction_needs_a_reason(db):
    res = db.scalar(select(m.LabResult).where(m.LabResult.status == "Complete").limit(1))
    refused(db, m.ResultCorrection(result_id=res.result_id, old_option_id=res.option_id, new_option_id=res.option_id, reason="   "))


def test_deletes_restrict_or_cascade(db):
    with pytest.raises(REFUSED):                                # a beneficiary with vouchers cannot be deleted
        db.execute(text("delete from beneficiary where beneficiary_id = 'BEN-0001'"))
    db.rollback()
    with pytest.raises(REFUSED):                                # a lab with vouchers cannot be deleted
        db.execute(text("delete from lab where lab_id = 'L01'"))
    db.rollback()
    rid = db.scalar(select(m.ResultCorrection.result_id).limit(1))
    db.execute(text("delete from lab_result where result_id = :r"), {"r": rid})   # child rows go with their parent
    assert db.scalar(select(m.func.count()).select_from(m.ResultCorrection).where(m.ResultCorrection.result_id == rid)) == 0
    cid = db.scalar(select(m.Teleconsult.consult_id).where(~m.Teleconsult.consult_id.in_(select(m.Prescription.consult_id))).limit(1))
    db.execute(text("delete from teleconsult where consult_id = :c"), {"c": cid})
    assert db.scalar(select(m.func.count()).select_from(m.ConsultSlot).where(m.ConsultSlot.consult_id == cid)) == 0


def test_user_rules(db):
    role = db.scalar(select(m.Role.role_id).where(m.Role.name == "Program User"))
    u = dict(role_id=role, username="new.user", password_hash="x", name="New User")
    refused(db, m.AppUser(**{**u, "username": "sadhana"}))      # username is unique
    refused(db, m.AppUser(**{**u, "username": "Has Space"}))    # lowercase letters, digits, . _ - only
    refused(db, m.AppUser(**{**u, "status": "Banned"}))
    refused(db, m.AppUser(**{**u, "lab_id": "L99"}))
    refused(db, m.Role(name="Hacker"))


def test_other_rules(db):
    refused(db, m.Consent(beneficiary_id="BEN-0001", given_by="Nobody", consent_text_version="v1", given_at=datetime(2026, 11, 8)))    # only Self or Guardian
    course = db.scalar(select(m.TptCourse.course_id).limit(1))
    refused(db, m.DoseLog(course_id=course, dose_no=1, due_date=date(2026, 11, 8)))      # dose 1 exists already
    refused(db, m.VoucherLabChange(voucher_id="VCH-26-0105", from_lab_id="L01", to_lab_id="L01"))
    refused(db, m.District(district_id="XXX", state_id="ZZ", name="Nowhere"))


def test_updated_at_moves_on_change(engine):
    with engine.begin() as c:
        before = c.execute(text("select updated_at from lab_test where lab_id='L01' and test_id='CXR'")).scalar()
        c.execute(text("update lab_test set updated_at = '2020-01-01' where lab_id='L01' and test_id='CXR'"))
        c.execute(text("update lab_test set doing_now = 1 - doing_now where lab_id='L01' and test_id='CXR'"))
        after = c.execute(text("select updated_at from lab_test where lab_id='L01' and test_id='CXR'")).scalar()
        c.execute(text("update lab_test set doing_now = 1 - doing_now where lab_id='L01' and test_id='CXR'"))
    assert after.year >= 2026 and before is not None
