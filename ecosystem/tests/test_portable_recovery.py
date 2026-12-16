"""Explicit owner decisions for lost, purely computational PWM attempts."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import cli, portable, verification
from ecosystem.core import Error, decode, digest, encode, validate
from ecosystem.portable_store import Directory


class PortableRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Directory(self.root)
        self.job = portable.plan()["task"]["id"]
        self.start = portable.submit(self.store, self.job)

    def lose(self, prior, action=portable.step):
        with patch.object(portable, "_run", side_effect=OSError("disconnected")), self.assertRaises(OSError):
            action(self.store, self.job, prior["head"])
        lost = portable.status(Directory(self.root), self.job, contains=prior["head"])
        self.assertEqual(lost["state"], "claimed")
        self.assertIsNone(lost["receipt"])
        self.assertEqual(lost["cases"], prior["cases"])
        return lost["head"]

    def close_lost(self, previous, action=portable.step):
        head = self.lose(previous, action)
        return portable.reconcile(self.store, self.job, head, confirm_stopped=True)

    def test_only_unfinished_group_runs_after_a_separate_decision(self):
        result = self.start
        self.assertEqual(result["schema"], "pos.portable-status/1")
        with patch.object(verification, "verify_case", wraps=verification.verify_case) as verifier:
            for n in (1, 2):
                history = self.store.read(self.job)
                unknown = self.close_lost(result)
                self.assertTrue(unknown["recheck_available"])
                self.assertIsNone(unknown["worker_present"])
                self.assertTrue(unknown["result_unknown"])
                self.assertEqual(unknown["receipt"]["verification"], "unknown")
                self.assertEqual(unknown["receipt"]["artifacts"], [])
                self.assertEqual(unknown["receipts"][:-1], result["receipts"])
                self.assertEqual(unknown["progress"], result["progress"])
                self.assertEqual(verifier.call_count, n - 1)
                result = portable.recheck(Directory(self.root), self.job, unknown["head"])
                self.assertEqual(result["schema"], "pos.portable-status/2")
                self.assertEqual(result["attempts"], n * 2)
                self.assertEqual(result["progress"], dict(completed=n, total=2))
                self.assertEqual(result["state"], "paused" if n == 1 else "completed")
                self.assertNotEqual(result["worker"], unknown["worker"])
                self.assertEqual(self.store.read(self.job)[:len(history)], history)
            self.assertEqual([c.args[0]["duty_pct"] for c in verifier.call_args_list], [40, 80])
        self.assertEqual(result["lost_attempts"], [dict(attempt=1, group=1), dict(attempt=3, group=2)])
        self.assertEqual([r["verification"] for r in result["receipts"]],
                         ["unknown", "pending", "unknown", "passed"])
        for n, receipt in enumerate(result["receipts"], 1):
            validate("receipt", receipt)
            self.assertEqual(receipt["id"], f"{self.job}.{n}")
        for raw in self.store.read(self.job):
            self.assertEqual(portable.status(self.store, self.job, contains=digest(raw)), result)

    def test_lost_recheck_is_recordable_but_cannot_repeat_indefinitely(self):
        first = portable.recheck(self.store, self.job, self.close_lost(self.start)["head"])
        second = self.close_lost(first)
        final = self.close_lost(second, portable.recheck)
        self.assertEqual(len(self.store.read(self.job)), 9)
        self.assertFalse(final["recheck_available"])
        self.assertEqual(final["lost_attempts"][-1], dict(attempt=4, group=2))
        for action in (portable.step, portable.recheck):
            with self.assertRaises(Error):
                action(self.store, self.job, final["head"])
        cancelled = portable.cancel(self.store, self.job, final["head"])
        self.assertEqual(len(self.store.read(self.job)), 10)
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertEqual(cancelled["receipts"], final["receipts"])
        for action in (portable.step, portable.recheck, portable.cancel):
            with self.assertRaises(Error):
                action(self.store, self.job, cancelled["head"])

    def test_cli_requires_manual_confirmation_and_the_exact_version(self):
        def call(action, expected, *args, read=False):
            command = ["pos", *(["--read-only"] if read else []), "portable", "--store", str(self.root),
                       action, self.job, "--expect", expected, *args]
            with patch.object(sys, "argv", command), patch("ecosystem.cli._open_registry", side_effect=AssertionError):
                return cli.execute()

        head = self.lose(self.start)
        for wrong in (None, False, 1, "yes"):
            with self.assertRaises(Error):
                portable.reconcile(self.store, self.job, head, confirm_stopped=wrong)
        with self.assertRaises(Error):
            call("reconcile", head)
        with self.assertRaises(Error):
            call("reconcile", head, "--confirm-stopped", read=True)
        with self.assertRaises(Error):
            call("reconcile", self.start["head"], "--confirm-stopped")
        with self.assertRaises(Error):
            call("recheck", head)
        self.assertEqual(len(self.store.read(self.job)), 2)
        new = call("reconcile", head, "--confirm-stopped")["head"]
        for action, expected in (("step", new), ("recheck", head), ("cancel", head)):
            with self.assertRaises(Error):
                call(action, expected)
        with self.assertRaises(Error):
            call("recheck", new, read=True)
        self.assertEqual(len(self.store.read(self.job)), 3)
        self.assertEqual(call("recheck", new)["state"], "paused")

    def test_changed_reconciliation_or_claim_is_never_a_new_permit(self):
        unknown = self.close_lost(self.start)
        with patch.object(portable.time, "monotonic", side_effect=(0, 31)):
            end = portable.recheck(self.store, self.job, unknown["head"])
        self.assertEqual(end["state"], "failed")
        self.assertEqual(end["receipt"]["failure"], "budget")
        self.assertFalse(end["recheck_available"])
        rows = self.store.read(self.job)
        for index, field, value in ((2, "group", 2), (2, "stopped_confirmed_by_owner", 1),
                                    (2, "schema", "pos.portable-reconcile/2"), (2, "action", "result"),
                                    (2, "previous", self.start["head"]), (3, "action", "claim"),
                                    (3, "attempt", 1), (3, "worker", decode(rows[1])["worker"])):
            changed = dict(decode(rows[index]), **{field: value})
            with self.subTest(field=field), patch.object(self.store, "read",
                    return_value=rows[:index] + [encode(changed) + b"\n"]), self.assertRaises(Error):
                portable.status(self.store, self.job)
