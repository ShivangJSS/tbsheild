"""Left-overs: timestamp header edge cases, time-zone in since=, wrong app at sign-in, what the phone is sent, tasks."""
import datetime as dt
import json

import httpx

from common import BASE, PW, Phone, Web, show
from t03_sync_upload import vouchers

coord, p1, p2 = Web.get("coord"), Phone.get("lab1"), Phone.get("lab2")

print("== X-Timestamp")
for n in (20, 300, 310, 400):
    show(f"X-Timestamp of {n} digits", p1.raw("GET", "/lab/pending", ts="9" * n), 110)
try:
    show("X-Timestamp = byte 0xB2 (superscript two)", p1.raw("GET", "/lab/pending", ts="1", extra={"X-Timestamp": b"\xb2"}), 110)
except Exception as e:      # noqa: BLE001
    print("client refused to send it:", type(e).__name__, e)
try:
    show("X-Timestamp = Arabic-Indic digits (utf-8 bytes)", p1.raw("GET", "/lab/pending", ts="1", extra={"X-Timestamp": "١٧٠٠٠٠٠٠٠٠".encode()}), 110)
except Exception as e:      # noqa: BLE001
    print("client refused to send it:", type(e).__name__, e)

print("== since= with a UTC offset")
now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0, tzinfo=None)
base = len(p1.call("GET", "/lab/sync", params={"since": (now - dt.timedelta(hours=4)).isoformat()}).json()["vouchers"])
same_instant = (now - dt.timedelta(hours=4) + dt.timedelta(hours=5, minutes=30)).isoformat() + "+05:30"      # the same moment written in India time
got = len(p1.call("GET", "/lab/sync", params={"since": same_instant}).json()["vouchers"])
z = len(p1.call("GET", "/lab/sync", params={"since": (now - dt.timedelta(hours=4)).isoformat() + "Z"}).json()["vouchers"])
print(f"   changed in the last 4 h: naive-UTC since -> {base} vouchers; same instant with Z -> {z}; same instant written as +05:30 -> {got}")

print("== sign-in with the wrong app (does not count as a wrong password)")
c = httpx.Client(base_url=BASE, timeout=30)
show("coordinator signing in to the Lab app", c.post("/auth/login", json={"username": "qa.coord", "password": PW["qa.coord"], "app": "Lab app"}))
show("lab user signing in to the Web MIS", c.post("/auth/login", json={"username": "qa.lab1", "password": PW["qa.lab1"], "app": "Web MIS"}))
show("app name unknown", c.post("/auth/login", json={"username": "qa.lab1", "password": "x", "app": "Admin"}), 200)

print("== what one voucher looks like on the phone (field names only + sensitive ones)")
s = p2.call("GET", "/lab/sync").json()
v = s["vouchers"][0]
print("   fields:", sorted(v.keys()))
print("   vouchers carrying condition_text:", sum(1 for x in s["vouchers"] if x["condition_text"]), "index_name:", sum(1 for x in s["vouchers"] if x["index_name"]), "of", len(s["vouchers"]))
print("   any 10-digit number in the whole download:", bool(__import__("re").search(r"\b[6-9]\d{9}\b", json.dumps({k: s[k] for k in ("vouchers",)}))))
print("   lab block:", s["lab"])

print("== tasks and messages for a result")
a = vouchers("racec")
tk = coord.call("GET", "/tasks?size=200")
items = tk.json().get("items", []) if tk.status_code == 200 else []
print("   GET /tasks ->", tk.status_code, "n:", len(items), "sample keys:", sorted(items[0].keys()) if items else None)
print("   tasks for this beneficiary:", [(t.get("kind"), t.get("title")) for t in items if a["ben"] in json.dumps(t)][:5])
r = show("trailing slash redirect", p1.call("GET", "/lab/sync/"), 60)
print("   Location:", r.headers.get("location"))
