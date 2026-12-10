"""Tests run against the separate tbshield_test database: built from the migrations, filled with the sample data."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

os.environ["RATE_LIMIT"] = "off"      # the limiter has its own test; everything else signs in many times from one address
BACKEND = Path(__file__).resolve().parent.parent
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))
from app.config import settings  # noqa: E402

assert settings.test_database_url and "tbshield_test" in settings.test_database_url


@pytest.fixture(scope="session")
def engine():
    env = {**os.environ, "ALEMBIC_DATABASE_URL": settings.test_database_url}
    py = sys.executable
    subprocess.run([py, "scripts/reset_db.py", settings.test_database_url], check=True, capture_output=True)
    subprocess.run([py, "-m", "alembic", "upgrade", "head"], check=True, capture_output=True, env=env)
    subprocess.run([py, "-m", "app.seed.load", settings.test_database_url], check=True, capture_output=True, env={**env, "SEED_PASSWORD": "Test-only-password-1"})
    return create_engine(settings.test_database_url)


@pytest.fixture()
def db(engine):
    """Each test runs in a transaction that is rolled back, so tests do not affect each other."""
    conn = engine.connect()
    tx = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    tx.rollback()
    conn.close()


# ---------------------------------------------------------------- API tests
SEED_PW, NEW_PW = "Test-only-password-1", "Maroon-Lantern-22"


@pytest.fixture()
def api(engine):
    """A test client whose database work is rolled back after the test, commits included."""
    from fastapi.testclient import TestClient

    from app.db import get_db
    from app.main import app

    conn = engine.connect()
    tx = conn.begin()

    def _db():
        with Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
            yield s

    app.dependency_overrides[get_db] = _db

    def client():
        return TestClient(app, base_url="http://testserver/api/v1")

    yield client
    app.dependency_overrides.clear()
    tx.rollback()
    conn.close()


@pytest.fixture()
def web(api):
    """web('sadhana') -> a signed-in web MIS client (cookies + CSRF header), first-sign-in password change already done."""
    open_sessions = {}                       # one sign-in per user per test

    def _login(username: str):
        if username in open_sessions:
            return open_sessions[username]
        c = api()
        r = c.post("/auth/login", json={"username": username, "password": SEED_PW})
        assert r.status_code == 200, r.text
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        r = c.post("/auth/change-password", json={"current_password": SEED_PW, "new_password": NEW_PW})
        assert r.status_code == 200, r.text
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        open_sessions[username] = c
        return c
    return _login


@pytest.fixture()
def lab(api):
    """lab('divya.lab') -> a signed-in lab app client (bearer token)."""
    def _login(username: str):
        c = api()
        first = c.post("/auth/login", json={"username": username, "password": SEED_PW, "app": "Lab app"})
        if first.status_code == 401:         # this user changed the password earlier in the test: a second phone signs in with the new one
            r = c.post("/auth/login", json={"username": username, "password": NEW_PW, "app": "Lab app"})
            assert r.status_code == 200, r.text
            c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
            c.refresh_token = r.json()["refresh_token"]
            return c
        r = first
        assert r.status_code == 200, r.text
        c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
        r = c.post("/auth/change-password", json={"current_password": SEED_PW, "new_password": NEW_PW})
        assert r.status_code == 200, r.text
        c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
        c.refresh_token = r.json()["refresh_token"]
        return c
    return _login


# ---------------------------------------------------------------- a simulated phone running the lab app
class Phone:
    """Signs every request the way the TB Shield app does (Ed25519 key kept on the phone)."""

    def __init__(self, client, register: bool = True):
        import base64
        import uuid

        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.c, self.key, self.device_id, self.clock_offset = client, Ed25519PrivateKey.generate(), str(uuid.uuid4()), 0
        self.public_key = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        if register:
            r = client.post("/devices/register", json={"device_id": self.device_id, "public_key": self.public_key, "platform": "android", "model": "Test phone", "app_version": "1.0.0"})
            assert r.status_code == 201, r.text

    def request(self, method, url, **kw):
        import base64
        import hashlib
        import time
        req = self.c.build_request(method, url, **kw)
        body = req.read()
        import secrets
        ts, nonce = str(int(time.time()) + self.clock_offset), secrets.token_urlsafe(16)
        text = f"{method.upper()}\n{req.url.raw_path.decode()}\n{ts}\n{nonce}\n{hashlib.sha256(body).hexdigest()}".encode()
        req.headers.update({"X-Device-Id": self.device_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": base64.b64encode(self.key.sign(text)).decode()})
        return self.c.send(req)

    def get(self, url, **kw): return self.request("GET", url, **kw)
    def post(self, url, **kw): return self.request("POST", url, **kw)
    def put(self, url, **kw): return self.request("PUT", url, **kw)


@pytest.fixture()
def phone(lab):
    """phone('ramesh.lab') -> a registered phone signed in as that lab user."""
    return lambda username: Phone(lab(username))
