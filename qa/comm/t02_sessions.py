"""2. Sessions: second sign-in, device registration with a token only, refresh rotation and reuse, logout."""
import base64
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from common import Phone, Web, pub_b64, show

p1 = Phone.get("lab1")
p1b = Phone.get("lab1b")
coord = Web.get("coord")
G = "/lab/pending"

victim = Phone.get("victim", "qa.lab1")                      # a second phone of the same user
show("first phone still works after 2nd sign-in on a new device", p1.call("GET", G), 30)
show("second phone works", victim.call("GET", G), 30)

H = {"Authorization": "Bearer " + victim.token}
reg = lambda dev, key, tok=None, **more: victim.c.post("/devices/register", json={"device_id": dev, "public_key": key, "platform": "qa", "model": "QA attacker", "app_version": "0", **more}, headers={"Authorization": "Bearer " + (tok or victim.token)})
show("register lab1b's device_id from qa.lab1", reg(p1b.device_id, pub_b64(victim.key)))
show("register with 31-byte key", reg(str(uuid.uuid4()), base64.b64encode(b"x" * 31).decode()))
show("register with non-base64 key", reg(str(uuid.uuid4()), "not base64 at all"))
show("register with device_id not a UUID", reg("../../etc/passwd", pub_b64(victim.key)))
show("register with a web (coordinator) session", coord.call("POST", "/devices/register", json={"device_id": str(uuid.uuid4()), "public_key": pub_b64(victim.key)}))

# --- the bearer token alone (no phone key) is used to enrol an attacker's key
k2, d2 = Ed25519PrivateKey.generate(), str(uuid.uuid4())
show("TOKEN ONLY: register a brand-new device + key on the victim's session", reg(d2, pub_b64(k2)))
show("  attacker signs with the new key -> /lab/pending", victim.raw("GET", G, key=k2, device_id=d2), 60)
show("  attacker signs with the new key -> /lab/sync", victim.raw("GET", "/lab/sync", key=k2, device_id=d2), 60)
show("  the real phone (original key) on the same session now", victim.call("GET", G), 120)
k3 = Ed25519PrivateKey.generate()
show("TOKEN ONLY: replace the key of an existing device_id", reg(victim.device_id, pub_b64(k3)))
show("  new key on the original device id", victim.raw("GET", G, key=k3), 60)
show("  original key on the original device id", victim.call("GET", G), 120)
show("put the victim's real key back", reg(victim.device_id, pub_b64(victim.key)), 80)
show("  real phone works again", victim.call("GET", G), 30)

# --- refresh rotation; then the old refresh token again (= a phone whose refresh reply was lost and which retries)
old_refresh, old_access = victim.refresh, victim.token
r = victim.c.post("/auth/refresh", json={"refresh_token": old_refresh})
print("refresh #1:", r.status_code, "rotated:", r.json()["refresh_token"] != old_refresh)
new_access, new_refresh = r.json()["access_token"], r.json()["refresh_token"]
show("old access token still accepted right after refresh", victim.call("GET", G), 30)
victim.token = new_access
show("new access token, still tied to the device", victim.call("GET", G), 30)
show("old refresh token used again (retry after lost reply)", victim.c.post("/auth/refresh", json={"refresh_token": old_refresh}))
show("  the NEW refresh token after that", victim.c.post("/auth/refresh", json={"refresh_token": new_refresh}))
show("  the new access token after that", victim.call("GET", G))
show("  first phone (other session of the same user) unaffected", p1.call("GET", G), 30)
show("refresh with garbage", victim.c.post("/auth/refresh", json={"refresh_token": "x" * 64}))
show("refresh with no body", victim.c.post("/auth/refresh"))
show("refresh with a number", victim.c.post("/auth/refresh", json={"refresh_token": 12345}))

# --- logout
v2 = Phone.get("victim2", "qa.lab1")
show("before logout", v2.call("GET", G), 30)
show("logout", v2.c.post("/auth/logout", headers={"Authorization": "Bearer " + v2.token}))
show("access token after logout: /lab/pending", v2.call("GET", G))
show("access token after logout: /auth/me", v2.c.get("/auth/me", headers={"Authorization": "Bearer " + v2.token}))
show("access token after logout: /devices/register", v2.c.post("/devices/register", json={"device_id": v2.device_id, "public_key": pub_b64(v2.key)}, headers={"Authorization": "Bearer " + v2.token}))
show("refresh token after logout", v2.c.post("/auth/refresh", json={"refresh_token": v2.refresh}))
show("first phone still fine", p1.call("GET", G), 30)
