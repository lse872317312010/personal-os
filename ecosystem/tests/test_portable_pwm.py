"""Independent, fixed public check. No local history or upstream project required."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import cli, handoff, portable, verification
from ecosystem.core import Error, decode, digest, encode, validate
from ecosystem.portable_store import Directory
from ecosystem.study import pulse_receipt


class Portable(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Directory(self.root)
        self.job = portable.plan()["task"]["id"]

    def test_input_is_the_public_sample_with_its_original_receipt(self):
        source = "pwm.frames@21b018d7f0c8e72e6ad1931644b3de516597987ee65e2f9a82390ff44a103c7a"
        doc = dict(portable._sample(), receipt=pulse_receipt(portable.ORIGINAL, source, portable.ASSET),
                   schema=handoff.FORMAT, audience="owner-private")
        raw = encode(dict(schema="pos.cli/1", ok=True, data=doc)) + b"\n"
        self.assertEqual(digest(raw), "3371155ec24fbb720e87ee915c888c6d85ad65c6196ee79affafaa05b8d5dd62")
        expected = handoff.inspect_record(doc, portable.ASSET)
        start = portable.submit(self.store, self.job)
        with patch.object(verification, "verify_case", wraps=verification.verify_case) as verify:
            first = portable.step(Directory(self.root), self.job, start["head"])
            self.assertEqual(first["receipt"]["verification"], "pending")
            self.assertEqual(portable.status(self.store, self.job, contains=start["head"]), first)
            self.assertEqual(verify.call_count, 1)
            final = portable.step(Directory(self.root), self.job, first["head"])
            self.assertEqual([c.args[0]["duty_pct"] for c in verify.call_args_list], [40, 80])
            for prior in (start, first, final):
                self.assertEqual(portable.status(self.store, self.job, contains=prior["head"]), final)
            self.assertEqual(verify.call_count, 2)
        fields = ("duty_pct", "final_id_a", "frame_s", "max_error_a", "period_ms", "points")
        self.assertEqual(final["cases"], [{k: c[k] for k in fields} for c in expected["cases"]])
        self.assertEqual(final["state"], "completed")
        self.assertEqual(final["submitted_head"], start["head"])
        self.assertEqual(final["receipt"]["verification"], "passed")
        self.assertEqual(final["progress"], dict(completed=2, total=2))
        for n, receipt in enumerate(final["receipts"], 1):
            validate("receipt", receipt)
            self.assertEqual(receipt["id"], f"{self.job}.{n}")
            self.assertEqual(receipt["artifacts"], [portable.ASSET])
        self.assertNotEqual(first["worker"], final["worker"])
        self.assertIsNone(final["worker_present"])
        self.assertFalse(final["origin_authenticated"])
        for fragment in (b"traces", b"pid", b"key", b"ticket", b"grant", str(self.root).encode()):
            self.assertNotIn(fragment, b"".join(self.store.read(self.job)))

    def test_same_identifier_in_a_different_authority_and_a_rolled_back_copy(self):
        other = self.root / "unrelated"
        other.mkdir(mode=0o700)
        second = Directory(other)
        a = portable.submit(self.store, self.job)
        b = portable.submit(second, self.job)
        self.assertNotEqual(a["head"], b["head"])
        for action in (portable.step, portable.cancel):
            with self.assertRaises(Error):
                action(second, self.job, a["head"])
        with self.assertRaises(Error):
            portable.status(second, self.job, contains=a["head"])
        later = portable.step(self.store, self.job, a["head"])
        before = self.store.read(self.job)
        with patch.object(self.store, "read", return_value=before[:1]), self.assertRaises(Error):
            portable.status(self.store, self.job, contains=later["head"])
        self.assertEqual(portable.status(second, self.job), b)

    def test_reject_mismatched_receipts_steps_and_noncanonical_records(self):
        current = portable.submit(self.store, self.job)
        for _ in range(2):
            current = portable.step(self.store, self.job, current["head"])
        saved = self.store.read(self.job)

        def rejects(rows):
            with patch.object(self.store, "read", return_value=rows), self.assertRaises(Error) as caught:
                portable.status(self.store, self.job)
            self.assertEqual(caught.exception.code, 4)

        # Truncate immediately after the changed event, so a later hash cannot catch the error.
        def mutate(n, path, value):
            doc = decode(saved[n])
            target = doc
            for name in path[:-1]:
                target = target[name]
            target[path[-1]] = value
            rejects(saved[:n] + [encode(doc) + b"\n"])

        mutate(0, ["task", "migration"], "Pinned")
        mutate(0, ["task", "budget", "paid"], 1)
        mutate(0, ["task", "input_receipt"], "sim-" + "1" * 64)
        mutate(0, ["task", "id"], "pwm-" + "0" * 32)
        mutate(1, ["attempt"], True)
        mutate(2, ["receipt", "verification"], "passed")
        mutate(2, ["case", "duty_pct"], 80)
        mutate(2, ["case", "max_error_a"], 0.0)
        mutate(3, ["worker"], decode(saved[1])["worker"])
        mutate(4, ["case", "points"], 500)
        mutate(4, ["receipt", "id"], self.job + ".1")
        mutate(4, ["receipt", "node"], decode(saved[1])["worker"])
        mutate(4, ["receipt", "scope"], "device")
        mutate(4, ["previous"], digest(saved[1]))
        mutate(4, ["extra"], "not stored")
        rejects(saved[:1] + saved[2:])
        rejects(saved + saved[4:])
        rejects([saved[0].rstrip()])
        rejects([b'{"action": "submit","action": "submit"}'])
        rejects([b"[]" * 3000])

    def test_changed_fixture_refuses_to_claim_and_crlf_survives(self):
        raw = portable.SAMPLE.read_bytes().replace(b"\r\n", b"\n")
        current = portable.submit(self.store, self.job)
        with patch.object(portable, "SAMPLE") as file:
            file.read_bytes.return_value = raw + b" "
            with self.assertRaises(Error):
                portable.check()
            with self.assertRaises(Error):
                portable.step(self.store, self.job, current["head"])
            self.assertEqual(len(self.store.read(self.job)), 1)
            file.read_bytes.return_value = raw.replace(b"\n", b"\r\n")
            self.assertEqual(portable.check()["fixture_sha256"], current["task"]["fixture_sha256"])
            self.assertEqual(portable.status(self.store, self.job), current)

    def test_failures_are_distinct_from_lost_replies(self):
        for clock, check in (((1, 31), "budget"), ((1, 0), "budget"), ((1, 2), "verification")):
            job = portable.plan()["task"]["id"]
            current = portable.submit(self.store, job)
            with patch.object(portable.time, "monotonic", side_effect=clock), \
                    patch.object(verification, "verify_case", return_value={"points": 0}):
                result = portable.step(self.store, job, current["head"])
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["receipt"]["failure"], check)
            self.assertEqual(result["receipt"]["verification"], "unknown" if check == "budget" else "failed")
            self.assertEqual(result["cases"], [])
            self.assertFalse(result["result_unknown"])
            with self.assertRaises(Error):
                portable.step(self.store, job, result["head"])

    def test_check_never_reads_a_store_or_runs_a_group(self):
        with patch("ecosystem.cli._open_registry", side_effect=AssertionError), \
                patch("ecosystem.portable_store.Directory", side_effect=AssertionError), \
                patch.object(verification, "verify_case", side_effect=AssertionError):
            command = ["pos", "--read-only", "portable"]
            with patch.object(sys, "argv", [*command, "check"]):
                result = cli.execute()
            with patch.object(sys, "argv", [*command, "--store", str(self.root), "check"]), \
                    self.assertRaises(Error):
                cli.execute()
        task = portable.plan()["task"]
        self.assertEqual(result["task_schema"], task["schema"])
        for key in ("input", "input_receipt", "version", "fixture_sha256"):
            self.assertEqual(result[key], task[key])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_cli_has_no_registry_fallback(self):
        missing = self.root / "unrelated"
        env = {**os.environ, "POS_HOME": str(missing), "PYTHONUTF8": "1"}
        with patch.dict(os.environ, env), patch("ecosystem.cli._open_registry", side_effect=AssertionError):
            def call(*args, read_only=False):
                head = ["pos", "--read-only"] if read_only else ["pos"]
                with patch.object(sys, "argv", [*head, "portable", "--store", str(self.root), *args]):
                    return cli.execute()

            self.assertFalse(call("plan", read_only=True)["persisted"])
            self.assertEqual(call("list")["total"], 0)
            with self.assertRaises(Error):
                call("status", self.job)
            with self.assertRaises(Error):
                call("submit", self.job, read_only=True)
            item = call("submit", self.job)
            for action in ("step", "cancel"):
                with self.assertRaises(Error):
                    call(action, self.job, "--expect", item["head"], read_only=True)
            status = call("status", self.job, "--contains", item["head"], read_only=True)
            self.assertEqual(status, item)
            other = call("plan")["task"]["id"]
            call("submit", other)
            self.assertTrue(call("list", "--limit", "1")["more"])
            self.assertEqual(call("list", "--offset", "1")["ids"], [max(self.job, other)])
            item = call("step", self.job, "--expect", item["head"])
            self.assertEqual(call("cancel", self.job, "--expect", item["head"])["state"], "cancelled")
            with self.assertRaises(Error):
                call("submit", "job-" + "b" * 64)

        process = subprocess.run([sys.executable, "-B", "-S", "pos", "--read-only", "portable",
                                  "--store", str(self.root), "status", self.job],
                                 capture_output=True, check=True, env=env, timeout=15)
        response = decode(process.stdout)["data"]
        self.assertEqual(response["state"], "cancelled")
        self.assertEqual(response["progress"]["completed"], 1)
        self.assertIsNone(response["receipt"])
        self.assertEqual(response["receipts"][0]["verification"], "pending")
        self.assertFalse(missing.exists())
