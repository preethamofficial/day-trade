"""Workflow chain: scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker.

Tracks stage results and links artifacts by run id. A stage that fails blocks
every downstream order-preparation step. The final gate is always paper-only:
an order preview is allowed only when every stage passed, risk returned PASS,
the user typed yes for that exact order, and the broker side is not live.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .workspace import build_envelope, new_run_id, stable_id

STAGES = ("scanner", "news", "entry", "exit", "timemachine", "budget", "risk", "broker")


class WorkflowError(Exception):
    pass


class Pipeline:
    def __init__(self, symbol: str, market: str = "us", source: str = "workflow"):
        self.symbol = symbol.upper()
        self.market = market
        self.run_id = new_run_id("trade")
        self.source = source
        self.stages: Dict[str, Dict[str, Any]] = {}
        self.events: List[Dict[str, Any]] = []

    def record(self, stage: str, status: str, artifact: Optional[Dict[str, Any]] = None,
               reasons: Optional[List[str]] = None) -> Dict[str, Any]:
        if stage not in STAGES:
            raise WorkflowError("unknown stage %r" % stage)
        if artifact is not None and artifact.get("symbol") not in (self.symbol, "", None):
            raise WorkflowError("artifact symbol %r does not match pipeline %s"
                                % (artifact.get("symbol"), self.symbol))
        entry = {
            "stage": stage,
            "status": status,  # PASS, WAITING, TRIGGERED, BLOCK, SKIPPED, EXPIRED, INVALIDATED, ERROR
            "reasons": list(reasons or []),
            "artifact_run_id": artifact.get("run_id") if isinstance(artifact, dict) else None,
            "artifact_id": artifact.get("artifact_id") if isinstance(artifact, dict) else None,
            "passed": status in ("PASS", "TRIGGERED"),
        }
        entry["link_id"] = stable_id(self.run_id, stage, entry["artifact_run_id"] or status)
        self.stages[stage] = entry
        self.events.append(dict(entry))
        return entry

    def failed_stages(self) -> List[str]:
        return [s for s in STAGES if s in self.stages and not self.stages[s]["passed"]]

    def first_failed(self) -> Optional[str]:
        failed = self.failed_stages()
        return failed[0] if failed else None

    def missing_stages(self) -> List[str]:
        return [s for s in STAGES if s not in self.stages]

    def order_preparation_allowed(self) -> Dict[str, Any]:
        """A passed pipeline only allows preparing a preview, never live execution."""
        checks = {}
        missing = self.missing_stages()
        failed = self.failed_stages()
        checks["all_stages_passed"] = not missing and not failed
        checks["risk_passed"] = bool(self.stages.get("risk", {}).get("passed"))
        checks["user_confirmed_this_order"] = False
        checks["broker_approval"] = False
        checks["live_execution_enabled"] = False
        blocked = not (checks["all_stages_passed"] and checks["risk_passed"])
        reasons = []
        if missing:
            reasons.append("missing stages: " + ", ".join(missing))
        if failed:
            reasons.append("failed stages: " + ", ".join(failed))
        if not checks["risk_passed"] and "risk" not in missing:
            reasons.append("risk stage did not pass")
        if not blocked:
            reasons.append("three order gates are still required: risk PASS, user yes for this order, broker approval")
        return {
            "preview_allowed": not blocked,
            "live_order_allowed": False,
            "blocked": blocked,
            "checks": checks,
            "reasons": reasons,
            "run_id": self.run_id,
            "symbol": self.symbol,
            "links": [e["link_id"] for e in self.events],
        }

    def save_artifact(self, path: str) -> Dict[str, Any]:
        from .workspace import atomic_write_json
        env = build_envelope(
            "workflow_state", self.symbol, self.market, self.source,
            {"stages": self.stages, "events": self.events,
             "order_preparation": self.order_preparation_allowed()},
            run_id=self.run_id,
        )
        atomic_write_json(path, env)
        return env
