"""Authentication, CSRF, rate limit, isolation and secret-handling tests."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from _webapp_helpers import (
    FakeMarketProvider, ist_dt, make_app, make_settings, register, scan_ready_provider,
)
from backend.database.db import Database
from backend.database.models import AuditLog, User
from backend.app import create_app


class AuthSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]

    def tearDown(self):
        self.tmp.cleanup()

    def _app(self, provider=None, **overrides):
        provider = provider or FakeMarketProvider(clock=lambda: self.now_ref[0])
        return make_app(self.dir, self.now_ref, provider, **overrides)

    def test_register_me_profile_and_logout(self):
        app, settings, db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            me = client.get("/api/auth/me")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["user"]["email"], "trader@example.com")
            self.assertTrue(me.json()["csrf_token"])
            # Password is stored as a bcrypt hash, never plaintext.
            with db.session() as s:
                user = s.scalar(select(User).where(User.email == "trader@example.com"))
                self.assertNotIn("StrongPass123!", user.password_hash)
                self.assertTrue(user.password_hash.startswith("$2"))
            # Cookie flags.
            cookies = client.cookies
            self.assertTrue(cookies.get("trader_session"))
            self.assertTrue(cookies.get("trader_csrf"))
            set_cookie = client.get("/api/auth/me").headers.get("set-cookie", "")
            self.assertTrue(client.cookies.get("trader_session"))
            # Profile update needs CSRF and works with it.
            self.assertEqual(client.patch("/api/auth/profile", json={"name": "New Name"}).status_code, 403)
            r = client.patch("/api/auth/profile", json={"name": "New Name"}, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["user"]["name"], "New Name")
            # Logout revokes the server-side session.
            old_cookie = client.cookies.get("trader_session")
            self.assertEqual(client.post("/api/auth/logout", headers=headers).status_code, 200)
            client.cookies.set("trader_session", old_cookie)
            r = client.get("/api/auth/me")
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()["error"]["code"], "SESSION_REVOKED")

    def test_login_errors_are_generic_and_duplicate_email_rejected(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            r = client.post("/api/auth/register", json={
                "email": "a@example.com", "name": "Alpha", "password": "StrongPass123!"})
            self.assertEqual(r.status_code, 200)
            r = client.post("/api/auth/register", json={
                "email": "A@example.com", "name": "Alpha Two", "password": "StrongPass123!"})
            self.assertEqual(r.status_code, 409)
            r = client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong-password"})
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()["error"]["code"], "INVALID_CREDENTIALS")
            r = client.post("/api/auth/login", json={"email": "missing@example.com", "password": "wrong-password"})
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()["error"]["code"], "INVALID_CREDENTIALS")
            r = client.post("/api/auth/register", json={
                "email": "short@example.com", "name": "Short", "password": "123"})
            self.assertEqual(r.status_code, 422)
            self.assertNotIn("123", r.text)

    def test_csrf_and_origin_checks(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            body = {"mode": "approval"}
            r = client.put("/api/config", json=body)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["error"]["code"], "CSRF_FAILED")
            r = client.put("/api/config", json=body, headers={"X-CSRF-Token": "wrong"})
            self.assertEqual(r.status_code, 403)
            r = client.put("/api/config", json=body, headers={"X-CSRF-Token": headers["X-CSRF-Token"],
                                                              "Origin": "https://evil.example"})
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["error"]["code"], "ORIGIN_NOT_ALLOWED")
            r = client.put("/api/config", json=body, headers=headers)
            self.assertEqual(r.status_code, 200)

    def test_unauthenticated_access_is_rejected(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            for path in ("/api/dashboard", "/api/config", "/api/reports"):
                r = client.get(path)
                self.assertEqual(r.status_code, 401, path)
                self.assertEqual(r.json()["error"]["code"], "AUTH_REQUIRED")
            # POST without a CSRF token is rejected by CSRF protection first.
            r = client.post("/api/engine/scan")
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["error"]["code"], "CSRF_FAILED")

    def test_login_rate_limit(self):
        app, _settings, _db = self._app(rate_limit_enabled=True)
        with TestClient(app) as client:
            client.post("/api/auth/register", json={
                "email": "limit@example.com", "name": "Limit", "password": "StrongPass123!"})
            codes = []
            for _ in range(11):
                r = client.post("/api/auth/login", json={"email": "limit@example.com", "password": "bad"})
                codes.append(r.status_code)
            self.assertEqual(codes[:10], [401] * 10)
            self.assertEqual(codes[10], 429)
            self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")

    def test_two_users_cannot_touch_each_others_data(self):
        self.now_ref[0] = ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)
        provider = scan_ready_provider(self.now_ref)
        app, _settings, _db = self._app(provider)
        with TestClient(app) as client_a:
            headers_a = register(client_a, email="a@example.com", name="User A")
            r = client_a.put("/api/config", json={"mode": "approval"}, headers=headers_a)
            self.assertEqual(r.status_code, 200)
            r = client_a.post("/api/engine/scan", headers=headers_a)
            self.assertEqual(r.status_code, 200, r.text)
            proposal_id = r.json()["proposals"][0]["id"]
            with TestClient(app) as client_b:
                headers_b = register(client_b, email="b@example.com", name="User B")
                r = client_b.post("/api/proposals/%d/approve" % proposal_id, headers=headers_b)
                self.assertEqual(r.status_code, 404)
                r = client_b.post("/api/proposals/%d/reject" % proposal_id, headers=headers_b)
                self.assertEqual(r.status_code, 404)
                self.assertEqual(client_b.get("/api/orders").json()["orders"], [])
                self.assertEqual(client_b.get("/api/portfolio").json()["positions"], [])
                # User A's proposal is still open and untouched.
                rows = client_a.get("/api/proposals").json()["proposals"]
                self.assertEqual(rows[0]["status"], "proposed")

    def test_security_headers_and_health(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            r = client.get("/api/health")
            self.assertEqual(r.status_code, 200)
            self.assertFalse(r.json()["live_execution_enabled"])
            self.assertFalse(r.json()["live_orders_allowed"])
            self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(r.headers.get("x-frame-options"), "DENY")
            self.assertIn("default-src 'self'", r.headers.get("content-security-policy", ""))
            self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_validation_errors_do_not_echo_password(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            r = client.post("/api/auth/register", json={
                "email": "valid@example.com", "name": "Valid Name", "password": "tiny",
                "unexpected": "secret-value"})
            self.assertEqual(r.status_code, 422)
            self.assertNotIn("tiny", r.text)
            self.assertNotIn("secret-value", r.text)


if __name__ == "__main__":
    unittest.main()
