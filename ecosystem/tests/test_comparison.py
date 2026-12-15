"""Use the pinned engine. No network and no private fixtures in CI."""
import copy
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import handoff, node, oeal
from ecosystem.core import Error, Registry, encode
from ecosystem.reuse import reuse
from ecosystem.study import study
from ecosystem.tests.test_registry import Local
from ecosystem.tests.test_study import fixture
from integrations.oeal_compare import assess, compare, review


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires pinned OEAL model")
class Placement(Local):
    def setUp(self):
        super().setUp()
        archive = self.home / "frames"
        fixture(archive)
        self.model = Path(os.environ["OEAL_ROOT"])
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", archive],
                       env={**os.environ, "POS_HOME": str(self.home)}, capture_output=True, check=True)
        self.reg = Registry(self.home)
        self.addCleanup(self.reg.db.close)
        args = SimpleNamespace(source=archive, sample="test", project=archive.name, oeal=self.model,
                               key="base", timeout=20)
        self.args = args
        self.asset = study(self.reg, args)["asset"]
        self.basis = reuse(self.reg, ref=self.asset)

    def test_local_second_question_and_reopen(self):
        with patch.object(oeal, "run", wraps=oeal.run) as engine:
            result = compare(self.reg, self.basis, self.model, "same", 20)
            self.assertEqual(result, compare(self.reg, self.basis, self.model, "same", 20))
            engine.assert_called_once()
            self.assertTrue(engine.call_args.kwargs["placement"])
        self.assertEqual(result["dependency"], self.asset)
        self.assertEqual(len(self.reg.trace(result["asset"])), 3)
        self.assertEqual(self.reg.get("asset", result["asset"])["verification"], "candidate")
        self.assertEqual(self.reg.get("receipt", result["receipt"])["scope"], "simulation")
        report = result["check"]
        for case, base in zip(report["cases"], self.basis["cases"], strict=True):
            self.assertTrue(case["resolved_front_lt_average_lt_back"])
            self.assertEqual(case["front_id_a"], base["final_id_a"])
            self.assertEqual([r["average"]["points"] for r in case["resolutions"]], [1001, 2001])
        reader = subprocess.run(
            [sys.executable, "integrations/oeal_compare.py", "review", result["asset"]],
            env={**os.environ, "POS_HOME": str(self.home)}, capture_output=True, check=True)
        self.assertEqual(json.loads(reader.stdout)["data"], report)

    def test_owner_can_pause_queue_during_both_foreground_models(self):
        run = oeal.run
        owner = Registry(self.home, timeout=0)
        self.addCleanup(owner.db.close)
        keys = iter(["stop-study", "stop-compare"])

        def interrupt(*args, **kwargs):
            self.assertFalse(self.reg.db.in_transaction)
            self.assertTrue(node.control(owner, "pause", next(keys))["policy"]["paused"])
            return run(*args, **kwargs)

        with patch.object(oeal, "run", side_effect=interrupt) as engine:
            self.args.key = "second"
            self.assertEqual(study(self.reg, self.args)["asset"], self.asset)
            node.control(owner, "resume", "release-study")
            result = compare(self.reg, self.basis, self.model, "compare", 20)
            self.assertEqual(review(self.reg, result["asset"]), result["check"])
            self.assertEqual(engine.call_count, 2)
        self.assertTrue(node.policy(self.reg)["paused"])

    def test_source_removed_before_or_during_experiment(self):
        overlay = self.home / "private.json"
        saved = overlay.read_bytes()
        run = oeal.run

        def revoke(*args, **kwargs):
            outcome = run(*args, **kwargs)
            overlay.write_bytes(b"[]")
            return outcome

        self.args.key = "unused-study"
        for operation in (lambda: study(self.reg, self.args),
                          lambda: compare(self.reg, self.basis, self.model, "unused-compare", 20)):
            before = self.reg.status()
            overlay.write_bytes(b"[]")
            with patch.object(oeal, "run", side_effect=AssertionError("unexpected run")):
                with self.assertRaisesRegex(Error, "project unavailable"):
                    operation()
            overlay.write_bytes(saved)
            with patch.object(oeal, "run", side_effect=revoke):
                with self.assertRaisesRegex(Error, "project unavailable"):
                    operation()
            self.assertEqual(before, self.reg.status())
            self.assertIsNone(self.reg.db.execute(
                "SELECT 1 FROM requests WHERE key LIKE 'unused-%'").fetchone())

    def test_exact_baseline_binding_preserves_existing_idempotency_keys(self):
        old = compare(self.reg, self.basis, self.model, "prior", 20)
        self.args.key = "repeated-study"
        second = study(self.reg, self.args)
        basis = reuse(self.reg, ref=self.asset, receipt_id=second["receipt"])
        self.assertNotEqual(basis["receipt"], self.basis["receipt"])
        with patch.object(oeal, "run", side_effect=AssertionError("unexpected simulation")):
            with self.assertRaisesRegex(Error, "different original execution"):
                compare(self.reg, basis, self.model, "prior", 20)
            self.assertEqual(compare(self.reg, self.basis, self.model, "prior", 20), old)
        new = compare(self.reg, basis, self.model, "next", 20)
        self.assertEqual(old["dependency"], new["dependency"])
        self.assertNotEqual(old["asset"], new["asset"])
        for result, source in ((old, self.basis), (new, basis)):
            self.assertEqual(review(self.reg, result["asset"])["original_receipt"], source["receipt"])

    def test_snapshot_is_not_a_promoted_study(self):
        doc = handoff.prepare(self.reg, self.asset)
        raw = encode(dict(schema="pos.cli/1", ok=True, data=doc))
        path = f"{handoff.FOLDER}/{self.asset.split('@')[1]}.json"
        recovered = handoff.read_record(raw, "a" * 40, self.asset, path)
        dest = self.home / "new"
        dest.mkdir()
        isolated = Registry(dest)
        self.addCleanup(isolated.db.close)
        result = compare(isolated, recovered, self.model, "snapshot", 20)
        self.assertEqual(review(isolated, result["asset"]), result["check"])
        self.assertEqual([d["verification"] for d in isolated.trace(result["asset"])],
                         ["candidate", "candidate"])
        with self.assertRaises(Error):
            reuse(isolated, query="PWM")
        with self.assertRaises(Error):
            handoff.prepare(isolated, result["asset"])
        with self.assertRaises(Error):
            compare(isolated, {**recovered, "commit": "f" * 40}, self.model, "snapshot", 20)

    def test_detect_altered_inputs_and_results(self):
        result = compare(self.reg, self.basis, self.model, "test", 20)
        output = self.reg.payload(result["asset"])["output"]
        for path, value in (
            (("model", "stator_resistance_ohm"), 0.31),
            (("cases", 0, "mode"), "back"), (("cases", 1, "frame"), "other"),
            (("cases", 2, "step_s"), 1e-5), (("cases", 3, "trace", 5, 0), 1.0),
            (("cases", 4, "trace", 1, 1), 0.1), (("cases", 5, "trace", 25, 2), 0.1),
            (("cases", 6, "trace", 50, 1), float("inf")), (("cases", 7, "trace"), []),
        ):
            with self.subTest(path=path), self.assertRaises(Error):
                bad = copy.deepcopy(output)
                current = bad
                for part in path[:-1]:
                    current = current[part]
                current[path[-1]] = value
                assess(self.basis, bad)
        damaged = copy.deepcopy(self.basis)
        damaged["cases"][0]["final_id_a"] += 0.01
        with self.assertRaises(Error):
            assess(damaged, output)
