"""One-use permission for an exact, paused simulation on the original node."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import checkpoint, jobs, node, resources, snapshot, verification
from ecosystem.core import Error, Registry, encode
from ecosystem.study import study
from ecosystem.tests.test_registry import Local
from ecosystem.tests.test_study import fixture


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires the pinned OEAL model")
@unittest.skipIf(resources.psutil is None, "requires process observation")
class Checkpoint(Local):
    @classmethod
    def setUpClass(cls):
        # Run the model and the first worker once. Each test gets a separate
        # database with a real exited worker and no permissions issued yet.
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        home = Path(tmp.name)
        local = home / "frames"
        fixture(local)
        env = {**os.environ, "POS_HOME": str(home)}
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", local],
                       env=env, check=True, capture_output=True, timeout=30)
        cls.seed = Registry(home)
        cls.addClassCleanup(cls.seed.db.close)
        args = SimpleNamespace(project="frames", source=local, sample="test", timeout=20,
                               oeal=Path(os.environ["OEAL_ROOT"]), key="model")
        result = study(cls.seed, args)
        ticket = jobs.submit(cls.seed, result["asset"], "target", 1, 20, receipt_id=result["receipt"])
        subprocess.run([sys.executable, "pos", "worker", "--expect", ticket["id"], "--max-steps", "1"],
                       env=env, check=True, capture_output=True, timeout=30)

    def setUp(self):
        super().setUp()
        self.seed.db.backup(self.reg.db)
        (self.home / "private.json").write_bytes((self.seed.home / "private.json").read_bytes())
        self.reg.db.close()
        self.reg = Registry(self.home, existing_only=True)
        self.addCleanup(self.reg.db.close)
        self.before = jobs.outcome(self.reg, "target")
        self.ticket = self.before["submission"]
        self.job = self.ticket["id"]
        self.assertEqual(self.before["attempt"]["state"], "paused")
        self.assertEqual(self.before["attempt"]["completed"], 1)

    def issue(self, key, ticket=None):
        if ticket is None:
            ticket = self.ticket
        checked = checkpoint.preview(self.reg, ticket)
        return checkpoint.grant(self.reg, ticket, checked["expected"], key)

    def test_evidence_follows_one_attempt_including_its_worker_and_existing_cases(self):
        permit = self.issue("permit")["id"]
        old = node.status(self.reg, attempt=self.job + ".1")["requested_worker"]
        plain = checkpoint.status(self.reg, permit)
        for field in ("paused_worker", "claimed_worker", "recorded"):
            self.assertNotIn(field, plain)
        index = self.home / "registry.db"
        before = index.read_bytes()
        paused = self.cli("--read-only", "checkpoint", "status", "--grant", permit, "--evidence")
        self.assertEqual(paused, dict(plain, paused_worker=old, claimed_worker=None, recorded=None))
        self.assertIs(paused["paused_worker"]["present"], False)
        self.assertEqual(index.read_bytes(), before)
        self.cli("checkpoint", "run", permit)
        current = checkpoint.status(self.reg, permit)
        saved = jobs.outcome(self.reg, "target", recorded_cases=True)
        worker = node.status(self.reg, attempt=saved["attempt"]["id"])["requested_worker"]
        before = index.read_bytes()
        result = self.cli("--read-only", "checkpoint", "status", "--key", "permit", "--evidence")
        self.assertEqual(result, dict(current, paused_worker=None, claimed_worker=worker,
                                      recorded=saved["recorded"]))
        self.assertIs(result["claimed_worker"]["present"], False)
        self.assertFalse(result["recorded"]["recomputed"])
        self.assertEqual(result["claimed_worker"]["recorded_pid"], result["claimed_attempt"]["pid"])
        self.assertEqual(result["claimed_worker"]["attempt"], result["claimed_receipt"]["id"])
        self.assertEqual(index.read_bytes(), before)
        with patch.object(Registry, "payload", side_effect=AssertionError), \
                patch.object(verification, "verify_case", side_effect=AssertionError):
            self.assertEqual(checkpoint.status(self.reg, permit, evidence=True), result)
        # A stale in-memory catalog must not authorize the saved numbers.
        (self.home / "private.json").write_bytes(b"[]")
        with self.assertRaisesRegex(Error, "source unavailable"):
            checkpoint.status(self.reg, permit, evidence=True)
        self.assertEqual(checkpoint.status(self.reg, permit), current)

    def test_evidence_neither_switches_to_a_new_grant_nor_hides_an_unknown_process(self):
        withdrawn = self.issue("withdrawn")["id"]
        checkpoint.revoke(self.reg, withdrawn)
        live = self.issue("live")["id"]
        with patch.object(resources, "psutil", None):
            result = checkpoint.status(self.reg, live, evidence=True)
            self.assertIsNone(result["paused_worker"]["present"])
        node.control(self.reg, "pause", "stop")
        with patch.object(node, "requested_worker", side_effect=AssertionError):
            for grant, state in ((withdrawn, "revoked"), (live, "stale")):
                result = checkpoint.status(self.reg, grant, evidence=True)
                self.assertEqual(result["state"], state)
                for field in ("paused_worker", "claimed_worker", "recorded"):
                    self.assertIsNone(result[field])
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)

    def test_evidence_does_not_mix_a_pause_and_a_concurrent_claim(self):
        permit = self.issue("permit")["id"]
        self.reg.db.execute("PRAGMA journal_mode=WAL")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        original = node.requested_worker

        def interleave(reg, ref):
            self.assertEqual(checkpoint.run(self.reg, permit)["state"], "claimed")
            return original(reg, ref)

        with patch.object(node, "requested_worker", interleave):
            paused = checkpoint.status(reader, permit, evidence=True)
        self.assertEqual(paused["state"], "granted")
        self.assertEqual(paused["paused_worker"]["attempt"], self.job + ".1")
        self.assertIsNone(paused["claimed_worker"])
        self.assertIsNone(paused["recorded"])
        later = checkpoint.status(reader, permit, evidence=True)
        self.assertEqual(later["state"], "claimed")
        self.assertEqual(later["claimed_worker"]["attempt"], self.job + ".2")
        self.assertIs(later["claimed_worker"]["present"], True)
        self.assertIsNone(later["paused_worker"])
        self.assertEqual(len(later["recorded"]["cases"]), 2)

    def test_find_pages_all_grants_for_one_job_in_issue_order_without_writes(self):
        # Neither sorting the random IDs nor grouping by job preserves issue order.
        with patch.object(checkpoint.secrets, "token_hex", side_effect=[c * 64 for c in "f1c"]):
            revoked = self.issue("private-first")
            checkpoint.revoke(self.reg, revoked["id"])
            stale = self.issue("private-second")
            node.control(self.reg, "configure", "limits", {"max_workers": 1})
            live = self.issue("private-third")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        index = self.home / "registry.db"
        before = index.read_bytes()
        result = checkpoint.find(reader, "PwM")
        self.assertEqual(result["schema"], "pos.checkpoint-list/1")
        self.assertEqual((result["query"], result["limit"], result["offset"]), ("PwM", 50, 0))
        self.assertIs(result["more"], False)
        rows = result["items"]
        self.assertEqual([row["id"] for row in rows], [g["id"] for g in (revoked, stale, live)])
        self.assertEqual([row["state"] for row in rows], ["revoked", "stale", "granted"])
        for row in rows:
            self.assertEqual((row["job"], row["attempt"], row["task_state"]), (self.job, 1, "paused"))
            self.assertEqual(row["input"], self.ticket["input"])
            self.assertEqual(row["input_receipt"], self.ticket["input_receipt"])
        for secret in (b"private-", b'"target"', b'"key"'):
            self.assertNotIn(secret, encode(result))

        page = self.cli("--read-only", "checkpoint", "find", "--query", "PwM", "--limit", "1",
                        "--offset", "1")
        self.assertEqual((page["limit"], page["offset"], page["items"]), (1, 1, rows[1:2]))
        self.assertIs(page["more"], True)
        last = checkpoint.find(reader, "PwM", limit=1, offset=2)
        self.assertEqual(last["items"], rows[2:])
        self.assertIs(last["more"], False)
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)

        checkpoint.run(self.reg, live["id"])
        claimed, = checkpoint.find(reader, live["id"][2:18].upper(), limit=1)["items"]
        self.assertEqual((claimed["id"], claimed["state"], claimed["task_state"], claimed["attempt"]),
                         (live["id"], "claimed", "completed", 1))

    def test_find_matches_only_literal_reference_substrings_and_requires_an_index(self):
        self.assertEqual(checkpoint.find(self.reg, "PWM")["items"], [])
        grant = self.issue("private-permit")
        for query in (self.job[:15].upper(), "LsE@", self.ticket["input_receipt"][:15].upper()):
            with self.subTest(query=query):
                row, = checkpoint.find(self.reg, query)["items"]
                self.assertEqual(row["id"], grant["id"])
        for query in ("%", "_", ".*", "private-permit", "target", "granted", "paused",
                      "input_receipt", grant["expected"], grant["version"], "x" * 256):
            with self.subTest(query=query):
                empty = checkpoint.find(self.reg, query)
                self.assertEqual(empty["items"], [])
                self.assertIs(empty["more"], False)
        for query in ("", " \t\n", "x" * 257):
            with self.subTest(query=query), self.assertRaises(Error):
                checkpoint.find(self.reg, query)
        for limit, offset in ((0, 0), (101, 0), (True, 0), (1, -1), (1, 2**31)):
            with self.subTest(limit=limit, offset=offset), self.assertRaises(Error):
                checkpoint.find(self.reg, "PWM", limit, offset)
        absent = self.home / "absent"
        self.cli("--read-only", "checkpoint", "find", "--query", "PWM", code=3, home=absent)
        self.assertFalse(absent.exists())

    def test_find_keeps_ambiguous_matches_together_across_a_concurrent_node_pause(self):
        one = self.issue("first")
        second = jobs.submit(self.reg, self.ticket["input"], "another", 2, 20,
                             receipt_id=self.ticket["input_receipt"])
        jobs.work(self.reg, 1, expect=second["id"])
        two = self.issue("second", second)
        self.reg.db.execute("PRAGMA journal_mode=WAL")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        original = checkpoint._status

        def interleave(reg, data, **kwargs):
            result = original(reg, data, **kwargs)
            if data["id"] == one["id"]:
                node.control(self.reg, "pause", "owner")
            return result

        with patch.object(checkpoint, "_status", interleave):
            page = checkpoint.find(reader, self.ticket["input_receipt"])
        self.assertEqual(page["total"], 2)
        self.assertNotIn("selected", page)
        self.assertEqual([(i["job"], i["state"]) for i in page["items"]],
                         [(one["job"], "granted"), (two["job"], "granted")])
        current = checkpoint.find(reader, "PWM")
        self.assertEqual([i["state"] for i in current["items"]], ["stale", "stale"])
        self.assertEqual(node.status(self.reg)["tasks"], {"paused": 2})

    def test_find_uses_one_checked_submission_per_job_and_never_caches_across_reads(self):
        for index in range(3):
            checkpoint.revoke(self.reg, self.issue(f"earlier-{index}")["id"])
        self.issue("now")
        with patch.object(jobs, "submitted_job", wraps=jobs.submitted_job) as read:
            self.assertEqual(checkpoint.find(self.reg, "pwm")["total"], 4)
            read.assert_called_once()
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='target'")
        with self.assertRaises(Error):
            checkpoint.find(self.reg, "pwm")

    def test_find_cannot_report_a_unique_match_if_either_grant_record_is_missing(self):
        old = self.issue("earlier")
        node.control(self.reg, "configure", "limits", {"max_workers": 1})
        self.issue("intact")
        proof = self.reg.get("work.grant", old["id"])
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='work.grant' AND ref=?", (old["id"],))
        with self.assertRaises(Error):
            checkpoint.find(self.reg, "PWM", limit=1)
        with self.reg.db:
            self.reg._store("work.grant", old["id"], proof)
            self.reg.db.execute("DELETE FROM requests WHERE key='earlier'")
        with self.assertRaises(Error):
            checkpoint.find(self.reg, "PWM", limit=1)

    def test_find_rejects_incomplete_revocation_evidence(self):
        revoked = self.issue("revoked")
        checkpoint.revoke(self.reg, revoked["id"])
        self.issue("active")
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='work.grant-revoke' AND ref=?",
                                (revoked["id"],))
        with self.assertRaises(Error):
            checkpoint.find(self.reg, self.job)

    def test_exact_ticket_and_pause_required_and_replay_cannot_undo_revocation(self):
        wrong = dict(self.ticket, input_receipt="sim-" + "a" * 64)
        plain = jobs.submit(self.reg, self.ticket["input"], "plain", 1, 20)
        self.assertEqual(jobs.work(self.reg, 1, expect=plain["id"])["state"], "paused")
        expected = checkpoint.preview(self.reg, self.ticket)["expected"]
        for ticket, token in ((wrong, expected), (plain, expected), (self.ticket, "0" * 64),
                              (self.ticket, True)):
            with self.subTest(ticket=ticket, token=token), self.assertRaises(Error):
                checkpoint.grant(self.reg, ticket, token, "permit")
        with self.assertRaises(Error):
            checkpoint.status(self.reg, key="permit")
        grant = self.issue("permit")
        self.assertEqual(grant["job"], self.job)
        self.assertEqual(grant["attempt"], 1)
        self.assertEqual(grant["input"], self.ticket["input"])
        self.assertEqual(grant["input_receipt"], self.ticket["input_receipt"])
        self.assertEqual(grant["generation"], node.policy(self.reg)["generation"])
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        current = checkpoint.status(reader, key="permit")
        self.assertEqual(current, checkpoint.status(reader, grant["id"]))
        self.assertEqual(current["grant"], grant)
        self.assertEqual(current["state"], "granted")
        self.assertIsNone(current["claimed_attempt"])
        self.assertIsNone(current["claimed_receipt"])
        with self.assertRaises(Error):
            checkpoint.grant(self.reg, wrong, expected, "permit")
        revoked = checkpoint.revoke(self.reg, grant["id"])
        self.assertFalse(revoked["replayed"])
        self.assertEqual(revoked["state"], "revoked")
        self.assertEqual(checkpoint.grant(self.reg, self.ticket, expected, "permit"), grant)
        self.assertTrue(checkpoint.revoke(self.reg, grant["id"])["replayed"])
        with self.assertRaises(Error):
            checkpoint.run(self.reg, grant["id"])
        self.assertEqual(checkpoint.status(reader, key="permit")["state"], "revoked")
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)

    def test_cli_read_only_recovery_and_independent_grants_survive_worker_turnover(self):
        envelope = encode(dict(ok=True, schema="pos.cli/1", data=self.ticket))
        review = self.cli("--read-only", "checkpoint", "preview", stdin=envelope)
        self.assertEqual(review["attempt"], self.before["attempt"])
        issue = ("checkpoint", "grant", "--expect", review["expected"], "--key", "permit")
        self.cli("--read-only", *issue, stdin=envelope, code=4)
        self.cli(*issue, stdin=envelope)
        saved = self.cli("--read-only", "checkpoint", "status", "--key", "permit")
        first = saved["grant"]["id"]
        self.assertNotIn(b"permit", encode(saved))
        second = jobs.submit(self.reg, self.ticket["input"], "another", 2, 20,
                             receipt_id=self.ticket["input_receipt"])
        self.cli("worker", "--expect", second["id"], "--max-steps", "1")
        earlier = self.before["attempt"]
        info = self.cli("--read-only", "node", "status", "--attempt", earlier["id"])
        self.assertNotIn(earlier["id"], [w["attempt"] for w in info["workers"]])
        self.assertEqual(info["requested_worker"], dict(attempt=earlier["id"], recorded_pid=earlier["pid"],
                                                        present=False, rss_bytes=None))
        self.assertTrue(info["accepting"])
        with patch.object(resources, "process_sample", wraps=resources.process_sample) as observe:
            watched = node.status(self.reg, attempt=second["id"] + ".1")
            self.assertEqual(watched["requested_worker"], watched["workers"][0])
            observe.assert_called_once()
        with patch.object(resources, "psutil", None):
            self.assertIsNone(node.status(self.reg, attempt=earlier["id"])["requested_worker"]["present"])
        for invalid in (self.job, "123", self.job + ".0", self.job + ".2"):
            with self.assertRaises(Error):
                node.status(self.reg, attempt=invalid)
        with self.assertRaises(Error):
            self.issue("duplicate")
        other = self.issue("other", second)
        self.assertEqual(checkpoint.status(self.reg, first), saved)
        self.cli("--read-only", "checkpoint", "run", first, code=4)
        absent = self.home / "absent"
        self.cli("node", "status", "--attempt", earlier["id"], code=3, home=absent)
        self.cli("checkpoint", "run", first, code=3, home=absent)
        self.assertFalse(absent.exists())
        result = self.cli("checkpoint", "run", first)
        self.assertFalse(result.pop("replayed"))
        self.assertEqual(result["claimed_receipt"]["verification"], "passed")
        self.assertEqual(self.cli("checkpoint", "status", "--grant", first), result)
        self.assertEqual(checkpoint.status(self.reg, other["id"])["state"], "granted")
        self.assertEqual(checkpoint.run(self.reg, other["id"])["claimed_attempt"]["reused"], 1)
        snapshot.save(self.home, self.home / "both", 20)

    def test_owner_controls_invalidate_grants_even_when_settings_match(self):
        first = self.issue("first")
        node.control(self.reg, "pause", "pause")
        with self.assertRaises(Error):
            self.issue("second")
        node.control(self.reg, "resume", "resume")
        second = self.issue("second")
        node.control(self.reg, "configure", "config", {"max_workers": 1})
        for grant in (first, second):
            self.assertEqual(checkpoint.status(self.reg, grant["id"])["state"], "stale")
            with self.assertRaises(Error):
                checkpoint.run(self.reg, grant["id"])
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)

    def test_review_must_precede_the_exact_pause_and_all_revocations(self):
        def token():
            return checkpoint.preview(self.reg, self.ticket)["expected"]

        first = token()
        jobs.control(self.reg, self.job, "resume", "resume")
        jobs.control(self.reg, self.job, "pause", "pause")
        second = token()
        self.assertNotEqual(first, second)
        node.control(self.reg, "configure", "limits", {"max_workers": 1})
        third = token()
        self.assertNotEqual(second, third)
        accepted = checkpoint.grant(self.reg, self.ticket, third, "once")
        checkpoint.revoke(self.reg, accepted["id"])
        current = token()
        for obsolete in (first, second, third):
            self.assertNotEqual(obsolete, current)
            with self.assertRaisesRegex(Error, "stale checkpoint preview"):
                checkpoint.grant(self.reg, self.ticket, obsolete, "pending")
        with self.assertRaisesRegex(Error, "key conflict"):
            checkpoint.grant(self.reg, self.ticket, current, "once")
        self.assertEqual(checkpoint.grant(self.reg, self.ticket, third, "once"), accepted)
        fresh = checkpoint.grant(self.reg, self.ticket, current, "pending")
        self.assertEqual(checkpoint.status(self.reg, fresh["id"])["state"], "granted")

    def test_missing_manual_pause_after_resume_cannot_restore_previous_grant(self):
        grant = self.issue("permit")["id"]
        jobs.control(self.reg, self.job, "resume", "resume")
        jobs.control(self.reg, self.job, "pause", "pause")
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='pause'")
        self.assertEqual(checkpoint.status(self.reg, grant)["state"], "stale")
        with self.assertRaises(Error):
            checkpoint.run(self.reg, grant)

    def test_lost_node_hold_cannot_fall_back_to_an_open_policy(self):
        grant = self.issue("permit")["id"]
        held = node.control(self.reg, "pause", "hold")["policy"]
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='node.policy' AND ref=?",
                                (f"{held['generation']:020d}",))
        for operation in (checkpoint.run, checkpoint.status):
            with self.assertRaises(Error):
                operation(self.reg, grant)
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "invalid", 20)
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)

    def test_older_unresolved_worker_of_the_same_job_cannot_overlap(self):
        node.control(self.reg, "configure", "capacity", {"max_workers": 2})
        other = jobs.submit(self.reg, self.ticket["input"], "another", 2, 20,
                            receipt_id=self.ticket["input_receipt"])
        job = other["id"]
        jobs.claim(self.reg, expect=job)
        jobs.control(self.reg, job, "reconcile", "lost")
        jobs.control(self.reg, job, "recheck", "again")
        self.cli("worker", "--expect", job, "--max-steps", "1")
        permit = self.issue("permit", other)
        self.assertTrue(node.admitted(self.reg))
        with self.assertRaisesRegex(Error, "previous worker"):
            checkpoint.run(self.reg, permit["id"])
        self.assertEqual(checkpoint.status(self.reg, key="permit")["state"], "granted")

    @unittest.skipUnless(sys.platform == "linux", "Linux PID namespaces")
    def test_copy_without_lifetime_evidence_and_failed_lock_creation_do_not_spend_a_grant(self):
        # The seed worker exited. Its lock is deliberately absent in this copy.
        key = self.issue("permit")["id"]
        ref = self.job + ".1"
        self.assertIn("worker_lock", self.reg.get("work.start", ref))
        lock = self.home / "worker.lock"
        with patch("ecosystem.worker_lifetime.scope", return_value=[-1, -1]):
            view = node.status(self.reg, attempt=ref)
            self.assertIsNone(view["requested_worker"]["present"])
            self.assertIn("worker_limit", view["blocked_by"])
            with self.assertRaisesRegex(Error, "previous worker"):
                checkpoint.run(self.reg, key)
            self.assertFalse(lock.exists())
        # Back in the same namespace a real PID check suffices, but a new
        # worker needs its own safe lock before committing work.start.
        lock.write_bytes(b"unrelated")
        self.cli("checkpoint", "run", key, code=4)
        self.assertEqual(lock.read_bytes(), b"unrelated")
        self.assertEqual(checkpoint.status(self.reg, key)["state"], "granted")
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)
        lock.unlink()
        result = self.cli("checkpoint", "run", key)
        self.assertEqual(result["claimed_attempt"]["reused"], 1)
        self.assertEqual(result["claimed_receipt"]["verification"], "passed")
        with patch("ecosystem.worker_lifetime.scope", return_value=[-1, -1]):
            view = node.status(self.reg, attempt=self.job + ".2")
            self.assertIs(view["requested_worker"]["present"], False)

    def test_lost_issue_request_cannot_turn_a_replay_into_new_permission(self):
        self.issue("permit")
        node.control(self.reg, "configure", "config", {"max_workers": 2})
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='permit'")
        with self.assertRaises(Error):
            self.issue("permit")
        self.assertEqual(len(list(self.reg.records("work.grant", ""))), 1)
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "invalid", 20)

    def test_earlier_embedded_worker_may_still_be_running_outside_watch_list(self):
        other = jobs.submit(self.reg, self.ticket["input"], "embedded", 2, 20,
                            receipt_id=self.ticket["input_receipt"])
        job = other["id"]
        self.assertEqual(jobs.work(self.reg, 1, expect=job)["state"], "paused")
        jobs.control(self.reg, job, "resume", "resume")
        script = """import sys
from ecosystem import jobs
from ecosystem.core import Registry, directory
reg = Registry(directory())
row = jobs.claim(reg, expect=sys.argv[1], one_shot=True)
jobs.control(reg, sys.argv[1], "pause", "hold")
jobs._run(reg, row, 2, False)
"""
        subprocess.run([sys.executable, "-c", script, job], capture_output=True, check=True,
                       env={**os.environ, "POS_HOME": str(self.home)}, timeout=30)
        self.assertNotIn(job + ".1", node.policy(self.reg)["watched"])
        self.assertTrue(node.admitted(self.reg))
        grant = self.issue("permit", other)
        with self.assertRaisesRegex(Error, "previous worker"):
            checkpoint.run(self.reg, grant["id"])
        self.assertEqual(jobs.get(self.reg, job)["attempt"], 2)

    def test_missing_half_of_revocation_can_never_reopen_a_grant(self):
        grant = self.issue("permit")["id"]
        checkpoint.revoke(self.reg, grant)
        new = self.issue("new")["id"]
        self.assertNotEqual(grant, new)
        snapshot.save(self.home, self.home / "valid", 20)
        for kind in ("work.grant-use", "work.grant-revoke"):
            with self.subTest(kind=kind):
                original = self.reg.get(kind, grant)
                with self.reg.db:
                    self.reg.db.execute("DELETE FROM records WHERE kind=? AND ref=?", (kind, grant))
                for operation in (checkpoint.status, checkpoint.run, checkpoint.revoke):
                    with self.assertRaises(Error):
                        operation(self.reg, grant)
                with self.assertRaises(Error):
                    snapshot.save(self.home, self.home / kind, 20)
                with self.reg.db:
                    self.reg._store(kind, grant, original)
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)

    def test_claim_and_snapshot_require_both_original_and_restored_steps(self):
        grant = self.issue("permit")["id"]
        checkpoint.run(self.reg, grant)
        for kind, ref in (("work.step", self.job + ".1.0"), ("work.end", self.job + ".1"),
                          ("work.start", self.job + ".2"), ("work.grant-use", grant)):
            with self.subTest(kind=kind):
                original = self.reg.get(kind, ref)
                with self.reg.db:
                    self.reg.db.execute("DELETE FROM records WHERE kind=? AND ref=?", (kind, ref))
                with self.assertRaises(Error):
                    checkpoint.status(self.reg, grant)
                with self.assertRaises(Error):
                    snapshot.save(self.home, self.home / kind, 20)
                with self.reg.db:
                    self.reg._store(kind, ref, original)

    def test_exit_and_admission_checked_before_claiming_only_the_granted_job(self):
        # A spare worker slot alone cannot authorize overlap with the prior attempt.
        node.control(self.reg, "configure", "capacity", {"max_workers": 2})
        permit = self.issue("permit")["id"]
        jobs.submit(self.reg, self.ticket["input"], "urgent", 9, 20)
        other = jobs.outcome(self.reg, "urgent")
        for present in (True, None):
            with patch.object(resources, "process_sample", return_value={"present": present}), \
                    self.assertRaises(Error):
                checkpoint.run(self.reg, permit)
        with patch.object(node, "admitted", return_value=False), self.assertRaises(Error):
            checkpoint.run(self.reg, permit)
        with patch("ecosystem.attempts._restore", return_value=[]), self.assertRaises(Error):
            checkpoint.run(self.reg, permit)
        self.assertEqual(checkpoint.status(self.reg, permit)["state"], "granted")
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)
        with patch.object(verification, "verify_case", wraps=verification.verify_case) as verify:
            done = checkpoint.run(self.reg, permit)
            self.assertFalse(done["replayed"])
            self.assertEqual(done["state"], "claimed")
            self.assertEqual(done["claimed_attempt"]["reused"], 1)
            self.assertEqual(done["claimed_receipt"]["verification"], "passed")
            self.assertEqual(checkpoint.run(self.reg, permit), dict(done, replayed=True))
            verify.assert_called_once()
        with self.assertRaises(Error):
            checkpoint.revoke(self.reg, permit)
        self.assertEqual(jobs.outcome(self.reg, "urgent"), other)

    def test_missing_source_receipt_after_grant_does_not_consume_the_checkpoint(self):
        permit = self.issue("permit")["id"]
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='receipt' AND ref=?",
                                (self.ticket["input_receipt"],))
        with patch.object(verification, "verify_case", side_effect=AssertionError), \
                self.assertRaises(Error):
            checkpoint.run(self.reg, permit)
        self.assertEqual(jobs.outcome(self.reg, "target"), self.before)
        with self.assertRaises(Error):
            snapshot.save(self.home, self.home / "invalid", 20)

    def test_restored_copy_and_a_fresh_pause_cannot_use_the_old_permission(self):
        permit = self.issue("permit")["id"]
        folder, home = self.home / "saved", self.home / "copy"
        pin = snapshot.save(self.home, folder, 20)["sha256"]
        snapshot.restore(folder, pin, home, 20)
        copy = Registry(home)
        self.addCleanup(copy.db.close)
        self.assertEqual(checkpoint.status(copy, permit)["state"], "stale")
        node.control(copy, "resume", "reopen")
        self.assertEqual(checkpoint.status(self.reg, permit)["state"], "granted")
        jobs.control(self.reg, self.job, "resume", "allow")
        jobs.control(self.reg, self.job, "pause", "hold-again")
        for reg in (copy, self.reg):
            with self.subTest(home=reg.home):
                self.assertEqual(checkpoint.status(reg, key="permit")["state"], "stale")
                with self.assertRaises(Error):
                    checkpoint.run(reg, permit)
                self.assertEqual(jobs.get(reg, self.job)["attempt"], 1)

    def test_lost_claim_remains_unknown_even_after_a_successful_recheck(self):
        permit = self.issue("permit")["id"]
        script = """import sys
from ecosystem import checkpoint, jobs
from ecosystem.core import Registry, directory
jobs._run = lambda *args, **kwargs: sys.exit(17)
checkpoint.run(Registry(directory()), sys.argv[1])
"""
        lost = subprocess.run([sys.executable, "-c", script, permit], capture_output=True,
                              env={**os.environ, "POS_HOME": str(self.home)}, timeout=30)
        self.assertEqual(lost.returncode, 17, lost)
        replay = checkpoint.run(self.reg, permit)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["claimed_attempt"]["state"], "running")
        self.assertIsNone(replay["claimed_receipt"])
        pending = checkpoint.status(self.reg, permit, evidence=True)
        self.assertIsNone(pending["recorded"])
        self.assertIs(pending["claimed_worker"]["present"], False)
        jobs.control(self.reg, self.job, "reconcile", "lost")
        unknown = jobs.outcome(self.reg, "target")
        self.assertEqual(unknown["receipt"]["execution"], "unknown")
        jobs.control(self.reg, self.job, "recheck", "again")
        self.assertEqual(jobs.work(self.reg, expect=self.job)["state"], "completed")
        read = checkpoint.status(self.reg, key="permit")
        self.assertEqual(read["task"]["receipt"], self.job + ".3")
        self.assertEqual(read["claimed_attempt"], unknown["attempt"])
        self.assertEqual(read["claimed_receipt"], unknown["receipt"])
        evidence = checkpoint.status(self.reg, permit, evidence=True)
        self.assertEqual(evidence["claimed_worker"]["attempt"], self.job + ".2")
        self.assertIsNone(evidence["recorded"])
        self.assertIsNone(evidence["paused_worker"])
        self.assertEqual(checkpoint.run(self.reg, permit), dict(read, replayed=True))
