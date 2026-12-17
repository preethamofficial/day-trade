"""Trading engine tests: approvals, paper fills, partial fills, rejections and duplicates."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import select

from _webapp_helpers import (
    FakeMarketProvider, ist_dt, make_app, register, scan_ready_provider, seed_connected_broker,
)
from backend.database.models import Order, OrderProposal, Position
from backend.errors import BrokerError, EngineError
from backend.execution import paper
from backend.execution.engine import TradingEngine
from backend.portfolio.service import get_preference
from backend.database.models import User


class EngineApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]

    def _ready(self, **provider_kwargs):
        provider = scan_ready_provider(self.now_ref, **provider_kwargs)
        app, settings, db = make_app(self.dir, self.now_ref, provider)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        headers = register(client)
        seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
        r = client.put("/api/config", json={"mode": "approval"}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        r = client.post("/api/engine/scan", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return app, settings, db, client, headers, provider, r.json()["proposals"]

    def test_mode_b_approve_creates_paper_order_position_and_blocks_second_approval(self):
        app, settings, db, client, headers, provider, props = self._ready()
        self.assertEqual(len(props), 3)
        first, second = props[0], props[1]
        r = client.post("/api/proposals/%d/approve" % first["id"], headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        order = out["order"]
        self.assertEqual(out["proposal"]["status"], "executed")
        self.assertEqual(order["status"], "filled")
        self.assertEqual(order["mode"], "paper")
        self.assertEqual(order["broker"], "paper-simulator")
        self.assertIsNone(order["broker_order_id"])
        self.assertEqual(order["filled_qty"], first["qty"])
        self.assertGreater(order["charges_estimated_inr"], 0.0)
        self.assertIsNone(order["charges_actual_inr"])
        self.assertFalse(order["mode"] == "live")

        port = client.get("/api/portfolio").json()
        self.assertEqual(len(port["positions"]), 1)
        pos = port["positions"][0]
        self.assertEqual(pos["symbol"], first["symbol"])
        self.assertEqual(pos["quantity"], first["qty"])
        self.assertEqual(pos["status"], "open")
        self.assertEqual(port["portfolio"]["slots_used"], 1)
        self.assertLess(port["portfolio"]["available_cash_inr"], 5000.0)
        self.assertTrue(port["portfolio"]["new_entries_allowed"])
        execs = client.get("/api/executions").json()["executions"]
        self.assertEqual(len(execs), 1)
        self.assertEqual(execs[0]["source"], "paper_simulator")
        self.assertTrue(execs[0]["verified"])
        self.assertEqual(execs[0]["charges_source"], "estimated")
        self.assertIsNone(execs[0]["charges_actual_inr"])

        # Second approval of the same proposal is refused.
        r = client.post("/api/proposals/%d/approve" % first["id"], headers=headers)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "PROPOSAL_NOT_OPEN")
        # Rejecting another proposal works and it cannot then be approved.
        r = client.post("/api/proposals/%d/reject" % second["id"], headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["proposal"]["status"], "rejected")
        r = client.post("/api/proposals/%d/approve" % second["id"], headers=headers)
        self.assertEqual(r.status_code, 409, r.text)

    def test_partial_fill_and_duplicate_active_order_prevention(self):
        app, settings, db, client, headers, provider, props = self._ready()
        first = props[0]
        original_fill = paper.fill_paper_order

        def partial_fill(db_, account, order, quote_price, settings_, fill_ratio=1.0, now=None):
            return original_fill(db_, account, order, quote_price, settings_, fill_ratio=0.5, now=now)

        with mock.patch("backend.execution.engine.paper.fill_paper_order", side_effect=partial_fill):
            r = client.post("/api/proposals/%d/approve" % first["id"], headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual(out["order"]["status"], "partial")
        self.assertEqual(out["order"]["filled_qty"], max(1, int(round(first["qty"] * 0.5))))
        self.assertEqual(out["proposal"]["status"], "partially_executed")
        port = client.get("/api/portfolio").json()
        self.assertEqual(port["positions"][0]["quantity"], out["order"]["filled_qty"])

        # The still-open partial order blocks another BUY order in the same symbol.
        with db.session() as s:
            user = s.scalar(select(User))
            pref = get_preference(s, user.id)
            engine = TradingEngine(s, user, settings, market_factory=app.state.market_factory)
            with self.assertRaises(EngineError) as cm:
                engine._submit_order(
                    pref, symbol=first["symbol"], side="BUY", qty=1, price=first["price"],
                    stop_price=first["stop_price"], target_price=first["target_price"],
                    reason="duplicate test", exit_reason=None, mode="approval",
                    idempotency_key="dup-test-1",
                )
            self.assertEqual(cm.exception.code, "DUPLICATE_ACTIVE_ORDER")

    def test_rejected_paper_order_marks_proposal_rejected_and_commits(self):
        app, settings, db, client, headers, provider, props = self._ready()
        first = props[0]

        def reject_fill(*_args, **_kwargs):
            raise paper.PaperReject("INSUFFICIENT_FUNDS")

        with mock.patch("backend.execution.engine.paper.fill_paper_order", side_effect=reject_fill):
            r = client.post("/api/proposals/%d/approve" % first["id"], headers=headers)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "ORDER_REJECTED")
        self.assertIn("INSUFFICIENT_FUNDS", r.json()["error"]["message"])
        with db.session() as s:
            prop = s.get(OrderProposal, first["id"])
            self.assertEqual(prop.status, "rejected")
            order = s.scalar(select(Order).where(Order.proposal_id == prop.id))
            self.assertEqual(order.status, "rejected")
            self.assertEqual(order.error, "INSUFFICIENT_FUNDS")
            self.assertIsNone(s.scalar(select(Position)))
        self.assertEqual(client.get("/api/portfolio").json()["positions"], [])

    def test_quote_failure_on_approval_returns_503_and_marks_proposal_blocked(self):
        app, settings, db, client, headers, provider, props = self._ready()
        target = props[2]
        provider.quote_overrides[target["symbol"]] = BrokerError("simulated network failure", "BROKER_NETWORK")
        r = client.post("/api/proposals/%d/approve" % target["id"], headers=headers)
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["error"]["code"], "DATA_UNAVAILABLE")
        rows = client.get("/api/proposals").json()["proposals"]
        row = [p for p in rows if p["id"] == target["id"]][0]
        self.assertEqual(row["status"], "blocked")
        self.assertIn("DATA_UNAVAILABLE", row["reason"])
        self.assertEqual(client.get("/api/orders").json()["orders"], [])

    def test_paper_execution_charges_and_slippage_are_simulated(self):
        app, settings, db, client, headers, provider, props = self._ready()
        first = props[0]
        r = client.post("/api/proposals/%d/approve" % first["id"], headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        order = r.json()["order"]
        # Adverse slippage: BUY fills at or above the proposal price.
        self.assertGreaterEqual(order["avg_fill_price"], first["price"])
        self.assertGreater(order["charges_estimated_inr"], 0.0)
        self.assertEqual(order["charges_actual_inr"], None)


if __name__ == "__main__":
    unittest.main()
