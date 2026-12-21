"""Synthetic Git evidence for the read-only, multi-file OEAL audit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ecosystem.cli import execute
from ecosystem.core import Error, Registry, digest, encode
from ecosystem.git_link import manifest
from integrations.github import oeal_audit as audit, oeal_index as index


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.repo = Path(tmp.name)

        def git(*args, data=b""):
            return subprocess.check_output(
                ["git", "-C", str(cls.repo), "-c", "user.name=Test", "-c", "user.email=test@example.org",
                 "-c", "commit.gpgsign=false", *args], input=data).decode().strip()

        git("init", "-q")
        cls.data = {"a file": b"example", "large": b"\0" * 1250000, "binary": b"\x80",
                    "empty": b"", "pointer": b"version https://git-lfs.github.com/spec/v1\n"}
        blobs = {name: git("hash-object", "-w", "--stdin", data=b) for name, b in cls.data.items()}
        blobs["alias"] = blobs["large"]
        blobs["gone"] = "e"*40
        tree = "".join(f"100644 blob {oid}\t{name}\n" for name, oid in blobs.items())
        tree += f"120000 blob {blobs['a file']}\tlink\n"
        root = git("mktree", "--missing", data=tree.encode())
        cls.commit = git("commit-tree", root, "-m", "test")
        cls.other = git("commit-tree", root, "-m", "same tree")
        (cls.repo / "a file").write_bytes(b"uncommitted")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.reg = Registry(self.home)
        self.addCleanup(self.reg.db.close)
        for mock in (patch.dict(os.environ, POS_HOME=str(self.home), POS_OEAL_REPO=str(self.repo)),
                     patch.object(index, "source", side_effect=AssertionError("unexpected restore")),
                     patch.object(index, "urlopen", side_effect=AssertionError("unexpected network"))):
            mock.start()
            self.addCleanup(mock.stop)

    def add(self, path, commit=None, raw=None):
        data = self.data.get(path, b"") if raw is None else raw
        doc = manifest(index.PROJECT, commit or self.commit, path, digest(data), "title", "test", [])
        with self.reg.db:
            return self.reg.asset(doc)

    def invoke(self, *args):
        with patch.object(sys, "argv", ["pos", "--read-only", "oeal", *args]):
            return execute()

    def test_offline_hashes_unique_objects_once(self):
        for name in ("a file", "binary", "large", "empty"):
            self.add(name)
        self.add("a file", self.other)
        self.add("alias", raw=self.data["large"])
        before = (self.home / "registry.db").read_bytes()
        with patch.object(audit, "monotonic", side_effect=[0, 1, 6, 7, 8, 9]), \
                patch.object(audit, "_batch", wraps=audit._batch) as batches:
            result = self.invoke("audit", "--all")
        self.assertEqual(batches.call_count, 2)
        self.assertTrue(result["git_complete"] and result["all_matched"])
        self.assertEqual((result["match_total"], result["matched"], result["blobs_hashed"]), (6, 6, 4))
        self.assertEqual(result["source_commits"], 2)
        self.assertEqual(result["bytes_hashed"], 1250008)
        self.assertEqual(result["matched_by_access"], dict(text=3, large=2, binary=1))
        self.assertEqual((self.home / "registry.db").read_bytes(), before)
        self.assertNotIn(b'"example"', encode(result))
        query = self.invoke("search", "--path", "a file")
        check = self.invoke("audit", "--path", "a file", "--expect-set", query["match_set_sha256"])
        self.assertEqual((check["matched"], check["blobs_hashed"]), (2, 1))
        self.assertEqual(check["match_set_sha256"], query["match_set_sha256"])

    def test_unavailable_versions_are_not_success(self):
        for name in ("pointer", "gone", "missing", "link"):
            self.add(name)
        for i in range(5):
            self.add("absent" + str(i), "a"*40)
        self.add("a file", raw=b"uncommitted")
        self.add("large")
        result = self.invoke("audit", "--all")
        self.assertFalse(result["all_matched"] or result["git_complete"])
        self.assertEqual(result["issue_counts"], dict(lfs_pointer=1, unavailable_blob=1, sha256_mismatch=1,
                                                      unavailable_commit=5, missing_or_nonregular_file=2))
        self.assertEqual(len(result["issue_examples"]["unavailable_commit"]), 3)
        self.assertEqual((result["matched"], result["git_refs"]), (1, 11))
        self.assertNotIn(b"uncommitted", encode(result))
        empty = self.invoke("audit", "--path", "not-indexed")
        self.assertEqual(empty["match_total"], 0)
        self.assertFalse(empty["git_complete"] or empty["all_matched"])

    def test_invalid_or_stale_selectors_stop_before_git(self):
        self.add("a file")
        with patch.object(audit, "_locate", side_effect=AssertionError("unexpected Git operation")):
            for flags in ([], ["--all", "--path", "a file"], ["--ref", "partial"],
                          ["--path", "a file", "--expect-set", "d"*64]):
                with self.subTest(flags=flags), self.assertRaises(Error):
                    self.invoke("audit", *flags)
            with patch.dict(os.environ):
                del os.environ["POS_OEAL_REPO"]
                with self.assertRaisesRegex(Error, "offline audit"):
                    self.invoke("audit", "--all")
            with self.assertRaisesRegex(Error, "duplicate selector"):
                self.invoke("audit", "--all", "--repo", "a", "--repo", "b")

    def test_unchecked_release_does_not_invalidate_matched_git(self):
        self.add("binary")
        doc = dict(schema="pos.asset/1", project=index.PROJECT, id="github.release", kind="evidence",
                   source="GitHub release asset 12", title="Release", conditions="test",
                   location=f"https://github.com/{index.SOURCE}/releases/download/v1/a",
                   sha256=digest(b"package"), dependencies=[], sharing="local-only", verification="candidate")
        doc["version"] = digest(encode(doc))
        with self.reg.db:
            ref = self.reg.asset(doc)
        mixed = self.invoke("audit", "--repo", str(self.repo), "--all")
        self.assertTrue(mixed["git_complete"])
        self.assertFalse(mixed["all_matched"])
        self.assertEqual(mixed["issue_counts"], dict(release_unchecked=1))
        alone = self.invoke("audit", "--ref", ref)
        self.assertFalse(alone["git_complete"] or alone["all_matched"])
        self.assertEqual(alone["bytes_hashed"], 0)
        file = self.home / "a"
        args = ["audit", "--ref", ref, "--release-file", str(file)]
        with patch.dict(os.environ):
            del os.environ["POS_OEAL_REPO"]
            with self.assertRaisesRegex(Error, "regular release file"):
                self.invoke(*args)
            file.write_bytes(b"wrong")
            wrong = self.invoke(*args)
            self.assertFalse(wrong["all_matched"])
            self.assertEqual(wrong["issue_counts"], dict(release_sha256_mismatch=1))
            file.write_bytes(b"package")
            good = self.invoke(*args)
            self.assertTrue(good["all_matched"])
            self.assertEqual((good["release_matched"], good["release_bytes_hashed"]), (1, 7))
            with self.assertRaisesRegex(Error, "duplicate release"):
                self.invoke(*args, "--release-file", str(file))
            with self.assertRaisesRegex(Error, "no selected release"):
                self.invoke("audit", "--ref", ref, "--release-file", str(self.home / "b"))
        report = self.invoke("audit", "--all", "--report", "--release-file", str(file))
        self.assertTrue(report["all_matched"])
        self.assertEqual(report["outcomes"][ref], "matched")
        self.assertEqual(report["release_matched"], 1)
        self.assertNotIn(b"releases/download", encode(report))
        omitted = self.invoke("audit", "--all", "--report")
        self.assertEqual(omitted["outcomes"][ref], "release_unchecked")
        both = self.invoke("audit", "--all", "--release-file", str(file))
        self.assertTrue(both["git_complete"] and both["all_matched"])
        self.assertEqual((both["git_matched"], both["release_matched"], both["matched"]), (1, 1, 2))

    def test_restore_same_path_without_copying_git_data_or_paths_into_reports(self):
        one = self.add("a file")
        two = self.add("a file", self.other)
        self.add("gone")
        self.add("pointer")
        empty = self.home / "empty"
        subprocess.run(["git", "init", "-q", str(empty)], check=True, capture_output=True)
        before = (self.home / "registry.db").read_bytes()
        a = self.invoke("audit", "--all", "--report", "--repo", str(empty))
        self.assertEqual(a["issue_counts"], {"unavailable_commit": 4})
        b = self.invoke("audit", "--all", "--report", "--expect-set", a["match_set_sha256"])
        self.assertEqual((b["match_total"], b["git_matched"], b["release_matched"]), (4, 2, 0))
        self.assertEqual(b["issue_counts"], {"unavailable_blob": 1, "lfs_pointer": 1})
        self.assertFalse(b["all_matched"])
        for name, data in [("before", a), ("after", b)]:
            reply = encode(dict(schema="pos.cli/1", ok=True, data=data)) + b"\n"
            for field in (b"a file", b"example", b"uncommitted", b"title", b"issue_examples", self.commit.encode(),
                          digest(self.data["a file"]).encode(), str(self.repo).encode()):
                self.assertNotIn(field, reply)
            (self.home / name).write_bytes(reply)
        diff = self.invoke("audit-diff", str(self.home / "before"), str(self.home / "after"),
                           "--expect-before", a["report_sha256"], "--expect-after", b["report_sha256"])
        checked = self.invoke("audit-check", str(self.home / "after"), "--expect-report", b["report_sha256"])
        self.assertTrue(checked["expected_digest_checked"])
        self.assertEqual(checked["summary"], diff["after"])
        self.assertTrue(diff["same_set"])
        self.assertEqual(diff["counts"]["issue_changed"], 2)
        self.assertEqual({r["ref"] for r in diff["rows"] if r["change"] == "gained_match"}, {one, two})
        self.assertEqual((self.home / "registry.db").read_bytes(), before)
        self.assertNotIn("outcomes", self.invoke("audit", "--all"))
