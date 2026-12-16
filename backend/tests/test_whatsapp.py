"""WhatsApp: the safe sender, replies, reminders, missed doses, QR links and template matching. Nothing here contacts anyone."""
import hashlib
import hmac
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app import jobs
from app import models as m
from app.config import Settings, settings
from app.security import local_today, to_local, to_utc, utcnow
from app.services import sender
from app.services import whatsapp as wa
from tests.test_api_care import register, soon
from tests.test_api_lab import session_db

SECRET = "a-test-secret-that-is-long-enough-123"
RECEIVED = {"success": True, "message": "Webhook received successfully"}
ME = "9840777001"
TODAY = local_today()
L = m.MessageLog


@pytest.fixture()
def on(api, monkeypatch):
    """Test mode with one allowed number. Returns the fake provider; on.tick() is one round of the sender."""
    monkeypatch.setattr(settings, "whatsapp_test_numbers", ME)
    monkeypatch.setattr(settings, "whatsapp_mode", "test")
    monkeypatch.setattr(settings, "whatsapp_webhook_secret", SECRET)
    monkeypatch.setattr(settings, "whatsapp_webhook_auth", "signature")
    monkeypatch.setattr(settings, "public_base_url", "https://example.test/api/v1")
    fake = wa.FakeProvider()
    fake.tick = lambda: sender.tick(session_db, provider=fake)
    fake.tick()                                  # records "test", so what is saved from now on may go out
    return fake


def match(template, language="Tamil", names=("name",), body="Hello {{1}}", buttons=None, header="none", **kw):
    s = session_db()
    s.merge(m.ProviderTemplate(**{**dict(template_id=template, language=language, provider_name="dose", provider_template_id="1", approved_body=body, value_names_json=json.dumps(list(names)),
                                         buttons_json=json.dumps(buttons) if buttons else None, header=header, is_approved=True, signed_off_by="REACH", is_active=True), **kw}))
    s.commit()


DOSE_BUTTONS = {"b1": "taken", "b2": "not_taken", "b3": "side_effect", "b4": "call_me"}


def start_course(a, ben, days_ago=0, **kw):
    r = a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "6H", **kw})
    assert r.status_code == 201, r.text
    if days_ago:                                    # a course cannot be started in the past through the API
        from tests.test_api_care import started_days_ago
        started_days_ago(r.json()["course_id"], days_ago)
    return r.json()["course_id"]


def last(ben, template=None):
    q = select(L).where(L.beneficiary_id == ben).order_by(L.message_id.desc()).limit(1)
    return session_db().scalar(q.where(L.template_id == template) if template else q)


def at(hhmm, day=None):
    return to_utc(datetime.combine(day or TODAY, datetime.strptime(hhmm, "%H:%M").time()))


def call(api, payload, secret=SECRET, raw=None):
    raw = raw if raw is not None else json.dumps(payload).encode()
    return api().post("/webhooks/whatsapp", content=raw, headers={"X-Signature-256": "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()})


def sent_dose(on, a, ben, template_days=0):
    """A dose reminder that has been handed to the (fake) provider."""
    match("dose_reminder", buttons=DOSE_BUTTONS)
    cid = start_course(a, ben, template_days)
    assert a.post(f"/tpt/{cid}/remind").status_code in (200, 201)
    on.tick()
    msg = last(ben, "dose_reminder")
    assert msg.delivery_status == "Sent" and msg.provider_message_id and msg.dose_id
    return cid, msg


# ---------------------------------------------------------------- settings
def test_unsafe_settings_stop_the_server_from_starting():
    base = {k: v for k, v in settings.model_dump().items() if not k.startswith("whatsapp") and k != "environment"}
    blank = {"whatsapp_mode": "off", "whatsapp_provider": "none", "whatsapp_test_numbers": "", "whatsapp_webhook_secret": ""}
    base = {**base, **blank}

    def refused(**kw):
        with pytest.raises(ValidationError, match="(?i)whatsapp"):
            Settings(**{**base, **kw})
    assert Settings(**{**base, "environment": "local"}).whatsapp_mode == "off"
    assert ME in Settings(**{**base, "environment": "local", "whatsapp_mode": "test", "whatsapp_provider": "fake", "whatsapp_test_numbers": ME}).test_number_list
    refused(environment="local", whatsapp_mode="live", whatsapp_provider="fake")               # live only in production
    refused(environment="staging", whatsapp_mode="test", whatsapp_provider="fake", whatsapp_test_numbers=ME)      # no fake provider outside local
    refused(environment="local", whatsapp_mode="test", whatsapp_provider="fake")               # no test numbers
    refused(environment="local", whatsapp_mode="test", whatsapp_provider="fake", whatsapp_test_numbers="12345")
    refused(environment="local", whatsapp_mode="test", whatsapp_provider="none", whatsapp_test_numbers=ME)
    refused(environment="local", whatsapp_webhook_secret="short")


# ---------------------------------------------------------------- the real provider's sending format (no real calls)
URL = "https://provider.test/REST/directApi/message"
KEY = "not-a-real-key-123"


def test_the_real_provider_needs_complete_settings_and_cannot_go_live_yet():
    base = {k: v for k, v in settings.model_dump().items() if not k.startswith("whatsapp")}
    base |= {"environment": "local", "whatsapp_mode": "off", "whatsapp_provider": "directapi", "whatsapp_api_url": URL, "whatsapp_api_key": KEY,
             "whatsapp_waba_number": "919800000000", "whatsapp_test_numbers": "", "whatsapp_webhook_secret": ""}
    assert KEY not in repr(Settings(**base))
    Settings(**{**base, "whatsapp_api_key": KEY + "XX"})                           # the real key can end like this
    for bad in ({"whatsapp_api_url": ""}, {"whatsapp_api_url": URL.replace("https", "http")}, {"whatsapp_api_url": URL.replace("https://", "")}, {"whatsapp_api_url": URL + "?a=1"},
                {"whatsapp_api_url": "https://someone@provider.test/REST/directApi/message"}, {"whatsapp_api_url": "https://provider.test/REST/directApi/getTemplateList"},
                {"whatsapp_api_key": ""}, {"whatsapp_api_key": "two words"}, {"whatsapp_waba_number": "9800000000"},
                {"whatsapp_mode": "test", "whatsapp_test_numbers": ME}, {"whatsapp_mode": "test", "whatsapp_webhook_secret": SECRET},
                {"whatsapp_mode": "live", "environment": "production", "web_origins": "https://example.test", "rate_limit": "on", "whatsapp_webhook_secret": SECRET}):
        with pytest.raises(ValidationError, match="WHATSAPP_") as e:
            Settings(**{**base, **bad})
        assert KEY not in str(e.value) and base["jwt_secret"] not in str(e.value)      # start-up errors show no secrets
        if bad.get("whatsapp_mode") == "live": assert "error replies are not known" in str(e.value)
    assert Settings(**{**base, "whatsapp_mode": "test", "whatsapp_test_numbers": ME, "whatsapp_webhook_secret": SECRET}).whatsapp_mode == "test"


def test_the_real_provider_sends_what_its_document_shows(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_api_url", URL)
    monkeypatch.setattr(settings, "whatsapp_api_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "whatsapp_waba_number", "919800000000")
    calls = []

    def answer(request):
        calls.append(request)
        return httpx.Response(200, json={"id": "unknown-format"})
    real = wa.DirectApiProvider(httpx.Client(transport=httpx.MockTransport(answer)))
    with pytest.raises(ValueError):                             # a reply we cannot read is never taken as success
        real.send(wa.Outgoing(ME, "evouchers", "1", "en", ["Asha", "PHC", "2", "IGRA", "5 Dec"], "https://example.test/media/x"))
    r = calls[0]
    assert (r.method, str(r.url), r.headers["Key"], r.headers["wabaNumber"], r.headers["content-type"]) == ("POST", URL, KEY, "919800000000", "application/json")
    assert json.loads(r.content) == {
        "messaging_product": "whatsapp", "to": "91" + ME, "type": "template",
        "template": {"language": {"policy": "deterministic", "code": "en"}, "name": "evouchers", "components": [
            {"type": "HEADER", "parameters": [{"type": "image", "image": {"link": "https://example.test/media/x"}}]},
            {"type": "BODY", "parameters": [{"type": "text", "text": v} for v in ("Asha", "PHC", "2", "IGRA", "5 Dec")]}]}}
    assert KEY not in r.content.decode()
    assert wa.DirectApiProvider().client.follow_redirects is False
    for wrong in (("evouchers", ["a"] * 5, None), ("message", ["a"], "https://example.test/x"), ("message", [], None), ("xyz", ["a"], None)):      # refused before anything leaves
        with pytest.raises(wa.Refused):
            real.send(wa.Outgoing(ME, wrong[0], "1", "en", wrong[1], wrong[2]))
    assert len(calls) == 1


# name: (vendor_template_id, number of values, picture), from the provider's 14 samples (30 Nov 2026)
SAMPLES = {"xyz": ("1894014924936563", 0, False), "issue": ("2788616611584979", 3, False), "call": ("3982971798509949", 1, False), "dose": ("1143760498542357", 7, False),
           "message": ("1129791022993554", 1, False), "report": ("1457609213147086", 2, False), "thanks": ("1352406773579233", 1, False), "reminders2": ("1822877018990574", 5, False),
           "reminders3": ("1381117247285000", 3, False), "reminder": ("4785173088382588", 3, False), "text": ("2321769548613029", 6, False), "tpt": ("1421633373385221", 6, False),
           "reach": ("1150590094044021", 7, False), "evouchers": ("1163417246163062", 5, True)}


@pytest.mark.parametrize("name", SAMPLES)
def test_each_of_the_14_templates_is_sent_like_the_providers_sample(monkeypatch, name):
    for key, value in (("whatsapp_api_url", URL), ("whatsapp_api_key", SecretStr(KEY)), ("whatsapp_waba_number", "919800000000")):
        monkeypatch.setattr(settings, key, value)
    vendor_id, n, picture = SAMPLES[name]
    t = wa.catalogue()[name]
    assert (t["id"], t["values"], t["header"] == "image", t["language"], t["status"]) == (vendor_id, n, picture, "en", "APPROVED")
    assert set(sender.re.findall(r"{{(.*?)}}", t["body"])) == {str(i) for i in range(1, n + 1)}
    calls = []
    real = wa.DirectApiProvider(httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200, json=GOOD))))
    values = [f"value{i}" for i in range(1, n + 1)]
    assert real.send(wa.Outgoing(ME, name, vendor_id, "en", values, "https://example.test/media/x" if picture else None)) == "wamid.TEST123=="
    want = {"language": {"code": "en", "policy": "deterministic"}, "name": name}
    parts = [{"type": "HEADER", "parameters": [{"image": {"link": "https://example.test/media/x"}, "type": "image"}]}] if picture else []
    if n: parts.append({"type": "BODY", "parameters": [{"text": v, "type": "text"} for v in values]})
    if parts: want["components"] = parts                    # the xyz sample has no "components" at all
    assert json.loads(calls[0].content) == {"template": want, "messaging_product": "whatsapp", "to": "91" + ME, "type": "template"}
    assert len(SAMPLES) == 14 and set(SAMPLES) <= set(wa.catalogue())


def test_the_template_check_only_reads_and_finds_changes(monkeypatch, capsys):
    from scripts import whatsapp_templates_check as tool
    for key, value in (("whatsapp_api_url", URL), ("whatsapp_api_key", SecretStr(KEY)), ("whatsapp_waba_number", "919800000000")):
        monkeypatch.setattr(settings, key, value)
    listed = [{"name": t["name"], "id": t["id"], "language": t["language"], "category": t["category"], "status": t["status"],
               "components": [{"type": "BODY", "text": t["body"]}] + ([{"type": "HEADER", "format": t["header"].upper()}] if t["header"] != "none" else [])
               + ([{"type": "BUTTONS", "buttons": [{"text": b} for b in t["buttons"]]}] if t["buttons"] else [])} for t in wa.catalogue().values()]
    calls = []
    run = lambda data, status=200: tool.main(httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(status, json=data))))  # noqa: E731
    assert run({"data": listed + [{"name": "resend3", "id": "9"}]}) == 0
    assert (calls[0].method, str(calls[0].url)) == ("GET", URL.replace("/message", "/getTemplateList"))
    listed[0]["status"] = "PAUSED"; listed[1]["components"][0]["text"] += "!"; listed.pop()
    assert run({"data": listed}) == 1 and run({}) == 1 and run({}, 500) == 1
    shown = capsys.readouterr().out
    assert all(x in shown for x in ("All 48 templates match", "resend3", "xyz: status has changed", "issue: body has changed", "consult_ben_noslot_u: not in")) and KEY not in shown


GOOD = {"messaging_product": "whatsapp", "contacts": [{"input": "91" + ME, "wa_id": "91" + ME}], "messages": [{"id": "wamid.TEST123==", "message_status": "accepted"}]}      # the shape of the real reply


def test_only_the_known_success_reply_counts_as_taken():
    read = wa.DirectApiProvider.message_id
    assert read(httpx.Response(200, json=GOOD)) == "wamid.TEST123=="
    one = GOOD["messages"][0]
    bare = {"messaging_product": "whatsapp", "contacts": [{"input": "919840777001", "wa_id": "919840777001"}], "messages": [{"id": "wamid.BARE1"}]}
    assert read(httpx.Response(200, json=bare, headers={"content-type": "text/plain;charset=UTF-8"})) == "wamid.BARE1"      # seen on 4 Dec 2026: no status word
    for held in ("held_for_quality_assessment", "paused", "", None):
        with pytest.raises(ValueError, match="^unclear reply$"):
            read(httpx.Response(200, json={**bare, "messages": [{"id": "wamid.BARE1", "message_status": held}]}))
    for status, body in ((500, GOOD), (201, GOOD), (200, {**GOOD, "messages": []}), (200, {**GOOD, "messages": [one, one]}), (200, {**GOOD, "messages": [{**one, "message_status": "other"}]}),
                         (200, {**GOOD, "messages": [{**one, "id": " "}]}), (200, {**GOOD, "messages": [{**one, "id": None}]}), (200, {**GOOD, "messages": None}), (200, {**GOOD, "messages": ["x"]}),
                         (200, []), (200, {"statusCode": 500, "msg": "error", "data": None})):
        with pytest.raises(ValueError, match="^unclear reply$"):
            read(httpx.Response(status, json=body))
    with pytest.raises(ValueError, match="^unclear reply$"):
        read(httpx.Response(200, text="<html>not JSON</html>"))


@pytest.mark.parametrize("error, state", [("good", "Sent"), (httpx.ConnectError, "Queued"), (httpx.ConnectTimeout, "Queued"), (httpx.ReadTimeout, "Unknown"), (None, "Unknown")])
def test_the_real_provider_is_tried_again_only_if_it_was_never_reached(web, on, monkeypatch, error, state):
    monkeypatch.setattr(settings, "whatsapp_api_url", URL)
    monkeypatch.setattr(settings, "whatsapp_api_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "whatsapp_waba_number", "919800000000")
    calls = []

    def answer(request):
        calls.append(request)
        if error and error != "good": raise error("test", request=request)
        return httpx.Response(200, json=GOOD if error else {})
    real = wa.DirectApiProvider(httpx.Client(transport=httpx.MockTransport(answer)))
    a = web("priya.s")
    ben = register(a, mobile=ME)
    match("dose_reminder", buttons=DOSE_BUTTONS, provider_name="message")       # a template with one value
    assert a.post(f"/tpt/{start_course(a, ben)}/remind").status_code in (200, 201)
    sender.tick(session_db, provider=real)
    sender.tick(session_db, provider=real)                      # straight away: it must not go twice
    assert last(ben, "dose_reminder").delivery_status == state and len(calls) == 1


def test_the_one_message_tool_sends_only_when_told_and_hides_the_key_and_number(monkeypatch, capsys):
    from scripts import whatsapp_test_send as tool
    calls = []

    def answer(request):
        calls.append(request)
        return httpx.Response(200, text=f"to 91{ME} key {KEY} id wamid.HBgTEST+/_-==")
    real = wa.DirectApiProvider(httpx.Client(transport=httpx.MockTransport(answer)))
    for name, value in (("whatsapp_api_url", URL), ("whatsapp_api_key", SecretStr(KEY)), ("whatsapp_waba_number", "919800000000")):
        monkeypatch.setattr(settings, name, value)
    assert tool.main(["--to", "98400000001", "--send"], real) == 2            # 11 digits
    assert tool.main(["--to", ME], real) == 0                                 # shows it only
    monkeypatch.setattr(settings, "whatsapp_api_url", "")
    assert tool.main(["--to", ME, "--send"], real) == 2                       # no confirmed address
    assert calls == []
    monkeypatch.setattr(settings, "whatsapp_api_url", URL)
    assert tool.main(["--to", ME, "--send"], real) == 0 and len(calls) == 1
    assert "visit the health facility immediately" in (shown := capsys.readouterr().out)       # the person sending it sees what it says
    for wrong in (["--template", "message"], ["--template", "message", "--value", " "], ["--value", "x"], ["--image", "https://example.test/x"],
                  ["--template", "evouchers", *["--value", "x"] * 5], ["--template", "evouchers", *["--value", "x"] * 5, "--image", "http://example.test/x"]):
        assert tool.main(["--to", ME, "--send", *wrong], real) == 2, wrong
    assert len(calls) == 1
    assert tool.main(["--to", ME, "--template", "message", "--value", "Asha {{1}}"], real) == 0 and "Your coordinator Asha {{1}}. will call" in capsys.readouterr().out
    assert "does not prove delivery" in shown and KEY not in shown and ME not in shown and "HBgTEST" not in shown and "==" not in shown


# ---------------------------------------------------------------- the sender
def test_off_sends_nothing_and_switching_on_never_releases_old_messages(web, api, monkeypatch):
    a = web("priya.s")
    ben = register(a)
    cid = start_course(a, ben)
    a.post(f"/tpt/{cid}/remind")
    old = last(ben, "dose_reminder")
    match("dose_reminder")
    fake = wa.FakeProvider()
    assert sender.tick(session_db, provider=fake) == 0 and not fake.sent and last(ben, "dose_reminder").delivery_status == "Queued"
    monkeypatch.setattr(settings, "whatsapp_test_numbers", ME)
    monkeypatch.setattr(settings, "whatsapp_mode", "test")
    assert sender.tick(session_db, provider=fake) == 0 and not fake.sent
    held = session_db().get(L, old.message_id)
    assert (held.delivery_status, held.error_code) == ("Held", "before_switch_on")
    a.post(f"/tpt/{cid}/remind")                                         # saved after switching on
    sender.tick(session_db, provider=fake)
    assert len(fake.sent) == 1 and fake.sent[0].to == ME
    monkeypatch.setattr(settings, "whatsapp_mode", "off")                # off, then on again: what was saved in between is held too
    a.post(f"/tpt/{cid}/remind")
    sender.tick(session_db, provider=fake)
    monkeypatch.setattr(settings, "whatsapp_mode", "test")
    sender.tick(session_db, provider=fake)
    assert len(fake.sent) == 1 and session_db().get(L, old.message_id).delivery_status == "Held"


def test_test_mode_reaches_only_the_listed_numbers(web, on):
    a = web("priya.s")
    ben = register(a, mobile="9840777002")
    match("dose_reminder")
    a.post(f"/tpt/{start_course(a, ben)}/remind")
    on.tick()
    assert not on.sent and last(ben, "dose_reminder").error_code == "not_a_test_number"


def test_a_message_is_marked_before_it_leaves_and_an_unclear_answer_is_never_sent_again(web, on):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder")
    a.post(f"/tpt/{start_course(a, ben)}/remind")

    def lost(out):
        assert last(ben, "dose_reminder").delivery_status == "Sending"   # already saved, so a crash now cannot send it twice
        raise ConnectionError("no answer")
    on.answer = lost
    on.tick(); on.tick(); on.tick()
    msg = last(ben, "dose_reminder")
    assert len(on.sent) == 1 and (msg.delivery_status, msg.error_code) == ("Unknown", "answer_unclear")
    assert a.post(f"/messages/{msg.message_id}/retry").json()["code"] == "not_failed"


def test_a_crash_while_sending_leaves_unknown(web, on):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder")
    a.post(f"/tpt/{start_course(a, ben)}/remind")
    s = session_db()
    s.execute(update(L).where(L.message_id == last(ben, "dose_reminder").message_id).values(delivery_status="Sending", claimed_at=utcnow() - timedelta(minutes=6))); s.commit()
    on.tick()
    assert not on.sent and last(ben, "dose_reminder").delivery_status == "Unknown"


def test_try_later_waits_then_gives_up_and_a_failed_message_is_sent_again_only_once(web, on):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder")
    a.post(f"/tpt/{start_course(a, ben)}/remind")

    def busy(_): raise wa.TryLater("busy")
    on.answer = busy
    on.tick(); on.tick()
    assert len(on.sent) == 1                                             # waits a minute before the second try
    for n in (2, 3, 4):
        s = session_db(); s.execute(update(L).where(L.delivery_status == "Queued").values(send_after=None)); s.commit()
        on.tick()
        assert len(on.sent) == n
    msg = last(ben, "dose_reminder")
    assert msg.delivery_status == "Failed"
    on.answer = None
    assert web("jothi").post(f"/messages/{msg.message_id}/retry").status_code in (403, 404)        # another state
    r = a.post(f"/messages/{msg.message_id}/retry")
    assert r.status_code == 200 and r.json()["message_id"] != msg.message_id
    assert a.post(f"/messages/{msg.message_id}/retry").json()["code"] == "already_retried"
    on.tick()
    new = last(ben, "dose_reminder")
    assert new.delivery_status == "Sent" and new.dose_id == msg.dose_id and session_db().get(L, msg.message_id).delivery_status == "Failed"


def test_refused_and_repeated_ids(web, on):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder")
    cid = start_course(a, ben)
    a.post(f"/tpt/{cid}/remind")

    def no(_): raise wa.Refused("bad_number")
    on.answer = no
    on.tick(); on.tick()
    assert len(on.sent) == 1 and last(ben, "dose_reminder").error_code == "provider:bad_number"
    on.answer = lambda _: "same-id"
    a.post(f"/tpt/{cid}/remind"); on.tick()
    a.post(f"/tpt/{cid}/remind"); on.tick(); on.tick()
    assert len(on.sent) == 3 and (last(ben, "dose_reminder").delivery_status, last(ben, "dose_reminder").error_code) == ("Unknown", "id_repeated")
    on.answer = lambda _: None
    a.post(f"/tpt/{cid}/remind"); on.tick()
    assert last(ben, "dose_reminder").delivery_status == "Unknown"


def test_two_senders_never_take_the_same_message(engine, monkeypatch):
    """The real claim, in four threads with their own connections. Everything is removed afterwards."""
    def make_session(): return Session(engine)
    tpl = SimpleNamespace(value_names_json="[]", provider_name="x", provider_template_id="1", header="none", approved_body="Hi", buttons_json=None)
    monkeypatch.setattr(sender, "check_message", lambda db, msg: (None, tpl))
    with make_session() as db:
        assert not db.scalar(select(L.message_id).where(L.delivery_status == "Queued").limit(1))
        rows = [L(recipient_mobile=ME, channel="WhatsApp", delivery_status="Queued") for _ in range(30)]
        db.add_all(rows); db.commit()
        ids = [x.message_id for x in rows]
    taken, start = [], threading.Barrier(4)

    def work():
        start.wait()
        while (job := sender._claim(make_session)) is not False:
            taken.append(job[0])
    try:
        monkeypatch.setattr(settings, "whatsapp_mode", "test")
        with make_session() as db: db.execute(update(m.SenderState).values(mode="test")); db.commit()
        with ThreadPoolExecutor(4) as pool:
            for f in [pool.submit(work) for _ in range(4)]: f.result(timeout=60)
        assert sorted(taken) == sorted(ids)                              # each one exactly once
    finally:
        with make_session() as db:
            db.execute(delete(L).where(L.message_id.in_(ids)))
            db.execute(update(m.SenderState).values(mode="off")); db.commit()


@pytest.mark.parametrize("change,reason", [("late", "too_late"), ("number", "number_changed"), ("answered", "not_needed"), ("stopped", "not_needed"), ("deleted", "no_consent"),
                                           ("consent", "no_consent"), ("template", "template_off"), ("language", "language_not_ready"), ("value", "values_missing")])
def test_everything_is_checked_again_just_before_sending(web, on, change, reason):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder")
    cid = start_course(a, ben)
    a.post(f"/tpt/{cid}/remind")
    msg, s = last(ben, "dose_reminder"), session_db()
    if change == "late": s.execute(update(L).where(L.message_id == msg.message_id).values(expires_at=utcnow() - timedelta(seconds=1)))
    if change == "number": s.execute(update(m.Beneficiary).where(m.Beneficiary.beneficiary_id == ben).values(whatsapp_no="9840777009"))
    if change == "answered": s.execute(update(m.DoseLog).where(m.DoseLog.dose_id == msg.dose_id).values(status="Taken"))
    if change == "stopped": s.execute(update(m.TptCourse).where(m.TptCourse.course_id == cid).values(status="Stopped"))
    if change == "deleted": s.execute(update(m.Beneficiary).where(m.Beneficiary.beneficiary_id == ben).values(is_deleted=True))
    if change == "consent": s.execute(text("DELETE FROM consent WHERE beneficiary_id = :b"), {"b": ben})
    if change == "template": s.execute(update(m.ProviderTemplate).values(is_active=False))
    if change == "language": s.execute(update(m.ProviderTemplate).values(language="English"))
    if change == "value": s.execute(update(L).where(L.message_id == msg.message_id).values(params_json='{"name": " "}'))
    s.commit()
    on.tick()
    got = session_db().get(L, msg.message_id)
    assert not on.sent and got.error_code == reason and got.delivery_status == ("Expired" if change == "late" else "Held")


def test_english_is_used_for_everyone_only_if_that_is_switched_on(web, on, monkeypatch):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder", language="English")
    monkeypatch.setattr(settings, "whatsapp_english_for_all", True)
    a.post(f"/tpt/{start_course(a, ben)}/remind")
    on.tick()
    assert len(on.sent) == 1


def test_values_are_put_in_safely_and_the_log_shows_what_was_sent(web, on):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder", names=("name", "dose_no"), body="{{1}}: dose {{2}}")
    a.post(f"/tpt/{start_course(a, ben)}/remind")
    s = session_db(); s.execute(update(L).where(L.beneficiary_id == ben).values(params_json=json.dumps({"name": "Lakshmi\n{{2}}", "dose_no": 1}))); s.commit()
    on.tick()
    assert on.sent[0].values == ["Lakshmi {{2}}", "1"] and last(ben, "dose_reminder").body == "Lakshmi {{2}}: dose 1"
    assert sender.clean_value(" a\n b\t\tc  ") == "a b c"


def test_results_and_unreal_meet_links_are_never_sent(web, on, monkeypatch):
    a = web("priya.s")
    ben = register(a)
    match("eprescription", names=("result",)); match("consult_link_patient", names=("doctor",))
    a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects", "agreed_at": soon(3)}).raise_for_status()
    s = session_db()
    s.add(L(template_id="eprescription", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", language="Tamil", params_json='{"result": "Positive"}', expires_at=utcnow() + timedelta(hours=1))); s.commit()
    on.tick()
    assert not on.sent and last(ben, "eprescription").error_code == "contains_result"
    assert last(ben, "consult_link_patient").error_code == "meet_not_connected"              # even though the chosen values do not include the link


def test_a_pasted_meet_link_is_real_but_an_old_one_is_not_sent(web, on):
    a = web("priya.s")
    ben = register(a)
    match("consult_link_patient", names=("doctor", "meet_link"))
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Side effects", "agreed_at": soon(3)}).json()["consult_id"]
    on.tick()
    assert not on.sent and last(ben, "consult_link_patient").error_code == "meet_not_connected"      # the placeholder code
    a.patch(f"/consults/{cid}", json={"action": "set_link", "meet_link": "https://meet.google.com/abc-defg-hij"}).raise_for_status()
    a.patch(f"/consults/{cid}", json={"action": "set_link", "meet_link": "https://meet.google.com/xyz-abcd-efg"}).raise_for_status()
    on.tick()
    s = session_db()
    rows = s.scalars(select(L).where(L.ref_id == cid, L.template_id == "consult_link_patient").order_by(L.message_id)).all()
    assert [(r.delivery_status, r.error_code) for r in rows[1:]] == [("Held", "not_needed"), ("Sent", None)]  # only the current link goes out
    assert len(on.sent) == 1


def test_sms_is_held_so_staff_can_see_that_a_call_is_needed(web, on):
    a = web("priya.s")
    ben = register(a)
    s = session_db(); s.execute(update(m.Beneficiary).where(m.Beneficiary.beneficiary_id == ben).values(whatsapp_no=None)); s.commit()
    start_course(a, ben)
    on.tick()
    rows = a.get(f"/messages?beneficiary={ben}").json()["items"]
    assert any(x["channel"] == "SMS" and x["delivery_status"] == "Held" and "call" in x["reason"] for x in rows) and not on.sent


# ---------------------------------------------------------------- calls from the provider
def test_the_webhook_refuses_anything_it_cannot_trust_or_read(api, on, monkeypatch):
    assert call(api, {"type": "text", "from": ME}, secret="wrong").status_code == 401
    assert api().post("/webhooks/whatsapp", json={"type": "text"}).status_code == 401
    for raw in (b"not json", b"[1]", b'{"events": 5}', b'"text"', b"\xff\xfe", b"[" * 20000, json.dumps({"events": [{}] * 101}).encode()):
        assert call(api, None, raw=raw).status_code == 422, raw[:20]
    assert call(api, {"type": "something new"}).json() == RECEIVED
    monkeypatch.setattr(settings, "whatsapp_webhook_secret", "")
    assert call(api, {"type": "text", "from": ME}).status_code == 503


def test_status_news_only_moves_forward_and_each_event_counts_once(web, api, on):
    a = web("priya.s")
    _, msg = sent_dose(on, a, register(a))
    news = lambda status, n: call(api, {"type": "status", "event_id": f"e{n}", "provider_message_id": msg.provider_message_id, "status": status}).json()  # noqa: E731
    now = lambda: session_db().get(L, msg.message_id).delivery_status  # noqa: E731
    assert news("Read", 1) == RECEIVED and now() == "Read"
    assert news("Read", 1) == RECEIVED and len(session_db().scalars(select(m.WebhookEvent)).all()) == 1
    for n, status in enumerate(("Sent", "Delivered", "Failed"), 2):
        news(status, n)
        assert now() == "Read"


def test_failed_then_delivered_and_news_that_comes_too_early(web, api, on):
    a = web("priya.s")
    ben = register(a)
    match("dose_reminder")
    cid = start_course(a, ben)
    on.answer = lambda _: "early-1"
    assert call(api, {"type": "status", "event_id": "x1", "provider_message_id": "early-1", "status": "Delivered"}).json() == RECEIVED
    a.post(f"/tpt/{cid}/remind")
    on.tick(); on.tick()
    msg = last(ben, "dose_reminder")
    assert msg.delivery_status == "Delivered"
    s = session_db(); s.execute(update(L).where(L.message_id == msg.message_id).values(delivery_status="Sent")); s.commit()
    call(api, {"type": "status", "event_id": "x2", "provider_message_id": "early-1", "status": "Failed", "error_code": "131026"})
    assert last(ben, "dose_reminder").error_code == "provider:131026"
    call(api, {"type": "status", "event_id": "x3", "provider_message_id": "early-1", "status": "Delivered"})
    assert last(ben, "dose_reminder").delivery_status == "Delivered" and last(ben, "dose_reminder").error_code is None


def test_on_a_shared_number_a_reply_changes_only_the_dose_it_answers(web, api, on):
    a = web("priya.s")
    one, two = register(a), register(a, name="Meena Narayanan", age=12, guardian_name="Narayanan K")
    c1, m1 = sent_dose(on, a, one)
    c2, m2 = sent_dose(on, a, two)
    assert m1.recipient_mobile == m2.recipient_mobile == ME
    first = lambda c: a.get(f"/tpt/{c}/doses").json()[0]["status"]  # noqa: E731
    assert call(api, {"type": "button", "event_id": "r1", "answers": m2.provider_message_id, "from": "+91 98407 77001", "button": "b1"}).status_code == 200
    assert (first(c1), first(c2)) == ("Pending", "Taken")
    # Without the message it answers, nothing changes, whoever uses the number
    call(api, {"type": "button", "event_id": "r2", "from": ME, "button": "b1"})
    call(api, {"type": "text", "event_id": "r3", "from": ME})
    assert first(c1) == "Pending"
    tasks = session_db().scalars(select(m.Task).where(m.Task.kind == "WhatsApp reply", m.Task.status == "Open")).all()
    assert len(tasks) == 1 and tasks[0].beneficiary_id is None and "7001" in tasks[0].title and ME not in tasks[0].title
    # From a different number, nothing changes either
    call(api, {"type": "button", "event_id": "r4", "answers": m1.provider_message_id, "from": "9840777055", "button": "b1"})
    assert first(c1) == "Pending"


def test_replies_twice_different_late_typed_and_unknown(web, api, on):
    a = web("priya.s")
    ben = register(a)
    cid, msg = sent_dose(on, a, ben)
    tap = lambda button, n, kind="button": call(api, {"type": kind, "event_id": f"t{n}", "answers": msg.provider_message_id, "from": ME, "button": button})  # noqa: E731
    dose = lambda: a.get(f"/tpt/{cid}/doses").json()[0]  # noqa: E731
    tasks = lambda kind: session_db().scalars(select(m.Task).where(m.Task.beneficiary_id == ben, m.Task.kind == kind, m.Task.status == "Open")).all()  # noqa: E731
    tap("b9", 1); tap(None, 2, "text"); tap("b1", 3, "text")             # a button with no meaning, and typed replies
    assert dose()["status"] == "Pending" and len(tasks("WhatsApp reply")) == 1
    tap("b4", 4); tap("b4", 5)
    assert len(tasks("Call back")) == 1
    tap("b3", 6); tap("b3", 7)                                           # feeling unwell: says nothing about whether the dose was taken
    assert dose()["status"] == "Pending" and dose()["side_effect"] and len(tasks("Side effect")) == 1
    assert len(session_db().scalars(select(L).where(L.beneficiary_id == ben, L.template_id == "dose_side_effect")).all()) == 1
    tap("b1", 8); tap("b1", 9)
    assert dose()["status"] == "Taken" and dose()["reported_via"] == "WhatsApp" and dose()["side_effect"] and len(tasks("WhatsApp reply")) == 1
    tap("b2", 10); tap("b2", 11)                                         # a different answer later: staff decide
    assert dose()["status"] == "Taken" and len(tasks("WhatsApp reply")) == 2
    rows = session_db().scalars(select(m.WebhookEvent)).all()
    assert not any(ME in str(vars(r)) for r in rows)


def test_a_reply_after_treatment_has_stopped_changes_nothing(web, api, on):
    a = web("priya.s")
    cid, msg = sent_dose(on, a, register(a))
    s = session_db(); s.execute(update(m.TptCourse).where(m.TptCourse.course_id == cid).values(status="Stopped")); s.commit()
    call(api, {"type": "button", "event_id": "z", "answers": msg.provider_message_id, "from": ME, "button": "b1"})
    assert a.get(f"/tpt/{cid}/doses").json()[0]["status"] == "Pending"


def test_unknown_numbers_are_ignored(api, on):
    before = len(session_db().scalars(select(m.Task.task_id)).all())
    call(api, {"type": "text", "event_id": "n1", "from": "9999999999"}); call(api, {"type": "text", "event_id": "n2", "from": "junk"}); call(api, {"type": "text", "event_id": "n3"})
    assert len(session_db().scalars(select(m.Task.task_id)).all()) == before


# ---------------------------------------------------------------- reminders and missed doses
def test_the_reminder_is_made_once_at_the_chosen_time(web, on):
    a = web("priya.s")
    ben = register(a)
    start_course(a, ben, reminder_time="19:30")
    mine = lambda: session_db().scalars(select(L).where(L.beneficiary_id == ben, L.template_id == "dose_reminder")).all()  # noqa: E731
    jobs.send_dose_reminders(session_db(), at("19:29")); assert mine() == []
    for when in ("19:30", "19:31", "23:50"):
        s = session_db(); jobs.make_reminders(s, at(when))
    rows = mine()
    assert len(rows) == 1 and rows[0].dose_id and rows[0].expires_at == at("23:59").replace(second=59)
    s = session_db(); jobs.make_reminders(s, at("08:00", TODAY + timedelta(days=1)))       # a new day, but before the chosen time
    assert len(mine()) == 1


def test_silence_counts_as_missed_only_if_the_reminder_arrived(web, api, on):
    a = web("priya.s")
    ben = register(a)
    cid = start_course(a, ben, 4)
    doses = session_db().scalars(select(m.DoseLog).where(m.DoseLog.course_id == cid).order_by(m.DoseLog.dose_no)).all()
    s = session_db()
    for d, status in zip(doses, ("Failed", "Unknown", "Sent", "Read")):
        s.add(L(template_id="dose_reminder", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", dose_id=d.dose_id, delivery_status=status))
    s.commit()
    run = lambda: web("sadhana").post("/jobs/run").json()  # noqa: E731
    run(); run()
    got = a.get(f"/tpt/{cid}/doses").json()
    assert [d["status"] for d in got[:5]] == ["Pending", "Pending", "Pending", "Missed", "Pending"]
    tasks = session_db().scalars(select(m.Task).where(m.Task.beneficiary_id == ben, m.Task.kind == "Dose not confirmed")).all()
    assert len(tasks) == 1 and "3 doses not confirmed" in tasks[0].title
    asked = last(ben, "missed_dose")
    assert asked.dose_id == doses[3].dose_id and asked.send_after == at("08:00") and asked.expires_at == at("23:59").replace(second=59)
    for n in (1, 2, 3):
        assert session_db().get(m.Task, tasks[0].task_id).status == "Open"
        assert a.post(f"/tpt/{cid}/doses", json={"dose_no": n, "status": "Taken"}).status_code in (200, 201)
    assert session_db().get(m.Task, tasks[0].task_id).status == "Done"


def test_staff_keep_a_reported_side_effect_and_ending_a_course_closes_its_task(web, api, on):
    a = web("priya.s")
    ben = register(a)
    cid, msg = sent_dose(on, a, ben, 2)
    call(api, {"type": "button", "event_id": "s1", "answers": msg.provider_message_id, "from": ME, "button": "b3"})
    a.post(f"/tpt/{cid}/doses", json={"dose_no": 3, "status": "Taken", "reported_via": "Call"})
    assert a.get(f"/tpt/{cid}/doses").json()[2]["side_effect"] == "Reported on WhatsApp"
    web("sadhana").post("/jobs/run")
    open_tasks = lambda: len(session_db().scalars(select(m.Task).where(m.Task.beneficiary_id == ben, m.Task.kind == "Dose not confirmed", m.Task.status == "Open")).all())  # noqa: E731
    assert open_tasks() == 1
    assert a.patch(f"/tpt/{cid}", json={"status": "Stopped", "outcome": "Stopped"}).status_code == 200
    assert open_tasks() == 0


def test_the_answer_to_we_did_not_hear_from_you_replaces_no_reply(web, api, on):
    a = web("priya.s")
    ben = register(a)
    match("missed_dose", buttons=DOSE_BUTTONS)
    cid = start_course(a, ben, 1)
    s = session_db()
    dose = s.scalar(select(m.DoseLog).where(m.DoseLog.course_id == cid, m.DoseLog.dose_no == 1))
    s.add(L(template_id="dose_reminder", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", dose_id=dose.dose_id, delivery_status="Delivered")); s.commit()
    web("sadhana").post("/jobs/run")
    s = session_db(); s.execute(update(L).where(L.template_id == "missed_dose").values(send_after=None)); s.commit()
    on.tick()
    msg = last(ben, "missed_dose")
    assert msg.delivery_status == "Sent"
    call(api, {"type": "button", "event_id": "q", "answers": msg.provider_message_id, "from": ME, "button": "b1"})
    got = a.get(f"/tpt/{cid}/doses").json()[0]
    assert got["status"] == "Taken" and got["reason_not_taken"] is None


def test_remind_now_is_only_for_a_dose_due_today(web):
    a = web("priya.s")
    cid = start_course(a, register(a), 2)
    assert a.post(f"/tpt/{cid}/doses", json={"dose_no": 3, "status": "Taken"}).status_code in (200, 201)
    assert a.post(f"/tpt/{cid}/remind").json()["code"] == "nothing_due"


def consult(a, ben, when):
    s = session_db()
    s.add(m.Teleconsult(consult_id="T-TEST-1", beneficiary_id=ben, doctor_id="D01", reason="Side effects", status="Scheduled", scheduled_at=when, meet_link="abc-defg-hij")); s.commit()


def test_consultation_reminders_go_to_both_and_follow_a_new_time(web, on, monkeypatch):
    a = web("priya.s")
    ben = register(a)
    when = utcnow().replace(microsecond=0, second=0) + timedelta(days=5)
    consult(a, ben, when)
    s = session_db(); s.execute(update(m.Doctor).where(m.Doctor.doctor_id == "D01").values(mobile="9840777090")); s.commit()
    mine = lambda: session_db().scalars(select(L).where(L.ref_id == "T-TEST-1", L.template_id == "consult_reminder").order_by(L.message_id)).all()  # noqa: E731
    run = lambda before: jobs.make_reminders(session_db(), when - before)  # noqa: E731
    run(timedelta(hours=25)); run(timedelta(hours=12)); assert mine() == []
    run(timedelta(hours=23, minutes=30)); run(timedelta(hours=23, minutes=29))
    assert [x.recipient for x in mine()] == ["beneficiary", "doctor"] and "1 day" in mine()[0].body
    run(timedelta(minutes=15)); run(timedelta(minutes=3)); run(timedelta(minutes=-1))
    assert len(mine()) == 4 and mine()[3].recipient_mobile == "9840777090" and mine()[3].expires_at == when
    old, when2 = when, when + timedelta(days=1)                          # a new time: the old reminders are not sent, new ones are made
    s = session_db(); s.execute(update(m.Teleconsult).where(m.Teleconsult.consult_id == "T-TEST-1").values(scheduled_at=when2)); s.commit()
    monkeypatch.setattr(settings, "meet_connected", True)
    match("consult_reminder", names=("time",))
    on.tick()
    assert not on.sent and mine()[0].error_code == "not_needed" and old != when2
    when = when2
    run(timedelta(minutes=10)); assert len(mine()) == 6
    s = session_db(); s.execute(update(m.Teleconsult).where(m.Teleconsult.consult_id == "T-TEST-1").values(status="Cancelled")); s.commit()
    run(timedelta(minutes=9)); assert len(mine()) == 6
    on.tick(); assert not on.sent


def test_no_day_before_reminder_when_the_time_was_agreed_late(web, api):
    a = web("priya.s")
    ben = register(a)
    when = utcnow().replace(microsecond=0) + timedelta(hours=23, minutes=40)
    consult(a, ben, when)
    s = session_db()
    s.add(L(template_id="consult_link_patient", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", ref_type="consult", ref_id="T-TEST-1", sent_at=utcnow())); s.commit()
    assert jobs.send_consult_reminders(session_db(), utcnow()) == 0


# ---------------------------------------------------------------- QR links
def test_the_picture_link_works_for_one_voucher_and_stops(web, api, on):
    a = web("priya.s")
    ben = register(a)
    match("voucher_issued", names=("voucher_id",), header="qr")
    v = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02"}]}).json()["vouchers"][0]["voucher_id"]
    on.tick()
    url = on.sent[0].image_url
    token = url.rsplit("/", 1)[1]
    assert url.startswith("https://example.test/api/v1/media/") and len(token) >= 40
    assert all(token not in str(vars(x)) for x in session_db().scalars(select(m.MediaLink)))        # only a fingerprint is stored
    get = lambda t=token: api().get(f"/media/{t}")  # noqa: E731
    r = get()
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG" and "no-store" in r.headers["cache-control"]
    assert get(token[:-1] + ("a" if token[-1] != "a" else "b")).status_code == get("x" * 500).status_code == 404
    change = lambda model, **kw: (lambda s: (s.execute(update(model).values(**kw)), s.commit()))(session_db())  # noqa: E731
    change(m.MediaLink, withdrawn_at=utcnow()); assert get().status_code == 404
    change(m.MediaLink, withdrawn_at=None, expires_at=utcnow() - timedelta(seconds=1)); assert get().status_code == 404
    change(m.MediaLink, expires_at=utcnow() + timedelta(hours=1)); assert get().status_code == 200
    s = session_db(); s.execute(update(m.Voucher).where(m.Voucher.voucher_id == v).values(status="Cancelled")); s.commit()
    assert get().status_code == 404


def test_an_evoucher_goes_out_with_its_qr_picture(web, api, on, monkeypatch):
    """The whole way, with the real sending code and a made-up reply. Which value goes where is made up too: REACH decides that."""
    for key, value in (("whatsapp_api_url", URL), ("whatsapp_api_key", SecretStr(KEY)), ("whatsapp_waba_number", "919800000000")):
        monkeypatch.setattr(settings, key, value)
    calls = []
    real = wa.DirectApiProvider(httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(json.loads(r.content)) or httpx.Response(200, json=GOOD))))
    a = web("priya.s")
    ben = register(a, mobile=ME)
    t = wa.catalogue()["evouchers"]
    names = ["name", "facility", "test", "voucher_details", "expiry"]      # the fourth is one line with the test, the lab and the voucher number
    admin = web("sadhana")
    assert "voucher_details" in next(x for x in admin.get("/provider-templates").json()["messages"] if x["template_id"] == "voucher_issued")["values"]
    assert "voucher_details" not in next(x for x in admin.get("/provider-templates").json()["messages"] if x["template_id"] == "welcome")["values"]
    saved = admin.put("/provider-templates/voucher_issued/English", json={"provider_name": "evouchers", "approved_body": t["body"], "value_names": names, "is_approved": True, "signed_off_by": "REACH", "is_active": True})
    assert saved.status_code == 200 and saved.json()["header"] == "qr", saved.text
    assert admin.put("/provider-templates/welcome/English", json={"provider_name": "message", "approved_body": "Your coordinator {{1}}. will call you shortly.", "value_names": ["voucher_details"]}).status_code == 422
    assert a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02"}]}).status_code in (200, 201)
    sender.tick(session_db, provider=real)       # the person chose Tamil and the approved template is English: held, and nothing leaves
    first = last(ben, "voucher_issued")
    assert (first.delivery_status, first.error_code) == ("Held", "language_not_ready") and not calls
    monkeypatch.setattr(settings, "whatsapp_english_for_all", True)
    assert a.post(f"/vouchers/{first.ref_id}/resend").status_code in (200, 201)
    sender.tick(session_db, provider=real)
    assert last(ben, "voucher_issued").delivery_status == "Sent" and len(calls) == 1
    header, body = calls[0]["template"]["components"]
    link = header["parameters"][0]["image"]["link"]
    assert header["type"] == "HEADER" and link.startswith("https://example.test/api/v1/media/") and body["type"] == "BODY" and len(body["parameters"]) == 5
    line = body["parameters"][3]["text"]
    assert line.startswith("IGRA") and ": " in line and line.endswith(f"Voucher {last(ben, 'voucher_issued').ref_id}") and "\n" not in line
    r = api().get(link.removeprefix("https://example.test/api/v1"))
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"



def test_a_home_visit_evoucher_uses_the_lab_visit_template(web, api, on, monkeypatch):
    """9 Dec 2026: the gateway has one e-voucher template. A home-visit voucher has the same values, so it goes with that template instead of being held."""
    for key, value in (("whatsapp_api_url", URL), ("whatsapp_api_key", SecretStr(KEY)), ("whatsapp_waba_number", "919800000000"), ("whatsapp_english_for_all", True)):
        monkeypatch.setattr(settings, key, value)
    calls = []
    real = wa.DirectApiProvider(httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(json.loads(r.content)) or httpx.Response(200, json=GOOD))))
    a, admin = web("priya.s"), web("sadhana")
    ben = register(a, mobile=ME, test_location="Home", address="12 Long Street, Anna Nagar, Chennai 600040")
    assert admin.put("/labs/L02/tests/IGRA", json={"home_visit": True}).status_code == 200
    issue = lambda: a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02", "visit_mode": "Home"}]})  # noqa: E731
    made = issue()
    assert made.status_code == 201, made.text
    sender.tick(session_db, provider=real)                      # no template signed off at all: held, as before
    first = last(ben, "voucher_issued_home")
    assert (first.delivery_status, first.error_code) == ("Held", "template_off") and not calls
    t = wa.catalogue()["evouchers"]
    assert admin.put("/provider-templates/voucher_issued/English", json={"provider_name": "evouchers", "approved_body": t["body"], "value_names": ["name", "facility", "test", "voucher_details", "expiry"],
                                                                         "is_approved": True, "signed_off_by": "REACH", "is_active": True}).status_code == 200
    assert a.post(f"/vouchers/{first.ref_id}/resend").status_code in (200, 201)
    sender.tick(session_db, provider=real)
    sent = last(ben, "voucher_issued_home")
    assert sent.delivery_status == "Sent" and len(calls) == 1 and calls[0]["template"]["name"] == "evouchers"
    header, body = calls[0]["template"]["components"]
    details = body["parameters"][3]["text"]
    assert header["parameters"][0]["image"]["link"].startswith("https://example.test/api/v1/media/") and "at your home by" in details and "Long Street" not in json.dumps(calls[0])   # never the address
    assert "at your home by" in sent.body and "Long Street" not in sent.body                 # the log shows what was really sent


def test_the_access_log_does_not_show_the_link():
    from app.main import HidePictureLinks
    rec = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", "/api/v1/media/very-secret-token?x=1", "1.1", 200), None)
    assert HidePictureLinks().filter(rec) and "very-secret" not in rec.getMessage() and "/media/***" in rec.getMessage()
    assert any(isinstance(f, HidePictureLinks) for f in logging.getLogger("uvicorn.access").filters)


# ---------------------------------------------------------------- Meta's format (made-up data in the published shape, not the provider's own samples)
OUR = "919800000000"
VERIFY = "a-verify-token-that-is-long-enough-1"


@pytest.fixture()
def meta(on, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_waba_number", OUR)
    monkeypatch.setattr(settings, "whatsapp_verify_token", VERIFY)
    return on


def envelope(number=OUR, field="messages", **value):
    return {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": field, "value": {
        "messaging_product": "whatsapp", "metadata": {"display_phone_number": number, "phone_number_id": "2"}, **value}}]}]}


def incoming(kind, content, answers=None, sender="91" + ME, mid="wamid.IN1"):
    x = {"id": mid, "timestamp": "1764500000", "type": kind, kind: content}
    if sender: x["from"] = sender
    if answers: x["context"] = {"from": OUR, "id": answers}
    return x


def hub(api, payload, secret=SECRET, **headers):
    raw = json.dumps(payload).encode()
    sign = {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()} if secret else {}
    return api().post("/webhooks/whatsapp", content=raw, headers={**sign, **headers})


def test_the_address_check_returns_the_challenge_only_for_the_right_token(api, meta, monkeypatch):
    def check(**kw):
        return api().get("/webhooks/whatsapp", params={f"hub.{k}": v for k, v in {"mode": "subscribe", "verify_token": VERIFY, "challenge": "1158201444", **kw}.items()})
    r = check()
    assert (r.status_code, r.text) == (200, "1158201444") and r.headers["content-type"].startswith("text/plain")
    assert [check(verify_token="wrong").status_code, check(mode="other").status_code, check(challenge="").status_code, check(verify_token=SECRET).status_code] == [403] * 4
    assert api().get("/webhooks/whatsapp").status_code == 403
    monkeypatch.setattr(settings, "whatsapp_verify_token", "")
    assert check(verify_token="").status_code == 503


def test_each_call_must_be_proved_in_the_one_chosen_way(api, meta, monkeypatch):
    ok = envelope(messages=[incoming("text", {"body": "hi"})])
    assert hub(api, ok).status_code == 200
    assert hub(api, ok, secret="wrong").status_code == 401
    assert hub(api, ok, secret=None).status_code == 401
    assert hub(api, ok, secret=None, **{"X-Webhook-Token": SECRET}).status_code == 401       # tokens are not on
    monkeypatch.setattr(settings, "whatsapp_webhook_auth", "token")
    assert hub(api, ok, secret=None, **{"X-Webhook-Token": SECRET}).status_code == 200
    assert hub(api, ok, secret=None, **{"X-Webhook-Token": "wrong"}).status_code == 401
    assert hub(api, ok, secret=None, Authorization=f"Bearer {SECRET}").status_code == 200     # a gateway that can only send a Bearer token
    assert hub(api, ok, secret=None, Authorization=f"bearer  {SECRET} ").status_code == 200
    assert hub(api, ok, secret=None, Authorization="Bearer wrong").status_code == 401
    assert hub(api, ok, secret=None, Authorization="Bearer ").status_code == 401
    assert hub(api, ok, secret=None, Authorization=SECRET).status_code == 401                 # not as a bare value
    assert hub(api, ok, secret=None, Authorization=f"Basic {SECRET}").status_code == 401
    monkeypatch.setattr(settings, "whatsapp_webhook_auth", "signature")
    assert hub(api, ok, secret=None, Authorization=f"Bearer {SECRET}").status_code == 401     # a token is never enough when signatures are on
    monkeypatch.setattr(settings, "whatsapp_webhook_auth", "token")
    assert hub(api, ok).status_code == 401                                                    # and now signatures are not


def test_valid_calls_get_the_agreed_answer_and_the_log_has_no_private_details(api, meta, monkeypatch, caplog):
    monkeypatch.setattr(settings, "whatsapp_webhook_auth", "token")
    caplog.set_level(logging.INFO, logger="tbshield.webhook")
    ok = envelope(messages=[incoming("text", {"body": "private words 42"})], statuses=[{"id": "wamid.PRIVATE", "status": "read", "recipient_id": "91" + ME}])
    r = hub(api, ok, secret=None, **{"X-Webhook-Token": SECRET})
    assert (r.status_code, r.json()) == (200, {"success": True, "message": "Webhook received successfully"})
    assert hub(api, ok, secret=None, **{"X-Webhook-Token": SECRET}).json() == RECEIVED
    assert hub(api, envelope(number="919811111111"), secret=None, **{"X-Webhook-Token": SECRET}).json() == RECEIVED
    assert hub(api, ok, secret=None, **{"X-Webhook-Token": "wrong-private-value"}).status_code == 401
    assert hub(api, ok).status_code == 401
    assert api().post("/webhooks/whatsapp", content=b"private words 42", headers={"X-Webhook-Token": SECRET}).status_code == 422
    api().get("/webhooks/whatsapp"); api().get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wrong-private-value", "hub.challenge": "1"})
    api().get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "1"})
    got = [x.getMessage() for x in caplog.records if x.name == "tbshield.webhook"]
    assert len(got) == 9
    for line, words in zip(got, ("1 status, 0 button, 1 other replies; 2 new, 0 repeated", "0 new, 2 repeated", "nothing for our number", "401 (we expect: token). Header sent: X-Webhook-Token yes, signature no",
                                 "X-Webhook-Token no, signature yes", "422", "no hub values", "wrong or incomplete", "address check: 200")):
        assert words in line
    for private in (SECRET, VERIFY, ME, "wamid", "private"):
        assert private not in " ".join(got)


def test_the_callback_address_is_the_real_route():
    from app.main import app
    found = {(method, r.path) for r in app.routes for method in (getattr(r, "methods", None) or ()) if str(getattr(r, "path", "")).endswith("/webhooks/whatsapp")}
    if not found: found = {(k.upper(), p) for p, ops in app.openapi()["paths"].items() if p.endswith("/webhooks/whatsapp") for k in ops}
    assert {("GET", "/api/v1/webhooks/whatsapp"), ("POST", "/api/v1/webhooks/whatsapp")} <= found
    base = {k: v for k, v in settings.model_dump().items() if not k.startswith("whatsapp")}
    base |= {"environment": "local", "whatsapp_mode": "off", "whatsapp_provider": "none", "whatsapp_test_numbers": "", "whatsapp_webhook_secret": "", "whatsapp_verify_token": "", "public_base_url": ""}
    good = "https://example.test/tbshield/api/v1/webhooks/whatsapp"
    Settings(**{**base, "whatsapp_webhook_url": good})
    Settings(**{**base, "whatsapp_webhook_url": good, "public_base_url": "https://example.test/tbshield/api/v1"})
    for bad in ({"whatsapp_webhook_url": good.replace("https", "http")}, {"whatsapp_webhook_url": good + "/"}, {"whatsapp_webhook_url": good + "?a=1"}, {"whatsapp_webhook_url": "https://[bad"},
                {"whatsapp_webhook_url": "https://example.test/other"}, {"whatsapp_webhook_url": good, "public_base_url": "https://elsewhere.test/api/v1"}):
        with pytest.raises(ValidationError, match="WHATSAPP_WEBHOOK_URL"):
            Settings(**{**base, **bad})


def test_webhook_settings_are_checked_at_start():
    base = {k: v for k, v in settings.model_dump().items() if not k.startswith("whatsapp")}
    base |= {"environment": "local", "whatsapp_mode": "off", "whatsapp_provider": "none", "whatsapp_test_numbers": "", "whatsapp_webhook_secret": SECRET}
    Settings(**base, whatsapp_verify_token=VERIFY)
    for bad in ({"whatsapp_verify_token": "short"}, {"whatsapp_verify_token": SECRET}, {"whatsapp_webhook_auth": "none"}):
        with pytest.raises(ValidationError, match="WHATSAPP_"):
            Settings(**{**base, **bad})


def test_meta_delivery_news_and_button_taps_reach_the_right_dose(web, api, meta):
    a = web("priya.s")
    ben, other = register(a, mobile=ME), register(a, mobile=ME, name="Second Person")      # two people, one phone
    _, msg = sent_dose(meta, a, ben)
    cid2 = start_course(a, other)
    for word, state in (("sent", "Sent"), ("delivered", "Delivered"), ("read", "Read"), ("delivered", "Read")):
        assert hub(api, envelope(statuses=[{"id": msg.provider_message_id, "status": word, "timestamp": "1", "recipient_id": "91" + ME}])).status_code == 200
        assert last(ben, "dose_reminder").delivery_status == state
    tap = envelope(messages=[incoming("button", {"payload": "b1", "text": "Taken"}, msg.provider_message_id)])
    assert hub(api, tap).json() == RECEIVED
    assert hub(api, tap).json() == RECEIVED            # the same call again
    s = session_db()
    assert len(s.scalars(select(m.WebhookEvent).where(m.WebhookEvent.kind == "button")).all()) == 1      # and it counted once
    assert s.get(m.DoseLog, msg.dose_id).status == "Taken"
    assert set(s.scalars(select(m.DoseLog.status).where(m.DoseLog.course_id == cid2))) == {"Pending"}
    # the reply itself is kept with which button it was, also when the words people send are not saved (checked below)
    (one,) = kept()
    assert (one.kind, one.action, one.beneficiary_id) == ("button", "taken", ben)
    shown = a.get("/whatsapp/logs", params={"direction": "in"}).json()["items"]
    assert [(x["kind"], x["action"], x["result"], x["beneficiary_id"]) for x in shown] == [("button", "taken", "Applied", ben)]
    # a button we do not know, and a button under a message that is not ours, have no meaning to keep
    hub(api, envelope(messages=[incoming("button", {"payload": "zz", "text": "Something"}, msg.provider_message_id, mid="w7")]))
    hub(api, envelope(messages=[incoming("button", {"payload": "b1", "text": "Taken"}, "wamid.NOT-OURS", mid="w8")]))
    assert [x.action for x in kept()] == ["taken", None, None]


def test_the_tapped_button_is_kept_when_words_are_not_saved(web, api, meta, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_save_text", False)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    _, msg = sent_dose(meta, a, ben)
    hub(api, envelope(messages=[incoming("button", {"payload": "b2", "text": "Not taken"}, msg.provider_message_id)]))
    (one,) = kept()
    assert one.body is None and one.action in ("taken", "not_taken", "side_effect") and one.action == json.loads(msg.buttons_json)["b2"]
    assert a.get("/whatsapp/logs", params={"direction": "in"}).json()["items"][0]["action"] == one.action


def test_failed_news_keeps_the_error_code(web, api, meta):
    a = web("priya.s")
    ben = register(a, mobile=ME)
    _, msg = sent_dose(meta, a, ben)
    hub(api, envelope(statuses=[{"id": msg.provider_message_id, "status": "failed", "errors": [{"code": 131049, "title": "x"}]}]))
    assert (last(ben, "dose_reminder").delivery_status, last(ben, "dose_reminder").error_code) == ("Failed", "provider:131049")


@pytest.mark.parametrize("kind, content, linked, sender", [
    ("text", {"body": "private words 42"}, True, "91" + ME), ("text", {"body": "private words 42"}, False, "91" + ME), ("image", {"id": "9"}, True, "91" + ME),
    ("button", {"payload": "unknown", "text": "Taken"}, True, "91" + ME), ("button", {"payload": "b1"}, False, "91" + ME),
    ("button", {"payload": "b1"}, True, None), ("button", {"payload": "b1"}, True, "919840777009")])
def test_unclear_meta_replies_never_change_a_dose_and_their_words_are_not_kept(web, api, meta, kind, content, linked, sender):
    a = web("priya.s")
    ben = register(a, mobile=ME)
    _, msg = sent_dose(meta, a, ben)
    assert hub(api, envelope(messages=[incoming(kind, content, msg.provider_message_id if linked else None, sender)])).json() == RECEIVED
    s = session_db()
    tasks = s.scalars(select(m.Task).where(m.Task.kind == "WhatsApp reply")).all()
    assert s.get(m.DoseLog, msg.dose_id).status == "Pending"
    assert len(tasks) == (0 if sender == "919840777009" else 1)               # nobody is registered with that number
    assert not any("private words" in t.title for t in tasks)


def test_only_our_number_is_read_and_odd_items_do_not_block_the_rest(meta, monkeypatch):
    def read(payload): return wa.read_events(json.dumps(payload).encode())
    ok = {"id": "wamid.A", "status": "delivered"}
    assert read(envelope(number="919811111111", statuses=[ok])) == [] == read(envelope(field="account_update", statuses=[ok]))
    assert len(read(envelope(number="+91 98000 00000", statuses=[ok]))) == 1
    odd = [5, None, {}, {"id": 7, "status": "read"}, {"id": "x" * 81, "status": "read"}, {"id": "wamid.B", "status": ["read"]}, {"id": "wamid.B", "status": "played"}, ok]
    assert [e.provider_message_id for e in read(envelope(statuses=odd))] == ["wamid.A"]
    got = read(envelope(messages=[5, {}, incoming("system", {"type": "user_changed_number"}), incoming("reaction", {"message_id": "wamid.A"}), incoming("reaction", {"message_id": "wamid.A", "emoji": "👍"}, mid="r1"),
                                  incoming("interactive", {"type": "button_reply", "button_reply": {"id": "b2", "title": "x"}}, "wamid.A", mid="r2"),
                                  incoming("interactive", {"type": "list_reply", "list_reply": {"id": "b3", "title": "x"}}, "wamid.A", mid="r3"), incoming("text", "odd", "y" * 81, mid="r4")]))
    assert [(e.kind, e.button, e.provider_message_id) for e in got] == [("text", None, "wamid.A"), ("button", "b2", "wamid.A"), ("button", "b3", "wamid.A"), ("text", None, None)]
    for bad in ({"object": "whatsapp_business_account"}, {"object": "whatsapp_business_account", "entry": 5}, envelope(statuses=[{"id": f"w{i}", "status": "read"} for i in range(1001)])):
        with pytest.raises(ValueError): read(bad)
    monkeypatch.setattr(settings, "whatsapp_waba_number", "")
    with pytest.raises(wa.NotSetUp): read(envelope(statuses=[ok]))


def test_a_full_batch_is_taken_and_a_missing_number_asks_for_a_later_try(api, meta, monkeypatch):
    many = envelope(statuses=[{"id": f"wamid.{i}", "status": "read", "pad": "x" * 400} for i in range(1000)])
    assert len(json.dumps(many)) > 256 * 1024 and hub(api, many).json() == RECEIVED
    assert len(session_db().scalars(select(m.WebhookEvent.webhook_event_id)).all()) == 1000
    monkeypatch.setattr(settings, "whatsapp_waba_number", "")
    assert hub(api, many).status_code == 503


def test_the_access_log_does_not_show_the_verify_token():
    from app.main import HidePictureLinks
    rec = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", f"/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token={VERIFY}&hub.challenge=1", "1.1", 200), None)
    assert HidePictureLinks().filter(rec) and VERIFY not in rec.getMessage() and "hub.challenge=1" in rec.getMessage()


# ---------------------------------------------------------------- saved messages and the WhatsApp Logs page
I = m.WhatsappIncoming


def kept():
    return session_db().scalars(select(I).order_by(I.incoming_id)).all()


def test_words_are_saved_only_if_that_is_switched_on_and_each_message_once(web, api, meta, monkeypatch):
    assert Settings.model_fields["whatsapp_save_text"].default is False
    monkeypatch.setattr(settings, "whatsapp_save_text", False)
    hub(api, envelope(messages=[incoming("text", {"body": "private words 42"})]))
    (one,) = kept()
    assert (one.kind, one.mobile, one.body, one.beneficiary_id, one.provider_message_id) == ("text", ME, None, None, "wamid.IN1")
    assert one.action is None, "typed words are not a button"
    monkeypatch.setattr(settings, "whatsapp_save_text", True)
    hub(api, envelope(messages=[incoming("text", {"body": "private words 42"})]))             # the same message again: words are not added later
    assert [x.body for x in kept()] == [None]
    hub(api, envelope(messages=[incoming("text", {"body": "வணக்கம் 👍"}, mid="w2")]))
    assert [x.body for x in kept()] == [None, "வணக்கம் 👍"]


@pytest.mark.parametrize("kind, content, saved, words", [
    ("image", {"id": "9", "caption": "my report"}, "image", "my report"), ("audio", {"id": "9"}, "audio", None), ("button", {"payload": "b9", "text": "Yes"}, "button", "Yes"),
    ("interactive", {"type": "button_reply", "button_reply": {"id": "b9", "title": "No"}}, "interactive", "No"), ("reaction", {"message_id": "x", "emoji": "👍"}, "reaction", "👍"),
    ("text", {"body": ["odd"]}, "text", None), ("text", {"body": "a\x00b\ud800c\nd"}, "text", "abc\nd"), ("text", {"body": "x" * 9000}, "text", "x" * 4096), ("a-new-kind-that-is-very-long", {}, "other", None)])
def test_each_kind_of_message_is_saved_safely(api, meta, monkeypatch, kind, content, saved, words):
    monkeypatch.setattr(settings, "whatsapp_save_text", True)
    assert hub(api, envelope(messages=[incoming(kind, content)])).json() == RECEIVED
    assert [(x.kind, x.body) for x in kept()] == [(saved, words)]


def test_a_person_is_linked_only_by_the_message_that_was_answered(web, api, meta):
    a = web("priya.s")
    ben = register(a, mobile=ME)
    _, msg = sent_dose(meta, a, ben)
    pid = msg.provider_message_id
    hub(api, envelope(messages=[incoming("text", {"body": "x"}, pid, mid="1"), incoming("text", {"body": "x"}, None, mid="2"), incoming("text", {"body": "x"}, pid, "919840777009", mid="3"), incoming("text", {"body": "x"}, pid, None, mid="4")]))
    assert [(x.beneficiary_id, x.message_id) for x in kept()] == [(ben, msg.message_id), (None, None), (None, None), (ben, msg.message_id)]


def test_a_call_that_is_not_genuine_saves_nothing(api, meta):
    assert hub(api, envelope(messages=[incoming("text", {"body": "x"})]), secret="wrong" * 10).status_code == 401 and kept() == []


def test_the_logs_show_both_ways_with_status_history_and_filters(web, api, meta, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_save_text", True)
    a = web("sadhana")
    ben = register(a, mobile=ME, name="Logs Person")
    _, msg = sent_dose(meta, a, ben)
    hub(api, envelope(statuses=[{"id": msg.provider_message_id, "status": "delivered"}], messages=[incoming("text", {"body": "<b>hello</b>"}, msg.provider_message_id)]))
    get = lambda **kw: (lambda r: (r.status_code, r.json()))(a.get("/whatsapp/logs", params=kw))  # noqa: E731
    code, d = get(q="Logs Person", size=100)
    got, out = [x for x in d["items"] if x["direction"] == "in"], [x for x in d["items"] if x["id"] == msg.message_id and x["direction"] == "out"]
    assert code == 200 and d["save_text"] and len(got) == len(out) == 1
    assert (got[0]["body"], got[0]["name"], got[0]["result"], got[0]["mobile"], got[0]["answers_message_id"]) == ("<b>hello</b>", "Logs Person", "Task", "•••••• " + ME[-4:], msg.message_id)
    assert out[0]["status"] == "Delivered" and [h["status"] for h in out[0]["history"]] == ["Delivered"] and out[0]["sent_to_provider_at"]
    text_out = json.dumps(d)
    assert ME not in text_out and "wamid" not in text_out and msg.provider_message_id not in text_out
    assert [x["direction"] for x in get(direction="in")[1]["items"]] == ["in"] and {x["direction"] for x in get(direction="out")[1]["items"]} == {"out"}
    assert get(status="Delivered", q="Logs Person")[1]["total"] == 1 and get(direction="in", status="Delivered")[1]["total"] == 0
    assert get(direction="in", q=ME)[1]["total"] == get(direction="in", q=ME[-4:])[1]["total"] == 1 and get(q="%")[1]["total"] == 0
    today, later = TODAY.isoformat(), (TODAY + timedelta(days=1)).isoformat()
    assert get(direction="in", **{"from": today, "to": today})[1]["total"] == 1 and get(**{"from": later})[1]["total"] == 0
    assert get(status="x")[0] == get(direction="x")[0] == 422
    total, seen = get()[1]["total"], []
    for p in range(1, total // 7 + 2): seen += [(x["direction"], x["id"]) for x in get(page=p, size=7)[1]["items"]]
    assert len(seen) == len(set(seen)) == total


def test_who_sees_what_in_the_logs(web, api, meta):
    admin = web("sadhana")
    ben = register(admin, mobile=ME)                      # in Tamil Nadu
    _, msg = sent_dose(meta, admin, ben)
    hub(api, envelope(messages=[incoming("text", {"body": "x"}, msg.provider_message_id, mid="1"), incoming("text", {"body": "x"}, None, mid="2")]))
    s = session_db()
    user = s.scalar(select(m.AppUser).where(m.AppUser.username == "priya.s"))
    home = s.scalar(select(m.District.state_id).join(m.Facility, m.Facility.district_id == m.District.district_id).join(m.Beneficiary, m.Beneficiary.facility_id == m.Facility.facility_id).where(m.Beneficiary.beneficiary_id == ben))
    away = s.scalar(select(m.State.state_id).where(m.State.state_id != home).limit(1))
    staff = web("priya.s")

    def seen(state):
        s.execute(update(m.AppUser).where(m.AppUser.user_id == user.user_id).values(scope_state_id=state)); s.commit()
        return [x["beneficiary_id"] for x in staff.get("/whatsapp/logs", params={"direction": "in"}).json()["items"]]
    assert sorted(map(str, seen(None))) == sorted([ben, "None"]) and seen(home) == [ben] and seen(away) == []
    s.execute(update(m.Beneficiary).where(m.Beneficiary.beneficiary_id == ben).values(is_deleted=True)); s.commit()
    assert seen(None) == [None]
    assert api().get("/whatsapp/logs").status_code == 401


def test_database_errors_never_show_what_was_being_saved(engine):
    from app.db import engine as real
    assert real.hide_parameters
    assert "private" not in repr(wa.Event("text", "k", None, words="private", own_id="private"))


# ---------------------------------------------------------------- Super Admin
def test_only_a_super_admin_sees_the_status_and_it_has_no_secrets(web, on):
    assert web("priya.s").get("/whatsapp/status").status_code == 403 and web("priya.s").get("/provider-templates").status_code == 403
    r = web("sadhana").get("/whatsapp/status")
    assert r.status_code == 200 and r.json()["mode"] == "test" and r.json()["test_numbers"] == 1 and SECRET not in r.text and ME not in r.text


def test_a_template_can_be_switched_on_only_when_everything_fits(web, api, monkeypatch):
    a = web("sadhana")
    data = a.get("/provider-templates").json()
    assert len(data["provider"]) == 48 and data["matches"] == []         # nothing is matched by itself
    assert all(p["body"] and p["status"] == "APPROVED" for p in data["provider"])
    # None of the real 14 asks about a dose, so this made-up one is used for the rules
    one, wording = "made_up_dose", "Hello {{1}}, did you take your dose?"
    made_up = {"name": one, "id": "77", "values": 1, "header": "none", "language": "en", "category": "UTILITY", "status": "APPROVED", "body": wording, "buttons": ["Yes", "No"]}
    listed = {**wa.catalogue(), one: made_up, "paused": {**made_up, "name": "paused", "status": "PAUSED"}}
    monkeypatch.setattr(wa, "catalogue", lambda: listed)
    good = {"provider_name": one, "approved_body": "Hello {{1}}, did you take your dose?", "value_names": ["name"], "buttons": {"Y": "taken", "N": "not_taken"},
            "is_approved": True, "signed_off_by": "Someone at REACH", "is_active": True}
    put = lambda t="dose_reminder", lang="English", **kw: a.put(f"/provider-templates/{t}/{lang}", json={**good, **kw})  # noqa: E731
    assert web("priya.s").put("/provider-templates/dose_reminder/English", json=good).status_code == 403
    assert put("nope").status_code == 404 and put(lang="French").status_code == 404
    for bad in ({"provider_name": "nothing"}, {"provider_name": "paused"}, {"provider_name": "message", "approved_body": listed["message"]["body"]}, {"approved_body": wording + " Reply soon."},
                {"buttons": {"Y": "taken", "N": "not_taken", "U": "side_effect"}}, {"approved_body": "No values here"}, {"approved_body": "{{1}} and {{2}}"}, {"approved_body": "Hello {{name}}"}, {"value_names": []},
                {"value_names": ["result"]}, {"buttons": {}}, {"buttons": {"Y": "taken"}}, {"buttons": {"Y": "taken", "N": "delete"}}, {"is_approved": False}, {"signed_off_by": " "}):
        assert put(**bad).status_code == 422, bad
    assert put(lang="Tamil").status_code == 422                          # the provider's templates are in English
    assert put("tpt_complete").status_code == 422                        # Taken / Not taken belong to dose messages only
    assert put("result_to_coordinator", value_names=["test"], buttons={}).status_code == 422
    assert put("consult_link_patient", value_names=["doctor"], buttons={}).status_code == 200      # a link message can be matched without Meet: the sender never sends a placeholder
    r = put()
    assert r.status_code == 200, r.text
    assert r.json()["is_active"] and r.json()["provider_template_id"] == "77"
    assert put(is_active=False, is_approved=False, signed_off_by=None, buttons={}).json()["is_active"] is False     # a draft may be incomplete
    assert len(a.get("/provider-templates").json()["matches"]) == 2          # dose_reminder, and consult_link_patient above
    assert any("WhatsApp template" in x["detail"] for x in a.get("/activity?size=20").json()["items"])


def test_a_refused_call_shows_only_fixed_words_and_codes():
    body = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {"statuses": [
        {"id": "wamid.SECRETID", "status": "failed", "recipient_id": "919812345678", "errors": [{"code": 131053, "title": "Media upload error 919812345678"}]},
        {"id": "wamid.X", "status": "<b>odd</b>", "errors": [{"code": "131000"}, "x"]}], "messages": [{"from": "919812345678", "text": {"body": "private words"}}]}}]}]}
    said = wa.unproved(json.dumps(body).encode())
    assert "failed x1" in said and "other x1" in said and "error codes 131053;" in said and "incoming messages 1" in said
    assert not any(x in said for x in ("SECRETID", "9812345678", "private", "Media", "odd"))
    for junk in (b"", b"abc", b"[]", b'{"entry": 5}', b'{"entry": [{"changes": [{"value": 7}]}]}'):
        assert "statuses none; error codes none; incoming messages 0" in wa.unproved(junk)


def test_the_qr_picture_is_a_kind_whatsapp_accepts():
    """8-bit RGB: WhatsApp refused the 1-bit black-and-white kind (error 131053)."""
    import io
    import struct
    from PIL import Image
    from app.routers.whatsapp import qr_png
    data = qr_png("TBS:" + "a" * 32)
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">IIBB", data[16:26])[2:] == (8, 2) and len(data) < 100_000
    im = Image.open(io.BytesIO(data)); im.load()
    assert im.mode == "RGB" and im.size[0] == im.size[1] >= 300 and set(im.getdata()) == {(0, 0, 0), (255, 255, 255)} and im.getpixel((0, 0)) == (255, 255, 255)
    import segno
    want = segno.make("TBS:" + "a" * 32, error="m").matrix
    assert all((im.getpixel(((c + 4) * 12 + 6, (r + 4) * 12 + 6)) == (0, 0, 0)) == bool(want[r][c]) for r in range(len(want)) for c in range(len(want)))


def test_a_super_admin_can_add_test_numbers_in_settings(web, on):
    """Numbers added in Settings count as test numbers at once. Other staff never see them."""
    a, admin, other = web("priya.s"), web("sadhana"), "9840777003"
    ben = register(a, mobile=other)
    match("dose_reminder")
    cid = start_course(a, ben)
    a.post(f"/tpt/{cid}/remind"); on.tick()
    assert not on.sent and last(ben, "dose_reminder").error_code == "not_a_test_number"
    put = lambda v: admin.put("/settings", json={"values": {"whatsappTestNumbers": v}})  # noqa: E731
    for bad in ("12345", "9840777003, 1234567890", ", ".join(f"98407770{i:02d}" for i in range(16)), "+919840777003"):
        assert put(bad).status_code == 422, bad
    assert a.put("/settings", json={"values": {"whatsappTestNumbers": other}}).status_code == 403
    r = put(f" {other};9840777004 ,{other}")
    assert r.status_code == 200 and r.json()["whatsappTestNumbers"] == f"{other}, 9840777004"
    assert sender.test_numbers(session_db()) == {ME, other, "9840777004"}
    assert "whatsappTestNumbers" in admin.get("/settings").json() and "whatsappTestNumbers" not in a.get("/settings").json()
    assert other in admin.get("/web/data").text and other not in a.get("/web/data").text
    assert admin.get("/whatsapp/status").json()["test_numbers"] == 3
    a.post(f"/tpt/{cid}/remind"); on.tick()
    assert len(on.sent) == 1 and last(ben, "dose_reminder").delivery_status == "Sent"
    assert put("").status_code == 200 and sender.test_numbers(session_db()) == {ME}


def test_sending_can_be_opened_to_everyone_registered_from_now_on(web, on):
    """Earlier records (samples) and those made by a qa. test account still get nothing. Listed numbers always do."""
    a, admin = web("priya.s"), web("sadhana")
    match("dose_reminder")
    early = register(a, mobile="9840777011")
    courses = {}
    def remind(ben):
        if ben not in courses: courses[ben] = start_course(a, ben)
        on.sent.clear(); a.post(f"/tpt/{courses[ben]}/remind"); on.tick()
        return last(ben, "dose_reminder")
    assert remind(early).error_code == "not_a_test_number"
    assert a.put("/settings", json={"values": {"whatsappOpenFrom": True}}).status_code == 403
    since = admin.put("/settings", json={"values": {"whatsappOpenFrom": True}}).json()["whatsappOpenFrom"]
    assert since and admin.put("/settings", json={"values": {"whatsappOpenFrom": True}}).json()["whatsappOpenFrom"] == since      # the first moment is kept
    assert a.get("/web/data").json()["whatsapp"]["open"] is True
    s = session_db(); s.execute(update(m.Beneficiary).where(m.Beneficiary.beneficiary_id == early).values(created_at=utcnow() - timedelta(hours=1))); s.commit()
    assert remind(early).error_code == "not_a_test_number"                       # registered before: still not
    late = register(a, mobile="9840777012", name="Late Person")
    s = session_db(); s.execute(update(m.Beneficiary).where(m.Beneficiary.beneficiary_id == late).values(created_at=utcnow() + timedelta(seconds=5))); s.commit()
    assert remind(late).delivery_status == "Sent" and len(on.sent) == 1
    s = session_db(); s.execute(update(m.AppUser).where(m.AppUser.username == "priya.s").values(username="qa.coord")); s.commit()
    msg = last(late, "dose_reminder"); s = session_db()
    assert not sender.may_get(s, msg, s.get(m.Beneficiary, late))                  # our own checks never message anyone
    s.execute(update(m.AppUser).where(m.AppUser.username == "qa.coord").values(username="qa.admin")); s.commit()
    s = session_db(); assert sender.may_get(s, msg, s.get(m.Beneficiary, late))                      # other accounts, whatever their name, are real users
    s.execute(update(m.AppUser).where(m.AppUser.username == "qa.admin").values(username="priya.s")); s.commit()
    assert admin.put("/settings", json={"values": {"whatsappOpenFrom": False}}).json()["whatsappOpenFrom"] == ""
    s = session_db(); assert not sender.may_get(s, msg, s.get(m.Beneficiary, late))


SHEET = {      # apv-template1.xlsx (2 Dec 2026): our message -> the provider's template and what goes in each value
    "tpt_start": ("text", ["name", "doctor", "regimen", "duration", "word_tb", "every_dose_weekly"]),
    "dose_taken_reply": ("reminders2", ["name", "dose_no", "total", "next_date", "word_completed"]),
    "dose_not_taken_reply": ("reminders3", ["word_today", "word_coordinator", "word_double"]),
    "followup_taken_reply": ("thanks", ["word_confirming"]),
    "followup_not_taken_reply": ("report", ["word_today", "word_coordinator_space"]),
}


def use_sheet(web, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_english_for_all", True)
    admin = web("sadhana")
    for ours, (theirs, names) in SHEET.items():
        r = admin.put(f"/provider-templates/{ours}/English", json={"provider_name": theirs, "approved_body": wa.catalogue()[theirs]["body"], "value_names": names, "is_approved": True, "signed_off_by": "REACH", "is_active": True})
        assert r.status_code == 200, r.text


def test_treatment_start_uses_the_weekly_template_only_for_weekly_treatment(web, on, monkeypatch):
    use_sheet(web, monkeypatch)
    a = web("priya.s")
    weekly, daily = register(a, mobile=ME), register(a, mobile=ME, name="Meena Narayanan", relation_to_index="Daughter")
    start_course(a, weekly, regimen_id="3HP"); start_course(a, daily)
    on.tick()
    msg = last(weekly, "tpt_start")
    assert msg.delivery_status == "Sent" and "once a week for 12 weeks" in msg.body and "from developing TB." in msg.body and "on every dose day at your preferred time" in msg.body and "{{" not in msg.body
    assert on.sent[-1].template_name == "text" and len(on.sent[-1].values) == 6
    held = last(daily, "tpt_start")
    assert (held.delivery_status, held.error_code) == ("Held", "values_missing")       # the template says "once a week"


def test_dose_answers_use_the_templates_of_the_providers_sheet(web, api, on, monkeypatch):
    use_sheet(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    match("dose_reminder", buttons=DOSE_BUTTONS); match("missed_dose", buttons=DOSE_BUTTONS)
    cid = start_course(a, ben, regimen_id="3HP")
    assert a.post(f"/tpt/{cid}/remind").status_code in (200, 201)
    on.tick()
    msg = last(ben, "dose_reminder")
    call(api, {"type": "button", "event_id": "s1", "answers": msg.provider_message_id, "from": ME, "button": "b2"})
    on.tick()
    no = last(ben, "dose_not_taken_reply")
    assert no.delivery_status == "Sent" and "take your dose today if you can" in no.body and "contact your coordinator for guidance. Do not take a double dose." in no.body
    assert on.sent[-1].template_name == "reminders3" and on.sent[-1].values == ["today", "coordinator", "double"]
    s = session_db(); s.execute(update(m.DoseLog).where(m.DoseLog.dose_id == msg.dose_id).values(status="Pending", reason_not_taken=None, reported_via=None)); s.commit()
    again = last(ben, "dose_reminder")
    s = session_db(); s.add(L(template_id="dose_reminder", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", dose_id=again.dose_id, delivery_status="Sent", provider_message_id="again-1", buttons_json=json.dumps(DOSE_BUTTONS))); s.commit()
    call(api, {"type": "button", "event_id": "s2", "answers": "again-1", "from": ME, "button": "b1"})
    on.tick()
    yes = last(ben, "dose_taken_reply")
    due = TODAY + timedelta(days=7)
    assert yes.delivery_status == "Sent" and f"Dose 1 of 12 recorded. Your next dose is on {due:%d %b %Y}." in yes.body and "the full course is completed." in yes.body
    assert on.sent[-1].template_name == "reminders2"


@pytest.mark.parametrize("button, template, words, sent_as", [("b1", "followup_taken_reply", "Thanks for confirming! Recorded.", "thanks"),
                                                               ("b2", "followup_not_taken_reply", "Please take it today . We have informed your coordinator so they can help.", "report")])
def test_the_next_day_question_has_its_own_answers(web, api, on, monkeypatch, button, template, words, sent_as):
    use_sheet(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    match("missed_dose", buttons=DOSE_BUTTONS)
    cid = start_course(a, ben, 1, regimen_id="3HP")
    s = session_db()
    dose = s.scalar(select(m.DoseLog).where(m.DoseLog.course_id == cid, m.DoseLog.dose_no == 1))
    s.add(L(template_id="dose_reminder", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", dose_id=dose.dose_id, delivery_status="Delivered")); s.commit()
    web("sadhana").post("/jobs/run")
    s = session_db(); s.execute(update(L).where(L.template_id == "missed_dose").values(send_after=None)); s.commit()
    on.tick()
    call(api, {"type": "button", "event_id": "f1", "answers": last(ben, "missed_dose").provider_message_id, "from": ME, "button": button})
    on.tick()
    got = last(ben, template)
    assert got.delivery_status == "Sent" and words in got.body and on.sent[-1].template_name == sent_as
    tasks = session_db().scalars(select(m.Task.title).where(m.Task.kind == "Dose not taken", m.Task.beneficiary_id == ben)).all()
    assert len(tasks) == (1 if button == "b2" else 0)          # the message says the coordinator has been told, so there is a task


def test_with_a_dose_every_day_the_next_day_answer_never_says_take_it_today(web, api, on, monkeypatch):
    use_sheet(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    match("missed_dose", buttons=DOSE_BUTTONS)
    cid = start_course(a, ben, 1)
    s = session_db()
    dose = s.scalar(select(m.DoseLog).where(m.DoseLog.course_id == cid, m.DoseLog.dose_no == 1))
    s.add(L(template_id="dose_reminder", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", dose_id=dose.dose_id, delivery_status="Delivered")); s.commit()
    web("sadhana").post("/jobs/run")
    s = session_db(); s.execute(update(L).where(L.template_id == "missed_dose").values(send_after=None)); s.commit()
    on.tick()
    call(api, {"type": "button", "event_id": "f2", "answers": last(ben, "missed_dose").provider_message_id, "from": ME, "button": "b2"})
    on.tick()
    assert last(ben, "followup_not_taken_reply") is None and "Do not take a double dose" in last(ben, "dose_not_taken_reply").body


APPROVED = json.loads((Path(wa.__file__).resolve().parents[1] / "data" / "whatsapp_matches.json").read_text())      # the provider's list of 4 Dec 2026


def use_approved(web, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_english_for_all", True)
    admin = web("sadhana")
    for ours, (theirs, names, buttons) in APPROVED.items():
        r = admin.put(f"/provider-templates/{ours}/English", json={"provider_name": theirs, "approved_body": wa.catalogue()[theirs]["body"], "value_names": names, "buttons": buttons, "is_approved": True,
                                                                 "signed_off_by": "REACH", "is_active": True})
        assert r.status_code == 200, (ours, r.text)


def tap(api, msg, button, event):
    assert call(api, {"type": "button", "event_id": event, "answers": msg.provider_message_id, "from": ME, "button": button}).status_code == 200


def test_the_approved_templates_carry_a_daily_course_from_welcome_to_the_reasons(web, api, on, monkeypatch):
    use_approved(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    cid = start_course(a, ben)                                  # 6H, a dose every day
    assert a.post(f"/tpt/{cid}/remind").status_code in (200, 201)
    on.tick()
    names = [x.template_name for x in on.sent]
    assert names == ["welcome", "started", "doestakennottaken"], names
    start = last(ben, "tpt_start")
    assert "as advised by your doctor, you have started TB preventive treatment (6H – Isoniazid, daily) for 6 months." in start.body       # the template has no space after "by"
    tap(api, start, "Ok", "a0")
    assert not session_db().scalars(select(m.Task.task_id).where(m.Task.beneficiary_id == ben)).all()        # "Ok" needs no call
    ask = last(ben, "dose_reminder")
    assert "Today is your TPT dose day (1 of 180)" in ask.body
    tap(api, ask, "Not Taken", "a1")
    on.tick()
    why = last(ben, "dose_not_taken_reply")
    assert why.delivery_status == "Sent" and on.sent[-1].template_name == "dosenottaken" and "Is there a reason you could not take it?" in why.body
    assert a.get(f"/tpt/{cid}/doses").json()[0]["status"] == "Missed"
    tap(api, why, "Forgot", "a2")
    on.tick()
    at = to_local(session_db().get(m.DoseLog, ask.dose_id).reported_at + timedelta(hours=3))
    forgot, tasks = last(ben, "forgot_reply"), session_db().scalars(select(m.Task.title).where(m.Task.beneficiary_id == ben)).all()
    if at.date() == TODAY and 8 <= at.hour < 21:               # a second reminder will be made today, so we may say so
        assert forgot.delivery_status == "Sent" and f"second reminder at {at:%I:%M %p}".replace("at 0", "at ") in forgot.body and not tasks
    else:
        assert forgot is None and any("forgot dose 1" in t for t in tasks)
    tap(api, why, "Medicine Finished", "a3")                   # a second, different reason: the first one stays (10 Dec 2026)
    on.tick()
    assert last(ben, "refill_reply") is None and not session_db().scalar(select(m.Task.title).where(m.Task.beneficiary_id == ben, m.Task.kind == "Medicine finished"))
    told = last(ben, "already_answered")
    assert 'you have already answered this message: "Forgot". This answer cannot be changed on WhatsApp.' in told.body and (told.delivery_status, told.error_code) == ("Held", "template_off")   # no approved template yet
    assert any('tapped "Medicine finished" after answering "Forgot"' in t for t in session_db().scalars(select(m.Task.title).where(m.Task.beneficiary_id == ben)))
    tap(api, why, "Side Effects", "a4")
    on.tick()
    assert last(ben, "dose_side_effect").delivery_status == "Sent" and on.sent[-1].template_name == "dosesideeffect"
    assert session_db().scalar(select(m.Task.title).where(m.Task.beneficiary_id == ben, m.Task.kind == "Side effect"))
    assert a.get(f"/tpt/{cid}/doses").json()[0]["status"] == "Missed"            # a reason never changes the dose


def test_the_approved_taken_answer_names_the_next_dose(web, api, on, monkeypatch):
    use_approved(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    cid = start_course(a, ben, regimen_id="3HP")
    assert a.post(f"/tpt/{cid}/remind").status_code in (200, 201)
    on.tick()
    tap(api, last(ben, "dose_reminder"), "Taken", "t1")
    on.tick()
    got = last(ben, "dose_taken_reply")
    assert got.delivery_status == "Sent" and on.sent[-1].template_name == "dosetake" and f"Dose 1 of 12 recorded. Your next dose is on {TODAY + timedelta(days=7):%d %b %Y}." in got.body


def test_a_reason_button_belongs_only_under_the_not_taken_answer(web, monkeypatch):
    use_approved(web, monkeypatch)
    r = web("sadhana").put("/provider-templates/tpt_start/English", json={"provider_name": "started", "approved_body": wa.catalogue()["started"]["body"], "buttons": {"Ok": "forgot"}, "is_approved": True,
                                                                         "value_names": APPROVED["tpt_start"][1], "signed_off_by": "REACH", "is_active": True})
    assert r.status_code == 422 and "reason" in r.text


def test_a_missing_space_in_a_template_goes_into_the_value():
    assert sender.spaced("as advised by{{1}}, at {{2}} and {{3}}so on ({{4}})", ["Dr. A", "B", "C", "D"]) == [" Dr. A", "B", "C ", "D"]


KEY = "a-key-in-the-address-that-is-long-enough-12345"


def keyed(api, payload, key=KEY, **headers):
    return api().post(f"/webhooks/whatsapp/{key}", content=json.dumps(payload).encode(), headers=headers)


def test_a_gateway_that_cannot_send_a_header_proves_itself_by_a_key_in_the_address(api, meta, monkeypatch, caplog):
    ok = envelope(messages=[incoming("text", {"body": "hi"})])
    assert keyed(api, ok).status_code == 404                                                  # no key is set: the address does not exist
    assert keyed(api, ok, key=SECRET).status_code == 404 and keyed(api, ok, key=VERIFY).status_code == 404   # the other secrets never work as a key
    monkeypatch.setattr(settings, "whatsapp_webhook_path_key", KEY)
    with caplog.at_level("INFO", logger="tbshield.webhook"):
        r = keyed(api, ok)
        assert r.status_code == 200 and r.json() == RECEIVED
        assert "call: 200" in caplog.messages[-1]
        for wrong in (KEY[:-1], KEY + "x", KEY.upper(), "x", "é" * 50):
            assert keyed(api, ok, key=wrong).status_code == 404
        assert "wrong key" in caplog.messages[-1]
    assert KEY not in caplog.text
    assert api().post(f"/webhooks/whatsapp/{KEY}/more", content=b"{}").status_code in (404, 405)   # a longer address is never the webhook
    assert hub(api, ok, secret=None).status_code == 401                                       # the address without a key still needs its own proof
    assert hub(api, ok).status_code == 200
    assert keyed(api, {"object": "whatsapp_business_account"}).status_code == 422             # proved, but unreadable
    monkeypatch.setattr(settings, "whatsapp_webhook_secret", "")
    assert keyed(api, ok).status_code == 404                                                  # the webhook is off: so is this address


def test_delivery_news_through_the_keyed_address_updates_the_message(web, api, meta, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_webhook_path_key", KEY)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    _, msg = sent_dose(meta, a, ben)
    assert keyed(api, envelope(statuses=[{"id": msg.provider_message_id, "status": "delivered", "timestamp": "1", "recipient_id": "91" + ME}])).status_code == 200
    assert last(ben, "dose_reminder").delivery_status == "Delivered"


def test_the_address_check_also_works_on_the_keyed_address(api, meta, monkeypatch):
    def check(key=KEY, **kw):
        return api().get(f"/webhooks/whatsapp/{key}", params={f"hub.{k}": v for k, v in {"mode": "subscribe", "verify_token": VERIFY, "challenge": "1158201444", **kw}.items()})
    assert check().status_code == 404
    monkeypatch.setattr(settings, "whatsapp_webhook_path_key", KEY)
    assert check().status_code == 200 and check().text == "1158201444"
    assert check(verify_token="wrong").status_code == 403 and check(key="wrong").status_code == 404


def test_the_key_in_the_address_is_not_written_in_the_access_log_and_is_checked_at_start():
    from pydantic import ValidationError

    from app.config import Settings
    from app.main import HidePictureLinks
    for line in (f"/tbshield/api/v1/webhooks/whatsapp/{KEY}", f"/api/v1/webhooks/whatsapp/{KEY}?hub.mode=subscribe"):
        rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "POST", line, "1.1", 200), None)
        assert HidePictureLinks().filter(rec) and KEY not in rec.getMessage() and "/webhooks/whatsapp/***" in rec.getMessage()
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "POST", "/api/v1/webhooks/whatsapp", "1.1", 200), None)
    assert HidePictureLinks().filter(rec) and rec.getMessage().count("/webhooks/whatsapp ") == 1
    base = {k: v for k, v in settings.model_dump().items() if not k.startswith("whatsapp")}
    base |= {"environment": "local", "whatsapp_mode": "off", "whatsapp_provider": "none", "whatsapp_test_numbers": "", "whatsapp_webhook_secret": SECRET, "whatsapp_verify_token": VERIFY, "public_base_url": ""}
    Settings(**{**base, "whatsapp_webhook_path_key": KEY})
    for bad in ({"whatsapp_webhook_path_key": "short"}, {"whatsapp_webhook_path_key": KEY + "/x"}, {"whatsapp_webhook_path_key": "é" * 50},
                {"whatsapp_webhook_path_key": KEY, "whatsapp_webhook_secret": KEY}, {"whatsapp_webhook_path_key": KEY, "whatsapp_verify_token": KEY}, {"whatsapp_webhook_path_key": KEY, "environment": "production"}):
        with pytest.raises(ValidationError):
            Settings(**{**base, **bad})


def test_an_unclear_provider_reply_is_described_in_the_log_without_anything_private(caplog):
    import httpx
    P = wa.DirectApiProvider
    private = ("919840777001", "9840777001", "wamid.HBgMOTE5ODQwNzc3MDAx", "Asha Devi", "secret words")
    replies = (
        httpx.Response(400, json={"error": {"message": "(#131009) Parameter value is not valid for 919840777001", "type": "OAuthException", "code": 131009,
                                            "error_data": {"messaging_product": "whatsapp", "details": "Template wamid.HBgMOTE5ODQwNzc3MDAx needs buttons"}, "fbtrace_id": "Asha Devi"}}),
        httpx.Response(200, json={"messaging_product": "whatsapp", "contacts": [{"input": "919840777001", "wa_id": "919840777001"}],
                                  "messages": [{"id": "wamid.HBgMOTE5ODQwNzc3MDAx", "message_status": "held_for_quality_assessment", "name": "Asha Devi", "text": "secret words"}]}),
        httpx.Response(200, json={"status": "failed", "9840777001": "x", "to": "919840777001"}),
        httpx.Response(502, text="<html>secret words 919840777001</html>", headers={"content-type": "text/html"}),
        httpx.Response(200, json=["Asha Devi", "919840777001"]),
    )
    with caplog.at_level("WARNING", logger="tbshield.provider"):
        for r in replies:
            with pytest.raises(ValueError, match="^unclear reply$"):
                P.message_id(r)
    lines = caplog.messages
    assert len(lines) == len(replies) and not any(x in line for x in private for line in lines)
    assert "HTTP 400" in lines[0] and "code=<number>" in lines[0] and "type=OAuthException" in lines[0] and "Parameter value is not valid" in lines[0] and "needs buttons" in lines[0]
    assert "message_status=held_for_quality_assessment" in lines[1] and "messages[1]{id, message_status, name, text}" in lines[1]
    assert "status=failed" in lines[2] and "not JSON, 38 bytes" in lines[3] and "HTTP 200" in lines[4]
    caplog.clear()
    with caplog.at_level("WARNING", logger="tbshield.provider"):
        assert P.message_id(httpx.Response(200, json={"messages": [{"id": "wamid.OK", "message_status": "accepted"}]})) == "wamid.OK"
    assert not caplog.messages                                # a clear reply is not described at all


def test_the_first_answer_to_a_dose_question_stays(web, api, on, monkeypatch):
    """10 Dec 2026: "Taken", then "Not taken" on the same reminder. The dose stays taken, the person is told once, and the coordinator is asked to call."""
    use_approved(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    cid = start_course(a, ben)
    assert a.post(f"/tpt/{cid}/remind").status_code in (200, 201)
    on.tick()
    ask = last(ben, "dose_reminder")
    tap(api, ask, "Taken", "s1")
    tap(api, ask, "Taken", "s2")                               # the same button again: nothing to say
    assert last(ben, "already_answered") is None
    tap(api, ask, "Not Taken", "s3")
    tap(api, ask, "Not Taken", "s4")
    on.tick()
    s = session_db()
    told = s.scalars(select(m.MessageLog).where(m.MessageLog.beneficiary_id == ben, m.MessageLog.template_id == "already_answered")).all()
    assert len(told) == 1 and 'you have already answered this message: "Taken".' in told[0].body and "please call your care coordinator " in told[0].body        # once, however often it is tapped
    assert a.get(f"/tpt/{cid}/doses").json()[0]["status"] == "Taken" and last(ben, "dose_not_taken_reply") is None
    assert len(s.scalars(select(m.Task).where(m.Task.beneficiary_id == ben, m.Task.title.contains("differs from the record"))).all()) == 1
    shown = [(x["action"], x["result"], x["not_accepted"]) for x in a.get("/whatsapp/logs", params={"beneficiary": ben, "direction": "in"}).json()["items"]][::-1]
    assert shown == [("taken", "Applied", False), ("taken", "No change", False), ("not_taken", "Task", True), ("not_taken", "Task", True)], shown
    # with ordinary messages switched on and the 24 hours open, it goes out without a template
    monkeypatch.setattr(settings, "whatsapp_session_messages", True)
    s.execute(update(m.MessageLog).where(m.MessageLog.message_id == told[0].message_id).values(delivery_status="Queued", error_code=None)); s.commit()
    on.tick()
    assert last(ben, "already_answered").delivery_status == "Sent"


def test_a_dose_that_staff_recorded_is_not_called_the_persons_answer(web, api, on, monkeypatch):
    use_approved(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    cid = start_course(a, ben)
    assert a.post(f"/tpt/{cid}/remind").status_code in (200, 201)
    on.tick()
    ask = last(ben, "dose_reminder")
    s = session_db()
    s.execute(update(m.DoseLog).where(m.DoseLog.dose_id == ask.dose_id).values(status="Taken", reported_via="Call")); s.commit()
    tap(api, ask, "Not Taken", "c1")
    assert last(ben, "already_answered") is None and session_db().scalar(select(m.Task.title).where(m.Task.beneficiary_id == ben, m.Task.title.contains("differs from the record")))


def test_unwell_and_call_me_are_always_taken(web, api, on, monkeypatch):
    use_approved(web, monkeypatch)
    a = web("priya.s")
    ben = register(a, mobile=ME)
    cid = start_course(a, ben)
    s = session_db()
    s.add(m.MessageLog(template_id="health_checkin", beneficiary_id=ben, recipient_mobile=ME, channel="WhatsApp", ref_type="tpt", ref_id=str(cid), delivery_status="Delivered", provider_message_id="wamid.check1",
                       buttons_json=json.dumps({"w": "well", "c": "call_me", "u": "side_effect"}))); s.commit()
    ask = last(ben, "health_checkin")
    tap(api, ask, "w", "h1")
    tap(api, ask, "c", "h2")                                   # "Call me" after "I am well": taken
    tasks = lambda: session_db().scalars(select(m.Task.title).where(m.Task.beneficiary_id == ben)).all()  # noqa: E731
    assert any("asked for a call" in t for t in tasks()) and last(ben, "already_answered") is None
    tap(api, ask, "w", "h3")                                   # "I am well" after "Call me": the call is still made, and the person is told
    assert 'already answered this message: "Call me"' in last(ben, "already_answered").body and any('tapped "I am well" after answering "Call me"' in t for t in tasks())
    tap(api, ask, "u", "h4")
    assert any("reported feeling unwell" in t for t in tasks())
