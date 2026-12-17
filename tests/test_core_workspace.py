import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from trader_core import SCHEMA_VERSION
from trader_core.config import ConfigError, effective_paper, load_config, save_config, validate_config
from trader_core.workspace import (
    ArtifactError, atomic_write_json, build_envelope, init_workspace, new_run_id,
    read_artifact, redact_secrets, safe_path, stable_id, validate_envelope,
)


class Workspace(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.now = datetime(2026, 10, 19, 15, 0, tzinfo=timezone.utc)

    def _doc(self, **kw):
        return build_envelope("scan", "RELIANCE.NS", "india", "fixture",
                              {"hits": ["RELIANCE.NS"]}, data_as_of="2026-10-19",
                              generated_at=self.now, **kw)

    def test_envelope_fields_and_roundtrip(self):
        doc = self._doc()
        for key in ("schema_version", "artifact_type", "run_id", "symbol", "market",
                    "generated_at", "timezone", "data_source", "provenance", "payload"):
            self.assertIn(key, doc)
        self.assertEqual(doc["schema_version"], SCHEMA_VERSION)
        path = os.path.join(self.dir, "scan.json")
        atomic_write_json(path, doc)
        got = read_artifact(path, expected_type="scan", max_age_seconds=60, now=self.now)
        self.assertEqual(got["symbol"], "RELIANCE.NS")
        self.assertEqual(got["links"], {})
        self.assertFalse(os.path.exists(path + ".tmp"))

    def test_missing_stale_invalid_and_incompatible(self):
        path = os.path.join(self.dir, "a.json")
        with self.assertRaises(ArtifactError) as cm:
            read_artifact(path)
        self.assertEqual(cm.exception.code, "DATA_UNAVAILABLE")
        atomic_write_json(path, self._doc())
        with self.assertRaises(ArtifactError) as cm:
            read_artifact(path, max_age_seconds=60, now=self.now + timedelta(minutes=5))
        self.assertEqual(cm.exception.code, "DATA_STALE")
        with self.assertRaises(ArtifactError) as cm:
            read_artifact(path, expected_type="plan", now=self.now)
        self.assertEqual(cm.exception.code, "ARTIFACT_INCOMPATIBLE")
        with self.assertRaises(ArtifactError) as cm:
            read_artifact(path, allowed_symbol="TSLA", now=self.now)
        self.assertEqual(cm.exception.code, "ARTIFACT_INCOMPATIBLE")
        bad = self._doc()
        bad["schema_version"] = "9.9"
        with self.assertRaises(ArtifactError) as cm:
            validate_envelope(bad)
        self.assertEqual(cm.exception.code, "ARTIFACT_INCOMPATIBLE")
        with open(path, "w") as fh:
            fh.write("{broken")
        with self.assertRaises(ArtifactError) as cm:
            read_artifact(path)
        self.assertEqual(cm.exception.code, "ARTIFACT_INVALID")
        for field in ("run_id", "payload", "timezone"):
            d = self._doc()
            del d[field]
            with self.assertRaises(ArtifactError):
                validate_envelope(d)

    def test_workspace_dirs_and_path_traversal(self):
        root = os.path.join(self.dir, "trader")
        made = init_workspace(root)
        for name in ("state", "scans", "news", "plans", "backtests", "alerts", "orders", "logs", "reports"):
            self.assertTrue(os.path.isdir(made[name]))
        self.assertTrue(safe_path(root, "plans/plan.json").startswith(os.path.abspath(root)))
        for bad in ("../escape.json", "/abs.json", ""):
            with self.assertRaises(ArtifactError):
                safe_path(root, bad)

    def test_ids_and_redaction(self):
        self.assertNotEqual(new_run_id("x"), new_run_id("x"))
        self.assertEqual(stable_id("a", 1), stable_id("a", 1))
        self.assertNotEqual(stable_id("a", 1), stable_id("a", 2))
        doc = {"access_token": "ABC123", "nested": {"api_key": "secret-key-value", "ok": 1},
               "header": "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
               "text": "GROWW_ACCESS_TOKEN=supersecretvalue"}
        red = redact_secrets(doc)
        blob = json.dumps(red)
        for secret in ("ABC123", "secret-key-value", "eyJhbGciOiJIUzI1NiJ9", "supersecretvalue"):
            self.assertNotIn(secret, blob)
        self.assertEqual(red["nested"]["ok"], 1)


class Config(unittest.TestCase):
    def test_defaults_are_paper_and_valid(self):
        cfg, warnings = load_config(None)
        self.assertIs(cfg["paper"], True)
        self.assertIs(cfg["require_stop"], True)
        self.assertEqual(cfg["market"], "us")
        self.assertEqual(cfg["currency"], "USD")
        self.assertEqual(warnings, [])

    def test_missing_or_ambiguous_paper_resolves_to_paper(self):
        self.assertTrue(effective_paper({}))
        self.assertTrue(effective_paper({"paper": "false"}))
        self.assertTrue(effective_paper(None))
        self.assertFalse(effective_paper({"paper": False}))
        cfg, warn = validate_config({"paper": "no", "budget": 100})
        self.assertIs(cfg["paper"], True)
        self.assertTrue(any("ambiguous" in w for w in warn))
        cfg, warn = validate_config({"paper": False})
        self.assertIs(cfg["paper"], False)
        self.assertTrue(any("still blocks live" in w for w in warn))

    def test_validation_rejects_bad_values(self):
        for bad in ({"budget": -1}, {"cash_buffer_pct": 120}, {"max_trades_per_day": -2},
                    {"flat_by": "25:99"}, {"paper": True, "blocked": "TSLA"},
                    {"market": "mars"}, {"market": "india", "currency": "USD"},
                    {"require_stop": "yes"}):
            with self.assertRaises(ConfigError):
                validate_config(bad)

    def test_india_example_and_migration(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "trader-budget", "config.india.example.json")
        cfg, warnings = load_config(path)
        self.assertEqual(cfg["market"], "india")
        self.assertEqual(cfg["currency"], "INR")
        self.assertIs(cfg["paper"], True)
        self.assertEqual(cfg["schema_version"], "1.0")
        self.assertEqual(cfg["flat_by"], "15:15")

    def test_save_and_reload(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "trader", "config.json")
        clean = save_config(path, {"market": "us", "budget": 5000})
        self.assertTrue(os.path.exists(path))
        again, _ = load_config(path)
        self.assertEqual(again["budget"], 5000)


if __name__ == "__main__":
    unittest.main()
