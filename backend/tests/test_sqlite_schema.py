"""The phone's SQLite schema: it must load, enforce its keys, and line up with the server's allowed values."""
import sqlite3
from pathlib import Path

import pytest

from app import models as m

SCHEMA = (Path(__file__).resolve().parents[2] / "mobile" / "db" / "schema.sql").read_text()


@pytest.fixture()
def phone():
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA)
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("insert into test_type (test_id, name, short_name, test_kind) values ('CXR', 'Chest X-ray', 'CXR', 'Imaging')")
    con.execute("insert into result_option (option_id, test_id, label) values (1, 'CXR', 'Normal')")
    con.execute("""insert into voucher (voucher_id, qr_token, test_id, status, issued_on, valid_till, beneficiary_id, beneficiary_name, age, gender, updated_at)
                   values ('VCH-26-0105', 'tok1', 'CXR', 'Issued', '2026-11-04', '2026-11-19', 'BEN-0003', 'Selvi K', 64, 'F', '2026-11-04T10:00:00Z')""")
    yield con
    con.close()


def test_schema_loads_with_keys(phone):
    tables = [r[0] for r in phone.execute("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'")]
    assert sorted(tables) == ["attachment_queue", "lab_profile", "lab_result", "lab_test", "outbox", "result_correction", "result_option", "sync_state", "test_type", "voucher"]
    for t in tables:
        assert any(col[5] for col in phone.execute(f"pragma table_info({t})")), f"{t} has no primary key"
    assert phone.execute("pragma foreign_key_check").fetchall() == []


def refused(con, sql):
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(sql)


def test_offline_flow_and_rules(phone):
    # mark the test done offline, then submit the report
    phone.execute("insert into lab_result (client_uuid, voucher_id, test_done_on, touched_at) values ('u1', 'VCH-26-0105', '2026-11-08', 't1')")
    refused(phone, "insert into lab_result (client_uuid, voucher_id, test_done_on, touched_at) values ('u2', 'VCH-26-0105', '2026-11-08', 't2')")   # one result per voucher
    refused(phone, "update lab_result set status = 'Complete' where client_uuid = 'u1'")                                  # needs an outcome
    phone.execute("update lab_result set status = 'Complete', option_id = 1, reported_on = '2026-11-08' where client_uuid = 'u1'")
    refused(phone, "insert into lab_result (client_uuid, voucher_id, test_done_on, touched_at) values ('u3', 'VCH-NONE', '2026-11-08', 't')")       # voucher must exist
    refused(phone, "insert into result_correction (client_uuid, result_uuid, old_option_id, new_option_id, reason, corrected_at) values ('c1', 'u1', 1, 1, '  ', 't')")
    refused(phone, "insert into outbox (client_uuid, action, ref_id, payload_json, created_at) values ('u1', 'delete_everything', 'x', '{}', 't')")
    phone.execute("insert into outbox (client_uuid, action, ref_id, payload_json, created_at) values ('u1', 'submit_result', 'VCH-26-0105', '{}', 't')")
    refused(phone, "insert into outbox (client_uuid, action, ref_id, payload_json, created_at) values ('u1', 'submit_result', 'VCH-26-0105', '{}', 't')")   # same action queued once
    refused(phone, "insert into sync_state (id) values (2)")                                                              # single row
    phone.execute("delete from voucher where voucher_id = 'VCH-26-0105'")                                                 # result goes with its voucher
    assert phone.execute("select count(*) from lab_result").fetchone()[0] == 0


def test_allowed_values_match_the_server():
    for values in (m.VOUCHER_STATUS, m.RESULT_STATUS, m.ATTACHMENT_KINDS, m.TEST_KINDS, m.GENDERS):
        for v in values:
            assert f"'{v}'" in SCHEMA, f"{v} missing from the phone schema"
