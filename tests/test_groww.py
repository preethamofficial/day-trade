import contextlib
import importlib.util
import io
import os
import unittest
from unittest import mock

from _load import ROOT
from trader_core import groww
from trader_core.groww import (
    GrowwAuthError, GrowwBlockedError, GrowwError, GrowwReadOnlyClient, build_order_preview,
    preview_summary,
)


class FakeTransport:
    def __init__(self, status=200, body=None):
        self.status = status
        self.body = body if body is not None else {"status": "SUCCESS", "payload": {"ok": True}}
        self.calls = []

    def __call__(self, method, url, headers, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "timeout": timeout})
        return self.status, groww.json.dumps(self.body)


class GrowwClientTests(unittest.TestCase):
    def test_missing_token_is_auth_error_and_no_network(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(GrowwAuthError):
                GrowwReadOnlyClient(env={})
        with self.assertRaises(GrowwAuthError):
            GrowwReadOnlyClient(access_token="  ")

    def test_read_only_client_sends_get_with_token_header(self):
        ft = FakeTransport(body={"status": "SUCCESS", "payload": {"name": "Test"}})
        c = GrowwReadOnlyClient(access_token="secret-token-value", transport=ft)
        self.assertEqual(c.profile(), {"name": "Test"})
        self.assertEqual(ft.calls[0]["method"], "GET")
        self.assertTrue(ft.calls[0]["url"].startswith(groww.BASE_URL + "/v1/user/detail"))
        self.assertEqual(ft.calls[0]["headers"]["Authorization"], "Bearer secret-token-value")
        self.assertEqual(ft.calls[0]["headers"]["X-API-VERSION"], "1.0")
        self.assertTrue(c.connected)
        self.assertIsNotNone(c.last_success)
        st = c.status()
        self.assertEqual(st["mode"], "READ_ONLY")
        self.assertFalse(st["order_capable"])
        self.assertNotIn("secret-token-value", repr(c))
        self.assertNotIn("secret-token-value", str(st))

    def test_order_methods_are_blocked_and_never_call_transport(self):
        ft = FakeTransport()
        c = GrowwReadOnlyClient(access_token="t", transport=ft)
        for name in ("place_order", "modify_order", "cancel_order"):
            with self.assertRaises(GrowwBlockedError):
                getattr(c, name)({"trading_symbol": "RELIANCE"})
        with self.assertRaises(GrowwBlockedError):
            c._request("POST", "/v1/order/create", {"quantity": 1})
        with self.assertRaises(GrowwBlockedError):
            c._request("DELETE", "/v1/order/cancel/1")
        with self.assertRaises(GrowwBlockedError):
            c._request("GET", "/v1/order/create")
        self.assertEqual(ft.calls, [])

    def test_read_only_endpoints_and_argument_checks(self):
        ft = FakeTransport()
        c = GrowwReadOnlyClient(access_token="t", transport=ft)
        c.orders("CASH", 0, 500)
        self.assertIn("page_size=100", ft.calls[-1]["url"])
        c.quote("NSE", "CASH", "RELIANCE")
        self.assertIn("trading_symbol=RELIANCE", ft.calls[-1]["url"])
        c.ltp("NSE", "CASH", ["RELIANCE", "TCS"])
        c.ohlc("NSE", "CASH", ["RELIANCE"])
        c.historical_candles("NSE", "CASH", "NSE-RELIANCE", "2026-10-01", "2026-10-02")
        c.trades("ORD1", "CASH")
        c.order_status_by_reference("dt-abc123", "CASH")
        with self.assertRaises(GrowwError):
            c.orders("EQUITY")
        with self.assertRaises(GrowwError):
            c.quote("MCX", "CASH", "GOLD")
        with self.assertRaises(GrowwError):
            c.order_status("bad/id")
        with self.assertRaises(GrowwError):
            c.order_status_by_reference("bad/id")
        with self.assertRaises(GrowwError):
            c.ltp("NSE", "CASH", ["X"] * 51)
        with self.assertRaises(GrowwError):
            c.historical_candles("NSE", "CASH", "bad/sym", "a", "b")
        self.assertTrue(all(x["method"] == "GET" for x in ft.calls))
        self.assertGreater(len(ft.calls), 5)

    def test_status_error_handling(self):
        ft = FakeTransport(status=401, body={"status": "FAILURE"})
        c = GrowwReadOnlyClient(access_token="t", transport=ft)
        with self.assertRaises(GrowwAuthError):
            c.profile()
        self.assertFalse(c.connected)
        ft = FakeTransport(status=429, body={})
        c = GrowwReadOnlyClient(access_token="t", transport=ft)
        with self.assertRaises(GrowwError) as cm:
            c.holdings()
        self.assertEqual(cm.exception.code, "GROWW_RATE_LIMIT")
        ft = FakeTransport(status=200, body={"status": "FAILURE",
                                             "error": {"code": "E1", "message": "bad request"}})
        c = GrowwReadOnlyClient(access_token="t", transport=ft)
        with self.assertRaises(GrowwError) as cm:
            c.positions()
        self.assertEqual(cm.exception.code, "E1")
        ft = FakeTransport(status=502, body={})
        c = GrowwReadOnlyClient(access_token="t", transport=ft)
        with self.assertRaises(GrowwError) as cm:
            c.margins()
        self.assertEqual(cm.exception.code, "GROWW_SERVER_ERROR")
        # network exception is wrapped and the token is not leaked
        def boom(method, url, headers, timeout):
            raise RuntimeError("Bearer supersecret failed")
        c = GrowwReadOnlyClient(access_token="supersecret", transport=boom)
        with self.assertRaises(GrowwError) as cm:
            c.profile()
        self.assertNotIn("supersecret", str(cm.exception))


class OrderPreviewTests(unittest.TestCase):
    def test_preview_is_never_sent_and_all_gates_false(self):
        res = build_order_preview("RELIANCE", "NSE", "CASH", "MIS", "LIMIT", "BUY", 4,
                                  price=100.0, planned_stop=80.0,
                                  order_reference_id="dt-test-1")
        self.assertTrue(res["valid"])
        self.assertFalse(res["sent"])
        self.assertEqual(res["mode"], "PAPER_PREVIEW")
        self.assertEqual(res["stage"], "ORDER_PREVIEW_ONLY")
        self.assertEqual(res["payload"]["trading_symbol"], "RELIANCE")
        self.assertEqual(res["payload"]["quantity"], 4)
        self.assertEqual(res["payload"]["price"], 100.0)
        self.assertEqual(res["worst_case_planned_loss"], 80.0)
        for g in ("risk_passed", "explicit_user_confirmation", "broker_side_approval",
                  "live_execution_enabled"):
            self.assertFalse(res["gates"][g], g)
        self.assertTrue(any("MIS" in w for w in res["warnings"]))
        text = preview_summary(res)
        self.assertIn("NOT SENT", text)
        self.assertIn("DISABLED", text)
        self.assertIn("user_yes=False", text)

    def test_preview_rejects_bad_orders(self):
        res = build_order_preview("RELIANCE", quantity=0, price=None)
        self.assertFalse(res["valid"])
        self.assertFalse(res["sent"])
        self.assertTrue(any("quantity" in e for e in res["errors"]))
        self.assertTrue(any("price" in e for e in res["errors"]))
        res2 = build_order_preview("RELIANCE", order_type="SL", price=100.0, trigger_price=None)
        self.assertFalse(res2["valid"])
        self.assertTrue(any("F&O" in w for w in build_order_preview(
            "RELIANCE", segment="FNO", price=100.0)["warnings"]))
        res4 = build_order_preview("RELIANCE", price=100.0, planned_stop=110.0,
                                   order_reference_id="bad ref!")
        self.assertFalse(res4["valid"])
        self.assertTrue(any("stop" in w for w in res4["warnings"]))

    def test_groww_cli_preview_and_status_offline(self):
        spec = importlib.util.spec_from_file_location(
            "groww_cli", os.path.join(ROOT, "trader-groww", "groww_cli.py"))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(["preview", "--symbol", "RELIANCE", "--price", "100",
                             "--quantity", "4", "--stop", "80", "--json"])
        self.assertEqual(code, 0)
        import json
        out = json.loads(buf.getvalue())
        self.assertFalse(out["sent"])
        self.assertFalse(out["gates"]["live_execution_enabled"])
        with mock.patch.dict(os.environ, {}, clear=True):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli.main(["status"])
        self.assertEqual(code, 1)
        st = json.loads(buf.getvalue())
        self.assertFalse(st["order_capable"])
        self.assertFalse(st["token_present"])
        self.assertFalse(st["live_execution_enabled"])


if __name__ == "__main__":
    unittest.main()
