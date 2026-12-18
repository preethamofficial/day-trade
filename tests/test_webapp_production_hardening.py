"""Production hardening tests: locks, shared rate limits, production HTTPS and restarts."""

import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from _webapp_helpers import ist_dt, make_app, register, scan_ready_provider, seed_connected_broker
from backend.app import create_app
from backend.config.settings import Settings
from backend.database.db import Database, to_naive_utc
from backend.database.locks import acquire_db_lock, lock_owner, release_db_lock
from backend.database.models import Execution, Order, Position, User
from backend.errors import ConflictError, EngineError
from backend.execution.engine import TradingEngine
from backend.execution.worker import AutomationWorker, WORKER_LOCK_NAME
from backend.portfolio.service import get_preference


class ProductionSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.secret = "s" * 64
        self.fernet_key = Fernet.generate_key().decode("ascii")

    def _env(self, **extra):
        env = {"TRADER_ENV": "production", "TRADER_DATA_DIR": str(self.dir),
               "TRADER_AUTOMATION_LOOP_ENABLED": "false", "TRADER_RATE_LIMIT_ENABLED": "false"}
        env.update(extra)
        return env

    def test_production_defaults_to_secure_cookies_and_requires_explicit_keys(self):
        with mock.patch.dict(os.environ, self._env(), clear=True):
            with self.assertRaises(RuntimeError):
                Settings.from_env(data_dir=self.dir)
        with mock.patch.dict(os.environ, self._env(
                APP_SECRET_KEY=self.secret, APP_ENCRYPTION_KEY=self.fernet_key), clear=True):
            settings = Settings.from_env(data_dir=self.dir)
            self.assertTrue(settings.cookie_secure)
            self.assertTrue(settings.is_production)
        with mock.patch.dict(os.environ, self._env(
                APP_SECRET_KEY=self.secret, APP_ENCRYPTION_KEY=self.fernet_key,
                TRADER_COOKIE_SECURE="false"), clear=True):
            with self.assertRaises(RuntimeError):
                Settings.from_env(data_dir=self.dir)
        with mock.patch.dict(os.environ, self._env(
                APP_SECRET_KEY=self.secret, APP_ENCRYPTION_KEY="not-a-fernet-key"), clear=True):
            with self.assertRaises(RuntimeError):
                Settings.from_env(data_dir=self.dir)

    def test_production_enforces_https_hsts_and_secure_cookies(self):
        with mock.patch.dict(os.environ, self._env(
                APP_SECRET_KEY=self.secret, APP_ENCRYPTION_KEY=self.fernet_key), clear=True):
            settings = Settings.from_env(data_dir=self.dir)
        db = Database(settings.effective_database_url)
        app = create_app(settings=settings, database=db)
        with TestClient(app, base_url="https://testserver") as https_client:
            r = https_client.post("/api/auth/register", json={
                "email": "prod@example.com", "name": "Prod User", "password": "StrongPass123!"})
            self.assertEqual(r.status_code, 200, r.text)
            cookies = r.headers.get_list("set-cookie")
            session_cookie = [c for c in cookies if c.startswith(settings.session_cookie + "=")][0]
            self.assertIn("Secure", session_cookie)
            self.assertIn("HttpOnly", session_cookie)
            self.assertIn("max-age=31536000", r.headers.get("strict-transport-security", "").lower())
        with TestClient(app, base_url="http://testserver") as http_client:
            self.assertEqual(http_client.get("/api/health").status_code, 200)
            r = http_client.post("/api/auth/register", json={
                "email": "http@example.com", "name": "Http User", "password": "StrongPass123!"})
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["error"]["code"], "HTTPS_REQUIRED")
            r = http_client.get("/", follow_redirects=False)
            self.assertEqual(r.status_code, 308)
            self.assertTrue(r.headers["location"].startswith("https://"))


class SharedRateLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = scan_ready_provider(self.now_ref)

    def _client(self, db=None):
        app, settings, original_db = make_app(self.dir, self.now_ref, self.provider,
                                              rate_limit_enabled=True, automation_loop_enabled=False)
        database = Database(settings.effective_database_url)
        self.addCleanup(original_db.dispose)
        self.addCleanup(database.dispose)
        app.state.db = database
        app.state.limiter.engine = database.engine
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def test_login_limit_is_shared_across_two_app_instances(self):
        c1 = self._client()
        c2 = self._client()
        register(c1, email="shared@example.com")
        codes = []
        for i in range(10):
            c = c1 if i % 2 == 0 else c2
            r = c.post("/api/auth/login", json={"email": "shared@example.com", "password": "wrong"})
            codes.append(r.status_code)
        self.assertEqual(codes, [401] * 10)
        r = c2.post("/api/auth/login", json={"email": "shared@example.com", "password": "wrong"})
        self.assertEqual(r.status_code, 429, r.text)
        self.assertEqual(r.json()["error"]["code"], "RATE_LIMITED")
        with c1.app.state.db.engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM rate_limit_buckets WHERE bucket_key='login'")).scalar()
        self.assertGreaterEqual(int(count or 0), 1)


class ExecutionLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = scan_ready_provider(self.now_ref)
        app, settings, db = make_app(self.dir, self.now_ref, self.provider,
                                     automation_loop_enabled=False,
                                     execution_lock_wait_seconds=15.0)
        self.addCleanup(db.dispose)
        self.app, self.settings, self.db = app, settings, db
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = register(self.client)
        seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])

    def _approval_proposals(self):
        r = self.client.put("/api/config", json={"mode": "approval"}, headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post("/api/engine/scan", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["proposals"]

    def _engine(self, session):
        user = session.get(User, 1)
        return user, TradingEngine(session, user, self.settings,
                                   market_factory=self.app.state.market_factory)

    def test_second_process_is_busy_while_lock_is_held_and_stale_lock_is_recovered(self):
        self._approval_proposals()
        holder = "other-process"
        name = "engine:user:1"
        self.assertTrue(acquire_db_lock(self.db.engine, name, holder, 60, self.settings.now()))
        try:
            with self.db.session() as s:
                user, engine = self._engine(s)
                with self.assertRaises(EngineError) as cm:
                    engine.run_scan()
                self.assertEqual(cm.exception.code, "ENGINE_BUSY")
        finally:
            release_db_lock(self.db.engine, name, holder)
        self.assertIsNone(lock_owner(self.db.engine, name))
        with self.db.session() as s:
            _user, engine = self._engine(s)
            out = engine.run_scan()
            self.assertIn("analysis", out)
        # An expired lease from a crashed process can be taken over.
        past = to_naive_utc(self.settings.now()) - timedelta(minutes=10)
        with self.db.engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO execution_locks (name, owner, acquired_at, expires_at) "
                "VALUES (:n, :o, :a, :e)"), {"n": name, "o": "crashed", "a": past, "e": past})
        self.assertTrue(acquire_db_lock(self.db.engine, name, "new-owner", 60, self.settings.now()))
        release_db_lock(self.db.engine, name, "new-owner")

    def test_simultaneous_approval_of_one_proposal_creates_one_order(self):
        proposals = self._approval_proposals()
        pid = proposals[0]["id"]
        barrier = threading.Barrier(2)

        def approve():
            db = Database(self.settings.effective_database_url)
            try:
                with db.session() as s:
                    _user, engine = self._engine(s)
                    barrier.wait(timeout=10)
                    try:
                        res = engine.approve_proposal(pid, actor="thread")
                        return ("ok", res["order"]["id"])
                    except (EngineError, ConflictError) as exc:
                        return ("err", getattr(exc, "code", type(exc).__name__))
            finally:
                db.dispose()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _i: approve(), range(2)))
        ok = [r for r in results if r[0] == "ok"]
        self.assertEqual(len(ok), 1, results)
        with self.db.session() as s:
            self.assertEqual(s.scalar(select(func.count(Order.id)).where(Order.proposal_id == pid)), 1)
            self.assertEqual(s.scalar(select(func.count(Execution.id))), 1)
            self.assertEqual(s.scalar(select(func.count(Position.id)).where(Position.status == "open")), 1)

    def test_simultaneous_duplicate_orders_for_one_symbol_leave_one_order(self):
        proposals = self._approval_proposals()
        prop = proposals[0]
        barrier = threading.Barrier(2)

        def submit(key):
            db = Database(self.settings.effective_database_url)
            try:
                with db.session() as s:
                    _user, engine = self._engine(s)
                    pref = get_preference(s, 1)
                    barrier.wait(timeout=10)
                    try:
                        order = engine._submit_order(
                            pref, symbol="RACESYM", side="BUY", qty=4, price=100.0,
                            stop_price=99.0, target_price=103.0, reason="race test",
                            exit_reason=None, mode="approval", idempotency_key=key,
                        )
                        return ("ok", order.id)
                    except EngineError as exc:
                        return ("err", exc.code)
            finally:
                db.dispose()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, ["race-a", "race-b"]))
        ok = [r for r in results if r[0] == "ok"]
        self.assertEqual(len(ok), 1, results)
        with self.db.session() as s:
            self.assertEqual(s.scalar(select(func.count(Order.id)).where(Order.symbol == "RACESYM")), 1)
            self.assertEqual(s.scalar(select(func.count(Position.id)).where(Position.status == "open")), 1)

    def test_simultaneous_entries_respect_slot_and_capital_limits(self):
        self._approval_proposals()
        symbols = ["SYM%02d" % i for i in range(12)]
        barrier = threading.Barrier(len(symbols))

        def submit(symbol):
            db = Database(self.settings.effective_database_url)
            try:
                with db.session() as s:
                    _user, engine = self._engine(s)
                    pref = get_preference(s, 1)
                    barrier.wait(timeout=10)
                    try:
                        order = engine._submit_order(
                            pref, symbol=symbol, side="BUY", qty=4, price=100.0,
                            stop_price=99.0, target_price=103.0, reason="limit race",
                            exit_reason=None, mode="approval", idempotency_key="limit-" + symbol,
                        )
                        return ("ok", symbol, order.id)
                    except EngineError as exc:
                        return ("err", symbol, exc.code)
            finally:
                db.dispose()

        with ThreadPoolExecutor(max_workers=len(symbols)) as pool:
            results = list(pool.map(submit, symbols))
        ok = [r for r in results if r[0] == "ok"]
        self.assertEqual(len(ok), 10, results)
        with self.db.session() as s:
            positions = list(s.scalars(select(Position).where(Position.status == "open")).all())
            orders = list(s.scalars(select(Order).where(Order.status == "filled")).all())
            self.assertEqual(len(positions), 10)
            self.assertEqual(len(orders), 10)
            for pos in positions:
                self.assertLessEqual(pos.avg_entry_price * pos.qty, 500.0)
            self.assertLessEqual(sum(p.avg_entry_price * p.qty for p in positions), 5000.0)
            self.assertEqual(s.scalar(select(func.count(Position.id)).where(Position.status == "open")), 10)


class WorkerAndRestartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = scan_ready_provider(self.now_ref)

    def _app(self):
        app, settings, db = make_app(self.dir, self.now_ref, self.provider,
                                     automation_loop_enabled=False)
        self.addCleanup(db.dispose)
        return app, settings, db

    def test_only_one_worker_can_tick_an_active_session(self):
        app, settings, db = self._app()
        with TestClient(app) as client:
            worker = app.state.worker
            self.assertIsInstance(worker, AutomationWorker)
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            r = client.put("/api/config", json={"mode": "automation"}, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            r = client.post("/api/sessions/authorize", json={
                "typed_yes": "yes", "broker": "groww", "duration_minutes": 30,
                "max_trades_per_day": 1}, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            holder = "worker-process-b"
            self.assertTrue(acquire_db_lock(db.engine, WORKER_LOCK_NAME, holder, 120, settings.now()))
            try:
                busy = worker._tick_once()
                self.assertEqual(busy["status"], "worker_lease_busy")
                with db.session() as s:
                    self.assertEqual(s.scalar(select(func.count(Order.id))), 0)
            finally:
                release_db_lock(db.engine, WORKER_LOCK_NAME, holder)
            ran = worker._tick_once()
            self.assertEqual(ran["status"], "ok")
            self.assertGreaterEqual(ran["users"], 1)
            with db.session() as s:
                self.assertGreaterEqual(s.scalar(select(func.count(Order.id))), 1)
            snap = worker.snapshot()
            self.assertGreaterEqual(snap["ticks"], 1)
            self.assertGreaterEqual(snap["busy_skips"], 1)
            self.assertIsNotNone(snap["last_tick_at"])
            health = client.get("/api/health").json()
            self.assertEqual(health["monitoring"]["database"], "ok")
            self.assertEqual(health["monitoring"]["automation"]["busy_skips"], snap["busy_skips"])
            self.assertIn("last_tick_at", health["monitoring"]["automation"])

    def test_restart_disarms_active_session_and_clears_locks(self):
        app1, settings1, db1 = self._app()
        with TestClient(app1) as client:
            headers = register(client)
            seed_connected_broker(db1, settings1, 1, "groww", self.now_ref[0])
            r = client.put("/api/config", json={"mode": "automation"}, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            r = client.post("/api/sessions/authorize", json={
                "typed_yes": "yes", "broker": "groww", "duration_minutes": 30}, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(client.get("/api/engine/status").json()["state"], "automation_active")
        self.assertIsNone(lock_owner(db1.engine, "engine:user:1"))
        self.assertIsNone(lock_owner(db1.engine, WORKER_LOCK_NAME))
        # A new app process on the same database disarms the old session.
        app2, settings2, db2 = self._app()
        self.assertFalse(app2 is app1)
        with TestClient(app2) as client2:
            r = client2.post("/api/auth/login", json={
                "email": "trader@example.com", "password": "StrongPass123!"})
            self.assertEqual(r.status_code, 200, r.text)
            headers2 = {"X-CSRF-Token": r.json()["csrf_token"]}
            sessions = client2.get("/api/sessions").json()["sessions"]
            self.assertEqual(sessions[0]["status"], "revoked")
            self.assertEqual(sessions[0]["stop_reason"], "APP_RESTART")
            tick = client2.post("/api/engine/tick", headers=headers2)
            self.assertEqual(tick.status_code, 200, tick.text)
            self.assertEqual(tick.json()["status"], "no_session")


class PlannerCalculationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.now_ref = [datetime.now(timezone.utc)]

    def _client(self):
        settings = Settings.from_env(data_dir=self.dir, rate_limit_enabled=False,
                                     universe_scan_limit=3, now_fn=lambda: self.now_ref[0],
                                     automation_loop_enabled=False)
        db = Database(settings.effective_database_url)
        app = create_app(settings=settings, database=db, market_factory=None)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client, register(client)

    def test_plan_budget_reserves_exit_charges_and_caps_worst_case(self):
        client, headers = self._client()
        r = client.put("/api/config", json={"max_drawdown_pct": 10.0}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        body = {"trades_per_day": 10, "per_trade_inr": 500, "stop_loss_pct": 20.0,
                "take_profit_pct": 3.0, "win_rate_pct": 50, "slippage_bps": 5,
                "daily_loss_limit_inr": 1000}
        r = client.post("/api/plan/estimate", json=body, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        plan = r.json()
        per = plan["per_trade"]
        totals = plan["totals"]
        self.assertLessEqual(per["total_outlay_inr"], 500.0)
        self.assertEqual(per["total_outlay_inr"],
                         round(per["invest_value_inr"] + per["estimated_buy_charges_inr"]
                               + per["reserved_exit_charges_inr"], 2))
        self.assertFalse(per["meets_min_reward_risk"])
        self.assertTrue(any("Reward-to-risk after charges" in note for note in plan["notes"]))
        self.assertTrue(any("expected result is a loss" in note for note in plan["notes"]))
        # Drawdown 10 percent puts the kill floor at 4500, so only 500 can be lost.
        self.assertEqual(totals["kill_switch_equity_floor_inr"], 4500.0)
        self.assertEqual(totals["worst_case_loss_cap_inr"], 500.0)
        self.assertEqual(totals["max_loss_allowed_today_inr"], 500.0)
        worst = [s for s in plan["scenarios"] if s["key"] == "worst"][0]
        self.assertEqual(worst["net_pnl_inr"], -500.0)
        self.assertEqual(worst["ending_equity_inr"], 4500.0)
        self.assertEqual(totals["total_outlay_inr"], round(per["total_outlay_inr"] * 10, 2))


if __name__ == "__main__":
    unittest.main()
