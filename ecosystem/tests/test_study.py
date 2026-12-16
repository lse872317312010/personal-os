import copy
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import archive, jobs, oeal
from ecosystem.core import Error, Registry, digest, encode
from ecosystem.study import study
from ecosystem.tests.test_registry import Local
from ecosystem.verification import replay, verify


def fixture(path, duty_error=False):
    path.mkdir()
    (path / "data").mkdir()
    media = b"synthetic timing fixture, not real media"
    (path / "clip").write_bytes(media)
    report = digest(media) + "  clip\n"
    rows = []
    for t, high in [(2, 2), (7, 4)]:
        duty = high * 10
        report += (f"Video time {t}s, OCR\nPWM duty cycle\n"
                   f"HIGH {high}ms / Period10ms / Duty {duty + int(duty_error)}%\n\n")
        rows.append(encode(dict(id=f"t{t}", sample_id="test", kind="frame",
                                status="verified_local", start_s=t, end_s=t, artifact="ocr",
                                source="clip", claim=f"第 {t} 秒周期 10 ms、高电平 {high} ms、占空比 {duty}%")))
    (path / "ocr").write_bytes(report.encode())
    (path / "data/evidence.jsonl").write_bytes(b"\n".join(rows))
    for args in (["init", "-q"], ["config", "core.autocrlf", "false"],
                 ["add", "."], ["-c", "user.name=Test", "-c",
                 "user.email=example@example.org", "commit", "-qm", "fixture"]):
        subprocess.run(["git", *args], cwd=path, check=True)


class Study(Local):
    def setUp(self):
        super().setUp()
        self.path = self.home / "test-source"
        fixture(self.path)
        self.rev = archive.head(self.path, 5)

    def test_archive_uses_committed_blobs(self):
        (self.path / "clip").write_bytes(b"uncommitted")
        data = archive.extract(self.path, self.rev, "test", 5)
        self.assertEqual([r["duty_pct"] for r in data["frames"]], [20, 40])
        with self.assertRaises(Error):
            archive.blob(self.path, self.rev, "../outside", 5)

    def test_adjacent_reads_are_local_and_pinned(self):
        index = "data/evidence.jsonl"
        with patch.object(archive, "blob", wraps=archive.blob) as read:
            first = archive.extract(self.path, self.rev, "test", 5)
            self.assertEqual(archive.extract(self.path, self.rev, "test", 5), first)
            self.assertEqual([c.args[2] for c in read.call_args_list], [index, "ocr", "clip"] * 2)
            read.reset_mock()
            archive.extract(self.path, "HEAD", "test", 5)
            self.assertEqual([c.args[2] for c in read.call_args_list],
                             [index, "ocr", "clip", "ocr", "clip"])

    def test_reused_report_still_checks_second_claim(self):
        path = self.path / "data/evidence.jsonl"
        path.write_bytes(path.read_bytes().replace(b"40%", b"50%"))
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "commit", "-qam", "claim"], cwd=self.path, check=True)
        with self.assertRaisesRegex(Error, "frame and OCR disagree"):
            archive.extract(self.path, archive.head(self.path, 5), "test", 5)

    def test_invalid_ocr_fails(self):
        bad = self.home / "bad"
        fixture(bad, True)
        with self.assertRaises(Error):
            archive.extract(bad, archive.head(bad, 5), "test", 5)

    def test_conflicting_claim_fails(self):
        path = self.path / "data/evidence.jsonl"
        path.write_bytes(path.read_bytes().replace(b"20%", "20%，占空比 70%".encode()))
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "commit", "-qam", "conflict"], cwd=self.path, check=True)
        with self.assertRaises(Error):
            archive.extract(self.path, archive.head(self.path, 5), "test", 5)

    def experiment(self):
        if not os.getenv("OEAL_ROOT"):
            self.skipTest("set OEAL_ROOT to the reviewed OEAL checkout")
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", self.path],
                       env={**os.environ, "POS_HOME": str(self.home)}, check=True)
        reg = Registry(self.home)
        self.addCleanup(reg.db.close)
        args = SimpleNamespace(project="test-source", source=self.path, sample="test", timeout=15,
                               oeal=Path(os.environ["OEAL_ROOT"]), key="experiment")
        result = study(reg, args)
        self.assertEqual(result, study(reg, args))
        self.assertEqual(reg.status()["records"]["receipt"], 1)
        return reg, result["asset"]

    def test_real_engine_and_fresh_process(self):
        executable = sys.executable
        if os.name == "posix":
            executable = os.path.relpath(executable)
        with patch.object(oeal, "sys", SimpleNamespace(executable=executable)):
            reg, ref = self.experiment()
        self.assertEqual(self.cli("--read-only", "verify", ref), replay(reg, ref))
        data = reg.payload(ref)
        self.assertEqual(data["revision"], oeal.REV)
        parent = reg.trace(ref)[1]
        evidence = reg.payload(parent["id"] + "@" + parent["version"])
        for col in range(6):
            corrupted = copy.deepcopy(data["output"])
            corrupted["cases"][0]["trace"][10][col] += 0.1
            with self.assertRaises(Error):
                verify(evidence, corrupted)
        reg.db.execute("UPDATE records SET body=? WHERE kind='payload' AND ref=?", (b"{}", ref))
        reg.db.commit()
        self.cli("verify", ref, code=4)

    def test_queue_recovery_and_fencing(self):
        reg, ref = self.experiment()
        job = jobs.submit(reg, ref, "task", 1, 5)["id"]
        jobs.control(reg, job, "pause", "a")
        self.assertEqual(jobs.work(reg)["state"], "idle")
        jobs.control(reg, job, "resume", "b")
        old = self.abandoned_claim()
        self.assertIsNone(jobs.claim(reg))
        self.assertEqual(jobs.control(reg, job, "reconcile", "c")["state"], "unknown")
        with self.assertRaises(Error):
            jobs.control(reg, job, "retry", "d")
        self.assertEqual(jobs.work(reg)["state"], "idle")
        jobs.control(reg, job, "recheck", "e")
        self.assertEqual(self.cli("worker")["attempt"], 2)
        with self.assertRaises(Error), reg.db:
            jobs.finish(reg, old, "completed", None)
        self.assertEqual(jobs.get(reg, job)["state"], "completed")
        self.assertEqual(reg.get("receipt", job + ".1")["execution"], "unknown")

    def test_cancel_and_budget(self):
        reg, ref = self.experiment()
        with self.assertRaises(Error):
            jobs.submit(reg, ref, "bad", 1, 0)
        job = jobs.submit(reg, ref, "job", 3, 5)["id"]
        jobs.control(reg, job, "cancel", "cancel")
        with self.assertRaises(Error):
            jobs.control(reg, job, "resume", "undo")
        self.assertEqual(jobs.work(reg)["state"], "idle")

    def test_failed_job_and_retry(self):
        reg, ref = self.experiment()
        job = jobs.submit(reg, ref, "job", 1, 5)["id"]
        checksum = jobs.get(reg, job)["checkpoint"]
        reg.db.execute("UPDATE jobs SET checkpoint='broken'")
        reg.db.commit()
        self.assertEqual(jobs.work(reg)["state"], "idle")
        self.assertEqual(self.cli("node", "plan")["candidates"][0]["reason"], "input_changed")
        data = reg.payload(ref)
        with reg.db:
            reg.db.execute("UPDATE jobs SET checkpoint=?", (checksum,))
            reg.db.execute("UPDATE records SET body=? WHERE kind='payload' AND ref=?", (b"{}", ref))
        # A manifest-only preview cannot certify the contents. The worker still must check.
        self.assertEqual(self.cli("node", "plan")["selected"], job)
        self.assertEqual(jobs.work(reg)["state"], "failed")
        with reg.db:
            reg.db.execute("UPDATE records SET body=? WHERE kind='payload' AND ref=?", (encode(data), ref))
        self.assertEqual(jobs.control(reg, job, "retry", "retry")["state"], "queued")
        self.assertEqual(jobs.work(reg)["state"], "completed")
