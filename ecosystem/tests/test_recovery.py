"""Single-node, real simulation and process-level recovery tests."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import jobs, verification
from ecosystem.core import Error, Registry
from ecosystem.study import study
from ecosystem.tests.test_registry import Local
from ecosystem.tests.test_study import fixture


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires the pinned OEAL model")
class Recovery(Local):
    def setUp(self):
        super().setUp()
        local = self.home / "frames"
        fixture(local)
        self.env = {**os.environ, "POS_HOME": str(self.home)}
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", local],
                       env=self.env, capture_output=True, check=True)
        self.reg = Registry(self.home)
        self.addCleanup(self.reg.db.close)
        self.operator = Registry(self.home)
        self.addCleanup(self.operator.db.close)
        model = Path(os.environ["OEAL_ROOT"])
        args = SimpleNamespace(project="frames", source=local, sample="test", timeout=20,
                               oeal=model, key="model")
        self.ref = study(self.reg, args)["asset"]
        self.job = jobs.submit(self.reg, self.ref, "task-A", 7, 10)["id"]

    def test_slice_resume_runs_only_remaining_case(self):
        first = self.cli("worker", "--max-steps", "1")
        self.assertEqual(first["state"], "paused")
        self.assertIsNone(first["receipt"])
        self.assertEqual(first["progress"]["completed"], 1)
        self.assertEqual(self.cli("worker")["state"], "idle")
        self.cli("control", "resume", self.job, "--key", "resume")
        with patch.object(verification, "verify_case", wraps=verification.verify_case) as call:
            result = jobs.work(self.reg)
            call.assert_called_once()
            self.assertEqual(call.call_args.args[0]["at_s"], 7)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["attempt"], 2)
        self.assertEqual(result["progress"]["completed"], 2)
        history = self.cli("--read-only", "attempts", self.job)
        self.assertEqual([a["state"] for a in history], ["paused", "completed"])
        self.assertEqual([a["reused"] for a in history], [0, 1])
        self.assertEqual(self.cli("attempts", self.job, "--offset", "1", "--limit", "1"), history[1:])
        self.assertEqual(self.reg.get("receipt", result["receipt"])["attempt"], 2)

    def test_live_pause_and_cancel_are_acknowledged_by_worker(self):
        original = verification.verify_case

        def interrupt(*args):
            requested = jobs.control(self.operator, self.job, "pause", "pause")
            self.assertEqual(requested["state"], "pause_requested")
            with self.assertRaises(Error):
                jobs.control(self.operator, self.job, "resume", "early")
            return original(*args)

        with patch.object(verification, "verify_case", side_effect=interrupt):
            self.assertEqual(jobs.work(self.reg)["state"], "paused")
        jobs.control(self.operator, self.job, "resume", "resume")

        def cancel(*args):
            requested = jobs.control(self.operator, self.job, "cancel", "stop")
            self.assertEqual(requested["state"], "cancel_requested")
            return original(*args)

        with patch.object(verification, "verify_case", side_effect=cancel):
            result = jobs.work(self.reg)
        self.assertEqual(result["state"], "cancelled")
        self.assertIsNone(result["receipt"])
        self.assertEqual(jobs.work(self.reg)["state"], "idle")

    def test_expiry_does_not_blindly_requeue(self):
        claimed = jobs.claim(self.reg)
        expires = claimed["lease"]["expires_ms"]
        self.assertEqual(jobs.recover(self.operator, "too-soon")["unknown"], [])
        with patch.object(jobs, "now_ms", return_value=expires):
            self.assertTrue(jobs.get(self.reg, self.job)["lease"]["expired"])
            with self.assertRaises(Error), self.reg.db:
                jobs.finish(self.reg, claimed, "completed", None)
            self.assertEqual(jobs.work(self.reg)["state"], "idle")
            lost = jobs.recover(self.operator, "recover")
            self.assertEqual(lost["unknown"], [self.job])
        self.assertEqual(self.cli("recover", "--key", "recover"), lost)
        self.cli("--read-only", "recover", "--key", "test", code=4)
        self.assertEqual(self.cli("worker")["state"], "idle")
        self.cli("control", "retry", self.job, "--key", "retry", code=4)
        self.cli("control", "recheck", self.job, "--key", "review")
        final = self.cli("worker")
        self.assertEqual(final["state"], "completed")
        self.assertEqual(self.reg.get("receipt", self.job + ".1")["verification"], "unknown")
        with self.assertRaises(Error), self.reg.db:
            jobs.finish(self.reg, claimed, "completed", None)

    def test_process_loss_before_receipt(self):
        # Complete the numerical work in a separate process and terminate it
        # before publication. A new worker must neither claim nor certify it.
        code = """import os
from ecosystem import jobs
from ecosystem.core import Registry, directory
reg = Registry(directory())
def lost(*a, **kw):
    os._exit(17)
jobs.finish = lost
jobs.work(reg)
"""
        run = subprocess.run([sys.executable, "-c", code], env=self.env, capture_output=True,
                             timeout=30)
        self.assertEqual(run.returncode, 17, run.stderr)
        row = self.cli("--read-only", "task", self.job)
        self.assertEqual(row["state"], "running")
        self.assertIsNone(row["receipt"])
        self.assertEqual(row["progress"]["completed"], 2)
        self.assertEqual(self.cli("worker")["state"], "idle")
        self.cli("control", "reconcile", self.job, "--key", "lost")
        self.cli("control", "recheck", self.job, "--key", "review")
        with patch.object(verification, "verify_case", wraps=verification.verify_case) as call:
            self.assertEqual(jobs.work(self.reg)["state"], "completed")
            self.assertEqual(call.call_count, 2)

    def test_competing_workers_and_idempotent_submit(self):
        processes = [subprocess.Popen([sys.executable, "pos", "worker"], env=self.env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for _ in range(3)]
        outcomes = []
        for worker in processes:
            out, err = worker.communicate(timeout=30)
            self.assertEqual(worker.returncode, 0, err)
            outcomes.append(json.loads(out)["data"]["state"])
        self.assertCountEqual(outcomes, ["completed", "idle", "idle"])
        self.assertEqual(jobs.submit(self.reg, self.ref, "task-A", 7, 10)["id"], self.job)
        self.assertEqual(jobs.get(self.reg, self.job)["attempt"], 1)
        self.assertEqual(len(self.cli("attempts", self.job)), 1)

    def test_invalid_checkpoint_fails_without_blocking_next_job(self):
        self.assertEqual(jobs.work(self.reg, 1)["state"], "paused")
        jobs.control(self.operator, self.job, "resume", "next")
        other = jobs.submit(self.operator, self.ref, "task-B", 2, 10)["id"]
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=? WHERE kind='work.step'", (b"{}",))
        result = jobs.work(self.reg)
        self.assertEqual(result["state"], "failed")
        failure = self.reg.get("receipt", result["receipt"])
        self.assertEqual(failure["failure"], "invalid recovery checkpoint")
        self.assertEqual(failure["artifacts"], [])
        self.assertEqual(jobs.work(self.reg)["id"], other)

    def test_source_no_longer_available(self):
        self.reg.projects["frames"]["level"] = "L1"
        result = jobs.work(self.reg)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["progress"]["completed"], 0)
        self.assertIn("source", self.reg.get("receipt", result["receipt"])["failure"])

    def test_pending_attempt_cannot_self_certify(self):
        row = jobs.claim(self.reg)
        with self.assertRaises(Error), self.reg.db:
            jobs.finish(self.reg, row, "completed", None)
        self.assertEqual(jobs.get(self.reg, self.job)["state"], "running")
        # Even if its specification was edited while running, the lease is
        # bound to the previously claimed input.
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET checkpoint='different'")
        with self.assertRaises(Error), self.reg.db:
            jobs.finish(self.reg, row, "failed", "late")
