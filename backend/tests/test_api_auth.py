from tests.conftest import NEW_PW, SEED_PW


def login(c, username="sadhana", password=SEED_PW, app="Web MIS"):
    return c.post("/auth/login", json={"username": username, "password": password, "app": app})


def test_no_token_is_refused(api):
    c = api()
    for path in ("/auth/me", "/beneficiaries", "/users", "/vouchers", "/states"):
        r = c.get(path)
        assert r.status_code == 401 and r.headers["content-type"].startswith("application/problem+json"), path
    assert c.get("/health").status_code == 200


def test_wrong_password_and_unknown_user_look_the_same(api):
    c = api()
    a, b = login(c, password="wrong-password-1"), login(c, username="nobody", password="wrong-password-1")
    assert a.status_code == b.status_code == 401
    assert a.json()["detail"] == b.json()["detail"]


def test_what_a_stranger_types_as_username_is_not_stored(api, web):
    c = api()
    login(c, username='&quot;+alert(1)+&quot;', password="wrong-password-1")
    log = web("sadhana").get("/activity?action=Login failed&size=5").json()["items"]
    assert log[0]["user"] == "(not a valid username)" and "alert" not in str(log[0])


def test_lockout_after_five_wrong_attempts(api):
    c = api()
    for _ in range(5):
        assert login(c, password="wrong-password-1").status_code == 401
    assert login(c, password="wrong-password-1").status_code == 423
    assert login(c).status_code == 423                      # the right password is refused too while locked


def test_first_sign_in_forces_a_password_change(api):
    c = api()
    r = login(c)
    assert r.status_code == 200 and r.json()["user"]["must_change_password"] is True
    assert "access_token" not in r.json()                   # web tokens travel only in HttpOnly cookies
    assert "httponly" in r.headers["set-cookie"].lower()
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert c.get("/auth/me").status_code == 200
    blocked = c.get("/beneficiaries")
    assert blocked.status_code == 403 and blocked.json()["code"] == "password_change_required"
    bad = lambda new, cur=SEED_PW: c.post("/auth/change-password", json={"current_password": cur, "new_password": new})  # noqa: E731
    assert bad("short1").status_code == 400
    assert bad("onlyletterslong").status_code == 400
    assert bad("sadhana-12345").status_code == 400          # contains the username
    assert bad(SEED_PW).status_code == 400                  # same as before
    assert bad(NEW_PW, cur="not-the-current-1").status_code == 400
    ok = bad(NEW_PW)
    assert ok.status_code == 200 and ok.json()["user"]["must_change_password"] is False
    c.headers["X-CSRF-Token"] = ok.json()["csrf_token"]
    assert c.get("/beneficiaries").status_code == 200
    assert login(api()).status_code == 401                  # the old password no longer works
    assert login(api(), password=NEW_PW).status_code == 200


def test_csrf_header_is_needed_for_cookie_requests_that_change_data(web):
    c = web("sadhana")
    del c.headers["X-CSRF-Token"]
    assert c.get("/auth/me").status_code == 200             # reading is fine
    r = c.put("/settings", json={"values": {"voucherValidityDays": 20}})
    assert r.status_code == 403 and r.json()["code"] == "csrf"


def test_refresh_rotates_and_reuse_ends_the_session(lab, monkeypatch):
    from app.routers import auth
    monkeypatch.setattr(auth, "REFRESH_GRACE_SECONDS", 0)          # no grace: any reuse of an old token is treated as theft
    c = lab("divya.lab")
    old = c.refresh_token
    r = c.post("/auth/refresh", json={"refresh_token": old})
    assert r.status_code == 200 and r.json()["refresh_token"] != old
    c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
    assert c.get("/auth/me").status_code == 200
    assert c.post("/auth/refresh", json={"refresh_token": old}).status_code == 401   # the old one was used already: treated as stolen
    assert c.get("/auth/me").status_code == 401                                        # and the whole session is ended
    assert c.post("/auth/refresh", json={"refresh_token": r.json()["refresh_token"]}).status_code == 401


def test_a_lost_refresh_reply_does_not_sign_the_phone_out(lab):
    """Weak signal: the phone refreshes, the reply never arrives, the phone tries again with the same token a moment later."""
    c = lab("divya.lab")
    old = c.refresh_token
    first = c.post("/auth/refresh", json={"refresh_token": old})
    again = c.post("/auth/refresh", json={"refresh_token": old})      # within the grace period
    assert first.status_code == 200 and again.status_code == 200
    c.headers["Authorization"] = "Bearer " + again.json()["access_token"]
    assert c.get("/auth/me").status_code == 200
    assert c.post("/auth/refresh", json={"refresh_token": again.json()["refresh_token"]}).status_code == 200


def test_logout_ends_the_session(web):
    c = web("sadhana")
    assert c.post("/auth/logout").status_code == 204
    assert c.get("/auth/me").status_code == 401


def test_roles_sign_in_only_where_they_belong(api, lab, web):
    assert login(api(), "divya.lab").status_code == 403                       # a Lab User cannot sign in to the web MIS
    assert login(api(), "sadhana", app="Lab app").status_code == 403          # and MIS users cannot sign in to the lab app
    l = lab("divya.lab")
    assert l.get("/auth/me").json()["lab"]["lab_id"] == "L02"
    for path in ("/beneficiaries", "/vouchers", "/results", "/users", "/facilities"):
        assert l.get(path).status_code == 403, path                           # a lab token never opens MIS data
    assert l.get("/tests").status_code == 200                                  # reference lists are fine
    assert l.get("/labs/L02/tests").status_code == 403
    assert l.put("/labs/L02/tests/IGRA", json={"doing_now": False}).status_code == 403   # labs change this only from a registered phone
    assert l.get("/lab/pending").status_code == 401                            # signed in, but this phone is not registered yet


def test_tampered_token_is_refused(lab):
    c = lab("divya.lab")
    c.headers["Authorization"] = c.headers["Authorization"][:-3] + "abc"
    assert c.get("/auth/me").status_code == 401
