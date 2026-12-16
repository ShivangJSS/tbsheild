"""Master tables (add a district, edit or delete a clinic) and Google Meet rooms made by the server."""
import httpx
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from app import models as m
from app.config import settings
from app.services import google_meet
from tests.test_api_care import register, soon
from tests.test_api_lab import session_db
from tests.test_whatsapp import last, match, on  # noqa: F401  (on is a fixture)


# ---------------------------------------------------------------- districts
def test_a_super_admin_adds_a_district_with_a_three_letter_code(web):
    a = web("sadhana")
    r = a.post("/districts", json={"state_id": "TN", "name": "Tiruchirappalli", "district_id": "try"})
    assert r.status_code == 201 and r.json() == {"district_id": "TRY", "state_id": "TN", "name": "Tiruchirappalli"}
    assert any(d["district_id"] == "TRY" for d in a.get("/districts?state=TN").json())
    assert session_db().scalar(select(m.ActivityLog).where(m.ActivityLog.ref_type == "district", m.ActivityLog.ref_id == "TRY")) is not None

    made = a.post("/districts", json={"state_id": "TN", "name": "  Chennai   North "}).json()     # no code: made from the name; CHN is taken
    assert made["name"] == "Chennai North" and made["district_id"] == "CHE"
    assert a.post("/districts", json={"state_id": "DL", "name": "Shahdara"}).json()["district_id"] == "SHA"

    def code(**kw):
        return a.post("/districts", json={"state_id": "TN", "name": "Vellore", **kw}).json()["code"]
    assert code(district_id="CHN") == "district_code_taken"
    for bad in ("VE", "VELL", "V1L", "VÉL"):
        assert code(district_id=bad) == "bad_district_code", bad
    assert a.post("/districts", json={"state_id": "TN", "name": "chennai"}).json()["code"] == "district_exists"      # same name, any case
    assert a.post("/districts", json={"state_id": "XX", "name": "Nowhere"}).status_code == 404
    assert a.post("/districts", json={"state_id": "TN", "name": "1 2"}).json()["code"] == "district_code_needed"      # no letters to make a code from
    assert web("priya.s").post("/districts", json={"state_id": "TN", "name": "Salem"}).status_code == 403


# ---------------------------------------------------------------- clinics
def test_a_clinic_moves_only_within_its_state(web):
    a = web("sadhana")
    assert a.patch("/facilities/F01", json={"district_id": "MDU"}).json()["district_id"] == "MDU"
    assert a.patch("/facilities/F01", json={"district_id": "CHN", "name": "Renamed Clinic", "coordinator_name": "Anita"}).json()["name"] == "Renamed Clinic"
    r = a.patch("/facilities/F01", json={"district_id": "SDL"})
    assert r.status_code == 409 and r.json()["code"] == "other_state"
    assert a.patch("/facilities/F01", json={"district_id": "NOPE"}).status_code == 404
    assert a.get("/facilities").json()[0]["district_id"] == "CHN"
    assert web("priya.s").patch("/facilities/F01", json={"district_id": "MDU"}).status_code == 403


def test_only_an_unused_clinic_can_be_deleted(web):
    a = web("sadhana")
    new = a.post("/facilities", json={"district_id": "CHN", "name": "Typo Clinic", "facility_type": "Satellite"}).json()["facility_id"]
    assert web("priya.s").delete(f"/facilities/{new}").status_code == 403
    assert a.delete(f"/facilities/{new}").status_code == 204
    assert all(f["facility_id"] != new for f in a.get("/facilities").json())
    assert session_db().scalar(select(m.ActivityLog).where(m.ActivityLog.ref_id == new, m.ActivityLog.action == "Master tables", m.ActivityLog.detail.like("Deleted%")))
    r = a.delete("/facilities/F01")                                                  # has people, doctors and vouchers
    assert r.status_code == 409 and r.json()["code"] == "facility_in_use"
    assert any(f["facility_id"] == "F01" for f in a.get("/facilities").json())
    assert a.delete("/facilities/F99").status_code == 404


# ---------------------------------------------------------------- Google Meet
@pytest.fixture()
def google(monkeypatch):
    """Meet connected, with a fake Google. google.fail = 'token' or 'room' makes that call fail."""
    monkeypatch.setattr(settings, "meet_connected", True)
    monkeypatch.setattr(settings, "google_client_id", "client.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "google_client_secret", SecretStr("client-secret"))
    monkeypatch.setattr(settings, "google_refresh_token", SecretStr("refresh-token"))
    monkeypatch.setitem(google_meet._token, "value", None)
    state = type("G", (), {"fail": None, "calls": [], "rooms": 0})()

    def post(url, **kw):
        state.calls.append(url)
        req = httpx.Request("POST", url)
        if url == google_meet.TOKEN_URL:
            if state.fail == "token":
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."}, request=req)
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3599}, request=req)
        assert kw["headers"]["Authorization"] == "Bearer at" and kw["json"]["config"]["accessType"] == "OPEN"
        if state.fail == "room":
            return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED", "message": "secret detail"}}, request=req)
        state.rooms += 1
        return httpx.Response(200, json={"meetingUri": f"https://meet.google.com/abc-defg-hi{chr(96 + state.rooms)}"}, request=req)
    monkeypatch.setattr(google_meet.httpx, "post", post)
    return state


def book(a, ben, **kw):
    r = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects", "agreed_at": soon(3)} | kw)
    assert r.status_code == 201, r.text
    return r.json()


def test_meet_connected_gives_each_consultation_a_real_room_and_sends_it(web, on, google):
    a = web("priya.s")
    ben = register(a)
    match("consult_link_patient", names=("doctor", "meet_link"))
    c = book(a, ben)
    assert c["meet_link"] == "https://meet.google.com/abc-defg-hia" and c["meet_link_real"]
    assert book(a, register(a, name="Meena Raj", mobile="9840777031"), agreed_at=soon(5))["meet_link"].endswith("hib")
    assert google.calls.count(google_meet.TOKEN_URL) == 1                    # the sign-in is reused
    moved = a.patch(f"/consults/{c['consult_id']}", json={"action": "reschedule", "slot": soon(4, 15)}).json()
    assert moved["meet_link"] == c["meet_link"] and google.rooms == 2         # a new time keeps the room
    pasted = book(a, register(a, name="Kavya Raj", mobile="9840777032"), agreed_at=soon(6), meet_link="https://meet.google.com/xyz-abcd-efg")
    assert pasted["meet_link"].endswith("xyz-abcd-efg") and google.rooms == 2   # a pasted link comes first
    on.tick()
    assert last(ben, "consult_link_patient").delivery_status == "Sent"


@pytest.mark.parametrize("fail", ["token", "room"])
def test_when_google_fails_the_booking_goes_ahead_and_no_placeholder_is_sent(web, on, google, fail, caplog):
    google.fail = fail
    a = web("priya.s")
    ben = register(a)
    match("consult_link_patient", names=("doctor", "meet_link"))
    c = book(a, ben)
    assert not c["meet_link_real"] and "secret" not in str(c) and "revoked" not in str(c)
    on.tick()
    assert not on.sent and last(ben, "consult_link_patient").error_code == "meet_not_connected"
    assert "Google Meet room not made" in caplog.text and "secret detail" not in caplog.text and "refresh-token" not in caplog.text
    google.fail = None                                                       # the coordinator can still paste a link
    added = a.patch(f"/consults/{c['consult_id']}", json={"action": "set_link", "meet_link": "https://meet.google.com/pqr-stuv-wxy"}).json()
    assert added["meet_link_real"]


def test_a_placeholder_is_never_sent_even_with_meet_connected(web, on, monkeypatch):
    """Before: MEET_CONNECTED=true let every link through, also the made-up codes of consultations booked earlier."""
    a = web("priya.s")
    ben = register(a)
    match("consult_link_patient", names=("doctor", "meet_link"))
    book(a, ben)                                                             # Meet off: a placeholder code
    monkeypatch.setattr(settings, "meet_connected", True)
    on.tick()
    assert not on.sent and last(ben, "consult_link_patient").error_code == "meet_not_connected"


def test_meet_connected_needs_the_google_keys():
    from app.config import Settings
    good = dict(database_url="mysql+pymysql://u:p@db/tb", jwt_secret="k" * 40, rate_limit="on", environment="local", _env_file=None)
    keys = dict(google_client_id="c", google_client_secret="s", google_refresh_token="r")
    Settings(**good, meet_connected=True, **keys)
    for missing in keys:
        with pytest.raises(ValidationError, match="MEET_CONNECTED"):
            Settings(**good, meet_connected=True, **{**keys, missing: ""})


# ---------------------------------------------------------------- the gateway's Meet link templates (videocall, linkformeeting)
def test_the_meet_link_goes_to_the_person_and_the_doctor_with_the_gateway_templates(web, on, monkeypatch):
    from tests.test_whatsapp import use_approved
    use_approved(web, monkeypatch)                                  # Meet is off: the matches are allowed, a placeholder is still never sent
    doctor = session_db().get(m.Doctor, "D01")
    monkeypatch.setattr(settings, "whatsapp_test_numbers", f"9840777001,{doctor.mobile}")
    a = web("priya.s")
    ben = register(a, mobile="9840777001")
    c = book(a, ben, agreed_at=soon(3, 11))
    on.tick()
    assert not {"videocall", "linkformeeting"} & {x.template_name for x in on.sent} and last(ben, "consult_link_patient").error_code == "meet_not_connected"
    before = len(on.sent)
    a.patch(f"/consults/{c['consult_id']}", json={"action": "set_link", "meet_link": "https://meet.google.com/abc-defg-hij"}).raise_for_status()
    on.tick()
    sent = {x.template_name: x for x in on.sent[before:]}
    assert set(sent) == {"videocall", "linkformeeting"}, list(sent)
    L = m.MessageLog
    rows = {x.recipient: x for x in session_db().scalars(select(L).where(L.ref_id == c["consult_id"], L.template_id.in_(("consult_link_patient", "consult_link_doctor")), L.delivery_status == "Sent"))}
    when = c["scheduled_at"]
    from app.security import to_local
    from datetime import datetime, timedelta
    start = to_local(datetime.fromisoformat(when.replace("Z", "")))
    assert f"with {doctor.name} on {start:%d %b %Y, %H:%M}. At that time tap this link to join:https://meet.google.com/abc-defg-hij" in rows["beneficiary"].body
    end = start + timedelta(minutes=15)
    assert f"{start:%H:%M}–{end:%H:%M}" in rows["doctor"].body and rows["doctor"].body.count("Lakshmi Narayanan") == 2 and "https://meet.google.com/abc-defg-hij" in rows["doctor"].body
    assert rows["doctor"].recipient_mobile == doctor.mobile
