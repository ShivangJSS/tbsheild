"""Creates the test accounts on staging and writes how to sign in to deploy/staging-access.local.md (not in Git).

Run:  SEED_PASSWORD=$(ssh istage 'grep ^SEED_PASSWORD= ~/tbshield-app/.env | cut -d= -f2-') backend/.venv/bin/python deploy/setup_staging_accounts.py
The sample users (sadhana, hashita, priya.s, ramesh.lab ...) are left untouched: they still have the seed password and must change it at first sign-in.
"""
import os
import secrets
import sys
import time
from pathlib import Path

import httpx

BASE = os.environ.get("TBSHIELD_BASE", "https://istage.indevconsultancy.com/tbshield/api/v1")
SEED = os.environ["SEED_PASSWORD"]
OUT = Path(__file__).parent / "staging-access.local.md"
word = lambda: secrets.choice(["Maroon", "Harbor", "Violet", "Lantern", "Copper", "Meadow", "Summit", "Juniper"])  # noqa: E731
new_password = lambda: f"{word()}-{word()}-{secrets.randbelow(90) + 10}"  # noqa: E731


class Web:
    def __init__(self):
        self.c = httpx.Client(base_url=BASE, timeout=30)

    def call(self, method, path, **kw):
        r = self.c.request(method, path, headers={"X-CSRF-Token": self.c.cookies.get("tbs_csrf", "")}, **kw)
        if r.status_code == 429:
            time.sleep(int(r.headers.get("retry-after", "30")) + 1)
            return self.call(method, path, **kw)
        return r

    def sign_in(self, username, password, change_to=None):
        r = self.call("POST", "/auth/login", json={"username": username, "password": password})
        if r.status_code != 200:
            return r
        if r.json()["user"]["must_change_password"] and change_to:
            r = self.call("POST", "/auth/change-password", json={"current_password": password, "new_password": change_to})
        return r


def lab_first_sign_in(username, temp, final):
    c = httpx.Client(base_url=BASE, timeout=30)
    r = c.post("/auth/login", json={"username": username, "password": temp, "app": "Lab app"})
    assert r.status_code == 200, r.text
    r = c.post("/auth/change-password", json={"current_password": temp, "new_password": final}, headers={"Authorization": "Bearer " + r.json()["access_token"]})
    assert r.status_code == 200, r.text


existing = dict(line.split(" = ", 1) for line in OUT.read_text().splitlines() if " = " in line and line.startswith("- `")) if OUT.exists() else {}
admin_pw = next((v.strip("`") for k, v in existing.items() if "itadmin" in k), None)
admin = Web()
if admin_pw and admin.sign_in("itadmin", admin_pw).status_code == 200:
    print("itadmin: already set up")
else:
    admin_pw = new_password()
    r = admin.sign_in("itadmin", SEED, change_to=admin_pw)
    assert r.status_code == 200, f"itadmin sign-in failed: {r.text}"
    print("itadmin: password set")

accounts = {"itadmin": ("Super Admin (REACH IT Admin) – used to create the test accounts", admin_pw)}
WANT = [
    ("qa.admin", "QA Admin", "Super Admin", {}, "Web MIS"),
    ("qa.coord", "QA Coordinator", "Program User", {"scope_state_id": "TN", "facility_id": "F01"}, "Web MIS"),
    ("qa.delhi", "QA Delhi", "Program User", {"scope_state_id": "DL"}, "Web MIS"),
    ("qa.lab1", "QA Lab One", "Lab User", {"lab_id": "L01"}, "Lab app – Anna Nagar Imaging Centre (CXR)"),
    ("qa.lab1b", "QA Lab One B", "Lab User", {"lab_id": "L01"}, "Lab app – second phone, same lab"),
    ("qa.lab2", "QA Lab Two", "Lab User", {"lab_id": "L02"}, "Lab app – Chennai Diagnostics – TBI Lab (IGRA, TST, Cy-TB)"),
]
have = {u["username"]: u for u in admin.call("GET", "/users").json()}
for username, name, role, scope, where in WANT:
    final = new_password()
    if username in have:
        r = admin.call("POST", f"/users/{have[username]['user_id']}/reset-password")
    else:
        r = admin.call("POST", "/users", json={"username": username, "name": name, "role": role, **scope})
    assert r.status_code in (200, 201), r.text
    temp = r.json()["temporary_password"]
    if role == "Lab User":
        lab_first_sign_in(username, temp, final)
    else:
        assert Web().sign_in(username, temp, change_to=final).status_code == 200
    accounts[username] = (f"{role} – {where}", final)
    print(username, "ready")
    time.sleep(13)          # stay under the sign-in rate limit (10 a minute per address)

lines = ["# TB Shield staging – how to sign in", "", "Not in Git. Web MIS: https://istage.indevconsultancy.com/tbshield/  ·  API: " + BASE, "",
         "## Sample users (as in docs/seed-users.md)", "",
         "sadhana, prabhu, annie, hashita, jothi, priya.s, ritu.sharma (web) and ramesh.lab, divya.lab, sanjay.lab (lab app).",
         f"- `seed password` = `{SEED}`", "Each must choose a new password at first sign-in.", "",
         "## Test accounts (passwords already set; safe to use for testing)", ""]
lines += [f"- `{u}` = `{pw}`    ({what})" for u, (what, pw) in accounts.items()]
OUT.write_text("\n".join(lines) + "\n")
OUT.chmod(0o600)
print("written:", OUT)
