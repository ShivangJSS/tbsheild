"""Shared client for the web-MIS QA scripts. Signs in once per account and keeps the session cookies in the scratch folder,
so repeated runs do not use up the staging sign-in limit. Passwords are read from deploy/staging-access.local.md and never printed."""
import json, os, re, sys, time
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "deploy" / "staging-access.local.md").read_text()
BASE = re.search(r"API: (\S+)", TEXT).group(1)
SITE = BASE.replace("/api/v1", "")
PW = dict(re.findall(r"- `([\w.]+)` = `([^`]+)`", TEXT))
JAR = Path(os.environ.get("QA_JAR", "/private/tmp/claude-501/-Users-keder-Myproject-Reach-TBP/8bff86b8-df88-4315-adb1-c70fe99253d3/scratchpad/qa_sessions.json"))
ALLOWED = {"qa.admin", "qa.coord", "qa.delhi"}
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{str(detail)[:300]}]" if detail and not ok else ""))
    return bool(ok)


def note(*a):
    print("NOTE ", *a)


class Web:
    def __init__(self, username):
        assert username in ALLOWED, username
        self.username = username
        self.c = httpx.Client(base_url=BASE, timeout=60)
        saved = json.loads(JAR.read_text()) if JAR.exists() else {}
        for ck in saved.get(username, []):
            self.c.cookies.set(ck["name"], ck["value"], domain=ck["domain"], path=ck["path"])
        if saved.get(username):
            r = self.c.get("/auth/me")
            if r.status_code == 401:
                r = self.c.post("/auth/refresh", json={})
            if r.status_code == 200:
                self.save(); return
            self.c.cookies.clear()
        r = self.raw("POST", "/auth/login", json={"username": username, "password": PW[username]})
        assert r.status_code == 200, (username, r.status_code, r.text[:200])
        print("NOTE  signed in:", username)
        self.save()

    def save(self):
        saved = json.loads(JAR.read_text()) if JAR.exists() else {}
        saved[self.username] = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path} for c in self.c.cookies.jar]
        JAR.write_text(json.dumps(saved)); JAR.chmod(0o600)

    def raw(self, method, path, **kw):
        while True:
            r = self.c.request(method, path, headers={"X-CSRF-Token": self.c.cookies.get("tbs_csrf", path="/tbshield/") or ""}, **kw)
            if r.status_code != 429: return r
            time.sleep(int(r.headers.get("retry-after", "5")) + 1)

    def call(self, method, path, **kw):
        r = self.raw(method, path, **kw)
        if r.status_code == 401 and "/auth/" not in path:
            if self.c.post("/auth/refresh", json={}).status_code == 200:
                self.save(); r = self.raw(method, path, **kw)
        if r.status_code >= 500:
            print(f"5XX   {method} {path} -> {r.status_code} {r.text[:200]}")
        return r

    def data(self, parts="beneficiaries,vouchers,tpt,consults,calls,templates,users,activity,tasks"):
        r = self.call("GET", "/web/data?parts=" + parts)
        assert r.status_code == 200, r.text[:300]
        return r.json()


def summary():
    bad = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)} of {len(RESULTS)} checks passed; FAILED: {len(bad)}")
    for n in bad: print("  -", n)
