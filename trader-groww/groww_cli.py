#!/usr/bin/env python3
"""CLI for the Groww read-only connector and Stage 2 order preview."""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from trader_core import groww  # noqa: E402


def main(argv=None):
    p = argparse.ArgumentParser(prog="trader-groww", description="Groww read-only connector and order preview")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="show connection status (mode, token presence)")
    for name in ("profile", "holdings", "positions", "margins"):
        sub.add_parser(name, help="read %s from Groww (read-only)" % name)
    o = sub.add_parser("orders", help="list today's orders (read-only)")
    o.add_argument("--segment", default="CASH", choices=["CASH", "FNO"])
    o.add_argument("--page", type=int, default=0)
    o.add_argument("--page-size", type=int, default=100)
    st = sub.add_parser("order-status", help="read one order's status (read-only)")
    st.add_argument("--order-id", required=True)
    st.add_argument("--segment", default="CASH", choices=["CASH", "FNO"])
    q = sub.add_parser("quote", help="read a live quote (read-only)")
    q.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"])
    q.add_argument("--segment", default="CASH", choices=["CASH", "FNO"])
    q.add_argument("--symbol", required=True)
    pr = sub.add_parser("preview", help="Stage 2 order preview; never sends")
    pr.add_argument("--symbol", required=True)
    pr.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"])
    pr.add_argument("--segment", default="CASH", choices=["CASH", "FNO"])
    pr.add_argument("--product", default="MIS", choices=list(groww.PRODUCTS))
    pr.add_argument("--order-type", default="LIMIT", choices=list(groww.ORDER_TYPES))
    pr.add_argument("--transaction-type", default="BUY", choices=list(groww.TRANSACTION_TYPES))
    pr.add_argument("--quantity", type=int, default=1)
    pr.add_argument("--price", type=float)
    pr.add_argument("--trigger-price", type=float)
    pr.add_argument("--validity", default="DAY", choices=list(groww.VALIDITIES))
    pr.add_argument("--reference-id")
    pr.add_argument("--stop", type=float, dest="planned_stop")
    pr.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        if a.cmd == "status":
            token_present = bool((os.environ.get(groww.TOKEN_ENV) or "").strip())
            info = {"mode": "READ_ONLY", "order_capable": False, "token_present": token_present,
                    "live_execution_enabled": False, "docs_url": groww.DOCS_URL,
                    "docs_checked": groww.DOCS_CHECKED,
                    "note": "Set GROWW_ACCESS_TOKEN locally to connect. It expires daily at 06:00 IST."}
            print(json.dumps(info, indent=2))
            return 0 if token_present else 1
        if a.cmd == "preview":
            res = groww.build_order_preview(
                a.symbol, a.exchange, a.segment, a.product, a.order_type,
                a.transaction_type, a.quantity, a.price, a.trigger_price,
                a.validity, a.reference_id, planned_stop=a.planned_stop)
            if a.json:
                print(json.dumps(res, indent=2))
            else:
                print(groww.preview_summary(res))
            return 0 if res["valid"] else 1
        client = groww.GrowwReadOnlyClient()
        if a.cmd == "profile":
            out = client.profile()
        elif a.cmd == "holdings":
            out = client.holdings()
        elif a.cmd == "positions":
            out = client.positions()
        elif a.cmd == "margins":
            out = client.margins()
        elif a.cmd == "orders":
            out = client.orders(a.segment, a.page, a.page_size)
        elif a.cmd == "order-status":
            out = client.order_status(a.order_id, a.segment)
        else:
            out = client.quote(a.exchange, a.segment, a.symbol.upper())
        clean = groww.utc_now().isoformat()
        print(json.dumps({"mode": "READ_ONLY", "fetched_at": clean,
                          "last_success": client.last_success,
                          "warning": "Read-only data. No order was placed, changed or cancelled.",
                          "data": out}, indent=2))
        return 0
    except groww.GrowwError as exc:
        print("error [%s]: %s" % (exc.code, str(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
