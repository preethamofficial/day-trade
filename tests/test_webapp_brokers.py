"""Broker adapters, connection workflows, token encryption and order blocking tests."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import select

from _webapp_helpers import FakeMarketProvider, ist_dt, make_app, make_settings, register, seed_connected_broker
from backend.brokers import registry
from backend.brokers.angel_one import AngelOneAdapter
from backend.brokers.groww import GrowwAdapter
from backend.database.models import AuditLog, BrokerConnection
from backend.errors import BrokerError


class FakeGrowwTransport:
    def __init__(self, status=200, body=None):
        self.status = status
        self.body = body if body is not None else {
            "status": "SUCCESS",
            "payload": {"groww_client_id": "GROWW123", "name": "Groww Test User",
                        "email": "g@example.com"},
        }
        self.calls = []

    def __call__(self, method, url, headers, *args):
        body = args[0] if len(args) == 2 else None
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": body})
        return self.status, json.dumps(self.body)


def fake_angel_transport(calls):
    def transport(method, url, headers, body, timeout=15):
        calls.append({"method": method, "url": url, "headers": dict(headers),
                      "body": json.loads(body) if body else None})
        if url.endswith("/getProfile"):
            return 200, json.dumps({"status": True, "message": "SUCCESS",
                                    "data": {"clientcode": "ANG123", "name": "Angel Test User",
                                             "email": "a@example.com"}})
        if url.endswith("/getLtpData"):
            return 200, json.dumps({"status": True, "message": "SUCCESS",
                                    "data": {"ltp": 101.5, "trading_symbol": "RELIANCE-EQ"}})
        if url.endswith("/getCandleData"):
            return 200, json.dumps({"status": True, "data": [
                ["2026-12-17T09:15:00+05:30", 100, 101, 99.5, 100.5, 1000]]})
        if url.endswith("/placeOrder"):
            return 200, json.dumps({"status": True, "data": {"orderid": "ANGORDER1"}})
        return 200, json.dumps({"status": True, "data": {}})
    return transport


class GrowwConnectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = FakeMarketProvider(clock=lambda: self.now_ref[0])

    def tearDown(self):
        self.tmp.cleanup()

    def _app(self, **overrides):
        return make_app(self.dir, self.now_ref, self.provider, **overrides)

    def test_groww_connect_verifies_encrypts_and_never_returns_token(self):
        token = "groww-secret-token-value-123"
        transport = FakeGrowwTransport()
        app, settings, db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            with mock.patch("trader_core.groww._urllib_transport", transport):
                r = client.post("/api/brokers/groww/connect", json={"access_token": token}, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn(token, r.text)
            self.assertEqual(r.json()["connection"]["status"], "connected")
            self.assertTrue(r.json()["connection"]["account_verified"])
            self.assertEqual(r.json()["connection"]["account_ref"], "GROWW123")
            self.assertEqual(transport.calls[0]["method"], "GET")
            self.assertTrue(transport.calls[0]["url"].startswith("https://api.groww.in/v1/user/detail"))
            self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer " + token)
            with db.session() as s:
                conn = s.scalar(select(BrokerConnection).where(BrokerConnection.broker == "groww"))
                self.assertEqual(conn.status, "connected")
                self.assertNotIn(token, conn.encrypted_token)
                creds = registry.decrypt_for_use(settings, conn.encrypted_token)
                self.assertEqual(creds["access_token"], token)
                self.assertIsNotNone(conn.token_expires_at)
                for row in s.scalars(select(AuditLog)).all():
                    self.assertNotIn(token, json.dumps(row.details_json))
            cards = client.get("/api/brokers").json()
            self.assertNotIn(token, json.dumps(cards))
            groww = [b for b in cards["brokers"] if b["key"] == "groww"][0]
            self.assertTrue(groww["connected"])
            self.assertFalse(groww["live_execution_enabled"])
            self.assertEqual(groww["auth_flow"], "manual_token")
            keys = [b["key"] for b in cards["brokers"]]
            self.assertEqual(keys, ["groww", "angel_one", "future_broker"])

    def test_groww_failed_verification_does_not_mark_connected(self):
        token = "bad-groww-token-xyz"
        transport = FakeGrowwTransport(status=401, body={"status": "FAILURE"})
        app, _settings, db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            with mock.patch("trader_core.groww._urllib_transport", transport):
                r = client.post("/api/brokers/groww/connect", json={"access_token": token}, headers=headers)
            self.assertEqual(r.status_code, 401)
            self.assertNotIn(token, r.text)
            with db.session() as s:
                conn = s.scalar(select(BrokerConnection).where(BrokerConnection.broker == "groww"))
                self.assertIsNotNone(conn)
                self.assertEqual(conn.status, "error")
                self.assertIsNone(conn.encrypted_token)
                self.assertFalse(conn.last_verified_at)
            card = [b for b in client.get("/api/brokers").json()["brokers"] if b["key"] == "groww"][0]
            self.assertFalse(card["connected"])
            self.assertFalse(card["account_verified"])

    def test_disconnect_deletes_local_token_and_expired_token_is_reported(self):
        app, settings, db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            with mock.patch("trader_core.groww._urllib_transport", FakeGrowwTransport()):
                self.assertEqual(client.post("/api/brokers/groww/connect",
                                             json={"access_token": "valid-token-123"},
                                             headers=headers).status_code, 200)
            with db.session() as s:
                conn = s.scalar(select(BrokerConnection).where(BrokerConnection.broker == "groww"))
                conn.token_expires_at = (self.now_ref[0] - timedelta(minutes=1)).replace(tzinfo=None)
            card = [b for b in client.get("/api/brokers").json()["brokers"] if b["key"] == "groww"][0]
            self.assertEqual(card["status"], "token_expired")
            self.assertFalse(card["connected"])
            r = client.post("/api/brokers/groww/disconnect", headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["status"], "disconnected")
            with db.session() as s:
                conn = s.scalar(select(BrokerConnection).where(BrokerConnection.broker == "groww"))
                self.assertIsNone(conn.encrypted_token)
                self.assertEqual(conn.status, "disconnected")

    def test_refresh_marks_auth_failure_as_token_expired(self):
        app, _settings, db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, app.state.settings, 1, "groww", self.now_ref[0])
            with mock.patch("trader_core.groww._urllib_transport",
                            FakeGrowwTransport(status=401, body={"status": "FAILURE"})):
                r = client.post("/api/brokers/groww/refresh", headers=headers)
            self.assertEqual(r.status_code, 401)
            with db.session() as s:
                conn = s.scalar(select(BrokerConnection).where(BrokerConnection.broker == "groww"))
                self.assertEqual(conn.status, "token_expired")
                self.assertIsNone(conn.encrypted_token)


class GrowwAdapterUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.settings = make_settings(Path(self.tmp.name), self.now_ref)
        self.allow_settings = make_settings(
            Path(self.tmp.name) / "live", self.now_ref,
            live_execution_enabled=True, compliance_approved=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_order_is_blocked_by_default_and_never_calls_transport(self):
        ft = FakeGrowwTransport()
        adapter = GrowwAdapter({"access_token": "tok"}, self.settings, transport=ft)
        with self.assertRaises(BrokerError) as cm:
            adapter.place_order({"symbol": "RELIANCE", "qty": 1, "price": 100, "side": "BUY",
                                 "order_ref": "dtw-test-1"})
        self.assertEqual(cm.exception.code, "LIVE_EXECUTION_DISABLED")
        adapter2 = GrowwAdapter({"access_token": "tok"}, self.settings, transport=ft, allow_live_orders=True)
        with self.assertRaises(BrokerError) as cm:
            adapter2.place_order({"symbol": "RELIANCE", "qty": 1, "price": 100, "side": "BUY",
                                  "order_ref": "dtw-test-1"})
        self.assertEqual(cm.exception.code, "LIVE_EXECUTION_DISABLED")
        self.assertEqual(ft.calls, [])

    def test_order_payload_matches_documented_groww_endpoint_when_both_flags_set(self):
        ft = FakeGrowwTransport(body={"status": "SUCCESS", "payload": {"groww_order_id": "GORD1"}})
        adapter = GrowwAdapter({"access_token": "tok"}, self.allow_settings, transport=ft,
                               allow_live_orders=True, post_transport=ft)
        res = adapter.place_order({"symbol": "RELIANCE", "qty": 2, "price": 100.5, "side": "BUY",
                                   "order_type": "LIMIT", "product": "MIS", "order_ref": "dtw-test-1"})
        self.assertEqual(res["broker_order_id"], "GORD1")
        call = ft.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], "https://api.groww.in/v1/order/create")
        self.assertEqual(call["headers"]["Authorization"], "Bearer tok")
        body = json.loads(call["body"])
        self.assertEqual(body["trading_symbol"], "RELIANCE")
        self.assertEqual(body["quantity"], 2)
        self.assertEqual(body["order_type"], "LIMIT")
        self.assertEqual(body["product"], "MIS")
        self.assertEqual(body["exchange"], "NSE")
        self.assertEqual(body["segment"], "CASH")
        self.assertEqual(body["transaction_type"], "BUY")
        self.assertEqual(body["order_reference_id"], "dtw-test-1")

    def test_network_failure_is_a_safe_broker_error(self):
        def boom(*_args):
            raise OSError("connection reset for Bearer supersecret-token")
        adapter = GrowwAdapter({"access_token": "supersecret-token"}, self.settings, transport=boom)
        with self.assertRaises(BrokerError) as cm:
            adapter.fetch_profile()
        self.assertEqual(cm.exception.code, "BROKER_NETWORK")
        self.assertNotIn("supersecret-token", str(cm.exception))

    def test_token_expiry_is_next_0600_ist(self):
        adapter = GrowwAdapter({"access_token": "tok"}, self.settings)
        expiry = adapter.token_expiry()
        # 10:30 IST on 17 Dec -> next 06:00 IST is 18 Dec 00:30 UTC.
        self.assertEqual(expiry, datetime(2026, 12, 18, 0, 30, tzinfo=timezone.utc))


class AngelOneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = FakeMarketProvider(clock=lambda: self.now_ref[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_authorize_url_uses_official_publisher_login(self):
        settings = make_settings(self.dir, self.now_ref, angel_one_api_key="my-app-key",
                                 angel_one_redirect_uri="http://127.0.0.1:8000/api/brokers/angel-one/callback")
        url = AngelOneAdapter.build_authorize_url(settings, "state123")
        self.assertTrue(url.startswith("https://smartapi.angelone.in/publisher-login?"))
        self.assertIn("api_key=my-app-key", url)
        self.assertIn("state=state123", url)
        self.assertIn("redirect_url=", url)
        no_key = make_settings(self.dir / "nokey", self.now_ref, angel_one_api_key=None)
        with self.assertRaises(BrokerError) as cm:
            AngelOneAdapter.build_authorize_url(no_key, "state123")
        self.assertEqual(cm.exception.code, "BROKER_NOT_CONFIGURED")

    def test_adapter_profile_headers_and_blocked_order(self):
        settings = make_settings(self.dir, self.now_ref, angel_one_api_key="my-app-key",
                                 live_execution_enabled=True, compliance_approved=True,
                                 angel_one_static_ip_registered=False)
        calls = []
        adapter = AngelOneAdapter({"auth_token": "angel-secret", "feed_token": "feed",
                                   "client_code": "ANG123"}, settings,
                                  transport=fake_angel_transport(calls), allow_live_orders=True)
        profile = adapter.fetch_profile()
        self.assertEqual(profile["account_ref"], "ANG123")
        headers = calls[0]["headers"]
        self.assertEqual(headers["Authorization"], "Bearer angel-secret")
        self.assertEqual(headers["X-PrivateKey"], "my-app-key")
        self.assertEqual(headers["X-UserType"], "USER")
        # Static IP is required since 1 April 2026. No transport call happens.
        with self.assertRaises(BrokerError) as cm:
            adapter.place_order({"symbol": "RELIANCE", "qty": 1, "price": 100, "side": "BUY"})
        self.assertEqual(cm.exception.code, "STATIC_IP_NOT_REGISTERED")
        self.assertEqual(len(calls), 1)

    def test_quote_request_uses_documented_angel_one_field(self):
        settings = make_settings(self.dir, self.now_ref, angel_one_api_key="my-app-key")
        calls = []
        master = [{"token": "2885", "symbol": "RELIANCE-EQ", "exch_seg": "NSE", "name": "RELIANCE"}]
        adapter = AngelOneAdapter({"auth_token": "angel-secret", "feed_token": "feed"}, settings,
                                  transport=fake_angel_transport(calls), instrument_master=master)
        quotes = adapter.fetch_quotes(["RELIANCE"])
        self.assertEqual(quotes["RELIANCE"]["price"], 101.5)
        body = calls[-1]["body"]
        self.assertEqual(body["tradingsymbol"], "RELIANCE-EQ")
        self.assertEqual(body["symboltoken"], "2885")
        self.assertNotIn("trading_symbol", body)

    def test_adapter_order_payload_when_static_ip_confirmed(self):
        settings = make_settings(self.dir, self.now_ref, angel_one_api_key="my-app-key",
                                 live_execution_enabled=True, compliance_approved=True,
                                 angel_one_static_ip_registered=True)
        calls = []
        master = [{"token": "2885", "symbol": "RELIANCE-EQ", "exch_seg": "NSE", "name": "RELIANCE"}]
        adapter = AngelOneAdapter({"auth_token": "angel-secret", "feed_token": "feed",
                                   "client_code": "ANG123"}, settings,
                                  transport=fake_angel_transport(calls), allow_live_orders=True,
                                  instrument_master=master)
        res = adapter.place_order({"symbol": "RELIANCE", "qty": 3, "price": 100.5, "side": "BUY",
                                   "order_type": "LIMIT", "order_ref": "dtw-test-1"})
        self.assertEqual(res["broker_order_id"], "ANGORDER1")
        order_call = [c for c in calls if c["url"].endswith("/placeOrder")][0]
        self.assertTrue(order_call["url"].startswith("https://apiconnect.angelone.in/rest/secure/"))
        self.assertEqual(order_call["body"]["tradingsymbol"], "RELIANCE-EQ")
        self.assertEqual(order_call["body"]["symboltoken"], "2885")
        self.assertEqual(order_call["body"]["transactiontype"], "BUY")
        self.assertEqual(order_call["body"]["producttype"], "INTRADAY")
        self.assertEqual(order_call["body"]["quantity"], "3")

    def test_angel_one_redirect_callback_encrypts_tokens_and_rejects_bad_state(self):
        app, settings, db = make_app(
            self.dir, self.now_ref, self.provider, angel_one_api_key="my-app-key",
            angel_one_redirect_uri="http://127.0.0.1:8000/api/brokers/angel-one/callback",
        )
        calls = []
        with TestClient(app) as client:
            headers = register(client)
            r = client.get("/api/brokers/angel-one/authorize")
            self.assertEqual(r.status_code, 200, r.text)
            state = r.json()["state"]
            self.assertIn("state=" + state, r.json()["authorize_url"])
            # Bad state is rejected and creates no connection.
            r = client.get("/api/brokers/angel-one/callback", params={
                "auth_token": "angel-secret-token", "feed_token": "feed", "state": "wrong"},
                follow_redirects=False)
            self.assertEqual(r.status_code, 303)
            self.assertIn("status=error", r.headers["location"])
            self.assertIn("reason=INVALID_STATE", r.headers["location"])
            # Correct state goes through the mocked official profile call.
            with mock.patch.object(AngelOneAdapter, "_default_transport",
                                   staticmethod(fake_angel_transport(calls))):
                r = client.get("/api/brokers/angel-one/callback", params={
                    "auth_token": "angel-secret-token", "feed_token": "feed-token",
                    "client_code": "ANG123", "state": state}, follow_redirects=False)
            self.assertEqual(r.status_code, 303, r.text)
            self.assertIn("status=connected", r.headers["location"])
            self.assertNotIn("angel-secret-token", r.headers["location"])
            with db.session() as s:
                conn = s.scalar(select(BrokerConnection).where(BrokerConnection.broker == "angel_one"))
                self.assertEqual(conn.status, "connected")
                self.assertEqual(conn.account_ref, "ANG123")
                self.assertNotIn("angel-secret-token", conn.encrypted_token)
                creds = registry.decrypt_for_use(settings, conn.encrypted_token)
                self.assertEqual(creds["auth_token"], "angel-secret-token")
            card = [b for b in client.get("/api/brokers").json()["brokers"] if b["key"] == "angel_one"][0]
            self.assertTrue(card["connected"])
            self.assertTrue(card["static_ip_required"])
            self.assertFalse(card["live_execution_enabled"])


if __name__ == "__main__":
    unittest.main()
