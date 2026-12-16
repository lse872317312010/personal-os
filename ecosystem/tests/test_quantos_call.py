"""One explicit submission to the reviewed local CLI. A replay must never run it again."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import node
from ecosystem.core import Error, Registry, decode, digest, encode
from ecosystem.tests.test_registry import Local
from integrations import quantos_call as calls
from integrations.quantos_costs import review


class ReservationLookup(Local):
    """Opening an existing reservation needs neither the project nor its engine."""
    def setUp(self):
        super().setUp()
        self.out = self.home.with_name(self.home.name + "-missing") / "离线 01.json"

    def reserve(self, key, profile="standard"):
        call = calls.request(key, profile, calls._destination(self.out)[1])
        return self.reg.transaction(key, call, lambda: call)

    def test_exact_lookup_without_a_file_never_returns_a_key_or_opens_the_report(self):
        original = self.reserve("private-first")
        # A reference in another request does not reserve this location.
        self.reg.transaction("unrelated", [], lambda: dict(nested=original, id=original["id"]))
        expected = calls.status(self.reg, "private-first")
        self.assertEqual(expected["execution"], "unknown")
        self.assertIsNone(expected["receipt"])
        before = (self.home / "registry.db").read_bytes()
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        with patch.object(calls, "launch", side_effect=AssertionError), \
                patch.object(calls, "report_bytes", side_effect=AssertionError):
            self.assertEqual(calls.status(reader, call_id=original["id"]), expected)
            self.assertEqual(calls.status(reader, output=self.out), expected)
            self.assertNotIn(b"private-first", encode(expected))
            self.assertNotIn(self.out.name.encode(), encode(expected))
            with self.assertRaises(Error):
                calls.status(reader, call_id=original["id"][:-1])
            with self.assertRaises(Error):
                calls.status(reader, "private-first", output=self.out)
            with self.assertRaisesRegex(Error, "unknown call"):
                calls.status(reader, output=self.out.with_name("other.json"))
        self.assertEqual((self.home / "registry.db").read_bytes(), before)
        self.assertFalse(self.out.parent.exists())

    def test_cli_never_creates_an_index_or_relaxes_the_execution_inputs(self):
        missing = self.home / "empty"
        key = "qrun-" + "0" * 64
        for args, expected in ((["status", "--output", self.out], 3),
                               (["status", "--call", key], 3),
                               (["status", "--call", key, "--output", self.out], 2),
                               (["run", "--call", key, "--output", self.out, "--quantos", self.home,
                                 "--profile", "standard"], 2)):
            result = subprocess.run([sys.executable, "integrations/quantos_call.py", *args],
                                    env={**os.environ, "POS_HOME": str(missing)}, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, expected, result)
            self.assertFalse(decode(result.stdout)["ok"])
        self.assertFalse(missing.exists())
        self.assertFalse(self.out.parent.exists())

    def test_older_indices_can_have_two_reservations_for_one_location(self):
        first = self.reserve("private-first")
        second = self.reserve("private-second", "fee-limit")
        with self.assertRaisesRegex(Error, "ambiguous"):
            calls.status(self.reg, output=self.out)
        for call in (first, second):
            self.assertEqual(calls.status(self.reg, call_id=call["id"])["call"], call)
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET hash='bad' WHERE key='private-second'")
        with self.assertRaisesRegex(Error, "ambiguous"):
            calls.status(self.reg, output=self.out)
        with self.assertRaisesRegex(Error, "invalid request"):
            calls.status(self.reg, call_id=second["id"])
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='private-first'")
        with self.assertRaisesRegex(Error, "invalid request"):
            calls.status(self.reg, output=self.out)
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET hash=?, key='swapped'", (digest(encode(second)),))
        with self.assertRaisesRegex(Error, "invalid request"):
            calls.status(self.reg, output=self.out)

    def test_status_uses_one_read_transaction_across_a_concurrent_finish(self):
        original = self.reserve("first")
        self.reg.db.execute("PRAGMA journal_mode=WAL")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        reserved = calls.reserved

        def interleave(reg, key):
            result = reserved(reg, key)
            if reg is reader:
                calls.finish(self.reg, key, original, None, None, "native timeout")
            return result

        with patch.object(calls, "reserved", side_effect=interleave):
            reading = calls.status(reader, output=self.out)
        self.assertIsNone(reading["receipt"])
        self.assertFalse(reader.db.in_transaction)
        after = calls.status(reader, call_id=original["id"])
        self.assertEqual(after["receipt"], original["id"])
        self.assertEqual(after["execution"], "unknown")
        self.assertEqual(after["failure"], "native timeout")

    def test_orphans_cannot_supply_a_recovered_result(self):
        original = self.reserve("first")
        calls.finish(self.reg, "first", original, None, None, "native timeout")
        for kind in (calls.CAP, "receipt"):
            with self.assertRaisesRegex(Error, "incomplete call receipt"), self.reg.db:
                self.reg.db.execute("DELETE FROM records WHERE kind=?", (kind,))
                calls.status(self.reg, output=self.out)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests")
        with self.assertRaisesRegex(Error, "lost reservation"):
            calls.status(self.reg, call_id=original["id"])
        with self.assertRaisesRegex(Error, "unknown call"):
            calls.status(self.reg, output=self.out)


@unittest.skipUnless(os.getenv("QUANTOS_ROOT"), "requires reviewed QuantOs and Backtrader")
class Call(Local):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.out = self.folder / "costs.json"
        self.root = Path(os.environ["QUANTOS_ROOT"])

    def submit(self, key="test", profile="standard", out=None):
        return calls.run(self.reg, key, self.root, profile, out or self.out)

    def test_cli_replay_and_receipt_by_key_without_original_tree(self):
        def cli(*args, by_key=True):
            key = ["--key", "test"] if by_key else []
            p = subprocess.run([sys.executable, "integrations/quantos_call.py", *args, *key],
                               env={**os.environ, "POS_HOME": str(self.home)}, capture_output=True,
                               timeout=60, check=True)
            return decode(p.stdout)["data"]

        result = cli("run", "--quantos", self.root, "--profile", "standard", "--output", self.out)
        self.assertEqual((result["execution"], result["native_exit"]), ("completed", 0))
        receipt = self.reg.get("receipt", result["receipt"])
        self.assertEqual(receipt["verification"], "pending")
        self.assertEqual(receipt["artifacts"], [result["asset"]])
        report = self.out.read_bytes()
        self.assertEqual(result["report_sha256"], digest(encode(decode(report))))
        self.assertEqual(result["verification"], "pending")
        index = self.home / "registry.db"
        before = index.read_bytes()
        self.assertNotIn(b'"equity"', before)
        self.assertNotIn(str(self.out).encode(), before)
        self.assertEqual(result, cli("status"))
        self.assertEqual(result, cli("status", "--output", self.out, by_key=False))
        self.assertEqual(result, cli("status", "--call", result["receipt"], by_key=False))
        observed = cli("inspect", "--quantos", self.root, "--output", self.out)
        self.assertEqual(observed, cli("inspect", "--quantos", self.root, "--output", self.out,
                                       "--call", result["receipt"], by_key=False))
        self.assertEqual(observed["receipt"], result["receipt"])
        self.assertEqual(observed["check"], result["check"])
        self.assertEqual(observed["file_sha256"], digest(report))
        self.assertEqual(observed["checked_native_exit"], 0)
        self.assertTrue(observed["bytes_match"])
        self.assertFalse(observed["file_origin_authenticated"])
        self.assertEqual(result, cli("run", "--quantos", self.folder / "absent", "--profile",
                                     "standard", "--output", self.out))
        self.assertEqual(self.out.read_bytes(), report)
        self.assertEqual(index.read_bytes(), before)
        with self.assertRaises(Error):
            self.submit(profile="insufficient-cash")
        with self.assertRaises(Error):
            self.submit(out=self.folder / "other.json")
        self.out.unlink()
        with patch.object(calls, "launch", side_effect=AssertionError("replayed")):
            self.assertEqual(self.submit(), result)
        self.assertFalse(self.out.exists())
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET digest='bad' WHERE kind='receipt'")
        with self.assertRaises(Error):
            calls.status(self.reg, "test")

    def test_native_failure_scenarios_are_durable_candidates(self):
        for profile, name in (("fee-limit", "partial"), ("insufficient-cash", "failed")):
            out = self.folder / (name + ".json")
            result = self.submit(profile, profile, out)
            self.assertEqual((result["execution"], result["native_exit"]), ("failed", 1))
            self.assertEqual(result["check"]["status"], name)
            self.assertEqual(self.reg.get("asset", result["asset"])["verification"], "candidate")
            raw = calls.archive.blob(self.root, calls.REV, calls.CSV, 10)
            self.assertEqual(result["check"], review(self.reg, result["asset"], raw,
                                                     decode(out.read_bytes())))
            self.assertEqual(calls.status(self.reg, profile), result)
            inspected = calls.inspect_report(self.reg, profile, self.root, out)
            self.assertEqual(inspected["check"], result["check"])
            self.assertEqual(inspected["execution"], "failed")
            self.assertEqual(inspected["checked_native_exit"], 1)

    def test_no_dispatch_on_denial_or_unreviewed_input(self):
        with patch.object(calls, "launch", side_effect=AssertionError("unexpected invocation")):
            with self.assertRaises(Error):
                self.submit(out=self.home / "output.json")
            with patch.object(calls, "SOURCE", "0" * 64), self.assertRaisesRegex(Error, "source"):
                self.submit()
            node.control(self.reg, "pause", "hold")
            with self.assertRaisesRegex(Error, "admission"):
                self.submit()
            node.control(self.reg, "resume", "release")
            self.out.write_bytes(b"already there")
            with self.assertRaisesRegex(Error, "exists"):
                self.submit()
            self.assertIsNone(calls.reserved(self.reg, "test"))
            self.assertEqual(self.out.read_bytes(), b"already there")

    def test_loss_before_receipt_never_reruns_or_adopts_the_existing_report(self):
        def interrupt(reg, key, call, code, data, error):
            self.assertEqual(code, 0)
            self.assertIsNone(error)
            raise InterruptedError()

        with patch.object(calls, "finish", interrupt), self.assertRaises(InterruptedError):
            self.submit()
        self.assertTrue(self.out.is_file())
        reopened = Registry(self.home, readonly=True)
        try:
            pending = calls.status(reopened, "test")
        finally:
            reopened.db.close()
        self.assertEqual(pending["execution"], "unknown")
        self.assertIsNone(pending["receipt"])
        original = (self.home / "registry.db").read_bytes()
        with patch.object(calls, "launch", side_effect=AssertionError("no retries")):
            self.assertEqual(self.submit(), pending)
            report = calls.inspect_report(self.reg, "test", self.root, self.out)
        self.assertEqual(report["execution"], "unknown")
        self.assertEqual(report["verification"], "unknown")
        self.assertIsNone(report["receipt"])
        self.assertIsNone(report["asset"])
        self.assertFalse(report["file_origin_authenticated"])
        self.assertEqual(report["check"]["status"], "complete")
        self.assertEqual(calls.status(self.reg, "test"), pending)
        self.assertEqual(calls.status(self.reg, output=self.out), pending)
        self.assertEqual(calls.inspect_report(self.reg, None, self.root, self.out,
                                              call_id=pending["call"]["id"]), report)
        self.assertEqual((self.home / "registry.db").read_bytes(), original)
        self.assertEqual(self.reg.status()["records"], {calls.CHECKED: 1})

        raw = self.out.read_bytes()
        copy = self.folder / "another.json"
        copy.write_bytes(raw)
        with self.assertRaisesRegex(Error, "destination"):
            calls.inspect_report(self.reg, "test", self.root, copy)
        self.out.write_bytes(raw + b" ")
        with self.assertRaisesRegex(Error, "bytes changed"):
            calls.inspect_report(self.reg, "test", self.root, self.out)
        self.out.write_bytes(raw)
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET digest='bad' WHERE kind=?", (calls.CHECKED,))
        with self.assertRaisesRegex(Error, "digest"):
            calls.inspect_report(self.reg, "test", self.root, self.out)

    def test_unpublished_or_uncorroborated_bytes_cannot_supply_a_receipt(self):
        def stop(src, dest):
            self.assertFalse(Path(dest).exists())
            raw = Path(src).read_bytes()
            checked = calls.reserved(self.reg, "test")
            self.assertEqual(self.reg.get(calls.CHECKED, checked["id"])["file_sha256"], digest(raw))
            # Another writer publishes identical bytes. It cannot prove authorship.
            Path(dest).write_bytes(raw)
            raise FileExistsError()

        with patch.object(calls.os, "link", stop):
            result = self.submit()
        self.assertIsNotNone(result["receipt"])
        self.assertEqual(result["execution"], "unknown")
        with self.assertRaisesRegex(Error, "publication"):
            calls.inspect_report(self.reg, "test", self.root, self.out)
        self.assertFalse(self.reg.find("asset", "", 10, 0))

    def test_only_one_request_per_target_even_before_publication(self):
        native = calls.launch

        def competing(stage, profile):
            # The first reservation must already be visible to other CLI connections.
            self.assertFalse(self.out.exists())
            other = Registry(self.home, timeout=1)
            try:
                with patch.object(calls, "launch", side_effect=AssertionError("duplicate replay")):
                    with self.assertRaisesRegex(Error, "reserved"):
                        calls.run(other, "second", self.root, "fee-limit", self.out)
                    self.assertIsNone(calls.reserved(other, "second"))
                    self.assertEqual(calls.run(other, "test", self.root, profile, self.out)["execution"],
                                     "unknown")
            finally:
                other.db.close()
            return native(stage, profile)

        with patch.object(calls, "launch", competing):
            first = self.submit()
        self.assertEqual(first["execution"], "completed")
        self.out.unlink()
        with patch.object(calls, "launch", side_effect=AssertionError("reused old destination")):
            with self.assertRaisesRegex(Error, "reserved"):
                self.submit("second")
            self.assertEqual(self.submit(), first)
        other = self.submit("second", out=self.folder / "separate.json")
        self.assertEqual(other["asset"], first["asset"])
        self.assertNotEqual(other["receipt"], first["receipt"])
        self.assertEqual(calls.status(self.reg, output=self.out), first)
        self.assertEqual(calls.status(self.reg, output=self.folder / "separate.json"), other)
        with self.assertRaisesRegex(Error, "destination"):
            calls.inspect_report(self.reg, None, self.root, self.folder / "separate.json",
                                 call_id=first["call"]["id"])

    def test_prior_reservation_without_receipt_or_output_still_blocks_another_key(self):
        target = calls.digest(encode(os.path.normcase(str(self.out.resolve()))))
        old = calls.request("old", "standard", target)
        # A version 1 index from before the output check, lost after reservation.
        self.reg.transaction("old", old, lambda: old)
        with patch.object(calls, "launch", side_effect=AssertionError("lost request relaunched")):
            with self.assertRaisesRegex(Error, "reserved"):
                self.submit()
            self.assertEqual(self.submit("old")["execution"], "unknown")
        self.assertIsNone(calls.reserved(self.reg, "test"))
        self.assertFalse(self.out.exists())
        with self.assertRaisesRegex(Error, "no pre-publication check"):
            calls.inspect_report(self.reg, "old", self.root, self.out)

    def test_publication_race_and_timeout_do_not_produce_a_candidate(self):
        native = calls.launch

        def race(stage, profile):
            # A different writer can make progress while the external tool is running.
            other = Registry(self.home, timeout=1)
            try:
                other.transaction("unrelated", [], lambda: True)
                inflight = calls.status(other, "test")
                self.assertEqual(inflight["execution"], "unknown")
            finally:
                other.db.close()
            self.out.write_bytes(b"late file")
            return native(stage, profile)

        with patch.object(calls, "launch", race):
            collision = self.submit()
        self.assertEqual(self.out.read_bytes(), b"late file")
        self.assertEqual(collision["native_exit"], 0)
        with patch.object(calls, "launch", side_effect=subprocess.TimeoutExpired([], 35)):
            timeout = self.submit("slow", out=self.folder / "slow.json")
        self.assertIsNone(timeout["native_exit"])
        for result in (collision, timeout):
            self.assertIsNone(result["asset"])
            self.assertEqual(result["execution"], "unknown")
            self.assertTrue(self.reg.get("receipt", result["receipt"])["failure"])
        self.assertFalse(self.reg.find("asset", "", 10, 0))

    def test_wrong_exit_or_profile_is_not_a_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            raw = calls.prepare(self.root, stage)
            self.assertEqual(calls.launch(stage, "standard"), 0)
            for code, profile in ((1, "standard"), (2, "standard"), (0, "fee-limit")):
                with patch.object(calls, "launch", return_value=code):
                    actual, data, error = calls.execute(stage, raw, profile, self.out,
                                                        before_publish=self.fail)
                self.assertEqual(actual, code)
                self.assertIsNone(data)
                self.assertTrue(error)
                self.assertFalse(self.out.exists())
            (stage / "costs.json").write_bytes(encode({"status": "complete"}))
            with patch.object(calls, "launch", return_value=0):
                self.assertIsNone(calls.execute(stage, raw, "standard", self.out,
                                               before_publish=self.fail)[1])
            self.assertFalse(self.out.exists())
