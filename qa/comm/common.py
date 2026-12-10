"""Shared helpers for the lab-app communication QA scripts (staging only, qa.* accounts only).

Sessions are cached in a state file OUTSIDE the repo (QA_STATE env or the scratchpad default) so that each account
signs in once for the whole run (staging allows 10 sign-ins a minute, shared by all testers).
"""
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import uuid
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy"))
import e2e_staging as e2e  # noqa: E402  (Web, Phone, BASE, PW; its main() is not run)

BASE, PW, PREFIX_PATH = e2e.BASE, e2e.PW, e2e.PREFIX_PATH
STATE = Path(os.environ.get("QA_STATE", "/private/tmp/claude-501/-Users-keder-Myproject-Reach-TBP/8bff86b8-df88-4315-adb1-c70fe99253d3/scratchpad/qa_comm_state.json"))
FRESH_FOR = 11 * 60          # access tokens last 15 minutes; refresh a little early


def _load():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def _save(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s))


def pub_b64(key):
    return base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


class Phone(e2e.Phone):
    """e2e Phone + cached session + a raw sender that lets a test break one part of the signature at a time."""
    slot = None

    @classmethod
    def get(cls, slot, username=None, register=True, fresh=True):
        s = _load()
        if slot in s:
            d = s[slot]
            p = cls.__new__(cls)
            p.c = httpx.Client(base_url=BASE, timeout=60)
            p.token, p.refresh, p.device_id, p.at = d["token"], d["refresh"], d["device_id"], d["at"]
            p.key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(d["seed"]))
            p.slot, p.username = slot, d["username"]
            if fresh and time.time() - p.at > FRESH_FOR:
                p.do_refresh()
            return p
        p = cls(username, register=register)
        p.slot, p.username, p.at = slot, username, time.time()
        p.save()
        return p

    def save(self):
        s = _load()
        seed = self.key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        s[self.slot] = {"username": self.username, "token": self.token, "refresh": self.refresh, "device_id": self.device_id, "seed": base64.b64encode(seed).decode(), "at": self.at}
        _save(s)

    def do_refresh(self):
        r = self.c.post("/auth/refresh", json={"refresh_token": self.refresh})
        assert r.status_code == 200, (self.slot, r.status_code, r.text)
        self.token, self.refresh, self.at = r.json()["access_token"], r.json()["refresh_token"], time.time()
        self.save()
        return r

    def raw(self, method, path, *, sign_method=None, sign_path=None, ts=None, nonce=None, key=None, device_id=None, token=None, sig=None,
            sign_body=None, drop=(), extra=None, **kw):
        """Send a /lab request where any one element can differ from what was signed."""
        req = self.c.build_request(method, path, **kw)
        req.headers["Authorization"] = "Bearer " + (token or self.token)
        ts = str(int(time.time())) if ts is None else str(ts)
        nonce = secrets.token_urlsafe(16) if nonce is None else nonce
        body = req.read() if sign_body is None else sign_body
        text = f"{sign_method or method}\n{sign_path or req.url.raw_path.decode()}\n{ts}\n{nonce}\n{hashlib.sha256(body).hexdigest()}".encode()
        signature = sig if sig is not None else base64.b64encode((key or self.key).sign(text)).decode()
        h = {"X-Device-Id": device_id or self.device_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": signature}
        for d in drop: h.pop(d, None)
        for k, v in h.items():
            req.headers[k] = v if isinstance(v, str) else v
        for k, v in (extra or {}).items(): req.headers[k] = v
        return self.c.send(req)

    def sync(self, actions):
        return self.call("POST", "/lab/sync", json={"actions": actions})


class Web(e2e.Web):
    @classmethod
    def get(cls, slot, username=None):
        s = _load()
        if slot in s:
            d = s[slot]
            w = cls.__new__(cls)
            w.c = httpx.Client(base_url=BASE, timeout=60)
            for c in d["cookies"]:
                w.c.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
            w.slot, w.username, w.at = slot, d["username"], d["at"]
            if time.time() - w.at > FRESH_FOR:
                r = w.c.post("/auth/refresh", json={})
                assert r.status_code == 200, (slot, r.status_code, r.text)
                w.at = time.time(); w.save()
            return w
        w = cls(username)
        w.slot, w.username, w.at = slot, username, time.time()
        w.save()
        return w

    def save(self):
        s = _load()
        s[self.slot] = {"username": self.username, "at": self.at, "cookies": [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path} for c in self.c.cookies.jar]}
        _save(s)


def act(action, ref, payload=None, cu=None, **more):
    return {"client_uuid": cu or str(uuid.uuid4()), "action": action, "ref_id": ref, "payload": payload or {}, **more}


def short(r, n=260):
    """One line about a reply; never prints tokens."""
    t = r.text
    for word in ("access_token", "refresh_token"):
        if word in t: t = "<token reply hidden>"
    return f"{r.status_code} {t[:n]}"


def show(label, r, n=260):
    print(f"{label:<62} -> {short(r, n)}")
    return r


def kv(key, value=None):
    """Small notebook shared between scripts (ids of the test beneficiaries and vouchers made by this run)."""
    s = _load()
    nb = s.setdefault("_notes", {})
    if value is not None:
        nb[key] = value; _save(s)
    return nb.get(key)


def new_beneficiary(coord, tag, items):
    """Registers a letter-only, unique test beneficiary at F01 and issues vouchers. Returns (ben_id, [vouchers])."""
    stamp = str(int(time.time() * 10))[-7:]
    name = "Qacomm " + tag.capitalize() + " " + "".join(chr(97 + int(d)) for d in stamp).capitalize()
    mobile = "7" + stamp + str(secrets.randbelow(90) + 10)
    b = coord.call("POST", "/beneficiaries", json={"facility_id": "F01", "name": name, "age": 33, "gender": "M", "mobile": mobile, "ben_type": "HHC", "consent_given": True})
    assert b.status_code == 201, b.text
    ben = b.json()["beneficiary_id"]
    v = coord.call("POST", f"/beneficiaries/{ben}/vouchers", json={"items": items})
    assert v.status_code == 201, v.text
    return ben, v.json()["vouchers"]
