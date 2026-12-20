"""OEAL version discovery, handoff and comparisons over synthetic local records."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from ecosystem.cli import execute
from ecosystem.core import Error, Registry, digest, encode
from ecosystem.git_link import manifest
from integrations.github import oeal_index as index, oeal_selection as selection


class Selection(unittest.TestCase):
    path = "docs/评估.md"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, POS_HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.reg = Registry(self.home)
        self.addCleanup(self.reg.db.close)

    def add(self, marker, path=None, data=None, project=index.PROJECT):
        doc = manifest(project, marker*40, path or self.path, digest(data or marker.encode()),
                       "Example "+marker, "test", [])
        with self.reg.db:
            return self.reg.asset(doc)

    def invoke(self, *args):
        with patch.object(sys, "argv", ["pos", "--read-only", "oeal", *args]):
            return execute()

    def test_multipage_and_handoff(self):
        refs = [self.add(k) for k in "abc"]
        self.add("d", project="personal-os")
        self.add("e", "docs/评估.md.bak")
        first = self.invoke("search", "--path", self.path, "--limit", "2")
        self.assertEqual((first["match_total"], first["next_offset"]), (3, 2))
        self.assertEqual(first["content_total"], 3)
        self.assertIsNone(first["selected"])
        last = self.invoke("search", "--path", self.path, "--offset", "2",
                           "--expect-set", first["match_set_sha256"])
        self.assertEqual(len(last["matches"]), 1)
        self.assertEqual(last["content_total"], 3)
        self.assertIsNone(last["selected"])
        self.assertFalse(last["more"])
        self.assertIsNone(last["next_offset"])
        self.assertEqual([r["ref"] for r in first["matches"]+last["matches"]], sorted(refs))
        selected = self.invoke("search", "--path", self.path, "--source-commit", "a"*40,
                               "--sha256", digest(b"a"))
        self.assertEqual(selected["selected"], refs[0])
        self.assertEqual(selected["matches"][0]["location_total"], 3)
        self.assertEqual(self.invoke("search", "--ref", refs[0])["selected"], refs[0])
        conflict = self.invoke("search", "--ref", refs[0], "--sha256", digest(b"b"))
        self.assertEqual(conflict["matches"], [])
        self.assertEqual(conflict["content_total"], 0)
        self.assertIsNone(conflict["selected"])
        self.assertEqual(self.invoke("search", "--path", "Docs/评估.md")["match_total"], 0)

    def test_same_bytes_or_a_single_keyword_match_do_not_choose_a_version(self):
        a = self.add("a")
        self.add("b", data=b"a")
        same = self.invoke("search", "--sha256", digest(b"a"))
        self.assertEqual(same["match_total"], 2)
        self.assertEqual(same["content_total"], 1)
        self.assertIsNone(same["selected"])
        one = self.invoke("search", "EXAMPLE A", "--path", self.path)
        self.assertEqual(one["matches"][0]["ref"], a)
        self.assertIsNone(one["selected"])

    def test_set_changes_between_pages_and_is_portable(self):
        self.add("a")
        self.add("b")
        args = ["search", "--path", self.path, "--limit", "1"]
        signature = self.invoke(*args)["match_set_sha256"]
        replay = ["--expect-set", signature, "--offset", "1"]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, POS_HOME=tmp):
            other = Registry(Path(tmp))
            try:
                with other.db:
                    for _, doc in reversed(list(self.reg.records("asset", ""))):
                        other.asset(doc)
                self.assertEqual(self.invoke(*args, *replay)["match_total"], 2)
            finally:
                other.db.close()
        self.add("c", "elsewhere")
        self.assertEqual(self.invoke(*args, *replay)["match_total"], 2)
        with self.assertRaisesRegex(Error, "results changed"):
            self.invoke("search", "Example", *replay)
        self.add("d")
        with self.assertRaisesRegex(Error, "results changed"):
            self.invoke(*args, *replay)
        expanded = self.invoke(*args)["match_set_sha256"]
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE kind='asset' AND ref=?",
                                (self.invoke(*args)["matches"][0]["ref"],))
        with self.assertRaisesRegex(Error, "results changed"):
            self.invoke(*args, "--expect-set", expanded)

    def test_bad_selectors_fail_before_restore_or_network(self):
        with patch.object(index, "source", side_effect=AssertionError("unexpected restore")):
            for opts in ([], ["--path", "../bad"], ["--path", "a", "--path", "b"],
                         ["keyword", "--limit", "0"], ["keyword", "--offset", "-1"],
                         ["--sha256", "a"*63], ["--source-commit", "main"], ["--ref", "git.file@abc"],
                         ["--expect-set", "a"*64], ["query", "--expect-set", "bad"]):
                with self.subTest(opts=opts), patch.object(sys, "argv", ["pos", "oeal", "search", *opts]):
                    with self.assertRaises(Error):
                        execute()

    def test_release_metadata_is_searchable_but_not_a_git_file(self):
        doc = dict(schema="pos.asset/1", project=index.PROJECT, id="github.release",
                   kind="evidence", source="GitHub release asset 12", title="Result",
                   conditions="test", location=f"https://github.com/{index.SOURCE}/releases/download/v1/a",
                   sha256=digest(b"example"), dependencies=[], sharing="local-only", verification="candidate")
        doc["version"] = digest(encode(doc))
        with self.reg.db:
            ref = self.reg.asset(doc)
        self.assertEqual(self.invoke("search", "--ref", ref)["selected"], ref)
        self.assertEqual(self.invoke("search", "--ref", ref, "--path", "a")["match_total"], 0)
        with patch.object(index, "_read_pinned", side_effect=AssertionError("unexpected source read")):
            with self.assertRaises(Error):
                self.invoke("read", ref)
            with self.assertRaises(Error):
                self.invoke("compare", self.add("a"), ref)

    def test_damaged_off_page_match_is_not_ignored(self):
        _, last = sorted(self.add(k) for k in "ab")
        doc = self.reg.get("asset", last)
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=? WHERE ref=?", (b"{}", last))
        with self.assertRaisesRegex(Error, "record digest mismatch"):
            self.invoke("search", "--path", self.path, "--limit", "1")
        for key, value in [("title", ""), ("version", "d"*64)]:
            with self.subTest(key=key), self.reg.db:
                body = encode(dict(doc, **{key: value}))
                self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE ref=?",
                                    (body, digest(body), last))
            with self.assertRaises(Error):
                self.invoke("search", "--path", self.path, "--limit", "1")

    def test_compare_checks_both_pins_and_paths_first(self):
        a, b, c = self.add("a"), self.add("b"), self.add("c", "other")
        with patch.object(index, "_read_pinned", side_effect=AssertionError("unexpected source read")):
            for opts in ([a, a], [a, c], [a, b, "--expect-right-sha256", digest(b"c")],
                         [a, b, "--expect-left-sha256", digest(b"c")]):
                with self.subTest(opts=opts), self.assertRaises(Error):
                    self.invoke("compare", *opts)

    def test_bounded_diff(self):
        def content(text):
            return dict(text=text, sha256=digest(text.encode()))

        left = content("abc\n")
        self.assertTrue(selection.difference(left, left)["identical"])
        diff = selection.difference(left, content("abc"))
        self.assertFalse(diff["identical"])
        self.assertIn("-abc\n", diff["diff"])
        self.assertIn("+abc", diff["diff"])
        self.assertNotIn("text", diff["left"])
        for text in ("字"*9000, "many\n"*150):
            out = selection.difference(left, content(text))
            self.assertTrue(out["truncated"])
            self.assertLessEqual(len(out["diff"]), 120)
            self.assertLessEqual(sum(len(s.encode()) for s in out["diff"]), 24000)
        with self.assertRaisesRegex(Error, "too many lines"):
            selection.difference(content("large\n"*4097), left)
