"""1. Signing attacks. Also signs in the accounts once and stores the sessions for the other scripts."""
import base64
import secrets
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from common import Phone, Web, show

coord = Web.get("coord", "qa.coord")
p1 = Phone.get("lab1", "qa.lab1")
p1b = Phone.get("lab1b", "qa.lab1b")
p2 = Phone.get("lab2", "qa.lab2")

s = show("baseline signed GET /lab/sync", p1.call("GET", "/lab/sync"), 120)
print("   lab:", s.json()["lab"]["lab_id"], "tests:", [(t["test_id"], [(o["option_id"], o["label"]) for o in t["results"]]) for t in s.json()["tests"]], "lab_tests:", s.json()["lab_tests"], "n vouchers:", len(s.json()["vouchers"]))
s2 = p2.call("GET", "/lab/sync").json()
print("   lab2:", s2["lab"]["lab_id"], "tests:", [(t["test_id"], t["is_skin_test"], [(o["option_id"], o["label"]) for o in t["results"]]) for t in s2["tests"]], "lab_tests:", s2["lab_tests"], "n vouchers:", len(s2["vouchers"]))

G = "/lab/pending"
show("no signature headers at all", p1.call("GET", G, signed=False))
show("signed for a different path (/lab/history)", p1.raw("GET", G, sign_path=p1.c.build_request("GET", "/lab/history").url.raw_path.decode()))
show("signed path without the /tbshield prefix", p1.raw("GET", G, sign_path="/api/v1/lab/pending"))
show("nonce missing", p1.raw("GET", G, drop=("X-Nonce",)))
show("nonce 15 chars", p1.raw("GET", G, nonce="a" * 15))
show("nonce 16 chars (ok expected)", p1.raw("GET", G, nonce=secrets.token_hex(8)), 40)
show("nonce 64 chars (ok expected)", p1.raw("GET", G, nonce=secrets.token_hex(32)), 40)
show("nonce 65 chars", p1.raw("GET", G, nonce=secrets.token_hex(32) + "x"))
n = secrets.token_urlsafe(16)
ts = int(time.time())
show("nonce first use", p1.raw("GET", G, nonce=n, ts=ts), 40)
codes = [p1.raw("GET", G, nonce=n, ts=ts).status_code for _ in range(8)]
print(f"{'same nonce+ts replayed 8 times (all must be 401)':<62} -> {codes}")
now = int(time.time())
for d in (-320, -305, -290, 290, 305, 320):
    show(f"timestamp skew {d:+d}s", p1.raw("GET", G, ts=now + d), 60)
show("timestamp not a number", p1.raw("GET", G, ts="abc"), 120)
show("timestamp negative", p1.raw("GET", G, ts="-5"), 120)
show("timestamp float", p1.raw("GET", G, ts=f"{time.time():.3f}"), 120)
show("timestamp in milliseconds", p1.raw("GET", G, ts=int(time.time() * 1000)), 120)
show("timestamp superscript two (isdigit but not int)", p1.raw("GET", G, ts="²"), 200)
show("timestamp 5000 digits", p1.raw("GET", G, ts="9" * 5000), 200)
show("timestamp with leading zeros/space", p1.raw("GET", G, ts="000" + str(int(time.time()))), 60)
show("signature from another key", p1.raw("GET", G, key=Ed25519PrivateKey.generate()))
show("signature made by lab1b's key", p1.raw("GET", G, key=p1b.key))
show("device id of lab1b, key of lab1", p1.raw("GET", G, device_id=p1b.device_id))
show("device id AND key of lab1b with lab1 token", p1.raw("GET", G, device_id=p1b.device_id, key=p1b.key))
show("unknown device id", p1.raw("GET", G, device_id="00000000-0000-4000-8000-000000000000"))
show("device id 300 chars", p1.raw("GET", G, device_id="x" * 300))
show("signature not base64", p1.raw("GET", G, sig="!!!not-base64!!!"))
show("signature empty", p1.raw("GET", G, sig=""))
show("signature 10 bytes", p1.raw("GET", G, sig=base64.b64encode(b"0123456789").decode()))
show("signed with lower-case method text", p1.raw("GET", G, sign_method="get"), 80)
show("signed as POST, sent as GET", p1.raw("GET", G, sign_method="POST"))
try:
    show("HTTP method sent in lower case (get)", p1.raw("get", G, sign_method="GET"), 120)
except Exception as e:
    print("lower-case wire method: client error", type(e).__name__, e)
body = b'{"code":"VCH-26-0001"}'
show("body changed after signing", p1.raw("POST", "/lab/vouchers/verify", content=b'{"code":"VCH-26-0002"}', sign_body=body, headers={"Content-Type": "application/json"}))
show("query changed after signing", p1.raw("GET", "/lab/sync?since=2026-11-01T00:00:00", sign_path=p1.c.build_request("GET", "/lab/sync?since=2026-11-20T00:00:00").url.raw_path.decode()))
show("query added after signing", p1.raw("GET", "/lab/sync?since=2026-11-01T00:00:00", sign_path=p1.c.build_request("GET", "/lab/sync").url.raw_path.decode()))
show("empty query '?' signed as sent", p1.raw("GET", "/lab/pending?"), 80)
show("percent-encoded path signed as sent (/lab/%70ending)", p1.raw("GET", "/lab/%70ending"), 120)
r = show("trailing slash /lab/pending/", p1.raw("GET", "/lab/pending/"), 120)
print("   location:", r.headers.get("location"))
show("web (coordinator) cookie on /lab/pending", coord.call("GET", "/lab/pending"))
show("garbage bearer token", p1.raw("GET", G, token="abc.def.ghi"))
tampered = p1.token[:-3] + ("AAA" if not p1.token.endswith("AAA") else "BBB")
show("bearer token with altered signature", p1.raw("GET", G, token=tampered))
none_tok = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').decode().rstrip("=") + "." + p1.token.split(".")[1] + "."
show("bearer token alg=none", p1.raw("GET", G, token=none_tok))
show("lab2 token with lab1 device+key", p1.raw("GET", G, token=p2.token))
