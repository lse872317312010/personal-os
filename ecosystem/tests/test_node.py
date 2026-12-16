"""One-index admission and observation. No device, service or remote account."""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import cli, jobs, node, resources, snapshot, verification
from ecosystem.core import Error, Registry, encode
from ecosystem.study import study
from ecosystem.tests.test_registry import Local
from ecosystem.tests.test_study import fixture


class Policy(Local):
    def test_cold_status_works_without_site_packages_or_initialization(self):
        home = self.home / "empty"
        proc = subprocess.run([sys.executable, "-S", "-B", "pos", "--read-only", "node", "status"],
                              capture_output=True, check=True, env={**os.environ, "POS_HOME": str(home)})
        info = json.loads(proc.stdout)["data"]
        self.assertFalse(info["accepting"])
        self.assertEqual(info["blocked_by"], ["index_missing"])
        self.assertIsNone(info["tasks"])
        self.cli("node", "status", "--key", "lost", home=home, code=3)
        self.assertFalse(home.exists())

    def test_persisted_limits_and_idempotency(self):
        status = self.cli("--read-only", "node", "status")
        self.assertEqual(status["scope"], "local-index")
        self.assertEqual(status["policy"]["limits"]["max_workers"], 1)
        self.assertIsNone(status["watched_processes_exited"])
        self.cli("--read-only", "node", "pause", "--key", "deny", code=4)
        command = ("node", "configure", "--max-workers", "2", "--reserve-memory-mib", "100",
                   "--require-ac", "--key", "set")
        changed = self.cli(*command)
        self.assertEqual(self.cli(*command), changed)
        self.cli("node", "pause", "--key", "set", code=4)
        self.cli("node", "configure", "--key", "none", code=2)
        self.cli("node", "configure", "--max-workers", "0", "--key", "bad", code=2)
        self.cli("node", "configure", "--reserve-disk-mib", "-1", "--key", "bad", code=2)
        self.assertEqual(node.policy(self.reg), changed["policy"])
        first = self.cli("node", "pause", "--key", "hold")
        self.cli("node", "configure", "--no-require-ac", "--key", "ac")
        self.assertTrue(node.policy(self.reg)["paused"])
        self.assertFalse(node.policy(self.reg)["limits"]["require_ac"])
        self.cli("node", "resume", "--key", "open")
        self.assertEqual(self.cli("node", "pause", "--key", "hold"), first)
        self.assertFalse(node.policy(self.reg)["paused"])
        current = self.cli("--read-only", "node", "status", "--key", "hold")
        record = current["recorded_control"]
        self.assertEqual(record["policy"], first["policy"])
        self.assertTrue(record["key_bound"])
        self.assertFalse(record["same_generation"] or record["settings_match"])
        self.assertFalse(current["policy"]["paused"])

    def test_only_explicit_settings_are_compared_across_generations(self):
        old = dict(node.DEFAULTS)
        for mask in range(1, 16):
            fields = {k: v for i, (k, v) in enumerate(old.items()) if mask & (1 << i)}
            node.control(self.reg, "configure", str(mask), fields)
            got = node.status(self.reg, key=str(mask))["recorded_control"]
            self.assertEqual(got["changes"], fields)
            self.assertTrue(got["same_generation"] and got["settings_match"])
        node.control(self.reg, "configure", "ac", {"require_ac": True})
        for mask in range(1, 16):
            got = node.status(self.reg, key=str(mask))["recorded_control"]
            self.assertEqual(got["settings_match"], "require_ac" not in got["changes"])
        node.control(self.reg, "pause", "stop")
        node.control(self.reg, "resume", "once", ack_unobserved=True)
        with patch.object(resources, "psutil", None):
            status = node.status(self.reg, key="once")
        self.assertTrue(status["recorded_control"]["ack_unobserved"])
        self.assertTrue(status["recorded_control"]["settings_match"])
        self.assertFalse(status["accepting"])
        self.assertIn("power_unknown", status["blocked_by"])
        node.control(self.reg, "pause", "again")
        prior = node.status(self.reg, key="stop")["recorded_control"]
        self.assertFalse(prior["same_generation"])
        self.assertTrue(prior["settings_match"])

    def test_legacy_control_is_read_without_backfilling_or_replaying(self):
        original = node.control(self.reg, "configure", "old", {"reserve_memory_mib": 0})
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET response=? WHERE key='old'", (encode(original),))
        self.reg.transaction("other", ["not-node"], lambda: original)
        node.control(self.reg, "pause", "now")
        before = (self.home / "registry.db").read_bytes()
        status = node.status(self.reg, key="old")
        self.assertTrue(status["policy"]["paused"])
        prior = status["recorded_control"]
        self.assertFalse(prior["key_bound"])
        self.assertEqual(prior["changes"], {"reserve_memory_mib": 0})
        self.assertEqual(prior["policy"], original["policy"])
        for key, code in (("unknown", 3), ("other", 4), (" ", 2)):
            with self.assertRaises(Error) as error:
                node.status(self.reg, key=key)
            self.assertEqual(error.exception.code, code)
        self.assertEqual(before, (self.home / "registry.db").read_bytes())

    def test_same_operation_replies_cannot_be_interchanged(self):
        node.control(self.reg, "pause", "first")
        node.control(self.reg, "resume", "middle")
        node.control(self.reg, "pause", "last")
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET response=(SELECT response FROM requests "
                                "WHERE key='last') WHERE key='first'")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            node.status(self.reg, key="first")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            node.control(self.reg, "pause", "first")
        with self.assertRaisesRegex(Error, "binding mismatch"):
            snapshot.save(self.home, self.home / "invalid-copy", 10)

    def test_missing_readings_never_satisfy_explicit_minima(self):
        limits = dict(max_workers=2, reserve_memory_mib=10, reserve_disk_mib=20, require_ac=True)
        node.control(self.reg, "configure", "set", limits)
        unknown = dict(memory_available_bytes=None, disk_free_bytes=None, ac_power=None)
        with patch.object(resources, "observe", return_value=unknown):
            report = node.status(self.reg)
            self.assertEqual(set(report["blocked_by"]), {"disk_unknown", "memory_unknown", "power_unknown"})
            self.assertFalse(node.admitted(self.reg))
        enough = dict(memory_available_bytes=10 * resources.MIB, disk_free_bytes=20 * resources.MIB,
                      ac_power=True)
        for change in ({"memory_available_bytes": 1}, {"disk_free_bytes": 1}, {"ac_power": False}, {}):
            with patch.object(resources, "observe", return_value={**enough, **change}):
                self.assertEqual(node.admitted(self.reg), not change)

    def test_limits_include_visible_ancestors(self):
        group = self.home / "group"
        leaf = group / "child"
        leaf.mkdir(parents=True)
        membership = self.home / "membership"
        membership.write_text("0::/group/child\n")
        for directory, cpu, maximum, used in ((self.home, "400000", "max", "1"),
                                               (group, "100000", "300", "190"),
                                               (leaf, "250000", "100", "15")):
            (directory / "cpu.max").write_text(cpu + " 100000")
            (directory / "memory.max").write_text(maximum)
            (directory / "memory.current").write_text(used)
        self.assertEqual(resources.cgroup_limits(self.home, membership), (1, 85))
        membership.write_text("0::/../../outside\n")
        self.assertEqual(resources.cgroup_limits(self.home, membership), (None, None))

    def test_absent_process_observation_remains_unknown(self):
        with patch.object(resources, "psutil", None):
            self.assertIsNone(resources.process_birth())
            self.assertIsNone(resources.process_sample({"pid": 1})["present"])
            self.assertIsNone(resources.observe(self.home)["ac_power"])
        if resources.psutil is not None:
            other_birth = dict(pid=os.getpid(), process_birth=0)
            self.assertFalse(resources.process_sample(other_birth)["present"])

    @unittest.skipIf(resources.psutil is None, "psutil needed for process measurements")
    def test_unavailable_rss_does_not_hide_a_known_process(self):
        start = dict(pid=os.getpid(), process_birth=resources.process_birth())
        with patch.object(resources.psutil.Process, "memory_info", side_effect=resources.psutil.AccessDenied()):
            self.assertEqual(resources.process_sample(start), dict(present=True, rss_bytes=None))


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires the pinned OEAL model")
class NodeWork(Local):
    def setUp(self):
        super().setUp()
        local = self.home / "frames"
        fixture(local)
        self.env = {**os.environ, "POS_HOME": str(self.home)}
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", local],
                       env=self.env, capture_output=True, check=True)
        self.reg = Registry(self.home)
        self.addCleanup(self.reg.db.close)
        args = SimpleNamespace(project="frames", source=local, sample="test", timeout=20,
                               oeal=Path(os.environ["OEAL_ROOT"]), key="model")
        self.ref = study(self.reg, args)["asset"]

    def submit(self, key):
        return jobs.submit(self.reg, self.ref, key, 1, 60)["id"]

    def test_status_keeps_receipt_counts_and_completed_work_at_the_same_instant(self):
        job = self.submit("finishing")
        self.assertEqual(self.reg.db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)
        before = reader.status()
        original = reader.db.row_factory

        def finish_after_first_row(cursor, row):
            # WAL allows a different connection to commit during the read.
            cursor.row_factory = reader.db.row_factory = original
            self.assertEqual(jobs.work(self.reg, expect=job)["state"], "completed")
            return original(cursor, row)

        reader.db.row_factory = finish_after_first_row
        during = reader.status()
        after = reader.status()
        self.assertEqual(before["tasks"], {"queued": 1})
        self.assertEqual(after["tasks"], {"completed": 1})
        self.assertEqual(after["records"]["receipt"], before["records"]["receipt"] + 1)
        self.assertEqual(during, before)

    def test_task_reads_do_not_mix_a_pause_or_new_checkpoints_into_old_rows(self):
        first = self.submit("first")
        second = self.submit("second")
        self.assertEqual(self.reg.db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        reader = Registry(self.home, readonly=True)
        self.addCleanup(reader.db.close)

        def read(*args):
            options = cli.parser().parse_args(["--read-only", *args])
            result = cli.dispatch(reader, options)
            self.assertFalse(reader.db.in_transaction)
            return result

        original = jobs.get

        def pause_between_jobs(reg, job):
            if job == max(first, second):
                node.control(self.reg, "pause", "pause-both")
            return original(reg, job)

        before = read("tasks")
        with patch.object(jobs, "get", pause_between_jobs):
            self.assertEqual(read("tasks"), before)
        self.assertEqual([r["state"] for r in read("tasks")], ["node_held"] * 2)

        node.control(self.reg, "resume", "continue")
        claimed = jobs.claim(self.reg, expect=first)
        active = read("task", first)
        current = jobs.attempts.current

        def finish_before_progress(reg, row, now):
            if reg is reader:
                jobs._run(self.reg, claimed, 2, False)
            return current(reg, row, now)

        with patch.object(jobs.attempts, "current", finish_before_progress):
            self.assertEqual(read("task", first), active)
        self.assertEqual(read("attempts", first)[0]["state"], "completed")

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_worker_stuck_after_commit_counts_until_pipe_timeout(self):
        first, later = self.submit("blocked"), self.submit("other")
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        # Fill the buffer without leaving another write in progress. A pending
        # synchronous write can block Windows during child stdio initialization.
        if os.name == "nt":
            import ctypes
            import msvcrt

            capacity = ctypes.c_ulong()
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(read))
            self.assertTrue(ctypes.windll.kernel32.GetNamedPipeInfo(
                handle, None, None, ctypes.byref(capacity), None))
            self.assertGreater(capacity.value, 0)
            self.assertEqual(os.write(write, b"x" * capacity.value), capacity.value)
        else:
            os.set_blocking(write, False)
            with self.assertRaises(BlockingIOError):
                while os.write(write, b"x" * 4096):
                    pass
            os.set_blocking(write, True)
        args = [sys.executable, "pos", "--timeout", "2", "worker", "--expect", first]
        with subprocess.Popen(args, env=self.env, stdin=subprocess.DEVNULL, stdout=write,
                              stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 15
                while jobs.get(self.reg, first)["state"] != "completed":
                    self.assertIsNone(proc.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                confirmed = jobs.outcome(self.reg, "blocked")
                status = node.status(self.reg)
                self.assertEqual(status["active"], [])
                self.assertEqual(status["workers"][0]["recorded_pid"], proc.pid)
                self.assertTrue(status["workers"][0]["present"])
                self.assertIn("worker_limit", status["blocked_by"])
                self.assertIsNone(jobs.claim(self.reg))
                node.control(self.reg, "pause", "owner")
                with self.assertRaises(Error):
                    node.control(self.reg, "resume", "early", ack_unobserved=True)
                self.assertEqual(proc.wait(timeout=6), 5)
                self.assertEqual(proc.stderr.read(), b"")
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertTrue(node.status(self.reg)["watched_processes_exited"])
        self.assertEqual(jobs.outcome(self.reg, "blocked"), confirmed)
        self.assertEqual(confirmed["receipt"]["verification"], "passed")
        node.control(self.reg, "resume", "release")
        self.assertEqual(self.cli("worker", "--expect", later)["state"], "completed")
        self.assertEqual(node.policy(self.reg)["watched"], [later + ".1"])

    def test_preview_is_read_only_and_never_reserves_an_attempt(self):
        chosen, later = self.submit("first"), self.submit("later")
        db = self.home / "registry.db"
        before = db.read_bytes()
        page = self.cli("node", "plan", "--limit", "1", "--offset", "1")
        self.assertEqual(page["selected"], chosen)
        self.assertEqual(page["candidates"][0]["id"], later)
        self.assertFalse(page["more"])
        self.assertEqual(db.read_bytes(), before)
        self.cli("node", "plan", "--limit", "0", code=2)
        self.cli("worker", "--expect", later, code=4)
        node.control(self.reg, "pause", "hold")
        blocked = self.cli("--read-only", "node", "plan")
        self.assertIsNone(blocked["selected"])
        self.assertIn("owner_paused", blocked["blocked_by"])
        self.assertEqual([item["reason"] for item in blocked["candidates"]], ["node_held"] * 2)
        self.cli("worker", "--expect", chosen, code=4)
        node.control(self.reg, "resume", "return")
        jobs.control(self.reg, chosen, "pause", "individual")
        self.cli("worker", "--expect", chosen, code=4)
        self.assertEqual(jobs.get(self.reg, chosen)["attempt"], 0)
        self.assertEqual(jobs.get(self.reg, later)["attempt"], 0)
        self.assertEqual(self.cli("worker", "--expect", later)["id"], later)

    def test_admission_holds_all_paths_to_queue_without_auto_resume(self):
        waiting, manual = self.submit("a"), self.submit("b")
        jobs.control(self.reg, manual, "pause", "b-hold")
        node.control(self.reg, "pause", "take")
        self.assertEqual(jobs.get(self.reg, waiting)["state"], "node_held")
        fresh = self.submit("c")
        self.assertEqual(jobs.get(self.reg, fresh)["state"], "node_held")
        jobs.control(self.reg, fresh, "pause", "c-hold")
        jobs.control(self.reg, fresh, "resume", "c-release")
        self.assertEqual(jobs.get(self.reg, fresh)["state"], "node_held")
        jobs.control(self.reg, waiting, "cancel", "remove")
        self.assertIsNone(jobs.claim(self.reg))
        self.assertEqual(self.cli("worker")["state"], "idle")
        node.control(self.reg, "resume", "return")
        self.assertEqual(jobs.get(self.reg, waiting)["state"], "cancelled")
        self.assertEqual(jobs.get(self.reg, manual)["state"], "paused")
        self.assertEqual(jobs.work(self.reg)["id"], fresh)
        self.assertEqual(jobs.work(self.reg)["state"], "idle")

    def test_resource_gate_and_concurrent_limit(self):
        for key in ("a", "b", "c"):
            self.submit(key)
        node.control(self.reg, "configure", "limit", dict(reserve_disk_mib=10))
        with patch.object(resources, "observe", return_value={"disk_free_bytes": 0}):
            self.assertIsNone(jobs.claim(self.reg))
        node.control(self.reg, "configure", "release", dict(reserve_disk_mib=0))
        self.assertIsNotNone(jobs.claim(self.reg))
        self.assertIsNone(jobs.claim(self.reg))
        self.assertIn("worker_limit", node.status(self.reg)["blocked_by"])
        node.control(self.reg, "configure", "two", dict(max_workers=2))
        self.assertIsNotNone(jobs.claim(self.reg))
        self.assertIsNone(jobs.claim(self.reg))

    def test_pressure_pauses_after_checkpoint_and_only_explicit_resume_continues(self):
        job = self.submit("first")
        verify = verification.verify_case

        def lose_power(*args):
            answer = verify(*args)
            node.control(self.reg, "configure", "on-ac", {"require_ac": True})
            return answer

        with patch.object(resources, "observe", return_value={"ac_power": None}), \
                patch.object(verification, "verify_case", side_effect=lose_power) as engine:
            row = jobs.work(self.reg, expect=job, pause_on_pressure=True)
            self.assertEqual(engine.call_count, 1)
        self.assertEqual((row["state"], row["progress"]["completed"]), ("paused", 1))
        first = jobs.outcome(self.reg, "first")
        self.assertIsNone(first["receipt"])
        self.assertEqual(first["attempt"]["pause_reasons"], ["power_unknown"])
        node.control(self.reg, "configure", "release", {"require_ac": False})
        self.assertEqual(jobs.work(self.reg)["state"], "idle")
        jobs.control(self.reg, job, "resume", "again")
        done = self.cli("worker", "--expect", job, "--pause-on-pressure")
        self.assertEqual((done["state"], done["progress"]["reused"]), ("completed", 1))
        history = self.cli("attempts", job)
        self.assertEqual(history[0]["pause_reasons"], ["power_unknown"])
        self.assertTrue(all(row["pause_on_pressure"] for row in history))
        self.assertNotIn("pause_reasons", history[1])

    def test_guard_rechecks_before_payload_and_respects_recovery(self):
        job = self.submit("early")
        node.control(self.reg, "configure", "reserve", {"reserve_memory_mib": 15})
        enough, unknown = {"memory_available_bytes": 20 * resources.MIB}, {"memory_available_bytes": None}
        with patch.object(resources, "observe", side_effect=[enough, enough, unknown, unknown]), \
                patch.object(self.reg, "payload", side_effect=AssertionError("unexpected read")):
            result = jobs.work(self.reg, pause_on_pressure=True)
        self.assertEqual((result["state"], result["progress"]["completed"]), ("paused", 0))
        self.assertEqual(jobs.history(self.reg, job, 1, 0)[0]["pause_reasons"], ["memory_unknown"])
        jobs.control(self.reg, job, "resume", "continue")
        # A transient low value not confirmed under the write lock need not pause.
        with patch.object(resources, "observe", side_effect=[enough, enough, unknown, enough,
                                                             enough, enough]):
            self.assertEqual(jobs.work(self.reg, pause_on_pressure=True)["state"], "completed")

    def test_cancel_during_pressure_observation_has_priority(self):
        job = self.submit("cancel")
        other = Registry(self.home, timeout=0)
        self.addCleanup(other.db.close)
        node.control(self.reg, "configure", "reserve", {"reserve_disk_mib": 1})
        observed = 0

        def observe(_):
            nonlocal observed
            if jobs.get(other, job)["state"] == "queued":
                return {"disk_free_bytes": 2 * resources.MIB}
            observed += 1
            if observed == 2:
                jobs.control(other, job, "cancel", "cancel-now")
            return {"disk_free_bytes": 0}

        with patch.object(resources, "observe", side_effect=observe):
            self.assertEqual(jobs.work(self.reg, pause_on_pressure=True)["state"], "cancelled")
        self.assertNotIn("pause_reasons", jobs.history(self.reg, job, 1, 0)[0])

    def test_default_remains_admission_only_and_flag_is_per_attempt(self):
        job = self.submit("first")
        self.submit("next")
        original = verification.verify_case

        def changed(*args):
            node.control(self.reg, "configure", "raise", {"reserve_memory_mib": 32})
            return original(*args)

        with patch.object(resources, "observe", return_value={"memory_available_bytes": 0}), \
                patch.object(verification, "verify_case", side_effect=changed):
            result = jobs.work(self.reg, expect=job)
            self.assertEqual(result["state"], "completed")
            self.assertNotIn("pause_on_pressure", jobs.history(self.reg, job, 1, 0)[0])
            self.assertEqual(jobs.work(self.reg)["state"], "idle")

    @unittest.skipIf(resources.psutil is None, "psutil needed for process measurements")
    def test_lost_writer_keeps_its_slot_until_exit_even_after_reconcile_or_restore(self):
        task = self.submit("a")
        other = self.submit("b")
        script = """from ecosystem import jobs
from ecosystem.core import Registry, directory, Error
import sys
reg = Registry(directory())
row = jobs.claim(reg)
print(row["id"], flush=True)
sys.stdin.readline()
try:
    with reg.db:
        jobs.finish(reg, row, "failed", "late write")
except Error as exc:
    print(str(exc))
"""
        with subprocess.Popen([sys.executable, "-u", "-c", script], env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(), task)
                folder, dest = self.home / "backup", self.home / "copy"
                pin = snapshot.save(self.home, folder, 15)["sha256"]
                snapshot.restore(folder, pin, dest, 15)
                copy = Registry(dest)
                self.addCleanup(copy.db.close)
                with self.assertRaises(Error):
                    node.control(copy, "resume", "early")
                jobs.control(self.reg, task, "reconcile", "lost")
                status = node.status(self.reg)
                self.assertEqual(status["active"], [])
                self.assertIn("worker_limit", status["blocked_by"])
                self.assertFalse(status["watched_processes_exited"])
                self.assertEqual(status["workers"][0]["recorded_pid"], proc.pid)
                self.assertTrue(status["workers"][0]["present"])
                self.assertIsNone(jobs.claim(self.reg))
                node.control(self.reg, "configure", "two", dict(max_workers=2))
                self.assertTrue(node.admitted(self.reg))
                jobs.control(self.reg, task, "cancel", "abandon")
                node.control(self.reg, "pause", "hold")
                with self.assertRaises(Error):
                    node.control(self.reg, "resume", "still-live", ack_unobserved=True)
                out, err = proc.communicate("finish\n", timeout=30)
                self.assertEqual(proc.returncode, 0, err)
                self.assertEqual(out.strip(), "stale attempt")
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertTrue(node.status(self.reg)["watched_processes_exited"])
        self.assertTrue(node.status(copy)["watched_processes_exited"])
        self.assertEqual(jobs.get(copy, task)["state"], "unknown")
        node.control(self.reg, "resume", "reopen")
        self.assertEqual(jobs.work(self.reg)["id"], other)
        self.assertEqual(jobs.get(self.reg, task)["state"], "cancelled")

    def test_unobserved_exit_needs_owner_acknowledgement(self):
        task = self.submit("a")
        with patch.object(resources, "psutil", None):
            jobs.claim(self.reg)
        jobs.control(self.reg, task, "reconcile", "lost")
        self.assertFalse(node.admitted(self.reg))
        node.control(self.reg, "pause", "hold")
        status = node.status(self.reg)
        self.assertIsNone(status["watched_processes_exited"])
        self.assertIsNone(status["workers"][0]["present"])
        self.cli("node", "resume", "--key", "plain", code=4)
        self.cli("node", "resume", "--ack-unobserved", "--key", "confirmed")
        self.cli("node", "resume", "--key", "confirmed", code=4)
        self.assertTrue(node.admitted(self.reg))
        self.assertEqual(jobs.get(self.reg, task)["state"], "unknown")

    @unittest.skipIf(resources.psutil is None, "psutil needed for process measurements")
    def test_running_worker_pauses_exits_and_is_observed(self):
        job = self.submit("a")
        self.submit("b")
        # Use a pipe solely as a synchronization point inside a real verification step.
        script = """from ecosystem import jobs,verification
from ecosystem.core import Registry,directory
import json,sys
original = verification.verify_case
def checkpoint(*args):
    print("started",flush=True)
    sys.stdin.readline()
    return original(*args)
verification.verify_case = checkpoint
print(json.dumps(jobs.work(Registry(directory()))))
"""
        with subprocess.Popen([sys.executable, "-u", "-c", script], env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True) as worker:
            try:
                self.assertEqual(worker.stdout.readline().strip(), "started")
                node.control(self.reg, "pause", "take")
                current = node.status(self.reg)
                self.assertEqual(current["tasks"], {"node_held": 1, "pause_requested": 1})
                self.assertFalse(current["accepting"])
                self.assertFalse(current["watched_processes_exited"])
                self.assertTrue(current["workers"][0]["present"])
                self.assertGreater(current["workers"][0]["rss_bytes"], 0)
                with self.assertRaises(Error):
                    node.control(self.reg, "resume", "early")
                out, err = worker.communicate("finish\n", timeout=30)
                self.assertEqual(worker.returncode, 0, err)
                self.assertEqual(json.loads(out)["state"], "paused")
            finally:
                if worker.poll() is None:
                    worker.kill()
        stopped = node.status(self.reg)
        self.assertTrue(stopped["watched_processes_exited"])
        self.assertFalse(stopped["accepting"])
        self.assertIsNone(jobs.claim(self.reg))
        node.control(self.reg, "resume", "allow")
        self.assertEqual(jobs.get(self.reg, job)["state"], "paused")
        jobs.control(self.reg, job, "resume", "owner-ready")
        self.assertEqual(jobs.work(self.reg)["progress"]["reused"], 1)
