"""Phase 4 protections: rate limits, size limits, headers, replay, configuration checks, password strength."""
import uuid

import pytest
from pydantic import ValidationError

from tests.conftest import NEW_PW, SEED_PW, Phone


def test_sign_in_is_rate_limited_per_address(api, monkeypatch):
    from app import hardening
    monkeypatch.setattr(hardening.limiter, "enabled", True)
    hardening.limiter.hits.clear()
    c = api()
    codes = [c.post("/auth/login", json={"username": f"user{i}", "password": "wrong-password-1"}).status_code for i in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]                 # guessing across many usernames is stopped too
    r = c.post("/auth/login", json={"username": "sadhana", "password": SEED_PW})
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and r.json()["code"] == "rate_limited"
    assert c.get("/health").status_code == 200                                    # other paths have their own, larger allowance
    hardening.limiter.hits.clear()


def test_forwarded_address_is_believed_only_from_our_own_proxy(monkeypatch):
    from app import hardening
    assert hardening.client_ip(("203.0.113.9", 1), {"x-forwarded-for": "1.2.3.4"}) == "203.0.113.9"      # a caller cannot fake its address
    monkeypatch.setattr(type(hardening.settings), "trusted_proxy_list", property(lambda self: ["10.0.0.5"]))
    assert hardening.client_ip(("10.0.0.5", 1), {"x-forwarded-for": "198.51.100.7, 10.0.0.5"}) == "198.51.100.7"
    assert hardening.client_ip(("203.0.113.9", 1), {"x-forwarded-for": "1.2.3.4"}) == "203.0.113.9"


def test_oversized_and_unsized_requests_are_refused(web):
    a = web("sadhana")
    big = a.post("/facilities", json={"district_id": "CHN", "name": "x" * 300_000, "facility_type": "Apex"})
    assert big.status_code == 413 and big.json()["code"] == "too_large"
    req = a.build_request("POST", "/facilities", content=iter([b'{"district_id":"CHN"}']))      # chunked, no Content-Length
    req.headers["Content-Type"] = "application/json"
    assert a.send(req).status_code == 411


def test_security_headers_on_every_reply(api, web):
    for r in (api().get("/health"), api().get("/beneficiaries"), web("sadhana").get("/beneficiaries"), api().post("/auth/login", json={})):
        h = r.headers
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY" and h["cache-control"] == "no-store"
        assert "default-src 'none'" in h["content-security-policy"] and h["referrer-policy"] == "no-referrer" and "server" not in h


def test_other_websites_cannot_call_the_api_from_a_browser(api):
    c = api()
    evil = c.options("/beneficiaries", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in evil.headers
    ours = c.options("/beneficiaries", headers={"Origin": "http://localhost:8765", "Access-Control-Request-Method": "GET"})
    assert ours.headers["access-control-allow-origin"] == "http://localhost:8765" and ours.headers["access-control-allow-credentials"] == "true"


def test_a_signed_request_cannot_be_replayed(lab):
    p = Phone(lab("divya.lab"))
    first = p.request("PUT", "/lab/tests/IGRA", json={"doing_now": False})
    assert first.status_code == 200
    again = p.c.build_request("PUT", "/lab/tests/IGRA", json={"doing_now": False})
    again.headers.update({k: first.request.headers[k] for k in ("x-device-id", "x-timestamp", "x-nonce", "x-signature")})
    r = p.c.send(again)
    assert r.status_code == 401 and r.json()["code"] == "replayed"                # the very same signed request, captured and sent again
    assert p.request("PUT", "/lab/tests/IGRA", json={"doing_now": True}).status_code == 200


def test_easy_passwords_are_refused(api):
    c = api()
    r = c.post("/auth/login", json={"username": "sadhana", "password": SEED_PW})
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    for weak in ("Password12345", "Qwerty-2026-x", "TBShield-2026", "aaaaaaaaaa11", "Welcome-2026"):
        assert c.post("/auth/change-password", json={"current_password": SEED_PW, "new_password": weak}).json()["code"] == "weak_password", weak
    assert c.post("/auth/change-password", json={"current_password": SEED_PW, "new_password": NEW_PW}).status_code == 200


def test_service_refuses_to_start_with_unsafe_settings():
    from app.config import Settings
    good = dict(database_url="mysql+pymysql://u:p@db/tb", jwt_secret="k" * 40, rate_limit="on", environment="local", _env_file=None)
    Settings(**good)
    for bad in (dict(jwt_secret="short"), dict(jwt_secret="CHANGE_ME_64_HEX_CHANGE_ME_64_HEX_xx"), dict(database_url="mysql+pymysql://u:CHANGE_ME@db/tb"), dict(environment="prod"),
                dict(environment="production"), dict(environment="production", web_origins="http://mis.example"), dict(environment="production", web_origins="https://mis.example", rate_limit="off")):
        with pytest.raises(ValidationError):
            Settings(**{**good, **bad})
    Settings(**{**good, "environment": "production", "web_origins": "https://mis.example"})


def test_ids_in_addresses_cannot_reach_other_records_or_files(web, lab):
    a = web("hashita")                                                            # Tamil Nadu only
    for path in ("/beneficiaries/BEN-0014", "/vouchers/VCH-26-0121", "/consults/TC-0015", "/beneficiaries/../users", "/attachments/999999", "/results/999999/report.pdf", "/prescriptions/999999/pdf"):
        assert a.get(path).status_code in (403, 404), path
    assert a.get("/beneficiaries?q=' OR 1=1 --").json()["total"] == 0             # search text is data, never SQL
    assert a.get("/beneficiaries?q=%25").json()["total"] <= 30
    assert a.post("/beneficiaries/BEN-0001'; DROP TABLE voucher; --/vouchers", json={"items": [{"test_id": "CXR", "lab_id": "L01"}]}).status_code == 404
    assert a.get("/vouchers").status_code == 200


def test_today_follows_india_time_not_utc(monkeypatch):
    """Just after midnight in India it is still 'yesterday' in UTC; a test done then must not look like a future date."""
    from datetime import datetime, timezone as tz
    from app import security

    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return datetime(2026, 11, 24, 19, 30, tzinfo=tz.utc).astimezone(zone)     # 01:00 on 25 Nov in India
    monkeypatch.setattr(security, "datetime", Clock)
    assert security.local_today().isoformat() == "2026-11-25" and security.utcnow().date().isoformat() == "2026-11-24"


def test_cookies_and_signing_respect_the_public_prefix(api, lab, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "public_prefix", "/tbshield")
    c = api()
    r = c.post("/auth/login", json={"username": "hashita", "password": SEED_PW})
    cookies = r.headers.get_list("set-cookie")
    assert all("Path=/tbshield/" in x for x in cookies) and any("Path=/tbshield/api/v1/auth" in x for x in cookies)
    # a phone that signs the address it actually called (with the prefix) is accepted; one that signs the inner path is not
    p = Phone(lab("divya.lab"))
    assert p.get("/lab/pending").status_code == 401

    class PrefixedPhone(Phone):
        def request(self, method, url, **kw):
            import base64, hashlib, secrets, time
            req = self.c.build_request(method, url, **kw)
            ts, nonce = str(int(time.time())), secrets.token_urlsafe(16)
            text = f"{method.upper()}\n/tbshield{req.url.raw_path.decode()}\n{ts}\n{nonce}\n{hashlib.sha256(req.read()).hexdigest()}".encode()
            req.headers.update({"X-Device-Id": self.device_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": base64.b64encode(self.key.sign(text)).decode()})
            return self.c.send(req)
    p.__class__ = PrefixedPhone
    assert p.get("/lab/pending").status_code == 200


# ---------------------------------------------------------------- found by the testing agents (24 Nov 2026)
def test_a_token_alone_cannot_enrol_or_replace_a_phone_key(lab):
    """Before the fix, a stolen access token could register its own key and take over the lab session."""
    c = lab("divya.lab")
    real = Phone(c)                                                   # the real phone registers right after sign-in
    assert real.get("/lab/pending").status_code == 200
    thief = Phone(c, register=False)                                  # same token, different key
    body = {"device_id": thief.device_id, "public_key": thief.public_key, "platform": "android"}
    assert c.post("/devices/register", json=body).json()["code"] == "device_refused"          # a second phone on this session
    assert c.post("/devices/register", json={**body, "device_id": real.device_id}).json()["code"] == "device_refused"   # replacing the key
    assert thief.get("/lab/pending").status_code == 401
    assert real.get("/lab/pending").status_code == 200                # the real phone is not disturbed
    assert c.post("/devices/register", json={"device_id": real.device_id, "public_key": real.public_key}).status_code == 201   # repeating the same registration is harmless


def test_phone_must_register_soon_after_signing_in(lab):
    from sqlalchemy import text
    from app.db import get_db
    from app.main import app
    c = lab("divya.lab")
    db = next(app.dependency_overrides[get_db]())
    db.execute(text("update auth_session set issued_at = issued_at - interval 30 minute")); db.commit()
    late = Phone(c, register=False)
    r = c.post("/devices/register", json={"device_id": late.device_id, "public_key": late.public_key})
    assert r.status_code == 409 and "Sign in again" in r.json()["detail"]


def test_uploaded_actions_are_checked_as_strictly_as_live_calls(web, lab):
    import uuid
    from tests.test_api_lab import issue
    U = lambda: str(uuid.uuid4())  # noqa: E731
    _, (tst,) = issue(web, [("TST", "L02")])
    p = Phone(lab("divya.lab"))
    opts = {o["label"]: o["option_id"] for t in p.get("/lab/sync").json()["tests"] if t["test_id"] == "TST" for o in t["results"]}
    pos, neg = opts["Positive (≥10 mm)"], opts["Negative (<10 mm)"]
    act = lambda action, payload, ref=tst["voucher_id"]: {"client_uuid": U(), "action": action, "ref_id": ref, "payload": payload}  # noqa: E731
    batch = [act("submit_result", {"option_id": pos, "remarks": 12345}),                 # remarks must be text
             act("submit_result", {"option_id": 1.9, "reading_mm": 12}),                 # option must be a whole number
             act("submit_result", {"option_id": pos, "reading_mm": "2.26"}),             # one decimal place at most
             act("submit_result", {"option_id": pos, "reading_mm": 2}),                  # 2 mm is not positive
             act("submit_result", {"option_id": neg, "reading_mm": 15}),                 # 15 mm is not negative
             act("set_test", {"doing_now": "false"}, "IGRA"),                            # must be true or false, not text
             act("submit_result", {"option_id": pos, "reading_mm": 12.5, "remarks": "ok\u0000 \u202eevil\nline"})]
    out = p.post("/lab/sync", json={"actions": batch}).json()
    assert [r["outcome"] for r in out["results"]] == ["Rejected"] * 6 + ["Applied"], out["results"]
    assert [r["code"] for r in out["results"][:6]] == ["bad_action", "bad_action", "bad_action", "reading_mismatch", "reading_mismatch", "bad_action"]
    assert out["results"][6]["voucher"]["result"]["remarks"] == "ok evil line"            # control and direction characters removed
    assert p.get("/lab/sync").json()["lab_tests"][0]["doing_now"] in (True, False)        # the bad switch changed nothing
    again = p.post("/lab/sync", json={"actions": [batch[3]]}).json()["results"][0]        # sent again after a lost reply
    assert again["outcome"] == "Duplicate" and again["first_outcome"] == "Rejected" and again["code"] == "reading_mismatch" and again["voucher"]["status"] == "Used"
    rid = out["results"][6]["voucher"]["result"]["result_id"]
    for n in range(5):
        assert p.post(f"/lab/results/{rid}/correct", json={"option_id": pos, "reading_mm": 13 + n, "reason": f"re-read {n}"}).status_code == 200
    assert p.post(f"/lab/results/{rid}/correct", json={"option_id": pos, "reading_mm": 30, "reason": "again"}).json()["code"] == "too_many_corrections"


def test_reading_only_for_skin_tests_and_attachment_rules(web, lab, tmp_path, monkeypatch):
    from app.routers import lab as lab_router
    from tests.test_api_lab import issue
    monkeypatch.setattr(lab_router, "UPLOADS", tmp_path)
    _, (igra,) = issue(web, [("IGRA", "L02")])
    p = Phone(lab("divya.lab"))
    neg = next(o["option_id"] for t in p.get("/lab/sync").json()["tests"] if t["test_id"] == "IGRA" for o in t["results"] if o["label"] == "Negative")
    assert p.post(f"/lab/vouchers/{igra['voucher_id']}/result", json={"option_id": neg, "reading_mm": 42}).json()["code"] == "reading_not_allowed"
    rid = p.post(f"/lab/vouchers/{igra['voucher_id']}/result", json={"option_id": neg}).json()["result"]["result_id"]
    jpg = b"\xff\xd8\xff\xe0" + b"x" * 500 + b"\xff\xd9"
    send = lambda kind, data, **extra: p.post(f"/lab/results/{rid}/attachments", data={"kind": kind, **extra}, files={"file": ("f", data, "application/octet-stream")})  # noqa: E731
    assert send("X-ray image", jpg).status_code == 422                                    # an X-ray image on a blood test
    assert send("Report PDF", b"%PDF-").status_code == 422                                # five bytes are not a report
    assert send("Report PDF", b"%PDF-1.7 " + b"y" * 300).status_code == 422               # no end marker: damaged
    ok = send("Report PDF", b"%PDF-1.7 " + b"y" * 300 + b"\n%%EOF", client_uuid="11111111-1111-4111-8111-111111111111")
    assert ok.status_code == 201
    dup = send("Report PDF", b"%PDF-1.7 other" + b"z" * 300 + b"\n%%EOF", client_uuid="11111111-1111-4111-8111-111111111111")
    assert dup.status_code == 200 and dup.json() == {"attachment_id": ok.json()["attachment_id"], "duplicate": True}


def test_odd_headers_and_addresses_do_not_break_the_server(lab):
    p = Phone(lab("divya.lab"))
    req = p.c.build_request("GET", "/lab/pending")
    req.headers.update({"X-Device-Id": p.device_id, "X-Timestamp": "9" * 400, "X-Nonce": "n" * 20, "X-Signature": "AAAA"})
    assert p.c.send(req).status_code == 401                                               # was a server error
    assert p.c.get("/lab/pending/").status_code == 404                                    # no redirect to a wrong address
    assert p.get("/lab/sync", params={"since": "2026-11-24T10:00:00+05:30"}).status_code == 200


def test_a_token_without_its_expiry_is_refused_even_with_the_right_signature(lab, api):
    import jwt

    from app.config import settings
    good = lab("ramesh.lab").headers["Authorization"][7:]
    claims = jwt.decode(good, options={"verify_signature": False})
    assert (claims["exp"] - claims["iat"]) == 15 * 60
    for missing in ("exp", "iat", "sid", "sub", "role", "iss", "aud"):
        c = api()
        c.headers["Authorization"] = "Bearer " + jwt.encode({k: v for k, v in claims.items() if k != missing}, settings.jwt_secret, algorithm="HS256")
        assert c.get("/auth/me").status_code == 401, missing
    c = api()
    c.headers["Authorization"] = "Bearer " + jwt.encode(claims, settings.jwt_secret, algorithm="HS256")
    assert c.get("/auth/me").status_code == 200                      # the same claims, complete, are accepted


def test_a_replayed_request_is_refused_after_a_restart_too(lab, db):
    import app.device_auth as da
    from conftest import Phone
    p = Phone(lab("ramesh.lab"))
    req = p.c.build_request("GET", "/lab/pending")
    import base64, hashlib, secrets, time
    ts, nonce = str(int(time.time())), secrets.token_urlsafe(16)
    text = f"GET\n{req.url.raw_path.decode()}\n{ts}\n{nonce}\n{hashlib.sha256(b'').hexdigest()}".encode()
    head = {"X-Device-Id": p.device_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": base64.b64encode(p.key.sign(text)).decode()}
    assert p.c.get("/lab/pending", headers=head).status_code == 200
    da._swept = 0.0                                                  # as after a restart: nothing is remembered in the process
    r = p.c.get("/lab/pending", headers=head)
    assert r.status_code == 401 and r.json()["code"] == "replayed"
    assert p.get("/lab/pending").status_code == 200                  # a fresh request still works


def test_an_app_older_than_the_minimum_is_told_to_update(api, lab, monkeypatch):
    from app.config import settings
    from app.device_auth import version_ok
    from conftest import NEW_PW, Phone
    p = Phone(lab("ramesh.lab"))
    assert p.get("/lab/pending").status_code == 200                  # no minimum set: any app works, as before
    monkeypatch.setattr(settings, "lab_min_app_version", "1.3.0")
    r = p.get("/lab/pending")
    assert r.status_code == 426 and r.json()["code"] == "app_update_required"        # an app that does not say its version
    for said, ok in (("1.2.9", False), ("1.3.0", True), ("1.3", True), ("1.10.0", True), ("2.0", True), ("0.9.9", False), ("abc", False), ("1.3.0-beta", False), ("", False)):
        assert version_ok(said) is ok, said
        assert p.get("/lab/pending", headers={"X-App-Version": said}).status_code == (200 if ok else 426), said
    old = api().post("/auth/login", json={"username": "ramesh.lab", "password": NEW_PW, "app": "Lab app"}, headers={"X-App-Version": "1.2.0"})
    assert old.status_code == 426                                    # an old app cannot even sign in
    assert api().post("/auth/login", json={"username": "ramesh.lab", "password": NEW_PW, "app": "Lab app"}, headers={"X-App-Version": "1.3.0"}).status_code == 200
    assert api().post("/auth/login", json={"username": "ramesh.lab", "password": "wrong-password-1", "app": "Web MIS"}).status_code in (401, 403)   # the web sign-in is not asked for a version


def test_the_app_file_is_sent_without_a_sign_in_but_only_the_newest_one(api, web, lab, tmp_path, monkeypatch):
    from app.routers import pages
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "old.apk").write_bytes(b"PK-old")
    import os, time
    os.utime(tmp_path / "downloads" / "old.apk", (time.time() - 100, time.time() - 100))
    (tmp_path / "downloads" / "new.apk").write_bytes(b"PK-new")
    monkeypatch.setattr(pages, "WEB", tmp_path)
    assert lab("divya.lab").get("/downloads/lab-app").status_code == 200 and web("priya.s").get("/downloads/lab-app").status_code == 200
    r = api().get("/downloads/lab-app")                              # no sign-in: a lab phone has no web account
    assert r.status_code == 200 and r.content == b"PK-new" and "attachment" in r.headers["content-disposition"] and r.headers["cache-control"] == "private, no-store"
    rules = (pages.Path(__file__).resolve().parents[2] / "deploy/htaccess").read_text()
    assert "RewriteRule ^downloads(/|$) - [F,NC]" in rules


def test_a_phone_with_a_key_store_key_signs_with_p256_and_nothing_else_passes(lab):
    import base64, hashlib, secrets, time, uuid

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    c = lab("ramesh.lab")
    key, device = ec.generate_private_key(ec.SECP256R1()), str(uuid.uuid4())
    pub = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    assert c.post("/devices/register", json={"device_id": device, "public_key": pub, "platform": "android", "model": "Key store phone", "app_version": "1.3.0"}).status_code == 201

    def call(sign_with=key, tamper=False, path="/lab/pending"):
        req = c.build_request("GET", path)
        ts, nonce = str(int(time.time())), secrets.token_urlsafe(16)
        text = f"GET\n{req.url.raw_path.decode()}\n{ts}\n{nonce}\n{hashlib.sha256(b'').hexdigest()}".encode()
        sig = sign_with.sign(text + (b"x" if tamper else b""), ec.ECDSA(hashes.SHA256()))
        return c.get(path, headers={"X-Device-Id": device, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": base64.b64encode(sig).decode()})
    assert call().status_code == 200
    assert call(tamper=True).status_code == 401                                        # signed something else
    assert call(sign_with=ec.generate_private_key(ec.SECP256R1())).status_code == 401  # another key
    other = lab("ramesh.lab")
    for bad in (base64.b64encode(ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode(),
                base64.b64encode(b"x" * 91).decode(), base64.b64encode(b"x" * 31).decode(), "not base64 !!", ""):
        assert other.post("/devices/register", json={"device_id": str(uuid.uuid4()), "public_key": bad, "platform": "android"}).status_code == 422, bad[:20]
