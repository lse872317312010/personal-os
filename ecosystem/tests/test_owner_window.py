"""Read-only CLI windows over a synthetic owner catalog, without GitHub or a local index."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import cli, portable
from ecosystem.core import Error, digest, encode
from ecosystem.tests.test_owner_pages import note
from ecosystem.tests.test_owner_vault import Memory, PATH, sample
from integrations.github import catalog_pages as pages
from integrations.github import owner_session, vault


def keys(rows):
    return [row["sha256"] for row in rows]


class OwnerWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Make the first 32-item CLI window span two physical pages.
        small = patch.object(pages, "ROWS", 31)
        small.start()
        cls.addClassCleanup(small.stop)
        store = Memory()
        session = vault.Vault(store, initialize=True)
        cls.legacy = session.publish()["commit"]
        cls.primary = digest(store.history[0][PATH])
        other = session.stage("pwm.pulse", sample("sim-" + "2" * 64))
        cls.uncited = session.stage("pwm.pulse", sample("sim-" + "3" * 64))
        cls.originals = sorted((cls.primary, other, cls.uncited))
        cls.other_path = session.rows[other]["path"]
        cls.linked = [session.stage("finding", note(cls.primary, i)) for i in range(10)]
        for i in range(10, 46):
            session.stage("finding", note(other, i))
        cls.commit = session.publish()["commit"]
        cls.rows = list(session.rows.values())
        session.stage("pwm.pulse", sample("sim-" + "4" * 64))
        session.stage("finding", note(cls.primary, 46))
        session.publish()
        cls.history = store.history

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / ".pos"
        self.store = Memory()
        self.store.history = self.history[:-1]
        for mock in (patch.dict(os.environ, POS_HOME=str(self.home)),
                     patch.object(owner_session, "Store", return_value=self.store)):
            mock.start()
            self.addCleanup(mock.stop)

    def tearDown(self):
        self.assertFalse(self.home.exists())
        self.assertEqual(self.store.writes, 0)

    def call(self, *args):
        with patch.object(sys, "argv", ["pos", "--read-only", "vault", *args]):
            return cli.execute()

    def assert_directory_only(self, read):
        for call in read.call_args_list:
            self.assertFalse(call.args[1].startswith(("experiments/", "records/")), call.args[1])

    def test_list_continues_the_same_directory_after_main_advances(self):
        first = self.call("list")
        self.assertEqual((first["offset"], first["limit"], first["next_offset"]), (0, 32, 32))
        self.assertTrue(first["more"])
        self.store.history.append(self.history[-1])
        last = self.call("list", "--commit", first["commit"], "--offset", str(first["next_offset"]),
                         "--limit", "17")
        self.assertEqual(last["catalog_sha256"], first["catalog_sha256"])
        self.assertEqual((last["commit"], last["total"], last["entry_total"]), (self.commit, 49, 49))
        self.assertEqual(first["entries"] + last["entries"], self.rows)
        self.assertFalse(last["more"])
        self.assertIsNone(last["next_offset"])
        self.assertEqual(self.call("list")["total"], 51)

    def test_last_single_match_is_still_ambiguous_and_no_subset_is_rechecked(self):
        query = ("recall", "--query", "PWM", "--check-matches")
        with patch.object(self.store, "read", wraps=self.store.read) as read:
            first = self.call(*query, "--limit", "2")
            self.store.history.append(self.history[-1])
            last = self.call(*query, "--limit", "2", "--offset", "2", "--commit", first["commit"])
        self.assertEqual([first["next_offset"], last["next_offset"]], [2, None])
        self.assertEqual(keys(first["matches"]), self.originals[:2])
        self.assertEqual(keys(last["matches"]), self.originals[2:])
        for part in (first, last):
            self.assertEqual((part["state"], part["match_total"], part["total"]), ("multiple", 3, 49))
            self.assertIsNone(part["selected"])
            self.assertEqual(part["checked"], [])
            self.assertNotIn("result", part)
        self.assertFalse(last["more"])
        self.assert_directory_only(read)
        whole = self.call(*query, "--commit", self.commit, "--limit", "3")
        self.assertEqual(keys(whole["checked"]), self.originals)
        self.assertIsNone(whole["selected"])

    def test_card_search_windows_cover_sorted_matches_and_empty_results_stay_empty(self):
        args = ("recall", "--query", "方法卡", "--check-matches")
        with patch.object(self.store, "read", wraps=self.store.read) as read:
            first = self.call(*args)
            last = self.call(*args, "--commit", first["commit"], "--offset", str(first["next_offset"]))
            absent = self.call("recall", "--query", "量化回测")
            empty = self.call("list", "--evidence", self.uncited)
        self.assert_directory_only(read)
        self.assertEqual((first["match_total"], first["next_offset"], last["more"]), (46, 32, False))
        cards = sorted(row["sha256"] for row in self.rows if row["kind"] == "finding")
        self.assertEqual(keys(first["matches"] + last["matches"]), cards)
        self.assertEqual(first["checked"] + last["checked"], [])
        self.assertEqual((absent["state"], absent["match_total"], absent["matches"]), ("no_match", 0, []))
        self.assertEqual((empty["entry_total"], empty["entries"], empty["next_offset"]), (0, [], None))

    def test_evidence_filter_reaches_cards_beyond_the_inline_eight(self):
        result = self.call("recall", "--id", self.primary)
        self.assertEqual(keys(result["findings"]), self.linked[:8])
        self.assertTrue(result["more_findings"])
        self.assertEqual(result["finding_total"], 10)
        self.store.history.append(self.history[-1])
        tail = self.call("list", "--evidence", self.primary, "--commit", result["commit"],
                         "--offset", "8", "--limit", "2")
        self.assertEqual((tail["entry_total"], tail["total"]), (10, 49))
        self.assertEqual(keys(tail["entries"]), self.linked[8:])
        self.assertFalse(tail["more"])
        for key in (self.linked[0], "0" * 64):
            with self.subTest(key=key), self.assertRaisesRegex(Error, "unknown primary evidence"):
                self.call("list", "--evidence", key)

    def test_site_reference_selects_the_original_across_versions_and_other_receipts(self):
        self.store.history.append(self.history[-1])
        for commit in (self.legacy, self.commit, self.store.head()):
            with self.subTest(commit=commit), patch.object(self.store, "read", wraps=self.store.read) as read:
                found = self.call("recall", "--ref", portable.ASSET, "--commit", commit)
                self.assertEqual(found["selected"], self.primary)
                self.assertEqual(found["state"], "rechecked")
                self.assertEqual(found["commit"], commit)
                self.assertEqual(found["result"]["asset"], portable.ASSET)
                self.assertEqual(found["result"]["receipt"], portable.ORIGINAL)
                self.assertEqual(found["result"]["file"], PATH)
                self.assertFalse(found["reexecuted"])
                self.assertFalse(any(c.args[1].startswith("records/pwm.pulse/") for c in read.call_args_list))
                self.assertEqual(found, self.call("recall", "--id", self.primary, "--commit", commit))
        self.assertEqual(self.call("recall", "--query", "PWM")["match_total"], 4)
        other = self.call("recall", "--id", self.uncited)
        self.assertEqual(other["result"]["asset"], portable.ASSET)
        self.assertNotEqual(other["result"]["receipt"], portable.ORIGINAL)

    def test_absent_reference_never_selects_a_similar_experiment_or_filename(self):
        for commit in (self.legacy, self.commit):
            with self.subTest(commit=commit), patch.object(self.store, "read", wraps=self.store.read) as read:
                for value in ("0" * 64, self.primary, self.uncited):
                    with self.assertRaisesRegex(Error, "study not found"):
                        self.call("recall", "--ref", "pwm.pulse@" + value, "--commit", commit)
                with self.assertRaisesRegex(Error, "unknown asset digest"):
                    self.call("recall", "--id", portable.ASSET.split("@")[1], "--commit", commit)
                self.assert_directory_only(read)

    def test_invalid_or_mixed_site_locators_stop_before_access(self):
        ref, sha = portable.ASSET, self.primary
        with patch.object(owner_session, "Store", side_effect=AssertionError):
            for args in (("--ref", ref, "--id", sha), ("--ref", ref, "--query", "PWM"),
                         ("--ref", ref, "--check-matches"), ("--ref", ref, "--ref", ref),
                         ("--ref", ref, "--commit", self.commit, "--commit", self.legacy),
                         ("--id", sha, "--id", self.uncited), ("--query", "PWM", "--query", "回测"),
                         ("--ref", ref[:-1]), ("--ref", ref + "0"), ("--ref", ref.replace(".", "/")),
                         ("--ref", sha), ("--id", ref), ("--id", sha[:12]),
                         ("--query", "找出 PWM，实验版本为 " + ref), ("--query", "PWM.PULSE＠123"),
                         ("--query", "核对 PWM，实验版本为 pwm.pulse"), ("--query", "核对电流，文件 SHA-256"),
                         ("--query", "核对电流，实验版本为 000000000000"),
                         ("--query", "核对电流。文件 SHA-256 为 " + sha[:12]),
                         ("--query", "请核对电流 " + sha)):
                with self.subTest(args=args), self.assertRaises(Error):
                    self.call("recall", *args)
            with self.assertRaisesRegex(Error, "choose one"):
                self.call("list", "--evidence", sha, "--evidence", self.uncited)

    def test_audit_counts_only_the_requested_rows_and_checks_their_dependencies(self):
        first = self.call("audit", "--limit", "1")
        self.assertTrue(first["more"])
        self.assertFalse(first["complete"])
        with patch.object(self.store, "read", wraps=self.store.read) as read:
            last = self.call("audit", "--commit", self.commit, "--offset", "48", "--limit", "1")
        self.assertEqual(last["entries"], self.rows[-1:])
        self.assertEqual(last["rechecked"], 1)
        self.assertFalse(last["more"])
        self.assertFalse(last["complete"])
        self.assertCountEqual([c.args[1] for c in read.call_args_list],
                              [vault.POLICY, vault.CATALOG, pages.path(0), pages.path(1),
                               self.rows[-1]["path"], self.other_path])
        full = self.call("audit", "--limit", "128")
        self.assertEqual(full["rechecked"], 49)
        self.assertTrue(full["complete"])
        self.assertFalse(full["execution_performed"])

    def test_export_contains_only_the_pinned_directory_and_verifiable_pages(self):
        self.store.history.append(self.history[-1])
        for commit, count in ((self.legacy, 0), (self.commit, 2)):
            with self.subTest(commit=commit), patch.object(self.store, "read", wraps=self.store.read) as read:
                data = self.call("export", "--commit", commit)
                self.assertEqual(set(data), {"schema", "commit", "catalog_sha256", "manifest", "pages"})
                self.assertEqual((data["schema"], data["commit"]), ("pos.owner-export/1", commit))
                root = self.store.read(commit, vault.CATALOG)
                self.assertEqual(vault.serialize(data["manifest"]), root)
                self.assertEqual(data["catalog_sha256"], digest(root))
                descriptors = data["manifest"].get("pages", [])
                self.assertEqual(len(descriptors), count)
                self.assertEqual(len(data["pages"]), count)
                for desc, page in zip(descriptors, data["pages"], strict=True):
                    raw = vault.serialize(page)
                    self.assertEqual((digest(raw), len(raw)), (desc["sha256"], desc["size"]))
                    self.assertEqual(raw, self.store.read(commit, desc["path"]))
                wire = encode(data)
                self.assertNotIn(note(self.primary, 0)["statement"].encode(), wire)
                self.assertNotIn(b'"receipt"', wire)
                self.assert_directory_only(read)

    def test_direct_tail_is_the_same_window_without_traversing_other_replies(self):
        first = self.call("recall", "--query", "研究卡片", "--limit", "15")
        self.assertEqual((first["match_total"], first["last_offset"]), (46, 45))
        self.store.history.append(self.history[-1])
        with patch.object(self.store, "read", wraps=self.store.read) as read:
            query = ["recall", "--query", "研究卡片", "--limit", "15", "--commit", first["commit"],
                     "--check-matches"]
            with patch.object(self.store, "files", wraps=self.store.files) as files:
                last = self.call(*query, "--last")
                self.assertEqual(files.call_count, 2)  # current policy and one pinned directory
            self.assertEqual(self.call(*query, "--offset", "45"), last)
            self.assertEqual(len(last["matches"]), 1)
            self.assertEqual((last["state"], last["selected"], last["checked"]), ("multiple", None, []))
            self.assertEqual((last["more"], last["next_offset"]), (False, None))
            self.assert_directory_only(read)

    def test_direct_tail_counts_filtered_rows_and_never_overstates_coverage(self):
        linked = self.call("list", "--last", "--evidence", self.primary, "--limit", "5")
        self.assertEqual((linked["entry_total"], linked["offset"], len(linked["entries"])), (10, 5, 5))
        self.assertEqual(keys(linked["entries"]), self.linked[5:])
        for args in [("list", "--evidence", self.uncited), ("recall", "--query", "不匹配的不存在项目")]:
            page = self.call(*args, "--last")
            self.assertEqual((page["offset"], page["last_offset"], page["more"]), (0, 0, False))
        tail = self.call("audit", "--last", "--limit", "16")
        self.assertEqual((tail["offset"], tail["rechecked"], tail["complete"]), (48, 1, False))
        small = self.call("audit", "--last", "--limit", "49")
        self.assertEqual((small["offset"], small["rechecked"], small["complete"]), (0, 49, True))

    def test_bad_windows_never_turn_into_an_unpinned_or_empty_continuation(self):
        for args in (("list",), ("audit",), ("recall", "--query", "PWM")):
            with self.subTest(args=args), patch.object(owner_session, "Store", side_effect=AssertionError):
                for conflict in (("--last", "--offset", "0"), ("--offset", "0", "--last")):
                    with self.assertRaises(Error):
                        self.call(*args, *conflict)
                with self.assertRaisesRegex(Error, "requires the original --commit"):
                    self.call(*args, "--offset", "1")
                for option, value in (("--limit", "0"), ("--limit", "129"), ("--offset", "-1")):
                    with self.assertRaisesRegex(Error, "invalid catalog page range"):
                        self.call(*args, option, value)
        with self.assertRaisesRegex(Error, "invalid catalog page range"):
            self.call("recall", "--query", "PWM", "--offset", "3", "--commit", self.commit)
