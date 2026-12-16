"""Only a checked, contiguous, single-task history may leave the local reader."""
import sys
import time
from unittest.mock import patch

from ecosystem import brief, jobs, oeal, portable, verification
from ecosystem.cli import execute
from ecosystem.core import Error, Registry, digest, encode
from ecosystem.study import pulse_receipt
from ecosystem.tests.test_registry import Local


class Timeline(Local):
    def setUp(self):
        super().setUp()
        # Seed the pinned reader with the public synthetic trajectories. The
        # workers below check them normally, without a model or private overlay.
        sample = portable._sample()
        evidence = sample["evidence"]
        output = {k: sample[k] for k in ("model", "step_s", "numpy", "python")}
        output["cases"] = [dict(frame=f["id"], trace=[[*pair, 0.0, 0.0, 0.0, 0.0] for pair in trace])
                           for f, trace in zip(evidence["frames"], sample["traces"], strict=True)]
        with self.reg.db:
            parent = self.reg._projection("pwm.frames", "personal-os", "evidence", "synthetic",
                                          evidence["revision"] + ":" + evidence["index"],
                                          verification.FRAME_CONDITIONS, [], evidence, verification="verified")
            data = dict(output=output, check=sample["check"], files=oeal.FILES, revision=oeal.REV)
            ref = self.reg._projection("pwm.pulse", "open-engineering-agent-lab", "experiment", "pulse",
                                       oeal.REV + ":examples/pmsm_step.json", verification.PULSE_CONDITIONS,
                                       [parent], data, verification="verified")
            self.pin = self.reg._receipt(pulse_receipt("sim-" + "a" * 64, parent, ref), internal=True)
        self.ticket = jobs.submit(self.reg, ref, "private-key", 1, 20, receipt_id=self.pin)
        self.job = self.ticket["id"]

    def view(self):
        return jobs.outcome(self.reg, job=self.job, timeline=True)["observed"]

    def replace(self, kind, suffix, **changes):
        ref = self.job + suffix
        old = self.reg.get(kind, ref)
        body = encode(dict(old, **changes))
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind=? AND ref=?",
                                (body, digest(body), kind, ref))
        return old

    def test_single_task_without_control_or_process_fields(self):
        raw = encode(dict(schema="pos.cli/1", ok=True, data=self.ticket)) + b"\n"
        queued = self.cli("--read-only", "outcome", "--timeline", "--from-submit", stdin=raw)
        self.assertEqual(queued["schema"], "pos.task-timeline/1")
        self.assertEqual(queued["submission_sha256"], digest(raw))
        self.assertEqual(queued["observed"]["attempts"], [])
        jobs.work(self.reg, max_steps=1)
        paused = self.view()
        self.assertEqual(paused["state"], "paused")
        jobs.control(self.reg, self.job, "resume", "private-resume")
        resumed = self.view()
        self.assertEqual(resumed["state"], "queued")
        self.assertEqual(resumed["attempts"], paused["attempts"])
        jobs.work(self.reg)
        other = jobs.submit(self.reg, self.ticket["input"], "other", 1, 20)
        jobs.work(self.reg)
        index = self.home / "registry.db"
        before = index.read_bytes()
        reply = self.cli("outcome", "--timeline", "--key", "private-key")
        self.assertEqual(index.read_bytes(), before)
        self.assertNotIn(b"private-", encode(reply))
        self.assertNotIn(other["id"].encode(), encode(reply))
        current = reply["observed"]
        first, last = current.pop("attempts")
        self.assertEqual([first], paused["attempts"])
        self.assertEqual(first["completed"], 1)
        self.assertIsNone(first["receipt"])
        self.assertEqual(set(first), {"id", "number", "state", "started_ms", "finished_ms",
                                      "completed", "reused", "receipt"})
        self.assertEqual(last, dict(id=self.job + ".2", number=2, state="completed", completed=2, reused=1,
                                    started_ms=last["started_ms"], finished_ms=last["finished_ms"],
                                    receipt=current["receipt"]))
        self.assertLessEqual(first["finished_ms"], last["started_ms"])
        self.assertLessEqual(last["started_ms"], last["finished_ms"])
        self.assertLessEqual(last["finished_ms"], current["through_ms"])
        expected = brief.observe(self.reg, job=self.job)
        for key in ("from_ms", "through_ms"):
            expected["observed"][key] = current[key]
        self.assertEqual(reply, dict(expected, schema="pos.task-timeline/1"))
        # A timeline, like a brief, cannot be used as a submission.
        self.cli("outcome", "--timeline", "--from-submit", code=2,
                 stdin=encode(dict(schema="pos.cli/1", ok=True, data=queued)))

    def test_failed_and_unknown_survive_a_successful_recheck(self):
        claim = jobs.claim(self.reg)
        with self.reg.db:
            jobs.finish(self.reg, claim, "failed", "private-diagnosis")
        jobs.control(self.reg, self.job, "retry", "retry")
        self.abandoned_claim()
        jobs.control(self.reg, self.job, "reconcile", "reconcile")
        jobs.control(self.reg, self.job, "recheck", "recheck")
        pending = self.view()
        self.assertEqual((pending["state"], pending["receipt"]["execution"]), ("queued", "unknown"))
        jobs.work(self.reg, expect=self.job)
        result = self.cli("--read-only", "outcome", "--job", self.job, "--timeline")
        self.assertNotIn(b"private-", encode(result))
        attempts = result["observed"]["attempts"]
        self.assertEqual(attempts[:2], pending["attempts"])
        self.assertEqual([a["reused"] for a in attempts], [0, 0, 0])
        self.assertEqual([a["receipt"]["verification"] for a in attempts], ["failed", "unknown", "passed"])
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (self.job + ".2",))
        with self.assertRaises(Error):
            self.view()

    def test_concurrent_finish_uses_one_read_snapshot(self):
        self.assertEqual(self.reg.db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        jobs.work(self.reg, max_steps=1)
        jobs.control(self.reg, self.job, "resume", "resume")
        claimed = jobs.claim(self.reg)
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        original = jobs.past_outcome

        def finish(*args):
            self.assertTrue(reader.db.in_transaction)
            self.assertEqual(jobs._run(self.reg, claimed, 2, False)["state"], "completed")
            return original(*args)

        with patch.object(jobs, "past_outcome", side_effect=finish):
            report = jobs.outcome(reader, ticket=self.ticket, timeline=True)
        active = report["observed"]["attempts"][-1]
        self.assertEqual((active["state"], active["completed"], active["reused"]), ("running", 1, 1))
        self.assertIsNone(active["receipt"])
        self.assertIsNone(active["finished_ms"])
        self.assertIsNone(report["worker_present"])
        self.assertEqual(self.view()["state"], "completed")

    def test_requested_stop_is_open_until_the_worker_records_it(self):
        claim = jobs.claim(self.reg)
        for action in ("pause", "cancel"):
            jobs.control(self.reg, self.job, action, "owner-" + action)
            active, = self.view()["attempts"]
            self.assertEqual(active["state"], action + "_requested")
            self.assertIsNone(active["finished_ms"])
            self.assertIsNone(active["receipt"])
        jobs._run(self.reg, claim, 2, False)
        closed, = self.view()["attempts"]
        self.assertEqual(closed["state"], "cancelled")
        self.assertIsNotNone(closed["finished_ms"])
        self.assertIsNone(closed["receipt"])

    def test_reject_inconsistent_clock_checkpoint_and_orphan_records(self):
        jobs.work(self.reg, max_steps=1)
        jobs.control(self.reg, self.job, "resume", "resume")
        jobs.claim(self.reg)
        for kind, suffix, changes in (
            ("work.start", ".1", dict(started_ms=False)),
            ("work.start", ".1", dict(deadline_ms=1)),
            ("work.end", ".1", dict(finished_ms=0)),
            ("work.end", ".1", dict(completed=True)),
            ("work.start", ".2", dict(started_ms=1)),
            ("work.start", ".2", dict(restored=[{"private": "not the paused checkpoint"}])),
            ("work.start", ".2", dict(checkpoint_valid=False)),
        ):
            old = self.replace(kind, suffix, **changes)
            with self.subTest(kind=kind, suffix=suffix, changes=changes), self.assertRaises(Error):
                self.view()
            self.replace(kind, suffix, **old)
        self.assertEqual(self.view()["state"], "running")
        for kind, suffix in (("work.step", ".2.0"), ("work.start", ".4"), ("receipt", ".1")):
            ref = self.job + suffix
            with self.reg.db:
                self.reg._store(kind, ref, {})
            with self.subTest(kind=kind), self.assertRaisesRegex(Error, "journal"):
                self.view()
            with self.reg.db:
                self.reg.db.execute("DELETE FROM records WHERE kind=? AND ref=?", (kind, ref))
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='work.start' AND ref=?", (self.job + ".1",))
        with self.assertRaises(Error):
            self.view()

    def test_legacy_completed_receipt_cannot_hide_expired_or_over_budget_writes(self):
        base = 1_700_000_000_000
        with patch.object(jobs, "now_ms", return_value=base):
            jobs.work(self.reg)
        # Keep the receipt, step summaries and digests valid. Only the times
        # differ. A new step updates the heartbeat, never the 20 s budget.
        for first, second, end, error in (
            (0, 0, 14999, None),
            (0, 0, 15000, "lease"),
            (15000, 15000, 15000, "lease"),
            (1, 15001, 15001, "lease"),
            (14999, 20000, 20000, None),
            (14999, 20001, 20001, "budget"),
            (14999, 20000, 20001, "budget"),
        ):
            self.replace("work.step", ".1.0", at_ms=base + first)
            self.replace("work.step", ".1.1", at_ms=base + second)
            self.replace("work.end", ".1", finished_ms=base + end)
            with self.subTest(first=first, second=second, end=end):
                if error:
                    with self.assertRaisesRegex(Error, error):
                        self.view()
                else:
                    self.assertEqual(self.view()["receipt"]["verification"], "passed")

    def test_grace_for_pause_and_failure_and_late_reconciliation(self):
        base = 1_700_000_000_000
        cases = self.reg.payload(self.ticket["input"])["check"]["cases"]
        with patch.object(jobs, "now_ms") as clock:
            for index, offset in enumerate((0, 30000)):
                clock.return_value = base + offset
                row = jobs.claim(self.reg, expect=self.job)
                clock.return_value += 14999
                jobs._save(self.reg, row, index, cases[index], False, time.monotonic())
                clock.return_value += 10000
                if index == 0:
                    jobs.control(self.reg, self.job, "pause", "pause")
                    self.assertTrue(jobs._requested_stop(self.reg, row, False))
                    jobs.control(self.reg, self.job, "resume", "resume")
                else:
                    with self.reg.db:
                        jobs.finish(self.reg, row, "failed", "late failure")
                    jobs.control(self.reg, self.job, "retry", "retry")
            clock.return_value = base + 60000
            jobs.claim(self.reg, expect=self.job)
            clock.return_value += 90000
            self.assertEqual(jobs.recover(self.reg, "expired")["unknown"], [self.job])
        self.assertEqual([a["state"] for a in self.view()["attempts"]], ["paused", "failed", "unknown"])
        for suffix, end in ((".1", 25000), (".2", 55000)):
            old = self.replace("work.end", suffix, finished_ms=base + end)
            with self.subTest(suffix=suffix), self.assertRaisesRegex(Error, "lease"):
                self.view()
            self.replace("work.end", suffix, **old)
        self.replace("work.end", ".3", finished_ms=base + 59999)
        with self.assertRaisesRegex(Error, "journal time"):
            self.view()

    def test_limit_rejects_instead_of_truncating(self):
        for number in range(1, 102):
            if number > 1:
                jobs.control(self.reg, self.job, "retry", str(number))
            claim = jobs.claim(self.reg, expect=self.job)
            with self.reg.db:
                jobs.finish(self.reg, claim, "failed", "test")
            if number == 100:
                self.assertEqual(len(self.view()["attempts"]), 100)
        with self.assertRaisesRegex(Error, "100 attempts"):
            self.view()

    def test_exclusive_mode_never_opens_input_or_creates_an_index(self):
        with patch("ecosystem.cli._open_registry", side_effect=AssertionError("index read")), \
                patch("ecosystem.cli.brief.read", side_effect=AssertionError("stdin read")):
            for args in (["--from-brief", "0" * 64], ["--from-submit", "--brief"],
                         ["--job", self.job, "--recorded-cases"], ["--from-submit", "--admission-key", "a"],
                         ["--from-submit", "--admission-snapshot", "0" * 64]):
                with self.subTest(args=args), patch.object(sys, "argv", ["pos", "outcome", "--timeline", *args]), \
                        self.assertRaises(Error):
                    execute()
        fresh = self.home / "absent"
        self.cli("outcome", "--timeline", "--job", self.job, home=fresh, code=3)
        self.assertFalse(fresh.exists())
