import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ecosystem.cli import execute
from ecosystem.core import Error, Registry, encode


class GitLink(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args]).decode().strip()

    def invoke(self, *args):
        with patch.object(sys, "argv", ["pos", *args]):
            return execute()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.home = self.repo / "index"
        env = patch.dict(os.environ, POS_HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        self.data = b"sample\0" * 200000
        (self.repo / "signal.bin").write_bytes(self.data)
        (self.repo / "pointer").write_bytes(b"version https://git-lfs.github.com/spec/v1\n")
        (self.repo / "result.json").write_bytes(b'{"settling_ms":1.9}')
        self.git("add", "signal.bin", "pointer", "result.json")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "test")
        self.args = ["link", "--repo", str(self.repo), "--project", "open-engineering-agent-lab",
                     "--commit", self.git("rev-parse", "HEAD"), "--title", "sample",
                     "--conditions", "synthetic", "--key", "example", "--path", "signal.bin"]

    @patch("integrations.github.oeal_index.urlopen", side_effect=AssertionError("unexpected network"))
    def test_offline_handoff(self, remote):
        parent = self.invoke(*self.args)["ref"]
        handoff = self.invoke(*self.args[:-3], "report", "--path", "result.json", "--depends-on", parent)
        sha = handoff["manifest"]["sha256"]
        (self.repo / "result.json").write_text("different")
        read = ["--read-only", "oeal", "read", handoff["ref"]]
        with patch.dict(os.environ, POS_OEAL_REPO=str(self.repo)):
            result = self.invoke(*read, "--expect-sha256", sha)
            self.assertEqual(result["transport"], "local-git")
            self.assertEqual(result["text"], '{"settling_ms":1.9}')
            self.assertEqual(result["sha256"], sha)
            with self.assertRaisesRegex(Error, "handoff digest mismatch"):
                self.invoke(*read, "--expect-sha256", "f"*64)
            with self.assertRaisesRegex(Error, "repository missing"):
                self.invoke(*read, "--repo", str(self.repo / "missing"))
            with self.assertRaisesRegex(Error, "large file"):
                self.invoke("--read-only", "oeal", "read", parent)
        remote.assert_not_called()

    @patch("integrations.github.oeal_index.urlopen", side_effect=AssertionError("unexpected network"))
    def test_compare_uses_both_pinned_blobs(self, remote):
        first = self.invoke(*self.args[:-3], "old", "--path", "result.json")
        (self.repo / "result.json").write_bytes(b'{"settling_ms":2.1}')
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                 "-c", "commit.gpgsign=false", "commit", "-qam", "second")
        args = self.args[:-3]
        args[args.index("--commit")+1] = self.git("rev-parse", "HEAD")
        second = self.invoke(*args, "new", "--path", "result.json")
        (self.repo / "result.json").write_bytes(b"uncommitted")
        result = self.invoke("--read-only", "oeal", "compare", first["ref"], second["ref"],
                             "--expect-left-sha256", first["manifest"]["sha256"],
                             "--expect-right-sha256", second["manifest"]["sha256"], "--repo", str(self.repo))
        self.assertFalse(result["truncated"])
        self.assertEqual(result["left"]["integrity"], "matched")
        self.assertEqual(result["right"]["transport"], "local-git")
        self.assertEqual(result["diff"][-2:], ['-{"settling_ms":1.9}', '+{"settling_ms":2.1}'])
        remote.assert_not_called()

    def test_pinned_metadata_only(self):
        first = self.invoke(*self.args)
        (self.repo / "signal.bin").write_bytes(b"changed")
        self.assertEqual(first, self.invoke(*self.args))
        check = self.invoke("--read-only", "check-link", first["ref"], "--repo", str(self.repo))
        self.assertEqual(check["integrity"], "matched")
        self.assertEqual(check["manifest"]["sha256"], hashlib.sha256(self.data).hexdigest())
        self.assertEqual(check["bytes"], len(self.data))
        reg = Registry(self.home, readonly=True)
        self.addCleanup(reg.db.close)
        self.assertEqual(list(reg.records("payload", "")), [])
        self.assertEqual(len(list(reg.records("asset", ""))), 1)
        self.assertNotIn(str(self.repo).encode(), encode(first))
        with self.assertRaises(Error):
            self.invoke("check-link", first["ref"], "--repo", str(self.repo / "missing"))
        with patch("ecosystem.git_link.measure", return_value=("0" * 64, len(self.data))):
            with self.assertRaisesRegex(Error, "digest mismatch"):
                self.invoke("check-link", first["ref"], "--repo", str(self.repo))

    def test_refuse_unpinned_or_missing(self):
        for name in ("pointer", "missing", "../signal.bin", "*.bin"):
            with self.subTest(name=name), self.assertRaises(Error):
                self.invoke(*self.args[:-1], name)
        with self.assertRaises(Error):
            self.invoke(*self.args, "--commit", "HEAD")
        with self.assertRaises(Error):
            self.invoke("--read-only", *self.args)
