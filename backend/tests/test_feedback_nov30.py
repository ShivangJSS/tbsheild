"""Changes asked for on 30 Nov 2026: the client's clinic list, reports the person already has, and tests done at home."""
import subprocess
import sys
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import models as m
from app.security import local_today
from scripts import load_facilities as loader

U = lambda: str(uuid.uuid4())  # noqa: E731


# ---------------------------------------------------------------- the client's clinic list
def rows(tmp_path, text):
    f = tmp_path / "clinics.csv"
    f.write_text("﻿" + text, encoding="utf-8")
    return loader.read_rows(str(f))


def test_clinic_list_adds_updates_and_changes_nothing_the_second_time(db, tmp_path):
    before = db.scalar(select(func.count()).select_from(m.Facility))
    data, problems = rows(tmp_path, "Client code,State,District,Clinic name,Type,Coordinator name\n"
                                    "TN-001,Tamil Nadu,Chennai,Anna  Nagar Chest & Diabetes Clinic,apex,\n"
                                    "TN-002,TN,Salem,Salem Chest Clinic,Satellite,Meena R\n"
                                    "TN-003,Tamil Nadu,Salem,Salem Lung Centre,Apex,\n")
    assert problems == [] and len(data) == 3
    changes, problems, extra = loader.load(db, data)
    assert problems == []
    assert db.get(m.Facility, "F01").client_code == "TN-001"                       # matched by district and name, then given its code
    salem = db.scalar(select(m.District).where(m.District.name == "Salem"))
    assert salem.state_id == "TN" and sum(c.startswith("Add district") for c in changes) == 1
    made = db.scalars(select(m.Facility).where(m.Facility.district_id == salem.district_id)).all()
    assert {f.name for f in made} == {"Salem Chest Clinic", "Salem Lung Centre"} and all(f.is_active for f in made)
    assert db.scalar(select(func.count()).select_from(m.Facility)) == before + 2   # nothing removed
    assert any(line.startswith("F02") for line in extra)                            # clinics missing from the file are only listed
    again, problems, _ = loader.load(db, data)
    assert again == [] and problems == []
    data[1]["name"] = "Salem Chest & Allergy Clinic"                                # renamed by the client: found by its code
    again, problems, _ = loader.load(db, data)
    assert problems == [] and len(again) == 1 and "Salem Chest & Allergy Clinic" in again[0]


def test_clinic_list_reports_every_kind_of_unclear_row(db, tmp_path):
    data, problems = rows(tmp_path, "State,District,Clinic name,Type,Client code\n"
                                    "Kerala,Kochi,Some Clinic,Apex,\n"
                                    "Tamil Nadu,Chenai,Typing Mistake Clinic,Apex,\n"
                                    "Tamil Nadu,Chennai,Wrong Type Clinic,Big,\n"
                                    "Tamil Nadu,Chennai,Twice Clinic,Apex,X1\n"
                                    "Tamil Nadu,Chennai,twice clinic,Apex,X2\n"
                                    "Tamil Nadu,Madurai,Other Clinic,Apex,x1\n"
                                    "Tamil Nadu,Chennai,Adyar Multispeciality Hospitals,Apex,\n")
    assert problems == []
    _, problems, _ = loader.load(db, data)
    text = "\n".join(problems)
    for part in ("Row 2: the state 'Kerala'", "Row 3: district 'Chenai' is very close to 'Chennai'", "Row 4: the type must be", "Row 6: twice clinic in Chennai is also in row 5",
                 "Row 7: client code x1 is also in row 5", "Row 8: 'Adyar Multispeciality Hospitals' is very close"):
        assert part in text, f"{part} missing from:\n{text}"


def test_clinic_list_never_moves_a_clinic_or_takes_another_code(db, tmp_path):
    db.get(m.Facility, "F01").client_code = "C1"
    db.get(m.Facility, "F02").client_code = "C2"
    db.flush()
    data, _ = rows(tmp_path, "State,District,Clinic name,Type,Client code\n"
                             "Tamil Nadu,Madurai,Anna Nagar Chest & Diabetes Clinic,Apex,C1\n"
                             "Tamil Nadu,Chennai,Adyar Multispeciality Hospital,Apex,C9\n")
    _, problems, _ = loader.load(db, data)
    assert "another district" in problems[0] and "already has the client code C2" in problems[1]
    assert db.get(m.Facility, "F01").district_id == "CHN" and db.get(m.Facility, "F02").client_code == "C2"


def test_clinic_list_file_problems(tmp_path):
    assert "Column missing: district, clinic name" in rows(tmp_path, "State,Type\nTamil Nadu,Apex\n")[1][0]
    assert "no clinics" in rows(tmp_path, "State,District,Clinic name,Type\n,,,\n")[1][0]
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"State,District\n\xff\xfe\xfa")
    assert "CSV UTF-8" in loader.read_rows(str(bad))[1][0]


def test_clinic_list_only_checks_unless_asked_to_save(engine, tmp_path):
    from sqlalchemy.orm import Session

    from app.config import settings
    f = tmp_path / "clinics.csv"
    f.write_text("State,District,Clinic name,Type\nTamil Nadu,Vellore,Vellore Test Clinic,Apex\n", encoding="utf-8")
    import os
    env = {**os.environ, "DATABASE_URL": settings.test_database_url}
    r = subprocess.run([sys.executable, "scripts/load_facilities.py", str(f)], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "CHECK ONLY: nothing saved" in r.stdout and "Add clinic Vellore Test Clinic" in r.stdout, r.stdout + r.stderr
    with Session(engine) as s:
        assert s.scalar(select(m.District).where(m.District.name == "Vellore")) is None
    assert subprocess.run([sys.executable, "scripts/load_facilities.py", str(f), "--aply"], capture_output=True, env=env).returncode == 2   # a mistyped option does nothing


def test_client_code_is_unique_and_can_be_cleared(web):
    a = web("sadhana")
    assert a.patch("/facilities/F01", json={"client_code": " TN-01 "}).json()["client_code"] == "TN-01"
    r = a.post("/facilities", json={"district_id": "CHN", "name": "Second Clinic", "facility_type": "Apex", "client_code": "tn-01"})
    assert r.status_code == 409 and r.json()["code"] == "client_code_taken"
    assert a.patch("/facilities/F01", json={"client_code": "TN-01"}).status_code == 200            # its own code again is fine
    assert a.patch("/facilities/F01", json={"client_code": ""}).json()["client_code"] is None
    assert next(f for f in a.get("/web/data").json()["facilities"] if f["id"] == "F02")["clientCode"] == ""


def test_a_users_clinic_is_in_their_state_and_fills_the_form(web):
    a = web("sadhana")
    hashita = next(u for u in a.get("/users").json() if u["username"] == "hashita")
    other = "F06" if hashita["scope_state_id"] == "TN" else "F01"
    mine = "F01" if hashita["scope_state_id"] == "TN" else "F06"
    r = a.patch(f"/users/{hashita['user_id']}", json={"facility_id": other})
    assert r.status_code == 422 and r.json()["code"] == "facility_other_state"
    assert a.patch(f"/users/{hashita['user_id']}", json={"facility_id": mine}).status_code == 200
    h = web("hashita")
    data = h.get("/web/data").json()
    assert data["me"]["facility"] == mine and len(data["facilities"]) > 1                          # filled in, not locked: other clinics stay available


# ---------------------------------------------------------------- reports the person already has
PDF = b"%PDF-1.4\n" + b"x" * 300 + b"\n%%EOF\n"
JPG = b"\xff\xd8\xff\xe0" + b"0" * 500 + b"\xff\xd9"


@pytest.fixture()
def uploads(monkeypatch, tmp_path):
    from app.services import files
    monkeypatch.setattr(files, "UPLOADS", tmp_path)
    return tmp_path


def send(c, ben, title="Chest X-ray, Oct 2026", data=PDF, name="report.pdf", client_uuid=None):
    return c.post(f"/beneficiaries/{ben}/documents", data={"title": title, "client_uuid": client_uuid or U()}, files={"file": (name, data, "application/octet-stream")})


def stored(folder):
    return [p for p in folder.rglob("*") if p.is_file()]


def test_document_is_uploaded_listed_opened_and_removed(web, uploads):
    a = web("sadhana")
    status = a.get("/beneficiaries/BEN-0016").json()["status"]
    r = send(a, "BEN-0016", title="  Chest X-ray,\n Oct 2026 ", name="../../etc/passwd")
    assert r.status_code == 201 and r.json()["title"] == "Chest X-ray, Oct 2026" and r.json()["mime_type"] == "application/pdf" and "file_path" not in r.json()
    second = send(a, "BEN-0016", title="IGRA <b>report</b>", data=JPG).json()
    assert second["mime_type"] == "image/jpeg"                                              # decided from the content, not from the name
    listed = a.get("/beneficiaries/BEN-0016/documents").json()
    assert [d["title"] for d in listed] == ["IGRA <b>report</b>", "Chest X-ray, Oct 2026"] and listed[0]["uploaded_by"]
    assert len(stored(uploads)) == 2 and all(p.parent == uploads / "documents" / "BEN-0016" and len(p.stem) == 32 for p in stored(uploads))
    got = a.get(f"/documents/{r.json()['document_id']}")
    assert got.content == PDF and got.headers["content-type"] == "application/pdf" and "no-store" in got.headers["cache-control"]
    assert a.delete(f"/documents/{second['document_id']}").status_code == 204
    assert a.get(f"/documents/{second['document_id']}").status_code == 404 and a.delete(f"/documents/{second['document_id']}").status_code == 404
    assert len(a.get("/beneficiaries/BEN-0016/documents").json()) == 1 and len(stored(uploads)) == 2      # hidden, not erased
    assert a.get("/beneficiaries/BEN-0016").json()["status"] == status                      # a document changes nothing else
    details = " ".join(x["detail"] or "" for x in a.get("/activity?size=20").json()["items"])
    assert "Opened a document" in details and "Removed a document" in details and "X-ray, Oct" not in details


def test_document_files_and_titles_are_checked(web, uploads):
    a = web("sadhana")
    for data in (b"hello, this is text" * 20, b"MZ" + b"0" * 400, PDF[:50], JPG[:-2], b"", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>" * 5):
        r = send(a, "BEN-0016", data=data)
        assert r.status_code == 422, data[:20]
    for title in ("", "ab", "   a   ", "x" * 81):
        assert send(a, "BEN-0016", title=title).status_code == 422, title
    assert send(a, "BEN-0016", client_uuid="not-an-id").status_code == 422
    big = b"%PDF-1.4\n" + b"0" * (10 * 1024 * 1024) + b"\n%%EOF"
    assert send(a, "BEN-0016", data=big).status_code == 413
    assert send(a, "BEN-9999").status_code == 404
    assert stored(uploads) == []                                                            # nothing is kept from a refused upload


def test_document_sent_twice_is_stored_once(web, uploads):
    a, one = web("sadhana"), U()
    first = send(a, "BEN-0016", client_uuid=one).json()
    again = send(a, "BEN-0016", client_uuid=one)
    assert again.status_code == 201 and again.json()["document_id"] == first["document_id"] and again.json()["duplicate"] is True
    assert send(a, "BEN-0015", client_uuid=one).json()["code"] == "upload_id_used"           # the same id for someone else
    assert len(stored(uploads)) == 1
    a.delete(f"/documents/{first['document_id']}")
    assert send(a, "BEN-0016", client_uuid=one).json()["code"] == "upload_id_used"


def test_document_limit_for_each_person(web, uploads):
    a = web("sadhana")
    ids = [send(a, "BEN-0016", title=f"Report {i}").json()["document_id"] for i in range(10)]
    assert send(a, "BEN-0016").json()["code"] == "too_many_files"
    a.delete(f"/documents/{ids[0]}")
    assert send(a, "BEN-0016").status_code == 201


def test_documents_stay_within_the_users_state_and_role(web, lab, uploads):
    a = web("sadhana")
    doc = send(a, "BEN-0001").json()["document_id"]                                          # Tamil Nadu
    delhi = web("jothi")
    assert send(delhi, "BEN-0001").status_code == 404 and delhi.get("/beneficiaries/BEN-0001/documents").status_code == 404
    assert delhi.get(f"/documents/{doc}").status_code == 404 and delhi.delete(f"/documents/{doc}").status_code == 404
    lab_user = lab("ramesh.lab")
    assert lab_user.get(f"/documents/{doc}").status_code == 403 and send(lab_user, "BEN-0001").status_code == 403
    del a.headers["X-CSRF-Token"]
    assert send(a, "BEN-0001").status_code == 403                                            # no CSRF token, no upload


def test_file_is_removed_when_its_record_cannot_be_saved(web, uploads, monkeypatch):
    from app.routers import documents
    a = web("sadhana")

    def fail(*_, **__):
        raise RuntimeError("database problem")
    monkeypatch.setattr(documents, "audit", fail)
    with pytest.raises(RuntimeError):
        send(a, "BEN-0016")
    assert stored(uploads) == []


# ---------------------------------------------------------------- tests done at home
HOME = "14 Second Street, Anna Nagar, Chennai 600040"
PERSON = {"facility_id": "F01", "name": "Home Visit Person", "age": 40, "gender": "F", "mobile": "9840555001", "ben_type": "HR", "consent_given": True}


def day(n=0):
    return (local_today() + timedelta(days=n)).isoformat()


def person(a, **kw):
    r = a.post("/beneficiaries", json=PERSON | {"test_location": "Home", "address": HOME} | kw)
    assert r.status_code == 201, r.text
    return r.json()["beneficiary_id"]


def web_labs(a):
    return a.get("/labs").json()


def allow_home(a, *pairs):
    labs = {x["lab_id"]: x["name"] for x in web_labs(a)}
    assert a.put("/settings", json={"values": {"homeVisitLabs": ", ".join(labs[i] for i in dict.fromkeys(i for i, _ in pairs))}}).status_code == 200
    for lab_id, test_id in pairs:
        assert a.put(f"/labs/{lab_id}/tests/{test_id}", json={"home_visit": True}).status_code == 200


def issue(a, ben, *items, **kw):
    return a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": t, "lab_id": lab_id, **x} for t, lab_id, x in items]} | kw)


def messages(a, ben):
    return [(x["template_id"], x["body"]) for x in a.get(f"/messages?beneficiary={ben}&size=50").json()["items"]]


def last_message(a, ben):
    rows_ = a.get(f"/messages?beneficiary={ben}&size=50").json()["items"]
    newest = max(rows_, key=lambda x: x["message_id"])
    return newest["template_id"], newest["body"]


def on_phone(p, voucher_id, since=None):
    d = p.get("/lab/sync" + (f"?since={since}" if since else "")).json()
    return next((v for v in d["vouchers"] if v["voucher_id"] == voucher_id), None), d


def test_registration_keeps_the_choice_and_needs_an_address_for_home(web):
    a = web("sadhana")
    for address in (None, "", "   ", "Short", "a  \n  b  \t c"):
        r = a.post("/beneficiaries", json=PERSON | {"test_location": "Home", "address": address})
        assert r.status_code == 422 and "full address" in r.text, address
    assert a.post("/beneficiaries", json=PERSON | {"test_location": "Clinic"}).status_code == 422
    ben = person(a, address="  " + HOME.replace(", Chennai", ",\n Chennai") + " ")
    b = a.get(f"/beneficiaries/{ben}").json()
    assert b["test_location"] == "Home" and b["address"] == HOME
    plain = a.post("/beneficiaries", json=PERSON | {"mobile": "9840555002"}).json()           # as older callers send it
    assert plain["test_location"] is None and plain["address"] is None
    row = next(x for x in a.get("/web/data?parts=beneficiaries").json()["beneficiaries"] if x["id"] == ben)
    assert row["testLocation"] == "Home" and row["address"] == HOME
    assert a.patch(f"/beneficiaries/{plain['beneficiary_id']}", json={"test_location": "Home"}).json()["code"] == "home_address_required"
    assert a.patch(f"/beneficiaries/{ben}", json={"address": "x"}).json()["code"] == "home_address_required"
    assert a.patch(f"/beneficiaries/{ben}", json={"test_location": "Lab"}).json()["test_location"] == "Lab"


def test_home_and_lab_for_different_tests_of_one_person(web):
    a = web("sadhana")
    ben = person(a)
    no = issue(a, ben, ("IGRA", "L02", {"visit_mode": "Home"}))
    assert no.status_code == 409 and no.json()["code"] == "home_visit_not_offered"           # off for every lab until switched on
    assert a.get("/labs/available?test=IGRA&facility=F01&visit_mode=Home").json() == []
    allow_home(a, ("L02", "IGRA"))
    assert [x["lab_id"] for x in a.get("/labs/available?test=IGRA&facility=F01&visit_mode=Home").json()] == ["L02"]
    assert len(a.get("/labs/available?test=IGRA&facility=F01").json()) > 1
    assert a.get("/web/data").json()["labHome"] == {"L02": ["IGRA"]}

    r = issue(a, ben, ("CXR", "L01", {}), ("IGRA", "L02", {"visit_mode": "Home", "visit_on": day(3)}))
    assert r.status_code == 201, r.text
    cxr, igra = r.json()["vouchers"]
    assert (cxr["visit_mode"], cxr["visit_address"], cxr["visit_on"]) == ("Lab", None, None)
    assert (igra["visit_mode"], igra["visit_address"], igra["visit_on"]) == ("Home", HOME, day(3))
    sent = dict(messages(a, ben))
    assert "Please go to" in sent["voucher_issued"] and "at your home (preferred date:" in sent["voucher_issued_home"]
    assert all(HOME not in body and "{{" not in body for body in sent.values())               # no address, and nothing left to fill in
    a.patch(f"/beneficiaries/{ben}", json={"address": "99 New Road, Velachery, Chennai"})
    assert a.get(f"/vouchers/{igra['voucher_id']}").json()["visit_address"] == HOME           # the booked visit stays where it was
    homes = a.get("/vouchers?visit_mode=Home&size=100").json()["items"]
    assert [v["voucher_id"] for v in homes] == [igra["voucher_id"]]
    row = next(v for v in a.get("/web/data?parts=vouchers").json()["vouchers"] if v["id"] == igra["voucher_id"])
    assert (row["visitMode"], row["visitAddress"], row["visitOn"]) == ("Home", HOME, day(3))
    a.post(f"/vouchers/{igra['voucher_id']}/resend")
    assert last_message(a, ben)[0] == "voucher_issued_home"
    details = " ".join(x["detail"] or "" for x in a.get("/activity?size=50").json()["items"])
    assert HOME not in details and "99 New Road" not in details


def test_home_visit_details_are_checked(web):
    a = web("sadhana")
    allow_home(a, ("L02", "IGRA"))
    ben = person(a, test_location="Lab", address=None)
    assert issue(a, ben, ("IGRA", "L02", {"visit_mode": "Home"})).json()["code"] == "home_address_required"
    for d in (day(-1), day(16)):
        assert issue(a, ben, ("IGRA", "L02", {"visit_mode": "Home", "visit_on": d}), visit_address=HOME).json()["code"] == "bad_visit_date"
    assert issue(a, ben, ("CXR", "L01", {"visit_on": day(1)})).json()["code"] == "bad_visit_date"
    assert issue(a, ben, ("IGRA", "L02", {"visit_mode": "Van"})).status_code == 422
    assert a.get(f"/vouchers?beneficiary={ben}").json()["total"] == 0                        # a refused request issues nothing
    ok = issue(a, ben, ("IGRA", "L02", {"visit_mode": "Home", "visit_on": day(15)}), visit_address=HOME)
    assert ok.status_code == 201 and ok.json()["vouchers"][0]["visit_address"] == HOME


def test_one_bad_test_means_no_voucher_is_issued(web):
    a = web("sadhana")
    ben = person(a)
    r = issue(a, ben, ("CXR", "L01", {}), ("IGRA", "L02", {"visit_mode": "Home"}))
    assert r.json()["code"] == "home_visit_not_offered" and a.get(f"/vouchers?beneficiary={ben}").json()["total"] == 0


def test_unused_voucher_switches_between_lab_and_home(web, phone):
    a = web("sadhana")
    allow_home(a, ("L10", "IGRA"))
    ben = person(a)
    vid = issue(a, ben, ("IGRA", "L02", {})).json()["vouchers"][0]["voucher_id"]
    old = phone("divya.lab")
    assert a.get("/users").status_code == 200
    _, first = on_phone(old, vid)
    lab_id = first["lab"]["lab_id"]
    change = lambda **kw: a.post(f"/vouchers/{vid}/change-visit", json=kw)  # noqa: E731
    assert change(visit_mode="Home").json()["code"] == "home_visit_not_offered"               # its present lab does not go to homes
    assert change(visit_mode="Lab").json()["code"] == "no_change"
    r = change(visit_mode="Home", lab_id="L10", visit_on=day(2))
    assert r.status_code == 200 and r.json()["lab"]["lab_id"] == "L10" and r.json()["visit_address"] == HOME
    template, body = last_message(a, ben)
    assert template == "voucher_visit_changed" and "at your home (preferred date:" in body and HOME not in body and "{{" not in body
    if lab_id == "L02":
        assert vid in on_phone(old, vid, first["cursor"])[1]["removed_voucher_ids"]           # the first lab's phone drops it
    assert a.get(f"/vouchers/{vid}").json()["lab_changes"][0]["to_lab_id"] == "L10"
    assert change(visit_mode="Home", visit_on=day(2)).json()["code"] == "no_change"
    assert change(visit_mode="Home", visit_on=day(4)).json()["visit_on"] == day(4)
    assert a.post(f"/vouchers/{vid}/change-lab", json={"lab_id": "L02"}).json()["code"] == "home_visit_not_offered"
    allow_home(a, ("L02", "IGRA"))
    assert a.post(f"/vouchers/{vid}/change-lab", json={"lab_id": "L02"}).status_code == 200
    assert last_message(a, ben)[0] == "voucher_lab_changed_home"
    back = change(visit_mode="Lab").json()
    assert (back["visit_mode"], back["visit_address"], back["visit_on"]) == ("Lab", None, None)
    assert "Please go to" in last_message(a, ben)[1]
    a.post(f"/vouchers/{vid}/cancel", json={"reason": "Not needed"})
    assert change(visit_mode="Home").json()["code"] == "voucher_not_unused"
    assert web("jothi").post(f"/vouchers/{vid}/change-visit", json={"visit_mode": "Lab"}).status_code == 404


def test_home_visit_switch_and_test_switch_do_not_change_each_other(web, phone):
    a = web("sadhana")
    allow_home(a, ("L01", "CXR"))
    ben = person(a)
    vid = issue(a, ben, ("CXR", "L01", {"visit_mode": "Home"})).json()["vouchers"][0]["voucher_id"]
    p = phone("ramesh.lab")
    p.put("/lab/tests/CXR", json={"doing_now": False})
    p.put("/lab/tests/CXR", json={"doing_now": True})
    cxr = lambda: next(t for t in a.get("/labs/L01/tests").json() if t["test_id"] == "CXR")  # noqa: E731
    assert cxr() == {"test_id": "CXR", "doing_now": True, "home_visit": True}                 # the lab's own switch left home visits alone
    assert a.put("/labs/L01/tests/CXR", json={}).status_code == 422
    off = a.put("/labs/L01/tests/CXR", json={"home_visit": False}).json()
    assert off["doing_now"] is True and off["unused_vouchers_at_this_lab"] == 1
    assert a.get(f"/vouchers/{vid}").json()["lab_stopped_test"] is True                       # shown as needing a change
    assert web("jothi").put("/labs/L01/tests/CXR", json={"home_visit": True}).status_code == 403


def contact(v):
    return v["visit_address"], v["contact_mobile"]


def test_lab_sees_address_and_number_only_while_the_visit_is_to_be_made(web, phone):
    a = web("sadhana")
    allow_home(a, ("L01", "CXR"))
    ben = person(a)
    home = issue(a, ben, ("CXR", "L01", {"visit_mode": "Home", "visit_on": day(1)})).json()["vouchers"][0]
    other = person(a, mobile="9840555003", test_location="Lab")                              # has an address, but goes to the lab
    at_lab = issue(a, other, ("CXR", "L01", {})).json()["vouchers"][0]["voucher_id"]
    p = phone("ramesh.lab")
    vid = home["voucher_id"]
    v, _ = on_phone(p, vid)
    assert contact(v) == (HOME, PERSON["mobile"]) and v["visit_mode"] == "Home" and v["visit_on"] == day(1) and v["mobile_masked"].endswith("5001")
    assert contact(on_phone(p, at_lab)[0]) == (None, None)
    assert contact(p.post("/lab/vouchers/verify", json={"code": home["qr_payload"]}).json()) == (HOME, PERSON["mobile"])
    done = p.post(f"/lab/vouchers/{vid}/test-done", json={}).json()
    assert contact(done) == (None, None) and done["visit_mode"] == "Home"                     # the visit is over
    assert contact(on_phone(p, vid)[0]) == (None, None)
    assert all(contact(x) == (None, None) for x in p.get("/lab/pending").json() + p.get("/lab/history").json())


def test_another_lab_never_sees_a_home_visit(web, phone):
    a = web("sadhana")
    allow_home(a, ("L02", "IGRA"))
    ben = person(a)
    v = issue(a, ben, ("IGRA", "L02", {"visit_mode": "Home"})).json()["vouchers"][0]
    p = phone("ramesh.lab")
    r = p.post("/lab/vouchers/verify", json={"code": v["qr_payload"]})
    assert r.json()["code"] == "other_lab" and HOME not in r.text and PERSON["mobile"] not in r.text
    assert on_phone(p, v["voucher_id"])[0] is None


def test_contact_rule_for_every_state(db):
    """Skin tests keep the contact details until the reading, because someone must go back to the home."""
    from app.services.lab import needs_home_contact

    def v(test, status, days=5, mode="Home"):
        return m.Voucher(test_id=test, status=status, visit_mode=mode, valid_till=local_today() + timedelta(days=days))
    assert needs_home_contact(db, v("IGRA", "Issued")) and needs_home_contact(db, v("IGRA", "Issued", days=0))
    assert not needs_home_contact(db, v("IGRA", "Issued", days=-1))                           # ended, even before the nightly job marks it
    for skin in ("TST", "CYTB"):
        assert needs_home_contact(db, v(skin, "Report pending", days=-1)), skin               # the reading may fall after the voucher's last day
        assert not needs_home_contact(db, v(skin, "Used"))
    for test in ("IGRA", "CXR"):
        assert not needs_home_contact(db, v(test, "Report pending"))
    for status in ("Cancelled", "Expired", "Used"):
        assert not needs_home_contact(db, v("TST", status)), status
    assert not needs_home_contact(db, v("TST", "Issued", mode="Lab"))


def test_cancelled_and_switched_vouchers_lose_the_contact_at_the_next_sync(web, phone):
    a = web("sadhana")
    allow_home(a, ("L01", "CXR"))
    p = phone("ramesh.lab")
    for n, action in enumerate((("cancel", {"reason": "Not needed"}), ("change-visit", {"visit_mode": "Lab"}))):
        ben = person(a, mobile=f"984055501{n}")
        vid = issue(a, ben, ("CXR", "L01", {"visit_mode": "Home"})).json()["vouchers"][0]["voucher_id"]
        v, d = on_phone(p, vid)
        assert contact(v)[0] == HOME
        assert a.post(f"/vouchers/{vid}/{action[0]}", json=action[1]).status_code == 200
        changed, _ = on_phone(p, vid, d["cursor"])
        assert changed is not None and contact(changed) == (None, None), action


def test_the_database_refuses_half_filled_home_visits(db):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    for change in ("visit_mode = 'Home'", "visit_mode = 'Home', visit_address = '   '", "visit_address = 'Somewhere far away'", "visit_on = '2026-12-01'", "visit_mode = 'Van'"):
        with pytest.raises(DBAPIError), db.begin_nested():
            db.execute(text(f"UPDATE voucher SET {change} WHERE voucher_id = 'VCH-26-0101'"))


# ---------------------------------------------------------------- bulk import
def upload(a, header, *lines):
    import csv
    import io
    out = io.StringIO()
    csv.writer(out).writerows([header, *lines])
    return a.post("/imports", files={"file": ("people.csv", out.getvalue().encode(), "text/csv")}).json()


def test_import_takes_the_new_columns_and_still_takes_older_files(web):
    from app.routers.reports import HEAD
    a = web("sadhana")
    line = lambda name, mob, *more: [name, 40, "F", mob, "Tamil", "HR", "", "", "", "F01", "Yes", "", *more]  # noqa: E731
    assert a.get("/imports/template").text.splitlines()[0].rstrip().endswith("Test at (Lab / Home),Home address")
    r = upload(a, HEAD, line("Goes Lab", "9840666001", "lab", ""), line("Stays Home", "9840666002", "HOME", HOME), line("No Choice", "9840666003", "", ""),
               line("No Address", "9840666004", "Home", "near"), line("Odd Place", "9840666005", "Van", ""))
    assert r["rows_ready"] == 3 and r["rows_with_issues"] == 2
    issues = {x["name"]: " ".join(x["issues"]) for x in r["rows"]}
    assert "full address" in issues["No Address"] and "Lab or Home" in issues["Odd Place"]
    a.post(f"/imports/{r['import_id']}/commit")
    saved = {b["name"]: (b["testLocation"], b["address"]) for b in a.get("/web/data?parts=beneficiaries").json()["beneficiaries"]}
    assert saved["Goes Lab"] == ("Lab", "") and saved["Stays Home"] == ("Home", HOME) and saved["No Choice"] == (None, "")
    assert "near" in a.get(f"/imports/{r['import_id']}/errors").text

    old = upload(a, HEAD[:12], line("Older File", "9840666006"))
    assert old["rows_ready"] == 1
    notes = upload(a, HEAD[:12] + ["My notes"], line("Own Notes", "9840666007", "call after 5"))   # a column of their own is not read as a place
    assert notes["rows_ready"] == 1


def test_import_saves_the_same_person_with_the_other_type(web):
    """Allowed since 25 Nov: the check passed the row, but the import itself left the person out without saying so."""
    from app.routers.reports import HEAD
    a = web("sadhana")
    person(a, name="Both Types", mobile="9840666010")                                        # registered as high-risk
    r = upload(a, HEAD, ["Both Types", 40, "F", "9840666010", "Tamil", "HHC", "", "", "", "F01", "Yes", "", "", ""])
    assert r["rows_ready"] == 1 and a.post(f"/imports/{r['import_id']}/commit").json()["imported"] == 1
