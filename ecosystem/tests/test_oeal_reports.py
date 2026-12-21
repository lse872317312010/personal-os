"""Compare private metadata from two offline OEAL checks, including index churn."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ecosystem.cli import execute
from ecosystem.core import Error, decode, digest, encode
from integrations.github import oeal_reports as reports


def ref(n, kind="git.file"):
    return f"{kind}@{n:064x}"


def reply(report):
    return encode(dict(schema="pos.cli/1", ok=True, data=report)) + b"\n"


def report(items, scope=None, selected=None):
    return reports.make_report("open-engineering-agent-lab", scope or {"path": None},
                               selected or digest(encode(sorted(items))), items)


class Reports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.left, self.right = self.root / "before.private", self.root / "after.private"

    def run_cli(self, *args):
        argv = ["pos", "--read-only", "oeal", *args]
        with patch.object(sys, "argv", argv), patch("ecosystem.core.Registry", side_effect=AssertionError):
            return execute()

    def diff(self, *opts):
        return self.run_cli("audit-diff", str(self.left), str(self.right), *opts)

    def check(self, path, *opts):
        return self.run_cli("audit-check", str(path), *opts)

    def test_single_summary_separates_supplied_digest_from_report_consistency(self):
        items = {ref(1): "matched", ref(2): "unavailable_commit",
                 ref(3, "github.release"): "release_unchecked"}
        data = report(items)
        self.left.write_bytes(reply(data))
        expected = {k: v for k, v in data.items() if k != "outcomes"}
        self.assertEqual(self.check(self.left), dict(schema="pos.oeal-audit-check/1", summary=expected,
                                                    expected_digest_checked=False))
        pin = data["report_sha256"]
        verified = self.check(self.left, "--expect-report", pin)
        self.assertTrue(verified["expected_digest_checked"])
        self.assertEqual(verified["summary"], expected)
        self.assertFalse(verified["summary"]["all_matched"])
        self.assertNotIn(b"git.file@", encode(verified))
        self.assertNotIn(b"github.release@", encode(verified))
        self.assertEqual(self.left.read_bytes(), reply(data))
        self.right.write_bytes(reply(report({})))
        self.assertFalse(self.check(self.right)["summary"]["all_matched"])
        # Even a different, internally valid report cannot satisfy the earlier pin.
        with self.assertRaisesRegex(Error, "input report.*digest"):
            self.check(self.right, "--expect-report", pin)
        for opts in (["--expect-report", "bad"], ["--expect-report", pin] * 2):
            with self.subTest(opts=opts), self.assertRaises(Error):
                self.check(self.left, *opts)

    def test_invalid_report_names_the_side_without_disclosing_paths_or_references(self):
        data = report({ref(1): "matched", ref(2): "unavailable_commit"})
        self.left.write_bytes(reply(data))
        self.right.write_bytes(reply(dict(data, matched=2)))
        with self.assertRaisesRegex(Error, "after report.*totals") as error:
            self.diff()
        self.assertEqual(error.exception.code, 4)
        self.assertNotIn(str(self.root), str(error.exception))
        self.assertNotIn(ref(1), str(error.exception))
        self.assertEqual(self.check(self.left)["summary"]["matched"], 1)
        with self.assertRaisesRegex(Error, "input report.*totals"):
            self.check(self.right)
        self.left, self.right = self.right, self.left
        with self.assertRaisesRegex(Error, "before report.*totals"):
            self.diff()
        self.left.write_bytes(reply(dict(data, report_sha256="0" * 64)))
        with self.assertRaisesRegex(Error, "before report.*checksum"):
            self.diff()
        self.left.write_bytes(reply(data))
        with self.assertRaisesRegex(Error, "after report.*digest"):
            self.diff("--expect-after", "0" * 64)
        with self.assertRaisesRegex(Error, "before report.*digest"):
            self.diff("--expect-before", "0" * 64)

    def test_bad_file_diagnostics_preserve_codes_without_echoing_input(self):
        self.left.write_bytes(reply(report({})))
        private = self.root / "unavailable-private-name"
        with self.assertRaisesRegex(Error, "input report file unavailable") as error:
            self.check(private)
        self.assertEqual(error.exception.code, 5)
        self.assertNotIn(private.name, str(error.exception))
        with self.assertRaisesRegex(Error, "input report.*regular") as error:
            self.check(self.root)
        self.assertEqual(error.exception.code, 3)
        for raw in (b"{", b"\xff", b'{"private":true,"private":false}', b"[" * 2000):
            self.right.write_bytes(raw)
            with self.assertRaisesRegex(Error, "after report") as error:
                self.diff()
            self.assertEqual(error.exception.code, 2)
            self.assertNotIn("private", str(error.exception))
        self.right.unlink()
        with self.assertRaisesRegex(Error, "after report file unavailable"):
            self.diff()

    def test_cancellation_is_not_parity_and_changes_have_direction(self):
        left = {ref(1): "matched", ref(2): "unavailable_commit", ref(3): "lfs_pointer",
                ref(4): "unavailable_tree", ref(5): "matched", ref(6): "sha256_mismatch"}
        right = {ref(1): "unavailable_blob", ref(2): "matched", ref(3): "lfs_pointer",
                 ref(4): "missing_or_nonregular_file", ref(5): "matched", ref(6): "sha256_mismatch"}
        self.left.write_bytes(reply(report(left)))
        self.right.write_bytes(reply(report(right)))
        result = self.diff()
        self.assertTrue(result["same_set"])
        self.assertEqual(result["before"]["matched"], result["after"]["matched"])
        self.assertEqual((result["change_total"], result["row_total"]), (3, 3))
        self.assertEqual([r["change"] for r in result["rows"]], ["lost_match", "gained_match", "issue_changed"])
        self.assertEqual(result["counts"]["unchanged"], 3)
        self.assertEqual(result["rows"][0], dict(ref=ref(1), before="matched", after="unavailable_blob",
                                                change="lost_match"))
        self.assertEqual([r["ref"] for r in self.diff("--show", "unmatched")["rows"]],
                         [ref(i) for i in (1, 3, 4, 6)])
        self.left, self.right = self.right, self.left
        self.assertEqual(self.diff()["rows"][0]["change"], "gained_match")

    def test_index_additions_and_omitted_attachments_are_not_recoveries_or_loss(self):
        first, second, third = (ref(i, "github.release") for i in range(3))
        a = {ref(1): "matched", first: "matched", second: "release_unchecked", third: "release_sha256_mismatch"}
        b = {ref(2): "matched", first: "release_unchecked", second: "matched", third: "matched"}
        self.left.write_bytes(reply(report(a)))
        self.right.write_bytes(reply(report(b)))
        result = self.diff()
        self.assertFalse(result["same_set"])
        self.assertEqual(result["counts"], dict(added=1, removed=1, gained_match=1, lost_match=0,
                                                newly_checked=1, now_unchecked=1, issue_changed=0, unchanged=0))
        self.assertEqual(result["after"]["release_matched"], 2)
        self.assertIsNone(result["rows"][0]["after"])
        self.assertIsNone(result["rows"][1]["before"])
        self.assertEqual([row["ref"] for row in self.diff("--show", "unmatched")["rows"]], [first])

    def test_paged_totals_and_pins_include_unchanged_off_page_results(self):
        a = {ref(n): "unavailable_commit" for n in range(129)}
        b = {key: "matched" for key in reversed(a)}
        old, new = report(a), report(b)
        self.left.write_bytes(reply(old))
        self.right.write_bytes(reply(new))
        pins = ["--expect-before", old["report_sha256"], "--expect-after", new["report_sha256"]]
        page = self.diff(*pins, "--limit", "100")
        self.assertEqual((page["row_total"], page["next_offset"], page["more"]), (129, 100, True))
        tail = self.diff(*pins, "--limit", "100", "--offset", "100")
        self.assertEqual([r["ref"] for r in page["rows"] + tail["rows"]], list(a))
        self.assertEqual((tail["next_offset"], tail["more"], tail["after"]["all_matched"]), (None, False, True))
        self.assertEqual(tail["counts"], page["counts"])
        b[ref(0)] = "unavailable_tree"
        self.right.write_bytes(reply(report(b)))
        with self.assertRaisesRegex(Error, "digest"):
            self.diff(*pins, "--offset", "100")
        for flags in (["--limit", "0"], ["--offset", "-1"], ["--limit", "101"],
                      ["--expect-before", "X"], ["--expect-after", "0"*64] * 2,
                      ["--show", "all", "--show", "changes"]):
            with self.subTest(flags=flags), self.assertRaises(Error):
                self.diff(*flags)

    def test_fresh_session_example_covers_unmatched_across_pages_and_a_removed_version(self):
        def key(i):
            return ref(i, "git.file" if i <= 25 else "github.release")

        past = {key(i): "matched" for i in range(1, 31)}
        past.update({key(i): "unavailable_blob" for i in range(4, 9)})
        past.update({key(26): "release_unchecked", key(27): "release_unchecked"})
        current = {key(i): "matched" for i in range(2, 32)}
        current.update({key(i): "unavailable_commit" for i in range(2, 19)})
        current.update({key(27): "release_unchecked", key(28): "release_unchecked",
                        key(29): "release_sha256_mismatch"})
        self.left.write_bytes(reply(report(past)))
        self.right.write_bytes(reply(report(current)))
        first = self.diff("--show", "unmatched")
        self.assertEqual((first["before"]["matched"], first["after"]["matched"]), (23, 10))
        self.assertEqual((first["row_total"], first["change_total"], first["next_offset"]), (20, 22, 12))
        self.assertEqual(first["counts"], dict(added=1, removed=1, gained_match=0, lost_match=13,
                                               newly_checked=1, now_unchecked=1, issue_changed=5, unchanged=9))
        last = self.diff("--show", "unmatched", "--offset", str(first["next_offset"]),
                         "--expect-before", first["before"]["report_sha256"],
                         "--expect-after", first["after"]["report_sha256"])
        self.assertFalse(last["more"])
        rows = first["rows"] + last["rows"]
        self.assertEqual([r["ref"] for r in rows], sorted(k for k in current if current[k] != "matched"))
        self.assertEqual([r["ref"] for r in rows if r["change"] == "unchanged"], [key(27)])
        self.assertEqual(self.diff()["rows"][0]["change"], "removed")

    def test_only_compare_the_same_selection_and_consistent_membership(self):
        states = {ref(1): "matched"}
        self.left.write_bytes(reply(report(states)))
        # One exact path and the entire index can contain the very same version.
        self.right.write_bytes(reply(report(states, {"path": "example"})))
        with self.assertRaisesRegex(Error, "selectors"):
            self.diff()
        for rows, pin in [(states, "1"*64), ({ref(2): "matched"}, report(states)["match_set_sha256"])]:
            self.right.write_bytes(reply(report(rows, selected=pin)))
            with self.assertRaisesRegex(Error, "membership"):
                self.diff()

    def test_no_match_is_never_complete_even_without_changes(self):
        for f in (self.left, self.right):
            f.write_bytes(reply(report({})))
        result = self.diff()
        self.assertFalse(result["before"]["all_matched"] or result["after"]["all_matched"])
        self.assertTrue(result["same_set"])
        self.assertEqual((result["change_total"], result["rows"], result["more"]), (0, [], False))
        unsupported = report({ref(12, "pwm.pulse"): "unsupported_reference"})
        self.assertEqual(unsupported["matched"], 0)
        self.assertEqual(unsupported["issue_counts"], {"unsupported_reference": 1})

    def test_reject_bad_envelopes_tampering_and_incompatible_statuses(self):
        ok = report({ref(1): "matched"})
        self.left.write_bytes(reply(ok))
        invalid = [reply(dict(ok, matched=True)), reply(dict(ok, outcomes={ref(1): "release_unchecked"})),
                   reply(dict(ok, outcomes={ref(1, "github.release"): "unavailable_commit"})),
                   reply(dict(ok, outcomes={ref(1): "unavailable_commit"})),
                   reply(dict(ok, report_sha256="a"*64)), reply(dict(ok, extra="not allowed")),
                   reply(dict(ok, outcomes={"git.file@123": "matched"})),
                   reply(dict(ok, outcomes={ref(1, "other"): "matched"})),
                   reply(ok).replace(b'"ok":true', b'"ok":false'), reply(ok).replace(b'"ok":true', b'"ok":true,"ok":true'),
                   reply(ok).replace(b"pos.cli/1", b"pos.cli/2"), reply({}), b"", b"{}"]
        for data in invalid:
            self.right.write_bytes(data)
            with self.subTest(data=data[:40]), self.assertRaises(Error):
                self.diff()
        with patch.object(reports, "MAX_BYTES", 10), self.assertRaisesRegex(Error, "oversized"):
            self.diff()

    def test_standalone_no_index_no_site_packages_and_windows_encoding(self):
        data = report({ref(1): "unavailable_blob"})
        raw = reply(data)
        self.left.write_bytes(raw)
        self.right.write_bytes(raw.decode().replace("\n", "\r\n").encode("utf-16"))
        home = self.root / "never-created"
        cli = Path(__file__).resolve().parents[2] / "pos"
        env = dict(os.environ, POS_HOME=str(home), POS_OEAL_REPO=str(home), PATH="")
        run = subprocess.run([sys.executable, "-B", "-S", str(cli), "--read-only", "oeal", "audit-diff",
                              str(self.left), str(self.right), "--show", "all"],
                             env=env, capture_output=True, cwd=self.root, timeout=30, check=True)
        result = decode(run.stdout)["data"]
        self.assertEqual(result["change_total"], 0)
        self.assertEqual(result["rows"][0]["change"], "unchanged")
        self.assertEqual(result["before"]["report_sha256"], data["report_sha256"])
        cmd = [sys.executable, "-B", "-S", str(cli), "--read-only", "oeal", "audit-check",
               str(self.right), "--expect-report", data["report_sha256"]]
        run = subprocess.run(cmd, env=env, capture_output=True, cwd=self.root, timeout=30, check=True)
        standalone = decode(run.stdout)["data"]
        self.assertEqual(standalone["summary"], result["after"])
        self.assertTrue(standalone["expected_digest_checked"])
        self.right.write_bytes(reply(dict(data, matched=1)))
        bad = subprocess.run(cmd, env=env, capture_output=True, cwd=self.root, timeout=30)
        self.assertEqual(bad.returncode, 4)
        failure = decode(bad.stdout)
        self.assertFalse(failure["ok"])
        self.assertNotIn("data", failure)
        self.assertNotIn(ref(1).encode(), bad.stdout)
        self.assertFalse(home.exists())
        self.assertEqual(self.left.read_bytes(), raw)
