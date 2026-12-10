"""The WhatsApp journey: ordinary messages, automatic replies, reports, appointments, reminders and the home-visit rule. Nothing here contacts anyone."""
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from app import jobs
from app import models as m
from app.config import Settings, settings
from app.security import to_local, to_utc, utcnow
from app.services import sender
from app.services import whatsapp as wa
from app.services.whatsapp_auto import PER_DAY, topic
from tests.test_api_care import register
from tests.test_api_lab import session_db
from tests.test_whatsapp import ME, SECRET, TODAY, L, at, envelope, hub, incoming, last, match, meta, on, start_course  # noqa: F401


@pytest.fixture()
def chat(meta, monkeypatch):  # noqa: F811
    """Ordinary messages are on. chat.says() is a real-looking incoming message, written now."""
    monkeypatch.setattr(settings, "whatsapp_session_messages", True)
    monkeypatch.setattr(settings, "whatsapp_save_text", False)
    count = iter(range(1, 1000))

    def says(api, words="hello", answers=None, sender_no=ME, ago=0, kind="text", content=None):
        x = incoming(kind, content if content is not None else {"body": words}, answers, "91" + sender_no, f"wamid.J{next(count)}")
        x["timestamp"] = str(int((datetime.now() - timedelta(hours=ago)).timestamp()))
        return hub(api, envelope(messages=[x]))
    meta.says = says
    meta.tap = lambda api, msg, button: says(api, kind="interactive", answers=msg.provider_message_id, content={"type": "button_reply", "button_reply": {"id": button, "title": "x"}})
    return meta


def english(a, **kw):
    return register(a, mobile=ME, language="English", **kw)


def writer():
    return session_db().scalars(select(L).where(L.recipient == "writer").order_by(L.message_id)).all()


def change(model, where, **kw):
    s = session_db(); s.execute(update(model).where(where).values(**kw)); s.commit()


def dose_sent(chat, api, a, ben):
    chat.says(api); cid = start_course(a, ben)
    assert a.post(f"/tpt/{cid}/remind").status_code == 200
    chat.tick()
    msg = last(ben, "dose_reminder")
    assert msg.delivery_status == "Sent", msg.error_code
    return cid, msg


# ---------------------------------------------------------------- how messages go out
def test_everything_new_is_off_unless_switched_on():
    assert Settings.model_fields["whatsapp_session_messages"].default is False and Settings.model_fields["whatsapp_send_reports"].default is False


def test_ordinary_messages_look_like_the_providers_file():
    out = lambda **kw: wa.DirectApiProvider.body(wa.Outgoing(to=ME, template_name="", provider_template_id="", language="en", values=[], text="Hello", **kw))  # noqa: E731
    assert out() == {"messaging_product": "whatsapp", "recipient_type": "individual", "to": "91" + ME, "type": "text", "text": {"body": "Hello"}}
    assert out(image_url="https://x/1")["image"] == {"caption": "Hello", "link": "https://x/1"}
    assert out(document_url="https://x/2")["document"] == {"caption": "Hello", "link": "https://x/2", "filename": "Lab-report.pdf"}
    assert out(buttons=(("a", "Taken"),))["interactive"] == {"type": "button", "body": {"text": "Hello"}, "action": {"buttons": [{"type": "reply", "reply": {"id": "a", "title": "Taken"}}]}}
    for bad in ({"buttons": (("a", "x" * 21),)}, {"buttons": (("a", "b"),) * 4}, {"buttons": (("a", "b"),), "image_url": "https://x"}):
        with pytest.raises(wa.Refused): out(**bad)
    assert all(len(b) <= 3 and all(len(words) <= 20 and meaning in wa.ACTIONS for _, words, meaning in b) for b in sender.BUTTONS.values())


def test_without_a_template_a_message_goes_only_within_24_hours_and_only_if_switched_on(web, api, chat, monkeypatch):
    a = web("priya.s")
    ben = english(a)
    chat.tick()
    assert last(ben, "welcome").error_code == "window_closed" and not chat.sent
    again = lambda: (change(L, L.message_id == last(ben, "welcome").message_id, delivery_status="Queued", error_code=None), chat.tick(), last(ben, "welcome"))[2]  # noqa: E731
    chat.says(api, ago=25)
    assert again().error_code == "window_closed"                    # WhatsApp's own time counts, not when the call reached us
    chat.says(api, sender_no="9840777009")
    assert again().error_code == "window_closed"                    # another number
    chat.says(api)
    monkeypatch.setattr(settings, "whatsapp_session_messages", False)
    assert again().error_code == "template_off"
    monkeypatch.setattr(settings, "whatsapp_session_messages", True)
    change(L, L.beneficiary_id == ben, language="Tamil")
    assert again().error_code == "language_not_ready"
    change(L, L.beneficiary_id == ben, language="English")
    done = again()
    assert done.delivery_status == "Sent" and any("welcome to REACH Support" in x.text for x in chat.sent)


def test_a_signed_off_template_comes_first_and_unfinished_texts_never_go(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    match("welcome", language="English")
    chat.says(api); chat.tick()
    assert any(x.template_name == "dose" and x.text is None for x in chat.sent)
    s = session_db()
    for t, body in (("eprescription", "Your prescription"), ("welcome", "Hello {{name}}")):
        s.add(L(template_id=t, beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", language="English", body=body, expires_at=utcnow() + timedelta(hours=1)))
    s.commit()
    change(m.ProviderTemplate, m.ProviderTemplate.template_id == "welcome", is_active=False)
    chat.tick()
    assert last(ben, "eprescription").error_code == "template_off" and last(ben, "welcome").error_code == "values_missing"


def test_a_voucher_goes_out_with_its_qr_picture(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    chat.says(api)
    a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02"}]}).raise_for_status()
    chat.tick()
    (x,) = [x for x in chat.sent if x.image_url]
    assert "Chennai Diagnostics" in x.text and last(ben, "voucher_issued").delivery_status == "Sent"
    r = api().get("/media/" + x.image_url.rsplit("/", 1)[1])
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


# ---------------------------------------------------------------- test done and reports
def test_the_report_goes_with_the_providers_pdf_template(web, api, phone, on, monkeypatch):  # noqa: F811
    """Point 12: the provider's approved report template carries the PDF, so the report goes without the person having written first."""
    a, lab = web("priya.s"), phone("divya.lab")
    tpl = wa.catalogue()["reportonwhhatsaptobeneficiary"]
    assert tpl["header"] == "document" and tpl["values"] == 5 and tpl["status"] == "APPROVED"
    fits = {"provider_name": tpl["name"], "approved_body": tpl["body"], "value_names": ["name", "test_date", "test", "facility", "coordinator"], "buttons": {},
            "is_approved": True, "signed_off_by": "Someone at REACH", "is_active": True}
    admin = web("sadhana")
    assert admin.put("/provider-templates/test_done/English", json=fits).status_code == 422          # a template with a document is for reports only
    assert admin.put("/provider-templates/result_shared/English", json={**fits, "value_names": ["name", "test_date", "result", "facility", "coordinator"]}).status_code == 422
    r = admin.put("/provider-templates/result_shared/English", json=fits)
    assert r.status_code == 200 and r.json()["header"] == "pdf" and r.json()["is_active"], r.text
    ben = english(a)
    v = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02"}]}).json()["vouchers"][0]["voucher_id"]
    option = session_db().scalars(select(m.TestResultOption).where(m.TestResultOption.test_id == "IGRA").order_by(m.TestResultOption.sort_order)).first()
    assert lab.post(f"/lab/vouchers/{v}/test-done", json={}).status_code in (200, 201)
    assert lab.post(f"/lab/vouchers/{v}/result", json={"option_id": option.option_id}).status_code in (200, 201)
    soon = lambda: (change(L, L.message_id == last(ben, "result_shared").message_id, send_after=None, delivery_status="Queued", error_code=None), on.tick(), last(ben, "result_shared"))[2]  # noqa: E731
    assert soon().error_code == "reports_off"                                                         # still needs the switch
    monkeypatch.setattr(settings, "whatsapp_send_reports", True)
    assert soon().delivery_status == "Sent"
    (x,) = [x for x in on.sent if x.document_url]
    assert x.template_name == tpl["name"] and x.provider_template_id == tpl["id"] and x.text is None and len(x.values) == 5
    assert all(x.values) and option.label not in " ".join(x.values)                                   # the result is only in the PDF
    assert api().get("/media/" + x.document_url.rsplit("/", 1)[1]).content[:5] == b"%PDF-"


def test_the_report_goes_as_a_pdf_by_a_private_link_that_stops_after_a_correction(web, api, phone, chat, monkeypatch):
    a, lab = web("priya.s"), phone("divya.lab")
    ben = english(a)
    chat.says(api)
    v = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02"}]}).json()["vouchers"][0]["voucher_id"]
    options = session_db().scalars(select(m.TestResultOption).where(m.TestResultOption.test_id == "IGRA").order_by(m.TestResultOption.sort_order)).all()
    assert lab.post(f"/lab/vouchers/{v}/test-done", json={}).status_code in (200, 201)
    chat.tick()
    assert last(ben, "test_done").delivery_status == "Sent"
    r = lab.post(f"/lab/vouchers/{v}/result", json={"option_id": options[0].option_id})
    assert r.status_code in (200, 201), r.text
    chat.tick()
    msg = last(ben, "result_shared")
    assert msg.delivery_status == "Queued" and msg.send_after > utcnow() + timedelta(minutes=1)       # the lab's photo is uploaded just after the result
    soon = lambda t: (change(L, L.message_id == last(ben, t).message_id, send_after=None, delivery_status="Queued", error_code=None), chat.tick(), last(ben, t))[2]  # noqa: E731
    assert soon("result_shared").error_code == "reports_off"
    monkeypatch.setattr(settings, "whatsapp_send_reports", True)
    assert soon("result_shared").delivery_status == "Sent"
    (x,) = [x for x in chat.sent if x.document_url]
    assert not any(o.label in x.text for o in options)               # the result is only in the PDF
    link = "/media/" + x.document_url.rsplit("/", 1)[1]
    r = api().get(link)
    assert r.status_code == 200 and r.content[:5] == b"%PDF-" and "no-store" in r.headers["cache-control"] and ben not in r.headers["content-disposition"]
    monkeypatch.setattr(settings, "whatsapp_send_reports", False)
    assert api().get(link).status_code == 404
    monkeypatch.setattr(settings, "whatsapp_send_reports", True)
    result = session_db().scalar(select(m.LabResult.result_id).where(m.LabResult.voucher_id == v))
    r = lab.post(f"/lab/results/{result}/correct", json={"option_id": options[1].option_id, "reason": "Typing mistake"})
    assert r.status_code in (200, 201), r.text
    assert api().get(link).status_code == 404                        # the earlier report can no longer be opened
    assert soon("result_corrected").delivery_status == "Sent" and soon("result_shared").error_code == "not_needed"
    new = [x for x in chat.sent if x.document_url][-1]
    assert not any(o.label in new.text for o in options) and api().get("/media/" + new.document_url.rsplit("/", 1)[1]).status_code == 200


# ---------------------------------------------------------------- doses
def test_taken_is_recorded_answered_once_and_shown_on_the_profile(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    cid, msg = dose_sent(chat, api, a, ben)
    out = next(x for x in chat.sent if x.buttons)
    assert [words for _, words in out.buttons] == ["Taken", "Not taken", "I feel unwell"]
    chat.tap(api, msg, "tbs_taken"); chat.tap(api, msg, "tbs_taken"); chat.tick()
    d = a.get(f"/tpt/{cid}/doses").json()[0]
    assert (d["status"], d["reported_via"]) == ("Taken", "WhatsApp") and [(x["label"], x["repeat"]) for x in d["reminders"]] == [("Sent", False)]
    replies = session_db().scalars(select(L).where(L.beneficiary_id == ben, L.template_id == "dose_taken_reply")).all()
    assert len(replies) == 1 and replies[0].delivery_status == "Sent" and f"Your next dose is on {TODAY + timedelta(days=1):%d %b %Y}" in replies[0].body
    assert len(writer()) == 1                                        # only the reply to "hello": a tap with a meaning has its own answer


def test_not_taken_then_one_second_reminder_where_taken_counts(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    cid, msg = dose_sent(chat, api, a, ben)
    chat.tap(api, msg, "tbs_not_taken"); chat.tick()
    reply = last(ben, "dose_not_taken_reply")
    assert reply.delivery_status == "Sent" and "double dose" in reply.body
    chat.tap(api, msg, "tbs_taken")                                  # a different answer to the same message: staff decide, as before
    assert a.get(f"/tpt/{cid}/doses").json()[0]["status"] == "Missed"
    run = lambda hhmm: (lambda s: (jobs.send_dose_repeats(s, at(hhmm)), s.commit())[0])(session_db())  # noqa: E731
    change(m.DoseLog, m.DoseLog.course_id == cid, reported_at=at("10:00"))
    assert [run("12:59"), run("21:30"), run("13:01"), run("15:00")] == [0, 0, 1, 0]
    chat.tick()
    again = last(ben, "dose_repeat")
    assert again.delivery_status == "Sent"
    chat.tap(api, again, "tbs_taken")
    assert a.get(f"/tpt/{cid}/doses").json()[0]["status"] == "Taken"


def test_no_second_reminder_if_the_first_never_left_or_staff_recorded_the_dose(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    cid = start_course(a, ben)
    a.post(f"/tpt/{cid}/remind"); chat.tick()                        # held: nobody has written to us
    run = lambda: (lambda s: (jobs.send_dose_repeats(s, at("20:00")), s.commit())[0])(session_db())  # noqa: E731
    assert last(ben, "dose_reminder").delivery_status == "Held" and run() == 0
    change(L, L.message_id == last(ben, "dose_reminder").message_id, delivery_status="Delivered", sent_to_provider_at=at("09:00"))
    a.post(f"/tpt/{cid}/doses", json={"dose_no": 1, "status": "Missed", "reported_via": "Call", "reason_not_taken": "Not taken"}).raise_for_status()
    assert run() == 0
    a.put("/settings", json={"values": {}})
    admin = web("sadhana")
    admin.post(f"/tpt/{cid}/doses", json={"dose_no": 1, "status": "Pending", "reported_via": "Web MIS"}).raise_for_status()
    assert admin.put("/settings", json={"values": {"repeatReminderHours": 99}}).status_code == 422
    admin.put("/settings", json={"values": {"repeatReminderHours": 0}}).raise_for_status()
    assert run() == 0
    admin.put("/settings", json={"values": {"repeatReminderHours": 3}}).raise_for_status()
    assert run() == 1


def test_the_health_check_in_comes_on_time_and_unwell_makes_a_task(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    start_course(a, ben, days_ago=14)
    run = lambda hhmm, day=TODAY: (lambda s: (jobs.send_check_ins(s, at(hhmm, day)), s.commit(), s.scalar(select(L.message_id).where(L.beneficiary_id == ben, L.template_id == "health_checkin")))[2])(session_db())  # noqa: E731
    assert run("10:59") is None and run("11:00", TODAY + timedelta(days=1)) is None
    first = run("11:00")
    assert first and run("12:00") == first
    change(L, L.message_id == first, expires_at=utcnow() + timedelta(hours=1))
    chat.says(api); chat.tick()
    msg = last(ben, "health_checkin")
    assert msg.delivery_status == "Sent" and json.loads(msg.buttons_json) == {"tbs_well": "well", "tbs_unwell": "side_effect", "tbs_call": "call_me"}
    chat.tap(api, msg, "tbs_well"); chat.tap(api, msg, "tbs_well"); chat.tap(api, msg, "tbs_unwell"); chat.tap(api, msg, "tbs_call"); chat.tick()
    ids = session_db().scalars(select(L.template_id).where(L.beneficiary_id == ben, L.message_id > msg.message_id)).all()
    assert sorted(ids) == ["call_me_reply", "checkin_well_reply", "dose_side_effect"]
    assert sorted(session_db().scalars(select(m.Task.kind).where(m.Task.beneficiary_id == ben))) == ["Call back", "Side effect", "WhatsApp reply"]        # the last one is for "hello"


# ---------------------------------------------------------------- automatic replies
@pytest.mark.parametrize("words, about", [
    ("Hello", "menu"), ("where is my VOUCHER?", "voucher"), ("QR code", "voucher"), ("my report please", "report"), ("I took my medicine", "dose"), ("Taken", "dose"), ("appointment date", "visit"), ("thank you", "thanks"),
    ("please call me", "call"), ("I have fever after the tablet, please call", "unwell"), ("not feeling well", "unwell"), ("I am not well", "unwell"), ("STOP", "stop"), ("please stop messages", "stop"),
    ("should I stop the medicine", "dose"), ("வணக்கம்", "menu"), ("skill", "menu"), ("", None), (None, None)])
def test_topics(words, about):
    assert topic(words) == about


def test_a_typed_message_gets_one_general_reply_and_changes_no_dose(web, api, chat):
    a = web("priya.s")
    ben = english(a, name="Very Private Name")
    cid, msg = dose_sent(chat, api, a, ben)
    before = len(writer())
    chat.says(api, "I have taken it", msg.provider_message_id)
    chat.tick()
    new = writer()[before:]
    assert [(x.template_id, x.delivery_status, x.beneficiary_id) for x in new] == [("reply_dose", "Sent", None)]
    assert "Very Private" not in new[0].body and a.get(f"/tpt/{cid}/doses").json()[0]["status"] == "Pending"
    d = a.get("/whatsapp/logs", params={"beneficiary": ben, "size": 100}).json()["items"]
    assert {(x["direction"], x["label"]) for x in d} == {("out", "Sent"), ("in", "Received")} and any(x["direction"] == "out" and x["template_id"] == "reply_dose" for x in d)


def test_the_reply_promises_a_call_only_if_there_is_a_task(web, api, chat):
    chat.says(api, "call me", sender_no=ME)
    assert [x.template_id for x in writer()] == ["reply_call_unknown"]
    english(web("priya.s"))
    chat.says(api, "call me"); chat.says(api, "I have a rash")
    assert [x.template_id for x in writer()] == ["reply_call_unknown", "reply_call", "reply_unwell"]
    tasks = session_db().scalars(select(m.Task).where(m.Task.ref_type == "whatsapp")).all()
    assert sorted(t.kind for t in tasks) == ["Call back", "Side effect"] and not any("rash" in t.title for t in tasks)


def test_stop_reactions_old_messages_and_the_daily_limit(web, api, chat, monkeypatch):
    english(web("priya.s"))
    chat.says(api, "STOP"); chat.says(api, kind="reaction", content={"message_id": "x", "emoji": "👍"}); chat.says(api, "hello", ago=30)
    assert writer() == [] or [x.template_id for x in writer()] == ["reply_menu"]
    assert any("stop messages" in t for t in session_db().scalars(select(m.Task.title).where(m.Task.ref_type == "whatsapp")))
    chat.says(api, kind="audio", content={"id": "9"})
    assert writer()[-1].template_id == "reply_media"
    for _ in range(PER_DAY + 3): chat.says(api)
    assert len(writer()) == PER_DAY
    monkeypatch.setattr(settings, "whatsapp_session_messages", False)
    chat.says(api, sender_no="9840777009")
    assert len(writer()) == PER_DAY


def test_a_writer_reply_can_never_carry_anything_personal(web, api, chat):
    chat.says(api)
    s = session_db()
    for t, params in (("welcome", "{}"), ("reply_menu", '{"name": "x"}')):
        s.add(L(template_id=t, recipient="writer", recipient_mobile=ME, channel="WhatsApp", language="English", body="Hi", params_json=params, expires_at=utcnow() + timedelta(hours=1)))
    s.commit(); chat.tick()
    assert [x.error_code for x in writer()[-2:]] == ["template_off", "template_off"]


def test_the_same_call_twice_gets_one_reply(api, chat):
    x = incoming("text", {"body": "hello"}) | {"timestamp": str(int(datetime.now().timestamp()))}
    hub(api, envelope(messages=[x])); hub(api, envelope(messages=[x]))
    assert len(writer()) == 1


# ---------------------------------------------------------------- appointments and reminders
def test_booking_moving_and_closing_an_appointment(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    url = f"/beneficiaries/{ben}/appointments"
    when = (to_local(utcnow()) + timedelta(days=3)).replace(hour=10, minute=30, second=0, microsecond=0)
    book = lambda t=when, kind="Clinic visit", **kw: a.post(url, json={"kind": kind, "starts_at": t.isoformat(), **kw})  # noqa: E731
    r = book(note="private note")
    assert r.status_code == 201 and r.json()["starts_at"] == when.isoformat()
    n = r.json()["appointment_id"]
    assert book().status_code == 409 and book(when - timedelta(days=9)).status_code == 422 and book(kind="Party").status_code == 422
    chat.says(api); chat.tick()
    msg = last(ben, "appointment_booked")
    assert msg.delivery_status == "Sent" and f"{when:%d %b %Y} at 10:30" in msg.body and "private note" not in msg.body
    patch = lambda **kw: a.patch(f"/appointments/{n}", json=kw).status_code  # noqa: E731
    assert patch() == patch(status="Done", starts_at=when.isoformat()) == 422 and patch(status="Done") == 409 and patch(starts_at=when.isoformat()) == 409
    assert patch(starts_at=(when + timedelta(days=1)).isoformat()) == 200
    chat.tick()
    assert last(ben, "appointment_changed").delivery_status == "Sent"
    run = lambda before: (lambda s: (jobs.send_appointment_reminders(s, to_utc(when + timedelta(days=1)) - before), s.commit())[0])(session_db())  # noqa: E731
    assert [run(timedelta(hours=x)) for x in (30, 23, 22, 10, 1.5, 1)] == [0, 1, 0, 0, 1, 0]
    change(m.Appointment, m.Appointment.appointment_id == n, starts_at=utcnow() - timedelta(minutes=5))
    assert patch(status="Done") == 200 and patch(status="Cancelled") == 409
    chat.tick()
    assert last(ben, "visit_confirmed").delivery_status == "Sent" and last(ben, "appointment_reminder").error_code in ("not_needed", "too_late")
    n = book(kind="Follow-up call").json()["appointment_id"]
    assert patch(status="Cancelled") == 200 and "follow-up call" in last(ben, "appointment_cancelled").body
    chat.tick()
    assert last(ben, "appointment_booked").error_code == "not_needed" and last(ben, "appointment_cancelled").delivery_status == "Sent"


def test_appointments_stay_inside_the_staff_members_state(web):
    admin = web("sadhana")
    ben = english(admin)
    home = session_db().scalar(select(m.District.state_id).join(m.Facility, m.Facility.district_id == m.District.district_id).join(m.Beneficiary, m.Beneficiary.facility_id == m.Facility.facility_id).where(m.Beneficiary.beneficiary_id == ben))
    away = session_db().scalar(select(m.State.state_id).where(m.State.state_id != home).limit(1))
    n = admin.post(f"/beneficiaries/{ben}/appointments", json={"kind": "Clinic visit", "starts_at": (to_local(utcnow()) + timedelta(days=2)).isoformat()}).json()["appointment_id"]
    staff = web("priya.s")
    change(m.AppUser, m.AppUser.username == "priya.s", scope_state_id=away)
    codes = [staff.get(f"/beneficiaries/{ben}/appointments").status_code, staff.patch(f"/appointments/{n}", json={"status": "Cancelled"}).status_code, staff.get("/whatsapp/logs", params={"beneficiary": ben}).status_code]
    assert all(c in (403, 404) for c in codes), codes


def test_voucher_reminders_for_lab_and_home(web):
    a = web("priya.s")
    ben = english(a)
    v = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02"}]}).json()["vouchers"][0]["voucher_id"]
    run = lambda hhmm: (lambda s: (jobs.send_voucher_reminders(s, at(hhmm)), s.commit())[0])(session_db())  # noqa: E731
    run("09:00")                                                     # sample vouchers may also be due
    assert last(ben, "voucher_reminder") is None
    change(m.Voucher, m.Voucher.voucher_id == v, issued_on=TODAY - timedelta(days=5), valid_till=TODAY + timedelta(days=2))
    assert [run("08:59"), run("09:00"), run("09:01")] == [0, 1, 0] and v in last(ben, "voucher_reminder").body
    change(m.Voucher, m.Voucher.voucher_id == v, visit_mode="Home", visit_address="1 Test Street", visit_on=TODAY + timedelta(days=1), valid_till=TODAY + timedelta(days=9))
    change(L, L.template_id == "voucher_reminder", auto_key=None)
    assert run("09:00") == 1 and "tomorrow" in last(ben, "voucher_reminder_home").body and "Test Street" not in last(ben, "voucher_reminder_home").body


# ---------------------------------------------------------------- the profile log, home visits and refused calls
def test_the_profile_log_is_honest_about_what_was_sent(web, api, chat):
    a = web("priya.s")
    ben = english(a)
    items = lambda: a.get("/whatsapp/logs", params={"beneficiary": ben}).json()["items"]  # noqa: E731
    assert [(x["template_id"], x["label"]) for x in items()] == [("welcome", "Waiting")]
    for status, label in (("Held", "Not sent"), ("Expired", "Not sent"), ("Failed", "Not sent"), ("Unknown", "Not certain"), ("Sent", "Sent"), ("Read", "Sent")):
        change(L, L.beneficiary_id == ben, delivery_status=status)
        assert items()[0]["label"] == label and items()[0]["can_retry"] == (status == "Failed")
    other = register(a, mobile=ME, name="Same Phone")
    chat.says(api, "hello")                                          # answers nothing, so it belongs to nobody
    assert not any(x["direction"] == "in" for p in (ben, other) for x in a.get("/whatsapp/logs", params={"beneficiary": p}).json()["items"])
    assert a.get("/whatsapp/logs", params={"beneficiary": "BEN-9999"}).status_code == 404


def test_the_switch_for_each_test_alone_decides_home_visits(web):
    """Point 3 of 9 Dec: the list of names in Settings no longer decides anything; the lab's switch for the test does."""
    a = web("sadhana")
    assert a.get("/settings").json()["homeVisitLabs"] == "City Lab, Cell Lab"                              # the old value stays stored, unused
    ben = english(a, address="12 Long Street, Chennai", test_location="Home")
    issue = lambda lab_id: a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": lab_id, "visit_mode": "Home"}]})  # noqa: E731
    homes = lambda: [x["lab_id"] for x in a.get("/labs/available", params={"test": "IGRA", "facility": "F01", "visit_mode": "Home"}).json()]  # noqa: E731
    assert issue("L02").json()["code"] == "home_visit_not_offered" and homes() == [] and a.get("/web/data").json()["labHome"] == {}
    assert "homeLabs" not in a.get("/web/data").json()
    assert a.put("/labs/L10/tests/IGRA", json={"home_visit": True}).status_code == 200                    # a lab not named in Settings
    assert homes() == ["L10"] and a.get("/web/data").json()["labHome"] == {"L10": ["IGRA"]}
    assert issue("L02").json()["code"] == "home_visit_not_offered" and issue("L10").status_code == 201
    assert a.put("/labs/L10/tests/IGRA", json={"home_visit": False}).json()["unused_vouchers_at_this_lab"] == 1 and homes() == []


def test_a_refused_call_is_explained_in_the_log_without_any_secret(api, chat, monkeypatch, caplog):
    monkeypatch.setattr(settings, "whatsapp_webhook_auth", "token")
    with caplog.at_level("WARNING", logger="tbshield.webhook"):
        r = hub(api, envelope(), secret=None, Authorization="Basic abc", **{"X-API-Key": SECRET, "X-Token": "other-value", SECRET: "x", "X-Private-Name": "y"})
    assert r.status_code == 401                                      # our token in the wrong place is still refused
    line = caplog.messages[-1]
    assert "authorization, x-api-key, x-token" in line and "Our token is in: x-api-key" in line and "WhatsApp call: yes" in line
    assert SECRET not in line and "other-value" not in line and "private" not in line.lower()
