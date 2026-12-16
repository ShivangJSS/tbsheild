"""Teleconsultation on WhatsApp with the provider's approved templates (sheet of 15 Dec 2026): the doctor is asked for times,
taps "Not available", is asked after the call how it went, taps Completed or No-show; the person is thanked, can ask to
reschedule, and gets the prescription message."""
from datetime import timedelta

from sqlalchemy import select, update

from app import jobs
from app import models as m
from app.config import settings
from app.routers.consults import plain_doctor
from app.security import utcnow
from tests.test_api_care import register, soon
from tests.test_api_lab import session_db
from tests.test_whatsapp import ME, call, last, on, tap, use_approved  # noqa: F401  (on is a fixture)

L = m.MessageLog


def setup(web, monkeypatch):
    use_approved(web, monkeypatch)
    doctor = session_db().get(m.Doctor, "D01")
    monkeypatch.setattr(settings, "whatsapp_test_numbers", f"{ME},{doctor.mobile}")
    return web("priya.s"), doctor


def doctor_tap(api, msg, button, event, mobile):
    assert call(api, {"type": "button", "event_id": event, "answers": msg.provider_message_id, "from": mobile, "button": button}).status_code == 200


def consult(cid):
    return session_db().get(m.Teleconsult, cid)


def tasks(ben):
    return session_db().scalars(select(m.Task).where(m.Task.beneficiary_id == ben, m.Task.status == "Open").order_by(m.Task.task_id)).all()


def call_was_held(cid, minutes=40):
    """The API books only future times; the call is moved back so that it has taken place."""
    s = session_db()
    s.execute(update(m.Teleconsult).where(m.Teleconsult.consult_id == cid).values(scheduled_at=(utcnow() - timedelta(minutes=minutes)).replace(second=0, microsecond=0)))
    s.commit()


def ask_outcome(on, ben, cid):
    s = session_db(); assert jobs.send_consult_outcome_asks(s) == 1; s.commit()
    s = session_db(); assert jobs.send_consult_outcome_asks(s) == 0; s.commit()           # once only
    on.tick()
    ask = last(ben, "consult_outcome_ask")
    assert ask.delivery_status == "Sent" and ask.recipient == "doctor" and ask.ref_id == cid, (ask.delivery_status, ask.error_code)
    return ask


def test_the_doctor_is_asked_for_times_and_can_say_not_available(web, api, on, monkeypatch):
    a, doctor = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects"}).json()["consult_id"]
    on.tick()
    ask = last(ben, "consult_doctor_times")
    out = next(x for x in on.sent if x.template_name == "sharingtime")
    assert ask.delivery_status == "Sent" and out.to == doctor.mobile and "Requested by coordinator. Please share up to 3 times" in ask.body and "Side effects" in ask.body
    doctor_tap(api, ask, "Not available", "d1", ME)                         # from another number: unclear, a call; nothing changes
    assert consult(cid).status == "Awaiting doctor" and [t.title.startswith("Unclear WhatsApp reply") for t in tasks(ben)] == [True]
    assert not session_db().scalars(select(L).where(L.template_id == "consult_unavailable_reply")).all()
    doctor_tap(api, ask, "Not available", "d2", doctor.mobile)
    assert consult(cid).status == "Awaiting doctor"                         # the coordinator chooses another doctor or asks again
    assert [t.kind for t in tasks(ben)][1:] == ["Teleconsultation"] and "not available" in tasks(ben)[1].title
    on.tick()
    reply = last(ben, "consult_unavailable_reply")
    assert reply.delivery_status == "Sent" and reply.recipient_mobile == doctor.mobile and reply.body.startswith("Noted. Coordinator ") and "will arrange another doctor or time" in reply.body
    doctor_tap(api, ask, "Not available", "d3", doctor.mobile)              # tapped again: no second answer
    assert len(session_db().scalars(select(L).where(L.template_id == "consult_unavailable_reply")).all()) == 1
    events = [e.text for e in session_db().scalars(select(m.ConsultEvent).where(m.ConsultEvent.consult_id == cid))]
    assert any("Not available" in t for t in events)


def test_share_my_times_asks_the_coordinator_to_call_the_doctor(web, api, on, monkeypatch):
    a, doctor = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects"}).json()["consult_id"]
    on.tick()
    doctor_tap(api, last(ben, "consult_doctor_times"), "Share my times", "s1", doctor.mobile)
    assert consult(cid).status == "Awaiting doctor" and "call the doctor and enter the times" in tasks(ben)[0].title
    assert not session_db().scalars(select(L).where(L.ref_id == cid, L.recipient == "doctor", L.template_id != "consult_doctor_times")).all()   # no promise is made to the doctor


def test_after_the_call_the_doctor_marks_it_completed_and_the_person_is_thanked(web, api, on, monkeypatch):
    a, doctor = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects", "agreed_at": soon(1),
                                    "meet_link": "https://meet.google.com/abc-defg-hij"}).json()["consult_id"]
    s = session_db(); assert jobs.send_consult_outcome_asks(s) == 0; s.commit()             # not before the call
    call_was_held(cid)
    ask = ask_outcome(on, ben, cid)
    assert ask.body == f"How did the consultation with {session_db().get(m.Beneficiary, ben).name} go?"
    doctor_tap(api, ask, "Completed", "c1", doctor.mobile)
    assert consult(cid).status == "Completed"
    on.tick()
    done, thanks = last(ben, "consult_completed_reply"), last(ben, "consult_thanks")
    assert done.delivery_status == "Sent" and done.recipient_mobile == doctor.mobile and done.body.startswith("Thank you, Doctor. Saved in the MIS")
    assert thanks.delivery_status == "Sent" and thanks.recipient == "beneficiary"
    assert f"Thank you for speaking with Dr. {plain_doctor(doctor.name)} today." in thanks.body and "Dr. Dr." not in thanks.body
    doctor_tap(api, ask, "No-show", "c2", doctor.mobile)                    # a later, different tap changes nothing
    assert consult(cid).status == "Completed" and not tasks(ben)
    # a prescription after the call: the approved message, with a tap that asks staff to share the file
    rx = {"regimen_id": "3HP", "weight_kg": 58, "medicines": [["Isoniazid + Rifapentine FDC 300/300 mg", "3 tablets", "Once a week", "12 weeks"]], "advice": ["Take after food"]}
    assert a.post(f"/consults/{cid}/prescription", json=rx).status_code == 201
    on.tick()
    sent = last(ben, "eprescription")
    assert sent.delivery_status == "Sent" and "here is your prescription from" in sent.body and any(x.template_name == "eprescription" for x in on.sent)
    tap(api, sent, "Download", "c3")
    assert "prescription file" in tasks(ben)[0].title


def test_a_no_show_is_recorded_and_the_coordinator_is_asked_to_call(web, api, on, monkeypatch):
    a, doctor = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects", "agreed_at": soon(1)}).json()["consult_id"]
    call_was_held(cid)
    ask = ask_outcome(on, ben, cid)
    doctor_tap(api, ask, "No-show", "n1", doctor.mobile)
    assert consult(cid).status == "No-show"
    assert [t.kind for t in tasks(ben)] == ["Call back"] and "did not join" in tasks(ben)[0].title
    on.tick()
    reply = last(ben, "consult_no_show_reply")
    assert reply.delivery_status == "Sent" and reply.body.endswith(f"will call {session_db().get(m.Beneficiary, ben).name} and reschedule.")
    assert last(ben, "consult_thanks") is None


def test_no_question_when_the_outcome_is_already_recorded(web, on, monkeypatch):
    a, _ = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects", "agreed_at": soon(1)}).json()["consult_id"]
    call_was_held(cid)
    assert a.patch(f"/consults/{cid}", json={"action": "complete", "duration_min": 12}).status_code == 200
    s = session_db(); assert jobs.send_consult_outcome_asks(s) == 0; s.commit()
    on.tick()
    assert last(ben, "consult_thanks").delivery_status == "Sent"                       # completed in the screens: thanked too, once
    assert len(session_db().scalars(select(L).where(L.template_id == "consult_thanks", L.ref_id == cid)).all()) == 1


def test_the_person_can_ask_to_reschedule_from_the_link_message(web, api, on, monkeypatch):
    a, _ = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects", "agreed_at": soon(2),
                                    "meet_link": "https://meet.google.com/abc-defg-hij"}).json()["consult_id"]
    on.tick()
    link = last(ben, "consult_link_patient")
    tap(api, link, "Join video call", "r1")
    assert not tasks(ben)                                                     # the link is in the text; nothing to do
    tap(api, link, "Reschedule", "r2")
    assert [t.kind for t in tasks(ben)] == ["Call back"] and cid in tasks(ben)[0].title and consult(cid).status == "Scheduled"


def test_teleconsultation_buttons_fit_only_their_own_message(web, monkeypatch):
    from app.services import whatsapp as wa
    admin = web("sadhana")

    def put(ours, theirs, names, buttons):
        return admin.put(f"/provider-templates/{ours}/English", json={"provider_name": theirs, "approved_body": wa.catalogue()[theirs]["body"], "value_names": names,
                                                                      "buttons": buttons, "is_approved": True, "signed_off_by": "REACH", "is_active": True})
    r = put("consult_link_doctor", "consult_outcome_ask_u", ["name"], {"Completed": "consult_done", "No-show": "consult_no_show"})
    assert r.status_code == 422 and "another teleconsultation message" in r.json()["detail"]
    r = put("consult_outcome_ask", "consult_outcome_ask_u", ["name"], {"Completed": "consult_done"})
    assert r.status_code == 422 and "Set the buttons for: consult no show." in r.json()["detail"]
    assert put("consult_outcome_ask", "consult_outcome_ask_u", ["name"], {"Completed": "consult_done", "No-show": "consult_no_show"}).status_code == 200


def test_the_doctor_name_loses_only_a_leading_dr():
    assert [plain_doctor(x) for x in ("Dr. Priya Raman", "dr Priya Raman", "DR.  Priya", "shivang", "Drishti Rao")] == ["Priya Raman", "Priya Raman", "Priya", "shivang", "Drishti Rao"]


# ---------------------------------------------------------------- the person picks the time on WhatsApp (View Slots -> list)
def reported_test(ben, test_id="IGRA"):
    """A reported test, as the lab app would leave it, so the approved wording can say "about your IGRA result"."""
    import secrets
    from datetime import date
    s = session_db()
    lab_id = s.scalar(select(m.LabTest.lab_id).where(m.LabTest.test_id == test_id).limit(1))
    option = s.scalar(select(m.TestResultOption.option_id).where(m.TestResultOption.test_id == test_id).limit(1))
    vid = f"VCH-T{secrets.token_hex(3).upper()}"
    s.add(m.Voucher(voucher_id=vid, beneficiary_id=ben, test_id=test_id, lab_id=lab_id, qr_token=secrets.token_hex(16), issued_on=date.today(), valid_till=date.today() + timedelta(days=7), status="Used"))
    s.flush()
    s.add(m.LabResult(voucher_id=vid, lab_id=lab_id, option_id=option, test_done_on=date.today(), reported_on=date.today(), status="Complete"))
    s.commit()
    return s.get(m.TestType, test_id).short_name


def offered(a, ben, times=(soon(2), soon(2, 16), soon(3))):
    r = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Pre-TPT counselling", "slots": list(times)})
    assert r.status_code == 201, r.text
    return r.json()["consult_id"]


def test_the_person_sees_the_doctors_times_as_a_list_and_picks_one(web, api, on, monkeypatch):
    a, doctor = setup(web, monkeypatch)
    monkeypatch.setattr(settings, "whatsapp_session_messages", False)          # the list goes out anyway: it answers the person's own tap
    ben = register(a, mobile=ME)
    short = reported_test(ben)
    cid = offered(a, ben)
    on.tick()
    ask = last(ben, "consult_choose_time")
    assert ask.delivery_status == "Sent" and any(x.template_name == "doctimingtoben" for x in on.sent)
    assert f"would like to speak with you on a video call about your {short} result. Please choose a time" in ask.body and "Positive" not in ask.body
    before = len(on.sent)
    tap(api, ask, "View Slots", "v1")
    on.tick()
    listed = on.sent[before]
    assert listed.text and not listed.template_name and listed.list_button == "Choose a time"
    assert [title for _, title, _ in listed.rows][-1] == "None of these suit me" and len(listed.rows) == 4 and all(len(t) <= 24 for _, t, _ in listed.rows)
    msg = last(ben, "consult_slot_list")
    assert msg.delivery_status == "Sent" and doctor.name in msg.body
    tap(api, msg, listed.rows[1][0], "v2")                                      # the second time
    c = consult(cid)
    chosen = session_db().scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == cid, m.ConsultSlot.is_chosen)).all()
    assert c.status == "Scheduled" and len(chosen) == 1 and c.scheduled_at == chosen[0].proposed_at and f"slot:{chosen[0].slot_id}" == listed.rows[1][0]
    assert session_db().scalar(select(L).where(L.ref_id == cid, L.template_id == "consult_link_patient")) is not None        # the Meet link follows
    tap(api, msg, listed.rows[0][0], "v3")                                      # a second pick changes nothing
    assert consult(cid).scheduled_at == chosen[0].proposed_at
    events = [e.text for e in session_db().scalars(select(m.ConsultEvent).where(m.ConsultEvent.consult_id == cid))]
    assert any(t.startswith("Time chosen on WhatsApp") for t in events)


def test_none_of_these_suit_me_asks_the_coordinator_to_call(web, api, on, monkeypatch):
    a, _ = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    reported_test(ben)
    cid = offered(a, ben)
    on.tick()
    tap(api, last(ben, "consult_choose_time"), "View Slots", "w1")
    on.tick()
    msg = last(ben, "consult_slot_list")
    tap(api, msg, "slot:none", "w2")
    assert consult(cid).status == "Awaiting patient" and [t.kind for t in tasks(ben)] == ["Call back"]
    on.tick()
    reply = last(ben, "consult_noslot_reply")
    assert reply.delivery_status == "Sent" and reply.body.startswith("No problem. Your coordinator ") and any(x.template_name == "consult_ben_noslot_u" for x in on.sent)


def test_without_a_reported_test_the_choose_time_message_is_held(web, on, monkeypatch):
    a, _ = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    offered(a, ben)
    on.tick()
    assert (last(ben, "consult_choose_time").delivery_status, last(ben, "consult_choose_time").error_code) == ("Held", "values_missing")


def test_a_time_the_doctor_no_longer_has_is_not_booked(web, api, on, monkeypatch):
    a, _ = setup(web, monkeypatch)
    ben = register(a, mobile=ME)
    reported_test(ben)
    cid = offered(a, ben)
    on.tick()
    tap(api, last(ben, "consult_choose_time"), "View Slots", "x1")
    on.tick()
    msg = last(ben, "consult_slot_list")
    tap(api, msg, "slot:999999", "x2")
    assert consult(cid).status == "Awaiting patient" and "– call" in tasks(ben)[0].title            # not one of our rows: unclear, a call
    s = session_db()                                                         # a time that has passed since the list was sent
    first = s.scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == cid).order_by(m.ConsultSlot.proposed_at)).first()
    first.proposed_at = utcnow().replace(microsecond=0) + timedelta(minutes=5); s.commit()
    tap(api, msg, f"slot:{first.slot_id}", "x3")
    assert consult(cid).status == "Awaiting patient" and any("no longer open" in t.title for t in tasks(ben))


def test_the_list_message_is_built_like_metas_and_refused_when_too_big():
    import pytest
    from app.services import whatsapp as wa
    out = wa.Outgoing(to="9840777001", template_name="", provider_template_id="", language="en", values=[], text="Pick a time",
                      rows=(("slot:1", "Tue 16 Dec, 11:00 AM", ""), ("slot:none", "None of these suit me", "Your coordinator will call you")), list_button="Choose a time")
    body = wa.DirectApiProvider.body(out)
    assert body["type"] == "interactive" and body["interactive"]["type"] == "list" and body["interactive"]["action"]["button"] == "Choose a time"
    assert body["interactive"]["action"]["sections"][0]["rows"] == [{"id": "slot:1", "title": "Tue 16 Dec, 11:00 AM"}, {"id": "slot:none", "title": "None of these suit me", "description": "Your coordinator will call you"}]
    with pytest.raises(wa.Refused):
        wa.DirectApiProvider.body(wa.Outgoing(**{**out.__dict__, "rows": tuple((f"s{i}", "t", "") for i in range(11))}))
    with pytest.raises(wa.Refused):
        wa.DirectApiProvider.body(wa.Outgoing(**{**out.__dict__, "rows": (("s", "x" * 25, ""),)}))
