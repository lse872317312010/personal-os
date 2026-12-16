"""A separate fixed node may be authorized for just one reviewed group."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import cli, portable, verification
from ecosystem.core import Error, decode, digest, encode
from ecosystem.portable_store import Directory


class FixedNode(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Directory(self.root)
        self.plan = self.invoke("plan", read=True)
        self.job = self.plan["task"]["id"]
        self.sha = self.pin(self.plan)

    @staticmethod
    def pin(value):
        return digest(encode(dict(schema="pos.cli/1", ok=True, data=value)) + b"\n")

    def invoke(self, *args, read=False):
        argv = ["pos", *(["--read-only"] if read else []), "portable", "--store", str(self.root), *args]
        with patch.object(sys, "argv", argv), patch("ecosystem.cli._open_registry", side_effect=AssertionError):
            return cli.execute()

    def test_different_plan_rejected_before_access_to_the_task_directory(self):
        task = self.plan["task"]
        with patch("ecosystem.portable_store.Directory", side_effect=AssertionError):
            for change in (dict(budget=dict(paid=1, seconds=30)), dict(version="future"),
                           dict(input_receipt="sim-" + 64 * "f"), dict(permissions="other")):
                other = dict(self.plan, task=dict(task, **change))
                with self.assertRaises(Error) as exc:
                    self.invoke("submit", self.job, "--expect-plan", self.pin(other))
                self.assertEqual(exc.exception.code, 4)
            for bad in ("", self.sha[:10], "A" * 64, self.pin(portable.plan()), self.pin(task),
                        self.pin(dict(self.plan, persisted=True))):
                with self.assertRaises(Error):
                    self.invoke("submit", self.job, "--expect-plan", bad)
            with self.assertRaises(Error):
                self.invoke("submit", self.job, "--expect-plan", self.sha, read=True)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_matching_plan_neither_claims_nor_changes_an_existing_job(self):
        with patch.object(verification, "verify_case", side_effect=AssertionError):
            started = self.invoke("submit", self.job, "--expect-plan", self.sha)
            self.assertEqual(started["task"], self.plan["task"])
            self.assertEqual(started["state"], "queued")
            self.assertEqual(started["attempts"], 0)
            with self.assertRaises(Error):
                self.invoke("submit", self.job, "--expect-plan", self.sha)
            self.assertEqual(self.invoke("status", self.job, read=True), started)

    def test_latest_head_does_not_authorize_the_other_group(self):
        queued = self.invoke("submit", self.job, "--expect-plan", self.sha)
        with patch.object(verification, "verify_case", wraps=verification.verify_case) as compute:
            for group, other in ((1, 2), (2, 1)):
                head = self.invoke("status", self.job, "--contains", queued["head"], read=True)["head"]
                before = self.store.read(self.job)
                for choice in (str(other), "0", "3", "none"):
                    with self.assertRaises(Error):
                        self.invoke("step", self.job, "--expect", head, "--group", choice)
                with self.assertRaises(Error):
                    self.invoke("step", self.job, "--group", str(group))
                self.assertEqual(before, self.store.read(self.job))
                self.assertEqual(compute.call_count, group - 1)
                self.invoke("step", self.job, "--expect", head, "--group", str(group))
        self.assertEqual([c.args[0]["duty_pct"] for c in compute.call_args_list], [40, 80])

    def test_recheck_group_is_not_the_next_attempt_number(self):
        queued = portable.submit(self.store, self.job)
        first = portable.step(self.store, self.job, queued["head"])
        with patch.object(portable, "_run", side_effect=OSError), self.assertRaises(OSError):
            portable.step(self.store, self.job, first["head"])
        lost = portable.status(self.store, self.job)
        current = portable.reconcile(self.store, self.job, lost["head"], confirm_stopped=True)
        before = self.store.read(self.job)
        for bad in (1, 3, True, 2.0):
            with self.assertRaises(Error):
                portable.recheck(self.store, self.job, current["head"], group=bad)
        self.assertEqual(before, self.store.read(self.job))
        done = self.invoke("recheck", self.job, "--group", "2", "--expect", current["head"])
        self.assertEqual(done["attempts"], 3)
        self.assertEqual(done["state"], "completed")

    @unittest.skipUnless(sys.platform == "linux", "Linux pipe capacity test")
    def test_full_pipe_leaves_one_submission_and_exits_with_a_transport_error(self):
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        os.set_blocking(write, False)
        with self.assertRaises(BlockingIOError):
            while os.write(write, b"x" * 4096):
                pass
        os.set_blocking(write, True)
        flags = [sys.executable, "-B", "-S", "pos", "--timeout", "1", "portable", "--store", self.root]
        process = subprocess.run([*flags, "submit", self.job, "--expect-plan", self.sha],
                                 timeout=8, stdout=write, stderr=subprocess.PIPE, input=b"")
        self.assertEqual(process.returncode, 5)
        self.assertFalse(process.stderr)
        self.assertTrue(os.get_blocking(write))
        record, = self.store.read(self.job)
        self.assertEqual(decode(record)["task"], self.plan["task"])
        self.assertEqual(portable.status(self.store, self.job)["state"], "queued")
