"""Owner-only point-in-time backups, corruption detection and held local recovery."""
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from ecosystem import node, snapshot
from ecosystem.core import Error, Registry
from ecosystem.tests.test_registry import Local, candidate


class Copy(Local):
    def setUp(self):
        super().setUp()
        self.bundle = self.home / "saved"
        self.target = self.home / "recovery"

    def test_committed_wal_only_with_no_source_log_or_index_activation(self):
        self.assertEqual(self.reg.db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        self.reg.db.execute("PRAGMA wal_autocheckpoint=0")
        with self.reg.db:
            self.reg.asset(candidate("confirmed"))
        (self.home / "arbitrary.log").write_text("do not copy")
        self.reg.db.execute("BEGIN IMMEDIATE")
        self.reg.asset(candidate("uncommitted"))
        try:
            self.assertGreater((self.home / "registry.db-wal").stat().st_size, 0)
            saved = self.cli("snapshot", "save", self.bundle)
        finally:
            self.reg.db.rollback()
        self.assertEqual(saved["counts"]["records"], {"asset": 1})
        self.assertEqual({f.name for f in self.bundle.iterdir()}, {"index.sqlite3", "manifest.json"})
        self.assertFalse(node.policy(self.reg)["paused"])
        pin = saved["sha256"]
        missing = self.home / "unavailable"
        result = subprocess.run([sys.executable, "-B", "-S", "pos", "--read-only", "snapshot",
                                 "check", self.bundle, "--sha256", pin],
                                env={**os.environ, "POS_HOME": str(missing)},
                                check=True, capture_output=True, timeout=20)
        self.assertTrue(json.loads(result.stdout)["data"]["bytes_match"])
        self.assertFalse(missing.exists())
        restored = self.cli("snapshot", "restore", self.bundle, "--sha256", pin, "--to", self.target)
        self.assertTrue(restored["paused"])
        copy = Registry(self.target, readonly=True)
        with closing(copy.db):
            self.assertEqual(copy.db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertTrue(node.policy(copy)["paused"])
            self.assertEqual(copy.get("asset", "confirmed@1"), candidate("confirmed"))
            with self.assertRaises(Error):
                copy.get("asset", "uncommitted@1")
            self.assertEqual(copy.get("snapshot.restore", pin)["reconciled"], [])

    def test_explicit_write_fresh_folder_and_pinned_bytes(self):
        self.cli("--read-only", "snapshot", "save", self.bundle, code=4)
        self.assertFalse(self.bundle.exists())
        saved = self.cli("snapshot", "save", self.bundle)
        pin = saved["sha256"]
        self.cli("snapshot", "save", self.bundle, code=4)
        self.cli("--read-only", "snapshot", "restore", self.bundle, "--sha256", pin,
                 "--to", self.target, code=4)
        self.assertFalse(self.target.exists())
        self.cli("snapshot", "check", self.bundle, "--sha256", "0" * 64, code=4)
        self.cli("snapshot", "restore", self.bundle, "--sha256", pin, "--to", self.home, code=4)
        self.assertFalse(node.policy(self.reg)["paused"])
        for name in ("manifest.json", "index.sqlite3"):
            file = self.bundle / name
            raw = bytearray(file.read_bytes())
            try:
                raw[0] ^= 1
                file.write_bytes(raw)
                with self.assertRaises(Error):
                    snapshot.restore(self.bundle, pin, self.target, 10)
                self.assertFalse(self.target.exists())
            finally:
                raw[0] ^= 1
                file.write_bytes(raw)

    def test_broken_record_not_saved_or_silently_repaired(self):
        with self.reg.db:
            self.reg.asset(candidate())
            self.reg.db.execute("UPDATE records SET digest='broken'")
        with self.assertRaises(Error):
            snapshot.save(self.home, self.bundle, 10)
        self.assertFalse(self.bundle.exists())
        with self.assertRaises(Error):
            self.reg.get("asset", "note@1")

    def test_expired_budget_no_completion_marker(self):
        with self.assertRaisesRegex(Error, "time budget"):
            snapshot.save(self.home, self.bundle, -1)
        self.assertFalse(self.bundle.exists())
        saved = snapshot.save(self.home, self.bundle, 10)
        with self.assertRaisesRegex(Error, "time budget"):
            snapshot.check(self.bundle, saved["sha256"], time.monotonic() - 1)
        with patch.object(snapshot.os, "link", side_effect=OSError("no space")), self.assertRaises(OSError):
            snapshot.restore(self.bundle, saved["sha256"], self.target, 10)
        self.assertFalse((self.target / "registry.db").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX directory privacy")
    def test_unsafe_permissions_and_overlay_are_rejected(self):
        catalog = self.home / "private.json"
        catalog.write_text("[]")
        saved = snapshot.save(self.home, self.bundle, 10)
        self.bundle.chmod(0o755)
        with self.assertRaises(Error):
            snapshot.restore(self.bundle, saved["sha256"], self.target, 10)
        self.bundle.chmod(0o700)
        overlay = self.bundle / "catalog.json"
        overlay.rename(self.bundle / "old")
        overlay.symlink_to(catalog)
        with self.assertRaises(Error):
            snapshot.restore(self.bundle, saved["sha256"], self.target, 10)
        self.assertFalse(self.target.exists())
