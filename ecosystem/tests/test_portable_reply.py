"""A saved reply can establish historical progress, never present ownership."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import portable, portable_reply, verification
from ecosystem.core import Error, decode, digest, encode
from ecosystem.tests.test_portable_interruptions import JOB, Store


def reply(status):
    return encode(dict(schema="pos.cli/1", ok=True, data=status)) + b"\n"


class SavedReply(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.ticket = portable.submit(self.store, JOB)
        self.original = digest(reply(self.ticket))

    def read(self, info, **kwargs):
        raw = reply(info)
        return portable_reply.read(io.BytesIO(raw), digest(raw), **kwargs)

    def compare(self, info):
        original = self.store.slots.copy()
        with patch.object(verification, "verify_case", side_effect=AssertionError), \
                patch.object(self.store, "read", side_effect=AssertionError):
            for row in original:
                data = self.read(info, expected=self.original, contains=digest(row))
                self.assertEqual(data["compared_head"], digest(row))
                self.assertIs(data["submission_compared"], True)
                self.assertEqual(data["submission_sha256"], self.original)
                observed = data["observed"]
                for field in ("id", "head", "state", "attempts", "cases", "progress", "result_unknown"):
                    self.assertEqual(observed[field], info[field])
                self.assertEqual(observed["lost_attempts"], info.get("lost_attempts", []))
                for entry, receipt in zip(observed["receipts"], info["receipts"], strict=True):
                    self.assertEqual(entry, {k: receipt[k] for k in ("attempt", "execution", "verification", "failure")})
                self.assertEqual(data["scope"], "historical-only")
                for field in ("first_record_checked", "origin_authenticated", "recomputed", "permits_execution"):
                    self.assertIs(data[field], False)
                self.assertIsNone(data["current_state"])
                self.assertIsNone(data["worker_present"])
                for field in ("worker", "recheck_available", "task", "receipt"):
                    self.assertNotIn(field, observed)
        self.assertEqual(self.store.slots, original)

    def lose(self, previous, action):
        with patch.object(portable, "_run", side_effect=OSError), self.assertRaises(OSError):
            action(self.store, JOB, previous["head"])
        lost = portable.status(self.store, JOB)
        self.compare(lost)
        unknown = portable.reconcile(self.store, JOB, lost["head"], confirm_stopped=True)
        self.compare(unknown)
        return unknown

    def test_every_stage_of_a_history_with_lost_and_repeated_checks(self):
        self.compare(self.ticket)
        first = self.lose(self.ticket, portable.step)
        paused = portable.recheck(self.store, JOB, first["head"])
        self.compare(paused)
        second = self.lose(paused, portable.step)
        closed = self.lose(second, portable.recheck)
        cancelled = portable.cancel(self.store, JOB, closed["head"])
        self.assertEqual(len(self.store.slots), 10)
        self.compare(cancelled)

    def test_failure_is_distinct_from_a_lost_receipt(self):
        for fault, reason in (
            (patch.object(portable, "_run", side_effect=Error("mismatch", 4)), "verification"),
            (patch.object(portable.time, "monotonic", side_effect=(0, 31)), "budget"),
        ):
            self.store = Store()
            start = portable.submit(self.store, JOB)
            self.original = digest(reply(start))
            with fault:
                failed = portable.step(self.store, JOB, start["head"])
            self.assertEqual(failed["receipt"]["failure"], reason)
            self.compare(failed)

    def test_earlier_checkpoint_and_different_submissions(self):
        paused = portable.step(self.store, JOB, self.ticket["head"])
        done = portable.step(self.store, JOB, paused["head"])
        self.compare(done)
        earlier = self.read(paused)
        self.assertIsNone(earlier["current_state"])
        self.assertFalse(earlier["submission_compared"])
        self.assertIsNone(earlier["compared_head"])
        self.assertEqual(earlier["observed"]["state"], "paused")
        other = portable.submit(Store(), JOB)
        # Same job ID and task body, independent submission instance.
        for pair in ((done, dict(expected=digest(reply(other)))), (other, dict(expected=self.original)),
                     (done, dict(contains=other["head"])), (paused, dict(contains=done["head"])),
                     (done, dict(expected=self.ticket["head"])), (done, dict(contains=self.original))):
            with self.assertRaises(Error):
                self.read(pair[0], **pair[1])

    def test_matching_submission_does_not_prove_a_later_branch(self):
        # Deliberately conflicting in-memory histories. Never fork a real task directory.
        fork = Store()
        fork.slots = self.store.slots.copy()
        a = portable.step(self.store, JOB, self.ticket["head"])
        b = portable.step(fork, JOB, self.ticket["head"])
        self.assertNotEqual(a["head"], b["head"])
        done = portable.step(self.store, JOB, a["head"])
        view = self.read(done, expected=self.original, contains=a["head"])
        self.assertEqual(view["observed"]["state"], "completed")
        self.assertTrue(self.read(b, expected=self.original)["submission_compared"])
        with self.assertRaises(Error):
            self.read(done, expected=self.original, contains=b["head"])
        with self.assertRaises(Error):
            self.read(view)

    def test_saved_reply_must_be_canonical_and_the_entire_suffix_must_match(self):
        current = self.lose(self.ticket, portable.step)
        info = portable.recheck(self.store, JOB, current["head"])
        raw = reply(info)
        for keys, change in (
            (("worker",), "0" * 32), (("revision",), 1), (("schema",), portable.STATUS),
            (("task", "goal"), "extra"), (("lost_attempts", 0, "group"), 2),
            (("receipt", "verification"), "passed"), (("receipts", 0, "node"), "f" * 32),
            (("receipts", 0, "failure"), "budget"), (("receipts", 1, "execution"), "unknown"),
            (("cases", 0, "points"), 500), (("submitted_head",), "0" * 64), (("head",), "a" * 64),
            (("cases", 0, "max_error_a"), 0), (("result_unknown",), 0), (("recheck_available",), True),
            (("state",), "claimed"), (("receipts",), []), (("receipts",), [None] * 5),
        ):
            value = data = decode(raw)["data"]
            for key in keys[:-1]:
                value = value[key]
            value[keys[-1]] = change
            with self.subTest(path=keys), self.assertRaises(Error):
                self.read(data)
        for invalid in (b"", b"{}", b"[]", b"null", b" " + raw, raw * 2, raw[:-1], b"x" * 8193,
                        raw.replace(b'"ok":true', b'"ok":true,"ok":true'), raw.replace(b'"ok":true', b'"ok":1')):
            with self.assertRaises(Error):
                portable_reply.read(io.BytesIO(invalid), digest(invalid))
        for invalid in ("", "a", "A" * 64, 0, "0" * 64):
            with self.assertRaises(Error):
                portable_reply.read(io.BytesIO(raw), invalid)

    def test_cli_reads_an_existing_reply_without_a_store_or_site_packages(self):
        raw = reply(portable.step(self.store, JOB, self.ticket["head"]))
        with tempfile.TemporaryDirectory() as name:
            home = Path(name) / "missing"
            env = {**os.environ, "POS_HOME": str(home), "PYTHONUTF8": "1"}
            args = [sys.executable, "-B", "-S", "pos", "--read-only", "portable"]
            action = ["inspect", digest(raw), "--expect-submit", self.original, "--contains", self.ticket["head"]]
            for flags in ([], ["--store", str(home)]):
                proc = subprocess.run([*args, *flags, *action], input=raw, capture_output=True, env=env, timeout=15)
                self.assertFalse(proc.stderr)
                self.assertFalse(home.exists())
                result = decode(proc.stdout)
                if flags:
                    self.assertEqual(proc.returncode, 2)
                    self.assertIs(result["ok"], False)
                else:
                    self.assertEqual(proc.returncode, 0)
                    self.assertEqual(result["data"]["observed"]["state"], "paused")
                    self.assertEqual(result["data"]["schema"], "pos.portable-observation/1")
                    self.assertIs(result["data"]["submission_compared"], True)
