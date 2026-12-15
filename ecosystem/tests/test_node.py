"""One-index admission and observation. No device, service or remote account."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import jobs, node, resources
from ecosystem.core import Error, Registry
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
