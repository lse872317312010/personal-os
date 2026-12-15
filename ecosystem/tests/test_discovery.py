"""Grouped local discovery uses exactly the same lookup as each original command."""
import json
import os
import subprocess
import sys
from unittest.mock import patch

from ecosystem.cli import dispatch, parser
from ecosystem.core import Catalog, Error, encode
from ecosystem.tests.test_registry import Local, candidate


class Discovery(Local):
    def test_no_local_index_is_not_no_results(self):
        empty = self.home / "not-created"
        proc = subprocess.run([sys.executable, "pos", "discover", "--query", "QuantOs"],
                              env={**os.environ, "POS_HOME": str(empty)},
                              check=True, capture_output=True, timeout=20)
        report = json.loads(proc.stdout)["data"]
        self.assertEqual(report["schema"], "pos.discovery/1")
        self.assertEqual(report["index"], "missing")
        self.assertIsNone(report["assets"])
        self.assertFalse(empty.exists())
        self.assertEqual(report["projects"][0]["id"], "QuantOs")
        self.assertTrue(report["capabilities"])

        actual = self.cli("discover", "--query", "QuantOs")
        self.assertEqual(actual["index"], "available")
        self.assertEqual(actual["assets"], [])
        self.assertEqual(actual["projects"], report["projects"])

    def test_separate_queries_are_equal_and_leave_snapshot_unchanged(self):
        with self.reg.db:
            self.reg.asset(candidate("quantos.costs", title="sample", project="QuantOs"))
        before = (self.home / "registry.db").read_bytes()
        report = self.cli("--read-only", "discover", "--query", "qUanTos")
        self.assertEqual(report["intent"], self.cli("--read-only", "intent"))
        self.assertFalse(report["more"])
        for key in ("projects", "capabilities", "assets"):
            self.assertEqual(report[key], self.cli("--read-only", key, "--query", "qUanTos"))
        self.assertEqual(report["assets"][0]["verification"], "candidate")
        self.assertEqual(before, (self.home / "registry.db").read_bytes())

    def test_distinct_lengths_use_same_offset_and_indicate_more(self):
        with self.reg.db:
            for n in range(3):
                self.reg.asset(candidate("test-" + str(n), title="QUANTOS"))
        def query(offset):
            return dispatch(self.reg, parser().parse_args(["discover", "--query", "QuantOs",
                                                           "--limit", "1", "--offset", str(offset)]))
        pages = [query(i) for i in range(3)]
        available = self.cli("capabilities", "--query", "QuantOs")
        for i, page in enumerate(pages):
            self.assertEqual(page["capabilities"], available[i:i+1])
            self.assertEqual("capabilities" in page["more"], i + 1 < len(available))
            self.assertEqual("assets" in page["more"], i < 2)
        self.assertEqual(pages[1]["projects"], [])
        self.assertEqual([p["assets"][0]["id"] for p in pages], ["test-0", "test-1", "test-2"])

    def test_literal_search_never_runs_manifest_or_reads_body(self):
        with self.reg.db:
            self.reg.asset(candidate("literal", title="100%[_]", location="manual:do-not-open"))
        args = parser().parse_args(["discover", "--query", "%[_]"])
        with patch.object(self.reg, "payload", side_effect=AssertionError("unexpected payload")), \
                patch.object(subprocess, "run", side_effect=AssertionError("unexpected tool call")):
            self.assertEqual(dispatch(self.reg, args)["assets"][0]["id"], "literal")
        self.assertEqual(self.cli("discover", "--query", "%wildcard%")["assets"], [])

    def test_missing_index_still_requires_valid_overlay_and_query(self):
        bad = self.home / "bad"
        bad.mkdir()
        (bad / "private.json").write_bytes(encode([dict(id="invalid")]))
        with self.assertRaises(Error):
            Catalog(bad)
        for flags in ([], ["--query", " "], ["--query", "q" * 257],
                      ["--query", "x", "--limit", "101"], ["--query", "x", "--offset", "-1"]):
            with self.assertRaises(Error):
                dispatch(self.reg, parser().parse_args(["discover", *flags]))

    def test_corrupt_index_or_record_never_reported_as_missing(self):
        with self.reg.db:
            self.reg.asset(candidate("quantos"))
            self.reg.db.execute("UPDATE records SET digest='broken' WHERE kind='asset'")
        self.cli("discover", "--query", "QuantOs", code=4)
        broken = self.home / "broken"
        broken.mkdir(mode=0o700)
        (broken / "registry.db").write_bytes(b"invalid database")
        proc = subprocess.run([sys.executable, "pos", "discover", "--query", "QuantOs"],
                              env={**os.environ, "POS_HOME": str(broken)},
                              capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 5)
        self.assertFalse(json.loads(proc.stdout)["ok"])
