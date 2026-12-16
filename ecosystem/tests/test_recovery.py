"""Single-node, real simulation and process-level recovery tests."""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import brief, jobs, node, resources, scheduling, snapshot, verification
from ecosystem.cli import read_submission
from ecosystem.core import Error, Registry, digest, encode
from ecosystem.study import study
from ecosystem.tests.test_registry import Local
from ecosystem.tests.test_study import fixture


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires the pinned OEAL model")
class Recovery(Local):
    @classmethod
    def _model_args(cls):
        return SimpleNamespace(project="frames", source=cls.frames, sample="test", timeout=20,
                               oeal=Path(os.environ["OEAL_ROOT"]), key="model")

    @classmethod
    def setUpClass(cls):
        # Share the committed synthetic inputs and one real simulation. Keep
        # the seed read-only and submit all work in each test's own index.
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        home = Path(tmp.name)
        cls.frames = home / "frames"
        fixture(cls.frames)
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", cls.frames],
                       env={**os.environ, "POS_HOME": str(home)}, capture_output=True,
                       check=True, timeout=30)
        seed = Registry(home)
        with closing(seed.db):
            first = study(seed, cls._model_args())
        cls.ref = first["asset"]
        cls.original = first["receipt"]
        cls.seed = Registry(home, readonly=True)
        cls.addClassCleanup(cls.seed.db.close)

    def setUp(self):
        super().setUp()
        self.seed.db.backup(self.reg.db)
        (self.home / "private.json").write_bytes((self.seed.home / "private.json").read_bytes())
        self.reg.db.close()
        self.env = {**os.environ, "POS_HOME": str(self.home)}
        self.reg = Registry(self.home, existing_only=True)
        self.addCleanup(self.reg.db.close)
        self.operator = Registry(self.home, existing_only=True)
        self.addCleanup(self.operator.db.close)
        self.model_args = self._model_args()
        self.job = jobs.submit(self.reg, self.ref, "task-A", 7, 10)["id"]

    def _paused_copy(self, *, owner_paused=False, record_exits=False):
        job = jobs.submit(self.reg, self.ref, "part", 9, 20, receipt_id=self.original)["id"]
        first = self.cli("worker", "--max-steps", "1", "--expect", job)
        self.assertEqual(first["state"], "paused")
        if owner_paused:
            node.control(self.reg, "pause", "stay-closed")
        folder = self.home / "held"
        pin = snapshot.save(self.home, folder, 20, record_exits=record_exits)["sha256"]
        home = self.home / "restored"
        snapshot.restore(folder, pin, home, 20)
        copy = Registry(home)
        self.addCleanup(copy.db.close)
        return copy, job, pin

    def _linux_pause(self, key="sealed"):
        if sys.platform != "linux" or resources.psutil is None:
            self.skipTest("Linux CLI exit evidence")
        job = jobs.submit(self.reg, self.ref, key, 9, 20, receipt_id=self.original)["id"]
        first = self.cli("worker", "--max-steps", "1", "--expect", job)
        self.assertEqual(first["state"], "paused")
        return job

    def test_sealed_exits_are_historical_and_only_allow_one_held_attempt(self):
        earlier = self._linux_pause()
        job = self._linux_pause("second")
        raw = (self.home / "registry.db").read_bytes()
        saved = self.cli("snapshot", "save", self.home / "bundle", "--record-exits")
        pin = saved["sha256"]
        self.assertEqual((self.home / "registry.db").read_bytes(), raw)
        self.assertEqual(saved["counts"]["records"]["snapshot.exits"], 1)
        self.assertFalse((self.home / "bundle" / "worker.lock").exists())
        home = self.home / "new"
        with patch("ecosystem.worker_lifetime.scope", return_value=[1, 1]):
            snapshot.restore(self.home / "bundle", pin, home, 20)
            self.assertFalse((home / "worker.lock").exists())
            copy = Registry(home)
            self.addCleanup(copy.db.close)
            status = node.status(copy)
            self.assertIsNone(status["watched_processes_exited"])
            self.assertEqual(status["workers"][0]["attempt"], job + ".1")
            self.assertEqual(status["recovery_workers"][0]["attempt"], earlier + ".1")
            for worker in status["workers"] + status["recovery_workers"]:
                self.assertIsNone(worker["present"])
                self.assertIs(worker["exited_before_backup"], True)
            with self.assertRaisesRegex(Error, "unobserved"):
                node.control(copy, "resume", "queue")
            with patch.object(resources, "process_sample", return_value=dict(present=True)), \
                    self.assertRaisesRegex(Error, "still running"):
                jobs.resume_one(copy, job, pin, "single")
            with patch.object(resources, "psutil", None), self.assertRaisesRegex(Error, "unobserved"):
                jobs.resume_one(copy, job, pin, "single")
            with patch("ecosystem.worker_lifetime.scope", return_value=None), \
                    self.assertRaisesRegex(Error, "unobserved"):
                jobs.resume_one(copy, job, pin, "single")
            (home / "worker.lock").touch(mode=0o600)
            with self.assertRaisesRegex(Error, "unobserved"):
                jobs.resume_one(copy, job, pin, "single")
            (home / "worker.lock").rename(home / "unexpected-file")
            with patch.object(node, "resource_reasons", return_value=["memory_below_reserve"]), \
                    self.assertRaises(Error):
                jobs.resume_one(copy, job, pin, "single")
            self.assertEqual(jobs.get(copy, job)["attempt"], 1)
            result = jobs.resume_one(copy, job, pin, "single")
            self.assertEqual(result["task"]["progress"], dict(completed=2, reused=1, total=2))
            self.assertTrue(jobs.resume_one(copy, job, pin, "single")["replayed"])
            with self.assertRaises(Error):
                jobs.resume_one(copy, earlier, pin, "other")
            self.assertEqual(jobs.get(copy, earlier)["state"], "paused")
            self.assertEqual(jobs.get(copy, self.job)["state"], "node_held")
            self.assertTrue(node.policy(copy)["paused"])

    def test_source_requires_both_lock_and_process_evidence_without_changing_default_backups(self):
        self._linux_pause()
        folder = self.home / "no"
        for occupied in (True, None):
            with patch("ecosystem.worker_lifetime.occupied", return_value=occupied), \
                    patch.object(resources, "process_sample", return_value=dict(present=False)), \
                    self.assertRaisesRegex(Error, "not confirmed"):
                snapshot.save(self.home, folder, 20, record_exits=True)
        for present in (True, None):
            with patch.object(resources, "process_sample", return_value=dict(present=present)), \
                    self.assertRaisesRegex(Error, "not confirmed"):
                snapshot.save(self.home, folder, 20, record_exits=True)
        with patch("ecosystem.worker_lifetime.scope", return_value=None), self.assertRaises(Error):
            snapshot.save(self.home, folder, 20, record_exits=True)
        (self.home / "worker.lock").rename(self.home / "old")
        with self.assertRaisesRegex(Error, "not confirmed"):
            snapshot.save(self.home, folder, 20, record_exits=True)
        self.assertFalse(folder.exists())
        self.assertFalse((self.home / "worker.lock").exists())
        normal = snapshot.save(self.home, folder, 20)
        self.assertNotIn("snapshot.exits", normal["counts"]["records"])

    def test_missing_unwatched_legacy_attempt_cannot_earn_an_exit_record(self):
        previous = self._linux_pause()
        jobs.control(self.reg, previous, "resume", "return")
        self.cli("worker", "--expect", previous)
        self._linux_pause("other")
        self.assertNotIn(previous + ".1", node.policy(self.reg)["watched"])
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE ref=? AND kind IN ('work.start','work.end')",
                                (previous + ".1",))
        with self.assertRaisesRegex(Error, "incomplete source observations"):
            snapshot.save(self.home, self.home / "no", 20, record_exits=True)

    @unittest.skipUnless(sys.platform == "linux" and resources.psutil, "Linux CLI exit evidence")
    def test_exit_proof_does_not_cover_a_changed_worker_or_a_new_hold(self):
        copy, job, pin = self._paused_copy(record_exits=True)
        ref = job + ".1"
        with patch("ecosystem.worker_lifetime.scope", return_value=[1, 1]):
            hold = copy.get("snapshot.restore", pin)
            with copy.db:
                raw = encode(dict(hold, sha256="0" * 64))
                copy.db.execute("UPDATE records SET body=?,digest=? WHERE kind='snapshot.restore' AND ref=?",
                                (raw, digest(raw), pin))
            with self.assertRaisesRegex(Error, "hold identity mismatch"):
                node.status(copy)
            with self.assertRaises(Error):
                jobs.resume_one(copy, job, pin, "changed")
            with copy.db:
                raw = encode(hold)
                copy.db.execute("UPDATE records SET body=?,digest=? WHERE kind='snapshot.restore' AND ref=?",
                                (raw, digest(raw), pin))
            before = copy.get("work.start", ref)
            with copy.db:
                raw = encode(dict(before, pid=before["pid"] + 1))
                copy.db.execute("UPDATE records SET body=?,digest=? WHERE kind='work.start' AND ref=?",
                                (raw, digest(raw), ref))
            with self.assertRaisesRegex(Error, "differs from exit evidence"):
                jobs.resume_one(copy, job, pin, "changed")
            with copy.db:
                copy.db.execute("UPDATE records SET body=?,digest=? WHERE kind='work.start' AND ref=?",
                                (encode(before), digest(encode(before)), ref))
            node.control(copy, "pause", "stop-again")
            self.assertNotIn("initial_hold", node.status(copy))
            with self.assertRaises(Error):
                jobs.resume_one(copy, job, pin, "later")
            folder, real = self.home / "second", self.home / "second-copy"
            with self.assertRaises(Error):
                snapshot.save(copy.home, folder, 20, record_exits=True)
            second = snapshot.save(copy.home, folder, 20)["sha256"]
            snapshot.restore(folder, second, real, 20)
            with closing(Registry(real, readonly=True).db) as db:
                saved, = db.execute("SELECT body FROM records WHERE kind='snapshot.restore' AND ref=?",
                                    (second,)).fetchone()
                self.assertNotIn("exit_binding", json.loads(saved))

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_resume_one_never_opens_the_queue_and_replay_does_not_work_again(self):
        copy, job, pin = self._paused_copy()
        queued = jobs.outcome(copy, "task-A")
        self.assertEqual(node.status(copy)["initial_hold"], dict(snapshot=pin, source_paused=False))
        with self.assertRaisesRegex(Error, "no completed case journal"):
            jobs.outcome(copy, "part", recorded_cases=True)
        args = ("node", "resume-one", job, "--from-snapshot", pin, "--key", "once")
        lookup = ("--read-only", "outcome", "--key", "part", "--admission-key", "once")
        by_pin = ("--read-only", "outcome", "--job", job, "--admission-snapshot", pin)
        self.cli(*lookup, home=copy.home, code=3)
        self.cli(*by_pin, home=copy.home, code=3)
        self.assertEqual(jobs.get(copy, job)["attempt"], 1)
        self.cli("--read-only", *args, home=copy.home, code=4)
        missing = self.home / "missing"
        self.cli(*args, home=missing, code=3)
        self.cli(*by_pin, home=missing, code=3)
        self.assertFalse(missing.exists())
        result = self.cli(*args, home=copy.home)
        self.assertFalse(result["replayed"])
        self.assertEqual(result["admission"]["attempt"], 2)
        self.assertEqual(result["task"]["state"], "completed")
        replay = jobs.resume_one(copy, job, pin, "once")
        self.assertTrue(replay["replayed"])
        self.assertEqual(result["admission"], replay["admission"])
        with self.assertRaises(Error):
            jobs.resume_one(copy, self.job, pin, "once")
        with self.assertRaises(Error):
            jobs.resume_one(copy, job, pin, "new")
        latest = jobs.outcome(copy, "part")
        self.assertNotIn("recorded", latest)
        self.assertNotIn("admission", latest)
        before = copy.db.execute("PRAGMA data_version").fetchone()[0]
        self.assertEqual(self.cli(*lookup, home=copy.home),
                         dict(latest, admission=result["admission"], admitted_attempt=latest["attempt"]))
        by_snapshot = self.cli(*by_pin, home=copy.home)
        self.assertEqual(by_snapshot, jobs.outcome(copy, "part", admission_key="once"))
        for key in (b'"part"', b'"once"'):
            self.assertNotIn(key, encode(by_snapshot))
        self.assertEqual(before, copy.db.execute("PRAGMA data_version").fetchone()[0])
        self.assertEqual(jobs.outcome(copy, job=job, admission_key="once"),
                         jobs.outcome(copy, "part", admission_key="once"))
        for submit, key, code in (("part", "absent", 3), ("task-A", "once", 4),
                                  ("part", "part", 4), ("part", "  ", 2)):
            with self.subTest(submit=submit, key=key), self.assertRaises(Error) as caught:
                jobs.outcome(copy, submit, admission_key=key)
            self.assertEqual(caught.exception.code, code)
        expected = self.reg.payload(self.ref)["check"]
        with patch.object(verification, "verify_case", side_effect=AssertionError), \
                patch.object(copy, "payload", side_effect=AssertionError):
            observed = jobs.outcome(copy, "part", recorded_cases=True, admission_key="once")
        self.assertEqual(observed.pop("admission"), result["admission"])
        self.assertEqual(observed.pop("admitted_attempt"), latest["attempt"])
        saved = observed.pop("recorded")
        self.assertEqual(observed, latest)
        self.assertFalse(saved["recomputed"])
        self.assertEqual(saved["cases"], expected["cases"])
        self.assertEqual(saved["scope"], "simulation")
        self.assertEqual(latest["attempt"]["reused"], 1)
        self.assertTrue(latest["attempt"]["pause_on_pressure"])
        self.assertIn(self.original, latest["receipt"]["result"])
        self.assertEqual(jobs.outcome(copy, "task-A"), queued)
        state = node.status(copy)
        self.assertNotIn("initial_hold", state)
        self.assertTrue(state["policy"]["paused"])
        self.assertEqual(state["active"], [])
        self.assertIn(latest["attempt"]["id"], state["policy"]["watched"])
        self.assertEqual(jobs.work(copy), {"state": "idle"})
        self.assertEqual(jobs.get(self.reg, job)["state"], "paused")
        snapshot.save(copy.home, self.home / "next", 20)
        wrong = encode({**result["admission"], "job": self.job})
        with copy.db:
            copy.db.execute("UPDATE requests SET response=? WHERE key='once'", (wrong,))
        with self.assertRaisesRegex(Error, "admission mismatch"):
            jobs.resume_one(copy, job, pin, "once")
        with self.assertRaisesRegex(Error, "admission mismatch"):
            jobs.outcome(copy, "part", admission_key="once")
        with self.assertRaises(Error):
            jobs.outcome(copy, job=job, admission_snapshot=pin)
        with self.assertRaisesRegex(Error, "admission mismatch"):
            snapshot.save(copy.home, self.home / "mismatch", 20)
        self.assertEqual(jobs.outcome(copy, "part"), latest)
        (copy.home / "private.json").rename(copy.home / "withdrawn")
        with self.assertRaisesRegex(Error, "source unavailable"):
            jobs.outcome(copy, "part", recorded_cases=True)

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_admission_snapshot_needs_one_matching_request_and_journal_pair(self):
        copy, job, pin = self._paused_copy()
        jobs.resume_one(copy, job, pin, "one-private")
        expected = jobs.outcome(copy, "part", admission_key="one-private")
        ticket = expected["submission"]
        for invalid in (dict(admission_snapshot=pin[:32]), dict(admission_snapshot=pin, admission_key="x")):
            with self.assertRaises(Error) as caught:
                jobs.outcome(copy, job=job, **invalid)
            self.assertEqual(caught.exception.code, 2)
        for other, digest_value, code in ((self.job, pin, 4), (job, "0" * 64, 3)):
            with self.assertRaises(Error) as caught:
                jobs.outcome(copy, job=other, admission_snapshot=digest_value)
            self.assertEqual(caught.exception.code, code)
        hashed, raw = copy.db.execute("SELECT hash,response FROM requests WHERE key='one-private'").fetchone()
        with copy.db:
            copy.db.execute("INSERT INTO requests VALUES(?,?,?)",
                            ("unrelated", "0" * 64, encode({"nested": expected["admission"]})))
        self.assertEqual(jobs.outcome(copy, ticket=ticket, admission_snapshot=pin), expected)
        conflict = encode(dict(expected["admission"], job=self.job))
        baseline = sqlite3.connect(":memory:")
        self.addCleanup(baseline.close)
        copy.db.backup(baseline)
        for sql, args in (
            ("INSERT INTO requests VALUES(?,?,?)", ("duplicate", hashed, raw)),
            ("INSERT INTO requests VALUES(?,?,?)", ("other-job", "a" * 64, conflict)),
            ("UPDATE requests SET hash=? WHERE key='one-private'", ("0" * 64,)),
            ("UPDATE requests SET key='renamed' WHERE key='one-private'", ()),
            ("UPDATE requests SET response=? WHERE key='one-private'", (b"{",)),
            ("DELETE FROM requests WHERE key='one-private'", ()),
            ("DELETE FROM records WHERE kind='work.resume'", ()),
            ("DELETE FROM records WHERE kind='snapshot.restore'", ()),
        ):
            with self.subTest(sql=sql):
                baseline.backup(copy.db)
                copy.db.execute(sql, args)
                copy.db.commit()
                with self.assertRaises(Error) as caught:
                    jobs.outcome(copy, job=job, admission_snapshot=pin)
                self.assertEqual(caught.exception.code, 4)
                self.assertNotIn("one-private", str(caught.exception))

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_admission_lookup_does_not_mix_a_pause_and_a_concurrent_commit(self):
        copy, job, pin = self._paused_copy()
        copy.db.execute("PRAGMA journal_mode=WAL")
        reader = Registry(copy.home, readonly=True)
        self.addCleanup(reader.db.close)
        lookup = jobs._admission_key

        def interleave(reg, selected, snapshot_pin):
            jobs.resume_one(copy, job, pin, "once")
            return lookup(reg, selected, snapshot_pin)

        with patch.object(jobs, "_admission_key", interleave), self.assertRaises(Error) as caught:
            jobs.outcome(reader, job=job, admission_snapshot=pin)
        self.assertEqual(caught.exception.code, 3)
        current = jobs.outcome(reader, job=job, admission_snapshot=pin)
        self.assertEqual(current["admitted_attempt"], current["attempt"])
        self.assertEqual(current["receipt"]["id"], job + ".2")

    def test_fresh_hold_cannot_override_an_existing_owner_pause(self):
        copy, job, pin = self._paused_copy(owner_paused=True)
        self.assertEqual(node.status(copy)["initial_hold"], dict(snapshot=pin, source_paused=True))
        with self.assertRaises(Error):
            jobs.resume_one(copy, job, pin, "blocked")
        self.assertEqual(jobs.outcome(self.reg, "part"), jobs.outcome(copy, "part"))
        self.assertTrue(node.policy(copy)["paused"])

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_lost_admission_does_not_inherit_a_later_recheck(self):
        copy, job, pin = self._paused_copy()
        script = """import sys
from ecosystem import jobs
from ecosystem.core import Registry, directory
jobs._run = lambda *args: sys.exit(17)
jobs.resume_one(Registry(directory()), sys.argv[1], sys.argv[2], "once")
"""
        stopped = subprocess.run([sys.executable, "-c", script, job, pin], timeout=30,
                                 env={**self.env, "POS_HOME": str(copy.home)}, capture_output=True)
        self.assertEqual(stopped.returncode, 17, stopped)
        jobs.control(copy, job, "reconcile", "verify-loss")
        previous = jobs.outcome(copy, "part", admission_key="once")
        self.assertEqual(previous["admitted_attempt"]["state"], "unknown")
        node.control(copy, "resume", "return")
        jobs.control(copy, job, "recheck", "again")
        self.assertEqual(jobs.work(copy, expect=job)["state"], "completed")
        current = jobs.outcome(copy, "part", admission_key="once")
        self.assertEqual(jobs.outcome(copy, job=job, admission_snapshot=pin), current)
        self.assertEqual(current["admission"], previous["admission"])
        self.assertEqual(current["admitted_attempt"], previous["attempt"])
        self.assertEqual(current["admitted_attempt"]["receipt"], job + ".2")
        self.assertEqual(current["receipt"]["id"], job + ".3")
        self.assertEqual(current["attempt"]["reused"], 0)
        self.assertEqual(jobs.get(copy, self.job)["attempt"], 0)

    def test_new_node_or_individual_pause_rejects_previous_hold(self):
        copy, job, pin = self._paused_copy()
        for changed in (False, True):
            if changed:
                jobs.control(copy, job, "resume", "hold")
                jobs.control(copy, job, "pause", "again")
            before = jobs.outcome(copy, "part")
            with self.assertRaises(Error):
                jobs.resume_one(copy, job, pin if changed else "b" * 64, "one")
            self.assertEqual(jobs.outcome(copy, "part"), before)
        node.control(copy, "pause", "stop")
        with self.assertRaisesRegex(Error, "unchanged hold"):
            jobs.resume_one(copy, job, pin, "one")
        self.assertFalse(copy.db.execute("SELECT 1 FROM requests WHERE key='one'").fetchone())

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_resume_one_checks_exit_resources_evidence_and_checkpoint_before_commit(self):
        copy, job, pin = self._paused_copy()
        before = jobs.outcome(copy, "part")
        for observe in (True, None):
            with patch.object(node, "_observe_workers", return_value=[{"present": observe}]), \
                    self.assertRaises(Error):
                jobs.resume_one(copy, job, pin, "once")
        with patch.object(node, "resource_reasons", return_value=["memory_below_reserve"]), \
                self.assertRaises(Error):
            jobs.resume_one(copy, job, pin, "once")
        with patch("ecosystem.attempts._restore", return_value=[]), self.assertRaises(Error):
            jobs.resume_one(copy, job, pin, "once")
        self.assertEqual(jobs.outcome(copy, "part"), before)
        with copy.db:
            copy.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (self.original,))
        with self.assertRaises(Error):
            jobs.resume_one(copy, job, pin, "once")
        self.assertEqual(jobs.outcome(copy, "part"), before)
        self.assertFalse(copy.db.execute("SELECT 1 FROM requests WHERE key='once'").fetchone())
        self.assertEqual(node.status(copy)["active"], [])

    def test_prior_unwatched_process_cannot_be_assumed_gone(self):
        # Like a pre-observation CLI, the embedded call has a recorded PID
        # but no node watch. This process is still alive during the restore.
        job = jobs.submit(self.reg, self.ref, "embedded", 9, 20, receipt_id=self.original)["id"]
        jobs.work(self.reg, 1, expect=job)
        folder, target = self.home / "saved", self.home / "target"
        pin = snapshot.save(self.home, folder, 20)["sha256"]
        snapshot.restore(folder, pin, target, 20)
        copy = Registry(target)
        self.addCleanup(copy.db.close)
        self.assertEqual(node.policy(copy)["watched"], [])
        self.assertEqual(copy.get("snapshot.restore", pin)["unconfirmed"], [job + ".1"])
        observed = node.status(copy)
        self.assertIsNone(observed["watched_processes_exited"])
        self.assertEqual(observed["recovery_workers"][0]["attempt"], job + ".1")
        self.assertIsNot(observed["recovery_workers"][0]["present"], False)
        with self.assertRaises(Error):
            jobs.resume_one(copy, job, pin, "deny")
        self.assertEqual(jobs.get(copy, job)["attempt"], 1)

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_operator_can_stop_a_single_grant_before_payload_access(self):
        copy, job, pin = self._paused_copy()
        operator = Registry(copy.home)
        self.addCleanup(operator.db.close)
        run = jobs._run

        def interleave(*args):
            status = node.status(operator)
            self.assertTrue(status["policy"]["paused"])
            self.assertFalse(status["accepting"])
            self.assertEqual(status["active"], [job + ".2"])
            self.assertTrue(jobs.resume_one(operator, job, pin, "one")["replayed"])
            running = jobs.outcome(operator, "part", admission_key="one")
            self.assertEqual(jobs.outcome(operator, job=job, admission_snapshot=pin)["admitted_attempt"]["state"],
                             "running")
            self.assertEqual(running["admission"]["attempt"], 2)
            self.assertEqual(running["admitted_attempt"]["state"], "running")
            self.assertEqual(running["task"]["state"], "running")
            self.assertIsNone(running["receipt"])
            jobs.submit(operator, self.ref, "later", 9, 2)
            self.assertEqual(jobs.work(operator), {"state": "idle"})
            self.assertEqual(jobs.outcome(operator, "later")["task"]["state"], "node_held")
            node.control(operator, "pause", "stop-now")
            return run(*args)

        with patch.object(jobs, "_run", interleave), patch.object(verification, "load_pulse") as load:
            reply = jobs.resume_one(copy, job, pin, "one")
        load.assert_not_called()
        self.assertEqual(reply["task"]["state"], "paused")
        self.assertEqual(reply["task"]["progress"]["reused"], 1)
        self.assertIsNone(jobs.outcome(copy, "part")["receipt"])
        self.assertEqual(jobs.outcome(copy, "part", admission_key="one")["admission"],
                         reply["admission"])

    def test_pin_binds_submission_pause_and_verification_to_one_execution(self):
        self.model_args.key = "same-model-new-execution"
        repeated = study(self.reg, self.model_args)
        rid = repeated["receipt"]
        self.assertEqual(repeated["asset"], self.ref)
        self.assertNotEqual(rid, self.original)
        args = ("submit", self.ref, "--priority", "9", "--key", "exact", "--receipt")
        ticket = self.cli(*args, rid)
        self.assertEqual(ticket["input_receipt"], rid)
        self.assertEqual(self.cli(*args, rid), ticket)
        self.cli(*args, self.original, code=4)
        self.cli("submit", self.ref, "--key", "missing", "--receipt", "sim-" + "a"*64, code=4)
        self.cli("submit", self.ref, "--key", "bad", "--receipt", "sim-not-a-receipt", code=2)
        self.assertEqual(len(self.cli("tasks")), 2)
        job = ticket["id"]
        first = jobs.work(self.reg, 1, expect=job)
        self.assertEqual(first["state"], "paused")
        jobs.control(self.reg, job, "resume", "go")
        second = jobs.work(self.reg, expect=job)
        self.assertEqual(second["progress"]["reused"], 1)
        out = jobs.outcome(self.reg, "exact")
        self.assertEqual(out["task"]["spec"]["input_receipt"], rid)
        self.assertEqual(out["submission"], ticket)
        self.assertEqual(out["receipt"]["verification"], "passed")
        self.assertIn(rid, out["receipt"]["result"])
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (rid,))
        with self.assertRaises(Error):
            jobs.outcome(self.reg, "exact")
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "bad", 10)

    def test_missing_pin_does_not_block_another_task_with_the_same_asset(self):
        self.model_args.key = "second-execution"
        rid = study(self.reg, self.model_args)["receipt"]
        high = jobs.submit(self.reg, self.ref, "high", 9, 10, receipt_id=rid)["id"]
        lower = jobs.submit(self.reg, self.ref, "lower", 8, 10, receipt_id=self.original)["id"]
        self.assertEqual(scheduling.plan(self.reg, 2, 0)["selected"], high)
        # Even a well-formed, internally checksummed receipt for the wrong input cannot qualify.
        other = self.reg.get("receipt", rid)
        other["artifacts"] = list(reversed(other["artifacts"]))
        raw = encode(other)
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind='receipt' AND ref=?",
                                (raw, digest(raw), rid))
        self.assertEqual(scheduling.plan(self.reg, 2, 0)["selected"], lower)
        with self.assertRaises(Error):
            jobs.submit(self.reg, self.ref, "changed-input", 9, 10, receipt_id=rid)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (rid,))
        view = scheduling.plan(self.reg, 2, 0)
        self.assertEqual(view["selected"], lower)
        self.assertEqual(view["candidates"][0]["reason"], "input_receipt_unavailable")
        with self.assertRaises(Error):
            jobs.work(self.reg, expect=high)
        self.assertEqual(jobs.work(self.reg, expect=lower)["state"], "completed")
        self.assertEqual(jobs.get(self.reg, high)["attempt"], 0)
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "bad", 10)

    def test_original_receipt_lost_during_verification_cannot_certify_a_pass(self):
        ticket = jobs.submit(self.reg, self.ref, "bound", 9, 10, receipt_id=self.original)
        original = verification.match_report

        def withdraw(*args):
            checked = original(*args)
            with self.operator.db:
                self.operator.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?",
                                         (self.original,))
            return checked

        with patch.object(verification, "match_report", withdraw):
            row = jobs.work(self.reg, expect=ticket["id"])
        self.assertEqual(row["state"], "failed")
        end = jobs.outcome(self.reg, "bound")
        self.assertEqual(end["receipt"]["verification"], "failed")
        self.assertEqual(end["attempt"]["completed"], 2)
        self.assertIn("receipt", end["receipt"]["failure"])

    def test_missing_last_receipt_rejects_a_content_only_pass(self):
        original = verification.match_report

        def lose_all(*args):
            result = original(*args)
            with self.operator.db:
                self.operator.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (self.original,))
            return result

        with patch.object(verification, "match_report", lose_all):
            jobs.work(self.reg, expect=self.job)
        result = jobs.outcome(self.reg, "task-A")
        self.assertEqual(result["receipt"]["verification"], "failed")
        self.assertIn("receipt", result["receipt"]["failure"])
        self.assertEqual(result["receipt"]["artifacts"], [])
        saved = brief.observe(self.reg, job=self.job)["observed"]
        self.assertEqual(saved["progress"]["completed"], 2)
        self.assertEqual(saved["receipt"]["verification"], "failed")
        self.assertNotIn("failure", saved["receipt"])

    def test_source_removed_between_steps_stops_before_second_case(self):
        save = jobs._save

        def withdraw(*args):
            result = save(*args)
            (self.home / "private.json").rename(self.home / "retired")
            return result

        with patch.object(jobs, "_save", withdraw), patch.object(
                verification, "verify_case", wraps=verification.verify_case) as verify:
            result = jobs.work(self.reg, expect=self.job)
        self.assertEqual(verify.call_count, 1)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["progress"]["completed"], 1)
        self.assertIn("source", self.reg.get("receipt", result["receipt"])["failure"])

    def test_final_check_preserves_content_semantics_and_counts_against_budget(self):
        payload = self.reg.payload(self.ref)
        other = json.dumps(payload, indent=1).encode()
        with self.operator.db:
            self.operator.db.execute("UPDATE records SET body=?,digest=? WHERE kind='payload' AND ref=?",
                                     (other, digest(other), self.ref))
        self.assertEqual(self.reg.payload(self.ref), payload)
        self.assertIsNone(self.reg.payload(self.ref, recheck=True))

        clock = jobs.now_ms
        check = jobs._completion_error
        later = None

        def slow(reg, row, seen):
            nonlocal later
            self.assertTrue(reg.db.in_transaction)
            self.assertEqual(seen, self.original)
            with patch.object(reg, "records", side_effect=AssertionError("repeated history scan")):
                self.assertIsNone(check(reg, row, seen))
            later = row["lease"]["started_ms"] + 10001  # 10 s budget plus 1 ms, still leased

        with patch.object(jobs, "_completion_error", slow), patch.object(
                jobs, "now_ms", side_effect=lambda: later or clock()):
            row = jobs.work(self.reg, expect=self.job)
        self.assertEqual(self.reg.get("receipt", row["receipt"])["failure"], "verification over budget")

    def test_content_only_task_can_still_use_another_receipt_for_identical_inputs(self):
        self.model_args.key = "second-execution"
        again = study(self.reg, self.model_args)
        self.assertEqual(again["asset"], self.ref)
        self.assertNotEqual(again["receipt"], self.original)
        original = verification.match_report

        def withdraw(*args):
            with self.operator.db:
                self.operator.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (self.original,))
            return original(*args)

        with patch.object(verification, "match_report", withdraw):
            result = jobs.work(self.reg, expect=self.job)
        self.assertEqual(result["state"], "completed")
        self.assertNotIn(again["receipt"], self.reg.get("receipt", result["receipt"])["result"])

    def test_last_moment_input_change_blocks_pass_but_preserves_progress(self):
        check = verification.match_report
        parent = self.reg.get("asset", self.ref)["dependencies"][0]
        overlay = self.home / "private.json"
        saved = overlay.read_bytes()
        backup = self.reg.db.execute("SELECT * FROM records WHERE kind='payload'").fetchall()
        for problem in ("source", "damaged frame", "damaged simulation", "missing simulation", "catalog"):
            def withdraw(*args, problem=problem):
                result = check(*args)
                if problem == "source":
                    overlay.write_bytes(b"[]")
                elif problem == "catalog":
                    overlay.write_bytes(b"[")
                elif problem == "missing simulation":
                    with self.operator.db:
                        self.operator.db.execute("DELETE FROM records WHERE kind='payload' AND ref=?", (self.ref,))
                else:
                    target = parent if problem == "damaged frame" else self.ref
                    with self.operator.db:
                        self.operator.db.execute("UPDATE records SET body=?,digest=? WHERE kind='payload' AND ref=?",
                                                 (b"{}", digest(b"{}"), target))
                return result

            with self.subTest(problem=problem):
                with patch.object(verification, "match_report", withdraw):
                    job = jobs.work(self.reg, expect=self.job)
                self.assertEqual(job["state"], "failed")
                self.assertEqual(job["progress"]["completed"], 2)
                failure = self.reg.get("receipt", job["receipt"])
                self.assertEqual(failure["verification"], "failed")
                self.assertEqual(failure["artifacts"], [])
            overlay.write_bytes(saved)
            with self.operator.db:
                self.operator.db.executemany("INSERT OR REPLACE INTO records VALUES(?,?,?,?,?)", backup)
            jobs.control(self.reg, self.job, "retry", "repair-" + problem)
            decision = jobs.control_status(self.reg, self.job, "repair-" + problem)
            self.assertEqual(decision["recorded_control"]["action"], "retry")
        success = jobs.work(self.reg, expect=self.job)
        self.assertEqual(success["state"], "completed")
        self.assertEqual(success["progress"]["reused"], 0)
        self.assertEqual(len(jobs.history(self.reg, self.job, 20, 0)), 6)

    def test_retrieve_by_key_after_both_client_replies_are_lost(self):
        # Discard both stdout streams. A second request has the same work spec.
        for args in (("submit", self.ref, "--priority", "7", "--key", "task-B"), ("worker",)):
            subprocess.run([sys.executable, "pos", *args], env=self.env, check=True,
                           stdout=subprocess.DEVNULL, timeout=30)
        index = self.home / "registry.db"
        before = index.read_bytes()
        first = self.cli("outcome", "--key", "task-A")
        self.assertEqual(first, self.cli("--read-only", "outcome", "--key", "task-A"))
        self.assertEqual(first["task"]["id"], self.job)
        self.assertEqual(first["submission"]["input"], self.ref)
        self.assertEqual(first["receipt"]["verification"], "passed")
        self.assertEqual(first["receipt"]["id"], first["task"]["receipt"])
        self.assertEqual(first["attempt"]["completed"], 2)
        other = self.cli("outcome", "--key", "task-B")
        self.assertNotEqual(other["submission"]["id"], self.job)
        self.assertEqual(other["task"]["state"], "queued")
        self.assertIsNone(other["attempt"])
        self.assertIsNone(other["receipt"])
        self.cli("outcome", "--key", "unsubmitted", code=3)
        self.cli("outcome", "--key", "model", code=3)
        self.cli("outcome", "--key", " ", code=2)
        self.assertEqual(index.read_bytes(), before)

    def test_brief_survives_index_loss_but_is_never_a_ticket_or_current_state(self):
        key = "private-submission-key"
        ticket = jobs.submit(self.reg, self.ref, key, 9, 20, receipt_id=self.original)
        job = ticket["id"]
        submit = encode(dict(schema="pos.cli/1", ok=True, data=ticket)) + b"\n"
        jobs.work(self.reg, 1, expect=job)
        db = self.home / "registry.db"
        before = db.read_bytes()
        raw = subprocess.check_output([sys.executable, "-B", "pos", "--read-only", "outcome",
                                       "--from-submit", "--brief"], input=submit, env=self.env, timeout=30)
        self.assertEqual(before, db.read_bytes())
        with self.assertRaises(Error):
            read_submission(io.BytesIO(raw), None)
        with self.assertRaisesRegex(Error, "different submission"):
            other = submit.replace(self.original.encode(), b"sim-" + b"0" * 64)
            brief.read(io.BytesIO(raw), digest(raw), expected=digest(other))
        jobs.control(self.reg, job, "resume", "complete-later")
        jobs.work(self.reg, expect=job)
        final = brief.observe(self.reg, key)["observed"]
        self.assertEqual(final["state"], "completed")
        self.assertEqual(final["progress"], dict(completed=2, reused=1, total=2))
        self.assertEqual(final["receipt"], dict(id=job + ".2", execution="completed",
                                                verification="passed", scope="simulation"))
        empty = self.home / "no-index"
        out = subprocess.check_output([sys.executable, "-B", "-S", "pos", "--read-only", "outcome",
                                       "--from-brief", digest(raw), "--expect-submit", digest(submit)],
                                      input=raw, env={**self.env, "POS_HOME": str(empty)}, timeout=30)
        self.assertFalse(empty.exists())
        result = json.loads(out)["data"]
        self.assertEqual(result, dict(json.loads(raw)["data"], checked_sha256=digest(raw),
                                      submission_compared=True))
        self.assertIsNone(result["current_state"])
        self.assertIsNone(result["worker_present"])
        self.assertFalse(result["permits_execution"])
        self.assertFalse(result["origin_authenticated"])
        historical = result["observed"]
        self.assertEqual(historical["state"], "paused")
        self.assertEqual(historical["input_receipt"], self.original)
        self.assertIsNone(historical["receipt"])
        self.assertEqual(historical["progress"]["completed"], 1)
        self.assertLessEqual(historical["from_ms"], historical["through_ms"])
        for term in (key, "lease", "pid", "priority", "budget", "persisted", "grant", "checkpoint", "spec"):
            self.assertNotIn(term.encode(), out)

    def test_brief_preserves_last_attempt_even_after_requeue(self):
        def check(state, last):
            data = brief.observe(self.reg, job=self.job)
            raw = encode(dict(schema="pos.cli/1", ok=True, data=data)) + b"\n"
            self.assertEqual(brief.read(io.BytesIO(raw), digest(raw)),
                             dict(data, checked_sha256=digest(raw), submission_compared=False))
            saved = data["observed"]
            self.assertIsNone(saved["input_receipt"])
            self.assertEqual(saved["state"], state)
            self.assertEqual(saved["attempt"] and saved["attempt"]["state"], last)
            self.assertEqual(saved["receipt"] and saved["receipt"]["verification"],
                             "unknown" if last == "unknown" else None)
            return raw

        check("queued", None)
        jobs.claim(self.reg, expect=self.job)
        check("running", "running")
        jobs.control(self.reg, self.job, "reconcile", "lost")
        check("unknown", "unknown")
        jobs.control(self.reg, self.job, "recheck", "ok")
        raw = check("queued", "unknown")
        with self.assertRaisesRegex(Error, "digest"):
            brief.read(io.BytesIO(raw), "0" * 64)
        for path, value in (("current_state", "running"), ("permits_execution", 0),
                            ("submission_sha256", "0" * 64), ("observed.pid", 1234),
                            ("observed.progress.completed", True), ("observed.progress.total", 1),
                            ("observed.progress.reused", 1), ("observed.attempt.number", 0),
                            ("observed.job", "private text"), ("observed.input_receipt", "path"),
                            ("observed.through_ms", 0), ("observed.state", "completed"),
                            ("observed.receipt.verification", "passed"), ("observed.receipt", None)):
            doc = json.loads(raw)
            target = doc["data"]
            *parents, field = path.split(".")
            for parent in parents:
                target = target[parent]
            target[field] = value
            changed = encode(doc) + b"\n"
            with self.subTest(path=path), self.assertRaises(Error):
                brief.read(io.BytesIO(changed), digest(changed))
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (self.job + ".1",))
        with self.assertRaises(Error):
            brief.observe(self.reg, job=self.job)

    def test_brief_requires_an_observed_journal_and_ordered_clock(self):
        with patch.object(jobs, "now_ms", side_effect=[3, 2, 1]), self.assertRaisesRegex(Error, "interval"):
            brief.observe(self.reg, job=self.job)
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET state='running',attempt=1 WHERE id=?", (self.job,))
        with self.assertRaisesRegex(Error, "unrecorded"):
            brief.observe(self.reg, job=self.job)

    def test_outcome_with_only_the_submit_reply(self):
        key = "not-in-the-ticket"
        raw = subprocess.check_output([sys.executable, "pos", "submit", self.ref, "--key", key,
                                       "--priority", "9", "--receipt", self.original], env=self.env)
        ticket = json.loads(raw)["data"]
        job = ticket["id"]
        self.assertNotIn(key.encode(), raw)
        self.assertEqual(jobs.work(self.reg, 1, expect=job)["state"], "paused")
        args = ("--read-only", "outcome", "--from-submit")
        index = self.home / "registry.db"
        before = index.read_bytes()
        read = self.cli(*args, stdin=raw)
        self.assertNotIn(key.encode(), encode(read))
        self.assertEqual(read, jobs.outcome(self.reg, key))
        self.assertEqual(read, self.cli("outcome", "--job", job))
        self.assertEqual(read["attempt"]["completed"], 1)
        self.assertEqual(index.read_bytes(), before)
        self.cli(*args, "--job", job, stdin=raw, code=2)
        self.cli(*args, stdin=raw + raw, code=2)
        with self.assertRaises(Error):
            jobs.outcome(self.reg, key, job=job)
        with self.assertRaises(Error) as caught:
            jobs.outcome(self.reg, job="job-" + "1" * 64)
        self.assertEqual(caught.exception.code, 3)
        # The same key in a different index gives the same job ID.
        for wrong in (dict(ticket, input_receipt="sim-" + "b" * 64),
                      dict(ticket, input="pwm.pulse@" + "a" * 64),
                      {k: v for k, v in ticket.items() if k != "input_receipt"},
                      dict(ticket, extra=1)):
            with self.assertRaisesRegex(Error, "differs") as caught:
                jobs.outcome(self.reg, ticket=wrong)
            self.assertEqual(caught.exception.code, 4)
        self.assertEqual(index.read_bytes(), before)
        jobs.control(self.reg, job, "resume", "go")
        self.assertEqual(jobs.work(self.reg, expect=job)["state"], "completed")
        result = self.cli(*args, "--recorded-cases", stdin=raw)
        self.assertEqual(result, jobs.outcome(self.reg, key, recorded_cases=True))
        self.assertEqual(result["attempt"]["reused"], 1)
        self.assertEqual(result["recorded"]["cases"], self.reg.payload(self.ref)["check"]["cases"])

    def test_first_claim_by_submit_reply_keeps_the_queue_order_and_identity(self):
        early = jobs.outcome(self.reg, "task-A")["submission"]
        exact = jobs.submit(self.reg, self.ref, "only-this", 9, 20, receipt_id=self.original)
        job = exact["id"]
        raw = encode(dict(schema="pos.cli/1", ok=True, data=exact))
        args = ("worker", "--from-submit")
        missing = self.home / "missing"
        self.cli(*args, home=missing, stdin=raw, code=3)
        self.assertFalse(missing.exists())
        index = self.home / "registry.db"
        before = index.read_bytes()
        self.cli("--read-only", *args, stdin=raw, code=4)
        self.cli(*args, "--expect", job, stdin=raw, code=2)
        self.cli(*args, stdin=raw[:-1], code=2)
        for wrong in (early, dict(exact, input="pwm.pulse@" + "a" * 64),
                      dict(exact, input_receipt="sim-" + "b" * 64),
                      {k: v for k, v in exact.items() if k != "input_receipt"},
                      dict(exact, extra="untrusted")):
            with self.assertRaisesRegex(Error, "differs"):
                jobs.work(self.reg, ticket=wrong)
        with self.assertRaises(Error):
            jobs.work(self.reg, ticket=exact, expect=job)
        self.assertEqual(index.read_bytes(), before)
        self.assertFalse((self.home / "worker.lock").exists())
        result = self.cli(*args, "--pause-on-pressure", "--max-steps", "1", stdin=raw)
        self.assertEqual(result["id"], job)
        self.assertEqual(result["state"], "paused")
        self.assertTrue(jobs.outcome(self.reg, ticket=exact)["attempt"]["pause_on_pressure"])
        jobs.control(self.reg, job, "resume", "again")
        self.assertEqual(scheduling.plan(self.reg, 10, 0)["selected"], job)
        with self.assertRaisesRegex(Error, "already attempted"):
            jobs.work(self.reg, ticket=exact)
        self.assertEqual(jobs.get(self.reg, job)["attempt"], 1)
        self.assertEqual(jobs.get(self.reg, self.job)["attempt"], 0)

    def test_only_one_first_claim_can_use_the_same_submit_reply(self):
        ticket = jobs.outcome(self.reg, "task-A")["submission"]
        raw = encode(dict(schema="pos.cli/1", ok=True, data=ticket))
        node.control(self.reg, "pause", "stop")
        with self.assertRaisesRegex(Error, "not available"):
            jobs.work(self.reg, ticket=ticket)
        node.control(self.reg, "resume", "start")
        # Explicit file redirection, as on a cold handoff. Each reader starts at byte zero.
        request = self.home / "ticket.json"
        request.write_bytes(raw)
        processes = []
        for _ in range(3):
            with request.open("rb") as stream:
                processes.append(subprocess.Popen([sys.executable, "pos", "worker", "--from-submit"],
                                                  stdin=stream, stdout=subprocess.PIPE,
                                                  stderr=subprocess.PIPE, env=self.env))
        replies = [p.communicate(timeout=40) for p in processes]
        self.assertEqual(sorted(p.returncode for p in processes), [0, 4, 4], replies)
        self.assertTrue(all(not stderr for _, stderr in replies))
        final = jobs.outcome(self.reg, ticket=ticket)
        self.assertEqual(final["attempt"]["id"], self.job + ".1")
        self.assertEqual(final["receipt"]["verification"], "passed")
        self.assertEqual(request.read_bytes(), raw)

    def test_lookup_by_id_requires_the_original_unambiguous_binding(self):
        ticket = jobs.outcome(self.reg, "task-A")["submission"]
        self.assertEqual(jobs.outcome(self.reg, ticket=ticket), jobs.outcome(self.reg, "task-A"))
        with self.reg.db:
            self.reg.db.execute("INSERT INTO requests SELECT 'other',hash,response FROM requests "
                                "WHERE key='task-A'")
        with self.assertRaisesRegex(Error, "ambiguous"):
            jobs.outcome(self.reg, job=self.job)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='task-A'")
        with self.assertRaisesRegex(Error, "invalid work submission"):
            jobs.outcome(self.reg, ticket=ticket)
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET key='task-A',response=? WHERE key='other'",
                                (encode(dict(ticket, persisted=1)),))
        with self.assertRaisesRegex(Error, "invalid work submission"):
            jobs.outcome(self.reg, job=self.job)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='task-A'")
        with self.assertRaisesRegex(Error, "missing"):
            jobs.outcome(self.reg, job=self.job)

    def test_task_control_key_checks_job_and_never_replays_a_missing_request(self):
        other = jobs.submit(self.reg, self.ref, "task-B", 7, 10)["id"]
        jobs.control(self.reg, other, "pause", "unrelated")
        jobs.control(self.reg, self.job, "pause", "stop")
        jobs.control(self.reg, self.job, "resume", "go")
        node.control(self.reg, "pause", "close")
        index = self.home / "registry.db"
        before = index.read_bytes()
        read = self.cli("--read-only", "task", self.job, "--control-key", "go")
        self.assertEqual(read.pop("recorded_control"),
                         dict(action="resume", state="queued", attempt=0, key_bound=True))
        self.assertEqual(read, jobs.get(self.reg, self.job))
        self.assertEqual(read["state"], "node_held")
        self.cli("task", self.job, "--control-key", "missing", code=3)
        for key in ("unrelated", "task-A", "close", "model", " "):
            with self.subTest(key=key), self.assertRaises(Error):
                jobs.control_status(self.reg, self.job, key)
        self.assertEqual(index.read_bytes(), before)
        jobs.control(self.reg, self.job, "pause", "stop-again")
        second = jobs.control(self.reg, self.job, "resume", "also-go")
        self.assertEqual(second["state"], "node_held")
        self.assertNotIn("task_control_sha256", second)
        self.assertEqual(jobs.control(self.reg, self.job, "resume", "also-go"), second)
        # Same task, action and epoch. A reply under the wrong key must not pass.
        sql = "UPDATE requests SET response=? WHERE key='go'"
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET response=(SELECT response FROM requests "
                                "WHERE key='also-go') WHERE key='go'")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            jobs.control_status(self.reg, self.job, "go")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            jobs.control(self.reg, self.job, "resume", "go")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            snapshot.save(self.home, self.home / "bad", 10)
        # An earlier version stored just the response. Do not guess which one.
        with self.reg.db:
            self.reg.db.execute(sql, (encode(second),))
        old = jobs.control_status(self.reg, self.job, "go")
        self.assertEqual(old["recorded_control"],
                         dict(action="resume", state=None, attempt=None, key_bound=False))
        self.assertEqual(old["state"], "node_held")

    def test_receipt_belongs_to_attempt_not_a_new_queue_or_cancellation(self):
        self.abandoned_claim()
        self.assertEqual(jobs.outcome(self.reg, "task-A")["task"]["state"], "running")
        jobs.control(self.reg, self.job, "reconcile", "lost")
        jobs.control(self.reg, self.job, "recheck", "checked")
        again = jobs.outcome(self.reg, "task-A")
        self.assertEqual(again["task"]["state"], "queued")
        self.assertEqual(again["receipt"]["execution"], "unknown")
        self.assertEqual(again["attempt"]["id"], self.job + ".1")
        jobs.work(self.reg, 1)
        partial = jobs.outcome(self.reg, "task-A")
        self.assertIsNone(partial["receipt"])
        self.assertEqual(partial["attempt"]["state"], "paused")
        jobs.control(self.reg, self.job, "cancel", "stop")
        stopped = jobs.outcome(self.reg, "task-A")
        self.assertEqual(stopped["task"]["state"], "cancelled")
        self.assertEqual(stopped["attempt"], partial["attempt"])
        self.assertIsNone(stopped["receipt"])
        for key, action, state in (("lost", "reconcile", "unknown"), ("checked", "recheck", "queued")):
            past = jobs.control_status(self.reg, self.job, key)
            self.assertEqual(past["recorded_control"],
                             dict(action=action, state=state, attempt=1, key_bound=True))
            self.assertEqual((past["attempt"], past["state"]), (2, "cancelled"))

    def test_swapped_task_receipts_or_changed_journal_do_not_survive_audit(self):
        second = jobs.submit(self.reg, self.ref, "task-B", 7, 10)["id"]
        jobs.work(self.reg)
        jobs.work(self.reg)
        rid = self.job + ".1"
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET receipt=? WHERE id=?", (second + ".1", self.job))
        with self.assertRaises(Error):
            jobs.outcome(self.reg, "task-A")
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "broken", 10)
        self.assertFalse((self.home / "broken").exists())
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET receipt=? WHERE id=?", (rid, self.job))
        self.assertEqual(jobs.outcome(self.reg, "task-A")["receipt"]["id"], rid)
        for kind, changes in (("receipt", dict(version="pulse.verify/1")),
                              ("receipt", dict(artifacts=[])), ("work.end", dict(completed=1)),
                              ("work.end", dict(results_sha256="a" * 64))):
            original = self.reg.get(kind, rid)
            altered = encode({**original, **changes})
            sql = "UPDATE records SET body=?, digest=? WHERE kind=? AND ref=?"
            with self.reg.db:
                self.reg.db.execute(sql, (altered, digest(altered), kind, rid))
            with self.subTest(kind=kind, changed=changes), self.assertRaises(Error):
                jobs.outcome(self.reg, "task-A")
            with self.reg.db:
                self.reg.db.execute(sql, (encode(original), digest(encode(original)), kind, rid))
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET hash=? WHERE key='task-A'", ("a" * 64,))
        with self.assertRaises(Error):
            jobs.outcome(self.reg, "task-A")
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?", (second + ".1",))
        self.cli("outcome", "--key", "task-B", code=4)

    def test_backup_holds_queue_preserves_manual_pause_and_reuses_clean_checkpoint(self):
        manual = jobs.submit(self.reg, self.ref, "manual", 9, 10)["id"]
        jobs.control(self.reg, manual, "pause", "manual-hold")
        waiting = jobs.submit(self.reg, self.ref, "waiting", 2, 10)["id"]
        node.control(self.reg, "configure", "limits", {"max_workers": 2})
        self.assertEqual(jobs.work(self.reg, 1)["progress"]["completed"], 1)
        bundle, target = self.home / "backup", self.home / "fresh"
        saved = snapshot.save(self.home, bundle, 10)
        report = snapshot.restore(bundle, saved["sha256"], target, 10)
        self.assertEqual(report["counts"]["tasks"], {"paused": 2, "node_held": 1})
        self.assertEqual(jobs.get(self.reg, waiting)["state"], "queued")
        self.assertFalse(node.policy(self.reg)["paused"])
        self.assertEqual((target / "private.json").read_bytes(), (self.home / "private.json").read_bytes())
        recovered = Registry(target)
        self.addCleanup(recovered.db.close)
        self.assertEqual(node.policy(recovered)["limits"]["max_workers"], 2)
        self.assertEqual(jobs.work(recovered)["state"], "idle")
        self.assertEqual(jobs.submit(recovered, self.ref, "task-A", 7, 10)["id"], self.job)
        self.assertEqual(jobs.get(recovered, self.job)["state"], "paused")
        node.control(recovered, "resume", "new-node")
        self.assertEqual(jobs.get(recovered, manual)["state"], "paused")
        self.assertEqual(jobs.get(recovered, waiting)["state"], "queued")
        jobs.control(recovered, self.job, "resume", "continue")
        with patch.object(verification, "verify_case", wraps=verification.verify_case) as verify:
            result = jobs.work(recovered)
            verify.assert_called_once()
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["progress"]["reused"], 1)
        self.assertEqual(jobs.get(self.reg, self.job)["state"], "paused")

    def test_active_snapshot_never_resumes_or_closes_the_source_attempt(self):
        node.control(self.reg, "configure", "limits", {"max_workers": 3})
        paused = jobs.submit(self.reg, self.ref, "other", 3, 10)["id"]
        cancelled = jobs.submit(self.reg, self.ref, "cancel", 1, 10)["id"]
        for task in (self.job, paused, cancelled):
            self.assertEqual(self.abandoned_claim()["id"], task)
        jobs.control(self.reg, paused, "pause", "please-stop")
        jobs.control(self.reg, cancelled, "cancel", "cancel-running")
        bundle, target = self.home / "snapshot", self.home / "target"
        saved = snapshot.save(self.home, bundle, 10)
        resumed = snapshot.restore(bundle, saved["sha256"], target, 10)
        self.assertEqual(set(resumed["reconciled"]), {self.job, paused, cancelled})
        old = [jobs.get(self.reg, t)["state"] for t in (self.job, paused, cancelled)]
        self.assertEqual(old, ["running", "pause_requested", "cancel_requested"])
        restored = Registry(target)
        self.addCleanup(restored.db.close)
        for task in resumed["reconciled"]:
            row = jobs.get(restored, task)
            self.assertEqual(row["state"], "unknown")
            self.assertIsNone(row["lease"])
            receipt = restored.get("receipt", row["receipt"])
            self.assertEqual(receipt["verification"], "unknown")
            self.assertIn("snapshot", receipt["failure"])
            with self.assertRaises(Error):
                jobs.control(restored, task, "retry", "blind")
        self.assertTrue(node.status(restored)["watched_processes_exited"])
        node.control(restored, "resume", "allow-new")
        self.assertEqual(jobs.work(restored), {"state": "idle"})
        jobs.control(restored, self.job, "recheck", "confirmed")
        self.assertEqual(jobs.work(restored)["progress"]["reused"], 0)
        self.assertEqual([a["state"] for a in jobs.history(restored, self.job, 10, 0)],
                         ["unknown", "completed"])

    def test_missing_submission_does_not_become_a_usable_backup(self):
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='task-A'")
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "broken", 10)
        self.assertFalse((self.home / "broken").exists())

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
        for key, state in (("pause", "pause_requested"), ("stop", "cancel_requested")):
            observed = jobs.control_status(self.reg, self.job, key)
            self.assertEqual(observed["recorded_control"]["state"], state)
            self.assertEqual(observed["state"], "cancelled")

    def _expired_claims(self, *jobs_to_claim):
        # The owner must really exit. Do not pretend the live test runner has stopped.
        script = """import sys
from ecosystem import jobs
from ecosystem.core import Registry, directory
jobs.now_ms = lambda: 1_700_000_000_000
reg = Registry(directory(), existing_only=True)
for job in sys.argv[1:]:
    jobs.claim(reg, expect=job)
reg.db.close()
"""
        subprocess.run([sys.executable, "-c", script, *jobs_to_claim], check=True, env=self.env,
                       capture_output=True, timeout=20)

    def test_lost_recovery_reply_is_not_a_request_to_expire_later_attempts(self):
        self.assertEqual(jobs.recover(self.reg, "initial"), dict(unknown=[]))
        self.assertEqual(jobs.recovery_status(self.reg, "initial")["attempts"], [])
        self._expired_claims(self.job)
        index = self.home / "registry.db"
        before = index.read_bytes()
        for key in ("missing", "task-A", "model", " "):
            with self.assertRaises(Error):
                jobs.recovery_status(self.reg, key)
        self.assertEqual(self.cli("recover", "--status", "--key", "initial")["unknown"], [])
        self.assertEqual(jobs.get(self.reg, self.job)["state"], "running")
        self.assertEqual(index.read_bytes(), before)
        first = self.cli("recover", "--key", "close-lost")
        self.assertEqual(first, dict(unknown=[self.job]))
        jobs.control(self.reg, self.job, "recheck", "again")
        second = jobs.work(self.reg, expect=self.job)
        self.assertEqual(second["state"], "completed")
        self.assertEqual(second["attempt"], 2)
        before = index.read_bytes()
        checked = self.cli("--read-only", "recover", "--status", "--key", "close-lost")
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(checked, dict(schema="pos.recovery-status/1", scope="historical-only",
                                      unknown=[self.job], key_bound=True, worker_present=None,
                                      current_state=None, permits_execution=False,
                                      attempts=[dict(job=self.job, attempt=1, receipt=self.job + ".1",
                                                     completed=0, execution="unknown", verification="unknown")]))
        self.assertEqual(jobs.recover(self.reg, "close-lost"), first)
        dest, target = self.home / "backup", self.home / "held"
        pin = snapshot.save(self.home, dest, 10)["sha256"]
        snapshot.restore(dest, pin, target, 10)
        with closing(Registry(target, readonly=True).db) as db:
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (self.job,)).fetchone()[0],
                             "completed")
        self.assertEqual(self.cli("recover", "--status", "--key", "close-lost", home=target), checked)

    def test_batch_with_the_same_ids_at_two_epochs_is_not_interchangeable(self):
        node.control(self.reg, "configure", "seats", {"max_workers": 2})
        other = jobs.submit(self.reg, self.ref, "task-B", 6, 20)["id"]
        for number in (1, 2):
            key = f"close-{number}"
            if number == 2:
                for job in (self.job, other):
                    jobs.control(self.reg, job, "recheck", "again-" + job)
            self._expired_claims(self.job, other)
            self.assertEqual(jobs.recover(self.reg, key)["unknown"], sorted([self.job, other]))
        for number in (1, 2):
            checked = jobs.recovery_status(self.operator, f"close-{number}")
            self.assertEqual([a["attempt"] for a in checked["attempts"]], [number, number])
        a, b = map(jobs.recovery_ref, ("close-1", "close-2"))
        with self.reg.db:
            self.reg.db.execute("""UPDATE records SET (body,digest)=
                (SELECT body,digest FROM records WHERE kind='work.recovery' AND ref=?)
                WHERE kind='work.recovery' AND ref=?""", (b, a))
        with self.assertRaisesRegex(Error, "binding mismatch"):
            jobs.recovery_status(self.operator, "close-1")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            jobs.recover(self.reg, "close-1")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            snapshot.save(self.home, self.home / "corrupt", 10)

    def test_bad_submission_rolls_back_the_entire_recovery(self):
        node.control(self.reg, "configure", "seats", {"max_workers": 2})
        other = jobs.submit(self.reg, self.ref, "task-B", 6, 20)["id"]
        self._expired_claims(self.job, other)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='task-B'")
        before = list(self.reg.db.iterdump())
        with self.assertRaises(Error):
            jobs.recover(self.reg, "must-rollback")
        self.assertEqual([jobs.get(self.reg, job)["state"] for job in (self.job, other)],
                         ["running", "running"])
        self.assertEqual(list(self.reg.db.iterdump()), before)

    def test_invalid_proof_is_not_a_legacy_reply(self):
        jobs.recover(self.reg, "torn")
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind='work.recovery'",
                                (b"null", digest(b"null")))
        with self.assertRaises(Error):
            jobs.recovery_status(self.reg, "torn")
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "no", 10)

    def test_old_reply_and_orphaned_proof_are_not_execution_evidence(self):
        with patch.object(jobs, "now_ms", return_value=1_700_000_000_000):
            jobs.claim(self.reg, expect=self.job)
        jobs.recover(self.reg, "old")
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='work.recovery'")
        legacy = jobs.recovery_status(self.reg, "old")
        self.assertFalse(legacy["key_bound"])
        self.assertIsNone(legacy["attempts"])
        self.assertIsNone(legacy["unknown"])
        self.assertTrue(snapshot.save(self.home, self.home / "legacy", 10)["saved"])
        jobs.recover(self.reg, "torn")
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='torn'")
        with self.assertRaisesRegex(Error, "missing lease recovery request"):
            jobs.recovery_status(self.operator, "torn")
        with self.assertRaisesRegex(Error, "missing lease recovery request"):
            jobs.recover(self.reg, "torn")
        with self.assertRaisesRegex(Error, "missing lease recovery request"):
            snapshot.save(self.home, self.home / "bad", 10)

    def test_batch_checks_the_submission_and_the_specific_lease_receipt(self):
        self._expired_claims(self.job)
        jobs.recover(self.reg, "recovered")
        rid = self.job + ".1"
        with self.reg.db:
            self.reg.db.execute("""INSERT INTO requests SELECT 'duplicate', hash, ?
                FROM requests WHERE key='task-A'""", (b"{}",))
        with self.assertRaisesRegex(Error, "ambiguous"):
            jobs.recovery_status(self.operator, "recovered")
        with self.assertRaisesRegex(Error, "ambiguous"):
            snapshot.save(self.home, self.home / "duplicate", 10)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='duplicate'")
        jobs.control(self.reg, self.job, "recheck", "check")
        self.assertEqual(jobs.work(self.reg, expect=self.job)["state"], "completed")
        # A manual reconciliation is another valid unknown receipt, not this batch.
        rec = self.reg.get("receipt", rid)
        rec["failure"] = "owner requested reconciliation"
        raw = encode(rec)
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind='receipt' AND ref=?",
                                (raw, digest(raw), rid))
        with self.assertRaisesRegex(Error, "different recovery evidence"):
            jobs.recovery_status(self.operator, "recovered")
        with self.assertRaisesRegex(Error, "different recovery evidence"):
            snapshot.save(self.home, self.home / "wrong-receipt", 10)

    def test_recovery_request_targets_only_an_existing_index(self):
        missing = self.home / "gone"
        for options in (["--read-only", "recover", "--status"], ["recover", "--status"], ["recover"]):
            self.cli(*options, "--key", "unknown", home=missing, code=3)
            self.assertFalse(missing.exists())

    @unittest.skipUnless(sys.platform == "linux", "Linux pipe behavior")
    def test_closed_recovery_output_is_not_a_reason_to_repeat_it(self):
        self._expired_claims(self.job)
        read, write = os.pipe()
        os.close(read)
        try:
            result = subprocess.run([sys.executable, "pos", "--timeout", "1", "recover", "--key", "lost"],
                                    input=b"", stdout=write, stderr=subprocess.PIPE, env=self.env, timeout=10)
        finally:
            os.close(write)
        self.assertEqual(result.returncode, 5)
        self.assertFalse(result.stderr)
        self.assertEqual(jobs.recovery_status(self.reg, "lost")["unknown"], [self.job])

    def test_lease_boundaries_and_explicit_recovery(self):
        start = 1_700_000_000_000
        node.control(self.reg, "configure", "three", {"max_workers": 3})
        short = jobs.submit(self.reg, self.ref, "short", 9, 2)["id"]
        long = jobs.submit(self.reg, self.ref, "long", 8, 30)["id"]
        held = jobs.submit(self.reg, self.ref, "held", 5, 10)["id"]
        jobs.control(self.reg, held, "pause", "hold")
        with patch.object(jobs, "now_ms", return_value=start) as clock:
            for job in (short, long, self.job):
                jobs.claim(self.reg, expect=job)
            jobs.control(self.operator, short, "pause", "ask-pause")
            jobs.control(self.operator, self.job, "cancel", "ask-cancel")
            for job, end in ((short, 7000), (long, 15000), (self.job, 15000)):
                for offset in (-1, 0, 1, end - 1, end, end + 1, 86_400_000):
                    with self.subTest(job=job, offset=offset):
                        clock.return_value = start + offset
                        lease = jobs.get(self.reg, job)["lease"]
                        self.assertEqual(lease["expires_ms"], start + end)
                        self.assertEqual(lease["expired"], offset < 0 or offset >= end)
            for offset, expected in ((6999, []), (7000, [short]), (14999, []),
                                     (15000, [self.job, long]), (86_400_000, [])):
                clock.return_value = start + offset
                result = jobs.recover(self.operator, f"at-{offset}")
                self.assertEqual(result["unknown"], sorted(expected))
            for job in (short, long, self.job):
                row = jobs.get(self.reg, job)
                self.assertEqual((row["state"], row["attempt"]), ("unknown", 1))
                self.assertEqual(self.reg.get("receipt", row["receipt"])["verification"], "unknown")
            self.assertEqual(jobs.get(self.reg, held)["state"], "paused")
            self.assertEqual(jobs.get(self.reg, held)["attempt"], 0)

    def test_lease_crossed_while_recording_a_step(self):
        start = 1_700_000_000_000
        job = jobs.submit(self.reg, self.ref, "long", 9, 30)["id"]
        cases = self.reg.payload(self.ref)["check"]["cases"]
        started = time.monotonic()
        with patch.object(jobs, "now_ms", return_value=start):
            row = jobs.claim(self.reg, expect=job)

        # The read under the write lock succeeds, then the clock jumps.
        for offset in (15000, -1):
            with self.subTest(offset=offset), patch.object(
                    jobs, "now_ms", side_effect=[start + 14999, start + offset]):
                with self.assertRaisesRegex(Error, "expired"):
                    jobs._save(self.reg, row, 0, cases[0], False, started)
        self.assertEqual(jobs.get(self.reg, job)["progress"]["completed"], 0)
        for index, (offset, end) in enumerate(((14999, 29999), (29998, 35000))):
            with patch.object(jobs, "now_ms", return_value=start + offset):
                self.assertFalse(jobs._save(self.reg, row, index, cases[index], False, started))
                self.assertEqual(jobs.get(self.reg, job)["lease"]["expires_ms"], start + end)
        # Roll back behind the last saved step while publishing a valid result.
        with patch.object(jobs, "now_ms", side_effect=[start + 29999, start + 29999, start + 29997]):
            with self.assertRaisesRegex(Error, "expired"), self.reg.db:
                self.reg.db.execute("BEGIN IMMEDIATE")
                jobs.finish(self.reg, row, "completed", None, digest(encode(cases)), started=started)
        self.assertIsNone(jobs.get(self.reg, job)["receipt"])
        with patch.object(jobs, "now_ms", return_value=start + 30000), self.reg.db:
            self.reg.db.execute("BEGIN IMMEDIATE")
            jobs.finish(self.reg, row, "completed", None, digest(encode(cases)), started=started)
        self.assertEqual(jobs.get(self.reg, job)["state"], "completed")

    def test_lease_expiry_at_publication_cannot_certify_or_acknowledge_a_stop(self):
        start = 1_700_000_000_000
        job = jobs.submit(self.reg, self.ref, "long", 9, 30)["id"]
        cases = self.reg.payload(self.ref)["check"]["cases"]
        started = time.monotonic()
        with patch.object(jobs, "now_ms", return_value=start):
            row = jobs.claim(self.reg, expect=job)
            for index, case in enumerate(cases):
                jobs._save(self.reg, row, index, case, False, started)
        with patch.object(jobs, "now_ms", side_effect=[start + 14999, start + 15000]):
            with self.assertRaisesRegex(Error, "expired"), self.reg.db:
                self.reg.db.execute("BEGIN IMMEDIATE")
                jobs.finish(self.reg, row, "failed", "late failure")
        for action in (None, "pause", "cancel"):
            if action:
                jobs.control(self.operator, job, action, "request-" + action)
            # A normal completion also rechecks the inputs under the lock.
            times = [start + 14999] * (1 if action else 2) + [start + 15000]
            with self.subTest(action=action), patch.object(jobs, "now_ms", side_effect=times):
                with self.assertRaisesRegex(Error, "expired"), self.reg.db:
                    self.reg.db.execute("BEGIN IMMEDIATE")
                    jobs.finish(self.reg, row, "completed", None, digest(encode(cases)), started=started)
            self.assertIsNone(jobs.get(self.reg, job)["receipt"])
        with patch.object(jobs, "now_ms", return_value=start - 1):
            self.assertEqual(jobs.recover(self.operator, "rolled-back")["unknown"], [job])
        with patch.object(jobs, "now_ms", return_value=start):
            with self.assertRaisesRegex(Error, "stale"), self.reg.db:
                jobs.finish(self.reg, row, "completed", None, digest(encode(cases)), started=started)
            outcome = jobs.outcome(self.operator, "long")
            self.assertEqual(outcome["attempt"]["completed"], 2)
            self.assertEqual(outcome["receipt"]["verification"], "unknown")

    def test_lease_grace_does_not_hide_a_failed_step_during_a_stop_request(self):
        start = 1_700_000_000_000
        verify = verification.verify_case

        def interrupt(*args):
            jobs.control(self.operator, target, action, action)
            clock.return_value = start + 10001
            return verify(*args)

        other = jobs.submit(self.reg, self.ref, "next", 6, 10)["id"]
        for target, action in ((self.job, "pause"), (other, "cancel")):
            with patch.object(jobs, "now_ms", return_value=start) as clock, \
                    patch.object(verification, "verify_case", interrupt):
                result = jobs.work(self.reg, expect=target)
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["progress"]["completed"], 0)
            self.assertEqual(self.reg.get("receipt", result["receipt"])["failure"], "verification over budget")
            status = jobs.control_status(self.operator, target, action)
            self.assertEqual(status["recorded_control"]["state"], action + "_requested")
        self.assertEqual(jobs.work(self.reg)["state"], "idle")

    def test_lease_alone_cannot_extend_the_worker_budget(self):
        # Keep wall time fixed, advance only the worker's elapsed timer.
        elapsed = 0
        timer = SimpleNamespace(monotonic=lambda: elapsed)

        def delayed(*args, **kwargs):
            nonlocal elapsed
            elapsed = delay
            return original(*args, **kwargs)

        for name, delay, state, steps in (("_save", 10.001, "failed", 0),
                                          ("_completion_error", 10.001, "failed", 2),
                                          ("_completion_error", 10, "completed", 2)):
            elapsed = 0
            original = getattr(jobs, name)
            job = jobs.submit(self.reg, self.ref, f"timer-{name}-{steps}-{state}", 9, 10)["id"]
            with self.subTest(name=name, delay=delay), patch.object(jobs, "time", timer), \
                    patch.object(jobs, "now_ms", return_value=1_700_000_000_000), \
                    patch.object(jobs, name, delayed):
                result = jobs.work(self.reg, expect=job)
                self.assertEqual(result["state"], state)
                self.assertEqual(result["progress"]["completed"], steps)
                failure = self.reg.get("receipt", result["receipt"])["failure"]
                self.assertEqual(failure, None if state == "completed" else "verification over budget")

    def test_expiry_does_not_blindly_requeue(self):
        claimed = self.abandoned_claim()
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
        self.assertIsNone(jobs.outcome(self.reg, "task-A")["receipt"])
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
        with patch.object(self.reg, "payload", side_effect=AssertionError("unexpected payload read")):
            self.assertEqual(jobs.work(self.reg), {"state": "idle"})
            self.assertEqual(jobs.get(self.reg, self.job)["attempt"], 0)
            self.assertEqual(scheduling.plan(self.reg, 10, 0)["candidates"][0]["reason"],
                             "source_unavailable")

    def test_source_removed_between_claim_and_read_is_an_explicit_failure(self):
        claim = jobs.claim

        def withdraw(reg, **kwargs):
            row = claim(reg, **kwargs)
            (self.home / "private.json").rename(self.home / "retired")
            return row

        with patch.object(jobs, "claim", side_effect=withdraw), patch.object(
                self.reg, "payload", side_effect=AssertionError("unexpected payload read")):
            result = jobs.work(self.reg)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["progress"]["completed"], 0)
        self.assertIn("source", self.reg.get("receipt", result["receipt"])["failure"])

    def test_removed_project_waits_without_reading_or_blocking_other_jobs(self):
        local = self.home / "extra"
        fixture(local)
        overlay = self.home / "private.json"
        prior = json.loads(overlay.read_bytes())
        newer = dict(prior[0], id="extra", version=subprocess.check_output(
            ["git", "-C", local, "rev-parse", "HEAD"], text=True).strip())
        overlay.write_bytes(encode([*prior, newer]))
        reg = Registry(self.home)
        self.addCleanup(reg.db.close)
        extra = study(reg, SimpleNamespace(project="extra", source=local, sample="test", timeout=20,
                                           oeal=Path(os.environ["OEAL_ROOT"]), key="more"))
        high = jobs.submit(reg, extra["asset"], "higher", 9, 20)["id"]
        self.assertEqual(self.cli("node", "plan")["selected"], high)
        overlay.write_bytes(encode(prior))
        with patch.object(reg, "payload", side_effect=AssertionError("unexpected payload read")):
            preview = scheduling.plan(reg, 1, 0)
            self.assertEqual(preview["selected"], self.job)
            self.assertTrue(preview["more"])
            self.assertEqual(preview["candidates"][0]["reason"], "source_unavailable")
            self.assertNotIn(b"extra", encode(preview))
            with self.assertRaises(Error):
                jobs.work(reg, expect=high)
            with self.assertRaises(Error):
                verification.replay(reg, extra["asset"])
        with patch.object(reg, "payload", wraps=reg.payload) as read:
            self.assertEqual(jobs.work(reg, expect=self.job)["state"], "completed")
            for item in read.call_args_list:
                self.assertNotIn(item.args[0], [extra["asset"], extra["source"]])
        self.assertEqual(jobs.get(reg, high)["attempt"], 0)
        self.assertIsNone(self.cli("node", "plan")["selected"])
        self.assertEqual(self.cli("worker")["state"], "idle")
        overlay.write_bytes(encode([*prior, newer]))
        self.assertEqual(self.cli("worker", "--expect", high)["state"], "completed")

    def test_invalid_high_priority_or_missing_proof_cannot_bypass_validation(self):
        higher = jobs.submit(self.reg, self.ref, "priority", 9, 10)["id"]
        old = jobs.get(self.reg, higher)["spec"]
        for raw, reason in ((b"{", "invalid_task"), (encode(dict(old, migration="Portable")), "invalid_task"),
                            (encode(dict(old, priority=8)), "submission_mismatch")):
            with self.reg.db:
                self.reg.db.execute("UPDATE jobs SET spec=? WHERE id=?", (raw, higher))
            preview = scheduling.plan(self.reg, 5, 0)
            self.assertEqual(preview["selected"], self.job)
            self.assertEqual(next(t["reason"] for t in preview["candidates"] if t["id"] == higher), reason)
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET spec=? WHERE id=?", (encode(old), higher))
            self.reg.db.execute("UPDATE requests SET response=? WHERE key='priority'", (b"{}",))
        self.assertEqual(scheduling.plan(self.reg, 1, 0)["candidates"][0]["reason"], "submission_mismatch")
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='priority'")
        self.assertEqual(jobs.work(self.reg)["id"], self.job)
        self.assertEqual(jobs.get(self.reg, higher)["attempt"], 0)

    def test_no_payload_or_no_registered_verifier_means_no_claim(self):
        with patch.dict(self.reg.caps):
            self.reg.caps.pop("pulse.verify")
            self.assertEqual(scheduling.plan(self.reg, 1, 0)["candidates"][0]["reason"],
                             "capability_unavailable")
            self.assertIsNone(jobs.claim(self.reg))
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='payload' AND ref=?", (self.ref,))
        self.assertEqual(self.cli("node", "plan")["candidates"][0]["reason"], "input_missing")
        self.assertEqual(self.cli("worker")["state"], "idle")
        self.assertEqual(jobs.get(self.reg, self.job)["attempt"], 0)

    def test_pending_attempt_cannot_self_certify(self):
        row = jobs.claim(self.reg)
        with self.assertRaises(Error), self.reg.db:
            jobs.finish(self.reg, row, "completed", None, started=time.monotonic())
        self.assertEqual(jobs.get(self.reg, self.job)["state"], "running")
        # Even if its specification was edited while running, the lease is
        # bound to the previously claimed input.
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET checkpoint='different'")
        with self.assertRaises(Error), self.reg.db:
            jobs.finish(self.reg, row, "failed", "late")

    def test_resume_one_from_submit_keeps_other_work_held_and_recovers_by_pin(self):
        ticket = jobs.submit(self.reg, self.ref, "first", 9, 20, receipt_id=self.original)
        other = jobs.submit(self.reg, self.ref, "second", 8, 20, receipt_id=self.original)
        job = ticket["id"]
        folder, home = self.home / "bundle", self.home / "restored"
        pin = snapshot.save(self.home, folder, 20)["sha256"]
        snapshot.restore(folder, pin, home, 20)
        copy = Registry(home, existing_only=True)
        self.addCleanup(copy.db.close)
        held = jobs.outcome(copy, ticket=other)
        self.assertEqual(held["task"]["state"], "node_held")
        wrong = dict(ticket, input_receipt="sim-" + "f" * 64)
        for invalid in (wrong, other):
            with self.assertRaises(Error) as caught:
                jobs.resume_one(copy, None, pin, "once", ticket=invalid)
            self.assertEqual(caught.exception.code, 4)
        self.assertEqual(jobs.get(copy, job)["attempt"], 0)
        raw = encode(dict(schema="pos.cli/1", ok=True, data=ticket))
        reply = self.cli("node", "resume-one", "--from-submit", "--from-snapshot", pin,
                         "--key", "once", home=home, stdin=raw)

        # A caller missing the reply and the grant key still has the original ticket and pin.
        reader = Registry(home, readonly=True)
        with closing(reader.db), patch.object(verification, "verify_case", side_effect=AssertionError):
            saved = jobs.outcome(reader, ticket=ticket, admission_snapshot=pin, recorded_cases=True)
        self.assertEqual(saved, jobs.outcome(copy, job=job, admission_key="once", recorded_cases=True))
        self.assertEqual(reply, dict(admission=saved["admission"], replayed=False, task=saved["task"]))
        self.assertEqual(saved["admission"]["attempt"], 1)
        self.assertEqual(saved["admission"]["snapshot"], pin)
        self.assertEqual(saved["admitted_attempt"], saved["attempt"])
        self.assertEqual(saved["task"]["state"], "completed")
        self.assertEqual(saved["task"]["progress"], dict(completed=2, total=2, reused=0))
        self.assertEqual(saved["receipt"]["id"], job + ".1")
        self.assertEqual(saved["receipt"]["verification"], "passed")
        self.assertIn(self.original, saved["receipt"]["result"])
        self.assertFalse(saved["recorded"]["recomputed"])
        self.assertEqual(saved["recorded"]["cases"], self.reg.payload(self.ref)["check"]["cases"])
        with self.assertRaises(Error):
            jobs.resume_one(copy, job, pin, "once")
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "once", ticket=wrong)
        self.assertEqual(jobs.resume_one(copy, None, pin, "once", ticket=ticket), dict(reply, replayed=True))
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "another", ticket=other)
        status = node.status(copy)
        self.assertTrue(status["policy"]["paused"])
        self.assertNotIn("initial_hold", status)
        self.assertEqual(jobs.work(copy), {"state": "idle"})
        self.assertEqual(jobs.outcome(copy, ticket=other), held)
        self.assertEqual(jobs.get(self.reg, job)["state"], "queued")
        self.assertEqual(snapshot.save(home, self.home / "next", 20)["counts"]["records"]["work.resume"], 1)
        original_hash = digest(encode(["resume-one/1", job, pin]))
        with self.assertRaisesRegex(Error, "key conflict"):
            copy._prior("once", original_hash)
        broken = dict(copy.get("snapshot.restore", pin), first_version="0" * 64)
        with copy.db:
            copy.db.execute("UPDATE records SET body=?,digest=? WHERE kind='snapshot.restore'",
                            (encode(broken), digest(encode(broken))))
        with self.assertRaises(Error):
            jobs.outcome(copy, ticket=ticket, admission_snapshot=pin)

    def _held_queue(self, *, sealed=False):
        folder, home = self.home / "bundle", self.home / "restored"
        pin = snapshot.save(self.home, folder, 20, record_exits=sealed)["sha256"]
        snapshot.restore(folder, pin, home, 20)
        copy = Registry(home, existing_only=True)
        self.addCleanup(copy.db.close)
        return copy, pin

    def test_first_claim_obeys_both_queue_orders_and_later_pauses(self):
        ticket = jobs.submit(self.reg, self.ref, "target", 8, 20, receipt_id=self.original)
        later = jobs.submit(self.reg, self.ref, "same", 8, 20, receipt_id=self.original)
        copy, pin = self._held_queue()
        self.assertEqual(node.status(copy)["initial_hold"]["first_job"], ticket["id"])
        self.assertIsNone(scheduling.plan(copy, 5, 0)["selected"])
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "one", ticket=later)
        with patch.object(node, "resource_reasons", return_value=["memory_below_reserve"]), \
                self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "one", ticket=ticket)
        new = jobs.submit(copy, self.ref, "higher", 9, 20, receipt_id=self.original)
        for blocked in (ticket, new):
            with self.assertRaises(Error):
                jobs.resume_one(copy, None, pin, "one", ticket=blocked)
        jobs.control(copy, new["id"], "cancel", "withdraw")
        jobs.control(copy, ticket["id"], "pause", "stop")
        jobs.control(copy, ticket["id"], "resume", "again")
        self.assertEqual(jobs.get(copy, ticket["id"])["state"], "node_held")
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "one", ticket=ticket)
        with copy.db:
            copy.db.execute("DELETE FROM requests WHERE key='stop'")
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "one", ticket=ticket)
        self.assertEqual(jobs.get(copy, ticket["id"])["attempt"], 0)
        self.assertFalse(copy.db.execute("SELECT 1 FROM requests WHERE key='one'").fetchone())

    def test_first_claim_cannot_skip_an_unattempted_content_only_head(self):
        ticket = jobs.submit(self.reg, self.ref, "same-priority", 7, 20, receipt_id=self.original)
        copy, pin = self._held_queue()
        self.assertNotIn("first_job", node.status(copy)["initial_hold"])
        jobs.control(copy, self.job, "cancel", "withdraw")
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "one", ticket=ticket)
        self.assertEqual(jobs.get(copy, ticket["id"])["attempt"], 0)

    def test_first_claim_cannot_assume_an_unwatched_worker_exited(self):
        jobs.work(self.reg, expect=self.job)
        ticket = jobs.submit(self.reg, self.ref, "target", 8, 20, receipt_id=self.original)
        copy, pin = self._held_queue()
        self.assertEqual(node.policy(copy)["watched"], [])
        self.assertEqual(copy.get("snapshot.restore", pin)["unconfirmed"], [self.job + ".1"])
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "one", ticket=ticket)
        self.assertEqual(jobs.get(copy, ticket["id"])["attempt"], 0)

    def test_missing_earlier_journal_blocks_single_claim_but_allows_recovery(self):
        jobs.work(self.reg, 1, expect=self.job)
        jobs.control(self.reg, self.job, "resume", "next")
        jobs.work(self.reg, expect=self.job)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE ref=? AND kind IN ('work.start','work.end')",
                                (self.job + ".1",))
        ticket = jobs.submit(self.reg, self.ref, "target", 8, 20, receipt_id=self.original)
        with patch.object(resources, "process_sample", return_value=dict(present=False)):
            copy, pin = self._held_queue()
            self.assertNotIn("first_job", node.status(copy)["initial_hold"])
            with self.assertRaisesRegex(Error, "incomplete worker history"):
                jobs.resume_one(copy, None, pin, "one", ticket=ticket)
        self.assertEqual(jobs.outcome(copy, ticket=ticket)["task"]["state"], "node_held")

    def test_first_claim_can_use_sealed_history_without_a_paused_task(self):
        previous = self._linux_pause()
        jobs.control(self.reg, previous, "resume", "confirm")
        self.cli("worker", "--expect", previous)
        ticket = jobs.submit(self.reg, self.ref, "target", 8, 20, receipt_id=self.original)
        copy, pin = self._held_queue(sealed=True)
        with patch("ecosystem.worker_lifetime.scope", return_value=[1, 1]):
            self.assertTrue(node.status(copy)["workers"][0]["exited_before_backup"])
            result = jobs.resume_one(copy, None, pin, "one", ticket=ticket)
        self.assertEqual(result["task"]["state"], "completed")
        self.assertEqual(result["admission"]["attempt"], 1)
        self.assertTrue(node.policy(copy)["paused"])

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_resume_one_checkpoint_key_cannot_replay_as_first_claim(self):
        copy, job, pin = self._paused_copy()
        ticket = jobs.outcome(copy, job=job)["submission"]
        reply = jobs.resume_one(copy, job, pin, "once")
        with self.assertRaises(Error):
            jobs.resume_one(copy, None, pin, "once", ticket=ticket)
        self.assertEqual(jobs.resume_one(copy, job, pin, "once"), dict(reply, replayed=True))

    def test_resume_one_requires_exactly_one_selector(self):
        from ecosystem.cli import parser

        command = parser()

        def parse(*selectors):
            return command.parse_args(["node", "resume-one", *selectors, "--from-snapshot", "a" * 64,
                                       "--key", "once"])

        self.assertEqual(parse(self.job).ref, self.job)
        self.assertTrue(parse("--from-submit").from_submit)
        for selectors in ([], [self.job, "--from-submit"], ["--from-submit", self.job]):
            with self.subTest(selectors=selectors):
                with self.assertRaises(Error) as caught:
                    parse(*selectors)
                self.assertEqual(caught.exception.code, 2)

    def test_open_tasks_pages_only_pending_work_but_counts_all_matches(self):
        done = jobs.submit(self.reg, self.ref, "done-private", 9, 20, receipt_id=self.original)
        part = jobs.submit(self.reg, self.ref, "the-paused-secret", 8, 20, receipt_id=self.original)
        cancelled = jobs.submit(self.reg, self.ref, "cancelled-private", 1, 20)
        jobs.work(self.reg, expect=done["id"])
        jobs.work(self.reg, 1, expect=part["id"])
        jobs.control(self.reg, cancelled["id"], "cancel", "stop-private")
        zero = dict(completed=0, total=2, reused=0)
        queued = dict(id=self.job, state="queued", input=self.ref, input_receipt=None,
                      attempt=None, receipt=None, progress=zero, evidence="checked")
        paused = dict(queued, id=part["id"], state="paused", input_receipt=self.original,
                      attempt=dict(id=part["id"] + ".1", state="paused"), progress=dict(zero, completed=1))
        items = sorted([queued, paused], key=lambda item: item["id"])
        expected = dict(schema="pos.open-tasks/1", scope="local-index", query="PWM", matched=4,
                        states=dict(completed=1, cancelled=1, queued=1, paused=1),
                        total=2, items=items, limit=50, offset=0, more=False)
        reader = Registry(self.home, readonly=True)
        with closing(reader.db):
            self.assertEqual(jobs.open_tasks(reader, "PWM"), expected)
            for offset in range(3):
                page = jobs.open_tasks(reader, "PWM", limit=1, offset=offset)
                self.assertEqual(page, dict(expected, limit=1, offset=offset, more=offset == 0,
                                            items=items[offset:offset + 1]))
            query = self.original.upper()
            self.assertEqual(jobs.open_tasks(reader, query),
                             dict(expected, query=query, matched=2, states=dict(completed=1, paused=1),
                                  total=1, items=[paused]))
            self.assertEqual(jobs.open_tasks(reader, part["id"][:16].upper())["items"], [paused])
            for needle in ("PWM%", "the-paused-secret"):
                self.assertEqual(jobs.open_tasks(reader, needle),
                                 dict(expected, query=needle, matched=0, states={}, total=0, items=[]))

    def test_open_tasks_distinguishes_requeue_from_last_unknown_attempt(self):
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        rid = self.job + ".1"

        def check(state, last, receipt):
            with patch.object(resources, "process_sample", side_effect=AssertionError):
                page = jobs.open_tasks(reader, self.job.upper())
            self.assertEqual(page["states"], {state: 1})
            expected = dict(id=self.job, state=state, input=self.ref, input_receipt=None,
                            attempt=dict(id=rid, state=last), receipt=receipt,
                            progress=dict(completed=0, total=2, reused=0), evidence="checked")
            self.assertEqual(page["items"], [expected])

        jobs.claim(self.reg, expect=self.job)
        check("running", "running", None)
        jobs.control(self.reg, self.job, "reconcile", "lost-private")
        unknown = dict(id=rid, execution="unknown", verification="unknown")
        check("unknown", "unknown", unknown)
        jobs.control(self.reg, self.job, "recheck", "recheck-private")
        check("queued", "unknown", unknown)
        node.control(self.reg, "pause", "hold-private")
        check("node_held", "unknown", unknown)

    def test_open_tasks_never_hides_broken_evidence_behind_a_closed_state(self):
        other = jobs.submit(self.reg, self.ref, "same-input", 6, 30, receipt_id=self.original)
        duplicate = jobs.submit(self.reg, self.ref, "duplicate", 1, 30)
        jobs.work(self.reg, expect=self.job)
        jobs.work(self.reg, expect=other["id"])
        jobs.control(self.reg, duplicate["id"], "cancel", "cancel-key")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        self.assertEqual(jobs.open_tasks(reader, "PWM")["total"], 0)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='receipt' AND ref IN (?,?)",
                                (self.original, self.job + ".1"))
            self.reg.db.execute("INSERT INTO requests SELECT 'other-key',hash,response FROM requests "
                                "WHERE key='duplicate'")
        page = jobs.open_tasks(reader, "PWM", limit=2)
        self.assertEqual(page["total"], 3)
        self.assertTrue(page["more"])
        self.assertEqual(page["states"], dict(completed=2, cancelled=1))
        items = page["items"] + jobs.open_tasks(reader, "PWM", limit=2, offset=2)["items"]
        self.assertEqual(items, sorted([dict(id=job, state=state, evidence="unconfirmed")
                                       for job, state in [(self.job, "completed"), (other["id"], "completed"),
                                                          (duplicate["id"], "cancelled")]],
                                      key=lambda entry: entry["id"]))

    def test_open_tasks_count_and_items_share_one_read_snapshot(self):
        jobs.submit(self.reg, self.ref, "second", 1, 20)
        self.assertEqual(self.reg.db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        original = jobs.latest_outcome

        def interleave(reg, row):
            if not node.policy(self.reg)["paused"]:
                node.control(self.reg, "pause", "while-reading")
            return original(reg, row)

        with patch.object(jobs, "latest_outcome", interleave):
            page = jobs.open_tasks(reader, "PWM")
        self.assertEqual(page["states"], {"queued": 2})
        self.assertEqual([r["state"] for r in page["items"]], ["queued", "queued"])
        self.assertFalse(reader.db.in_transaction)
        self.assertEqual(jobs.open_tasks(reader, "PWM")["states"], {"node_held": 2})

    def test_open_tasks_marks_legacy_running_attempt_unconfirmed(self):
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET state='running',attempt=1 WHERE id=?", (self.job,))
        self.assertEqual(jobs.open_tasks(self.reg, "PWM")["items"],
                         [dict(id=self.job, state="running", evidence="unconfirmed")])

    def test_open_tasks_does_not_treat_changed_references_as_a_negative_search(self):
        ticket = jobs.submit(self.reg, self.ref, "pinned", 9, 20, receipt_id=self.original)
        spec = jobs.get(self.reg, ticket["id"])["spec"]
        for changed, query in [(dict(spec, input="other@" + "e" * 64), "PWM"),
                               (dict(spec, input_receipt="sim-" + "e" * 64), self.original)]:
            with self.reg.db:
                self.reg.db.execute("UPDATE jobs SET spec=? WHERE id=?", (encode(changed), ticket["id"]))
            with self.assertRaisesRegex(Error, "cannot reliably exclude"):
                jobs.open_tasks(self.reg, query)
            self.assertEqual(jobs.open_tasks(self.reg, ticket["id"])["items"],
                             [dict(id=ticket["id"], state="queued", evidence="unconfirmed")])

    def test_open_tasks_never_hides_a_wrong_start_or_rolled_back_attempt(self):
        ticket = jobs.outcome(self.reg, job=self.job)["submission"]
        claimed = jobs.claim(self.reg, expect=self.job)
        jobs.control(self.reg, self.job, "cancel", "stop")
        self.assertTrue(jobs._requested_stop(self.reg, claimed, False))
        self.assertEqual(jobs.open_tasks(self.reg, "PWM")["total"], 0)
        start = self.reg.get("work.start", self.job + ".1")
        bad = encode(dict(start, id=self.job + ".2"))
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind='work.start'", (bad, digest(bad)))
        self.assertEqual(jobs.open_tasks(self.reg, "PWM")["items"],
                         [dict(id=self.job, state="cancelled", evidence="unconfirmed")])
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='work.start'")
            self.reg.db.execute("UPDATE jobs SET attempt=0,state='queued'")
        self.assertEqual(jobs.open_tasks(self.reg, "PWM")["items"],
                         [dict(id=self.job, state="queued", evidence="unconfirmed")])
        with self.assertRaisesRegex(Error, "already recorded"):
            jobs.outcome(self.reg, ticket=ticket)
        with self.assertRaisesRegex(Error, "already recorded"):
            jobs.claim(self.reg, ticket=ticket)
        self.assertEqual(jobs.get(self.reg, self.job)["attempt"], 0)

    def test_open_tasks_on_cli_is_explicit_and_read_only(self):
        expected = jobs.open_tasks(self.reg, "PWM")
        self.assertEqual(self.cli("tasks", "--open", "--query", "PWM"), expected)
        self.assertEqual(self.cli("--read-only", "tasks", "--query", "PWM"), [jobs.get(self.reg, self.job)])
        for query in ("", "  ", "p" * 257):
            with self.assertRaises(Error):
                jobs.open_tasks(self.reg, query)
        for size, offset in [(0, 0), (101, 0), (1, -1)]:
            with self.assertRaises(Error):
                jobs.open_tasks(self.reg, "PWM", size, offset)
        with self.reg.db:
            self.reg.db.execute("UPDATE jobs SET spec=?", (encode({"input": None}),))
        with self.assertRaises(Error):
            jobs.open_tasks(self.reg, "PWM")
