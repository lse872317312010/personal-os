"""Exercise catalog migration and append-only storage with a public in-memory sample."""
import unittest
from unittest.mock import patch

from ecosystem.core import Error, decode, digest
from ecosystem.tests.test_owner_vault import Memory, PATH, sample
from integrations.github import catalog_pages as pages
from integrations.github import finding, vault


def note(primary, number):
    return finding.capture(dict(kind="method", title=f"样本复核 {number}", statement="比较两组末值",
                                conditions="公开仿真", limits="未经实测", next="核对时刻", evidence=[primary]))


class OwnerPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store = Memory()
        session = vault.Vault(store, initialize=True)
        cls.primary = digest(store.history[0][PATH])
        # Recreate a full v1 catalog, including its original flat record paths.
        with patch.object(vault, "INLINE_ROWS", 512):
            for i in range(1, 512):
                session.stage("finding", note(cls.primary, i))
            cls.legacy = session.publish()["commit"]
        session = vault.Vault(store)
        cls.first = session.stage("finding", note(cls.primary, 512))
        cls.migrated = session.publish()["commit"]
        for i in range(513, pages.ROWS):
            session.stage("finding", note(cls.primary, i))
        cls.full = session.publish()["commit"]
        for i in (pages.ROWS, pages.ROWS + 1):
            session.stage("finding", note(cls.primary, i))
        session.publish()
        cls.history = store.history

    def setUp(self):
        self.store = Memory()
        self.store.history = [tree.copy() for tree in self.history]
        self.tree = self.store.history[-1]

    def test_batched_pages_have_the_same_checks_as_sequential_reads(self):
        original = self.store.head()

        def batch(commit, paths):
            self.assertEqual(commit, original)
            self.assertEqual(paths, [pages.path(0), pages.path(1)])
            return [self.tree[p] for p in paths]

        baseline = vault.Vault(self.store).rows
        self.store.read_pages = batch
        self.assertEqual(vault.Vault(self.store).rows, baseline)
        for transform in (lambda x: x[:-1], lambda x: x[::-1], lambda x: [None] * 2):
            with patch.object(self.store, "read_pages", lambda c, p, f=transform: f(batch(c, p))), \
                    self.assertRaises(Error):
                vault.Vault(self.store)
        with patch.object(self.store, "head", side_effect=[self.store.head(), self.legacy]), self.assertRaises(Error):
            vault.Vault(self.store)
        self.assertEqual(self.store.writes, 0)

    def test_migration_preserves_the_512_original_records_and_pinned_catalog(self):
        old = vault.Vault(self.store, commit=self.legacy)
        new = vault.Vault(self.store, commit=self.migrated)
        self.assertEqual(old.manifest["schema"], "pos.asset-catalog/1")
        self.assertEqual(len(old.rows), 512)
        self.assertEqual(new.manifest["schema"], pages.SCHEMA)
        self.assertEqual(new.manifest["total"], 513)
        self.assertEqual(list(new.rows.values())[:-1], old.manifest["entries"])
        for row in old.rows.values():
            path = row["path"]
            self.assertEqual(self.store.read(self.legacy, path), self.tree[path])
        self.assertEqual(old.inspect(self.primary)["commit"], self.legacy)
        self.assertEqual(new.inspect(self.first), note(self.primary, 512))
        self.assertEqual(new.rows[self.first]["path"],
                         f"records/finding/{self.first[0]}/{self.first[:2]}/{self.first}.json")

    def test_replaying_a_legacy_record_does_not_force_a_migration(self):
        self.store.history[-1] = {p: self.store.read(self.legacy, p) for p in self.store.files(self.legacy)}
        session = vault.Vault(self.store)
        session.stage("finding", note(self.primary, 1))
        self.assertEqual(session.changes()[1], {})
        self.assertFalse(session.publish()["changed"])
        self.assertEqual(self.store.writes, 0)
        self.store.history[-1][pages.path(0)] = self.tree[pages.path(0)]
        with self.assertRaisesRegex(Error, "unexpected pages"):
            vault.Vault(self.store)

    def test_crossing_a_page_then_appending_changes_only_the_tail_and_new_record(self):
        full = decode(self.store.read(self.full, vault.CATALOG))
        session = vault.Vault(self.store)
        self.assertEqual([p["count"] for p in full["pages"]], [pages.ROWS])
        self.assertEqual([p["count"] for p in session.manifest["pages"]], [pages.ROWS, 2])
        self.assertEqual(full["pages"][0], session.manifest["pages"][0])
        self.assertEqual(self.store.read(self.full, pages.path(0)), self.tree[pages.path(0)])
        tail = decode(self.tree[pages.path(1)])["entries"]
        card = note(self.primary, pages.ROWS + 2)
        key = session.stage("finding", card)
        self.assertEqual(session.stage("finding", card), key)
        doc, writes = session.changes()
        path = f"records/finding/{key[0]}/{key[:2]}/{key}.json"
        self.assertEqual(set(writes), {"README.md", vault.CATALOG, pages.path(1), path})
        self.assertEqual(decode(writes[pages.path(1)])["entries"], tail + [session.rows[key]])
        self.assertEqual(doc["pages"][1]["sha256"], digest(writes[pages.path(1)]))
        self.assertEqual(session.publish()["added"], [key])
        fresh = vault.Vault(self.store)
        self.assertEqual(fresh.inspect(key), card)
        for number in (1, 512, pages.ROWS + 2):
            fresh.stage("finding", note(self.primary, number))
        self.assertEqual(fresh.changes()[1], {})
        self.assertFalse(fresh.publish()["changed"])
        self.assertEqual(self.store.writes, 1)

    def test_append_cannot_rewrite_existing_rows_even_on_the_partial_page(self):
        for index in (0, pages.ROWS):
            with self.subTest(index=index):
                session = vault.Vault(self.store)
                list(session.rows.values())[index]["title"] = "被替换的标题"
                session.stage("finding", note(self.primary, pages.ROWS + 2))
                with self.assertRaises(Error):
                    session.publish()
        self.assertEqual(self.store.writes, 0)

    def test_second_page_card_checks_the_original_evidence_on_read(self):
        session = vault.Vault(self.store)
        key = decode(self.tree[pages.path(1)])["entries"][0]["sha256"]
        # A valid record with a different receipt cannot stand in for the pinned one.
        self.tree[PATH] = vault.serialize(sample("sim-" + "4" * 64))
        with self.assertRaisesRegex(Error, "owner asset differs from catalog"):
            session.inspect(key)

    def test_byte_limits_apply_to_both_reads_and_appends(self):
        full_size = len(self.tree[pages.path(0)])
        for field, limit in (("MAX_DIRECTORY_BYTES", full_size), ("MAX_PAGE_BYTES", full_size - 1)):
            session = vault.Vault(self.store)
            session.stage("finding", note(self.primary, pages.ROWS + 2))
            with self.subTest(field=field), patch.object(pages, field, limit):
                with self.assertRaises(Error):
                    vault.Vault(self.store)
                with self.assertRaises(Error):
                    session.publish()
        self.assertEqual(self.store.writes, 0)

    def test_missing_extra_or_malformed_pages_fail_before_reading_any_page(self):
        original = self.tree.copy()
        for change in ("missing", "extra", "wrong count", "wrong path", "wrong size", "wrong policy"):
            tree = original.copy()
            doc = decode(tree[vault.CATALOG])
            if change == "missing":
                del tree[pages.path(1)]
            elif change == "extra":
                tree[pages.path(2)] = tree[pages.path(1)]
            elif change == "wrong count":
                doc["pages"][1]["count"] = 1
            elif change == "wrong path":
                doc["pages"][1]["path"] = pages.path(0)
            elif change == "wrong size":
                doc["pages"][1]["size"] += 1
            else:
                doc["policy_sha256"] = "0" * 64
            tree[vault.CATALOG] = vault.serialize(doc)
            self.store.history[-1] = tree
            with self.subTest(change=change), patch.object(self.store, "read", wraps=self.store.read) as read:
                with self.assertRaises(Error):
                    vault.Vault(self.store)
                self.assertEqual([c.args[1] for c in read.call_args_list], [vault.POLICY, vault.CATALOG])

    def test_same_size_page_edits_are_detected_by_digest(self):
        path = pages.path(1)
        original = self.tree[path]
        self.tree[path] = original.replace("样本".encode(), "更改".encode(), 1)
        self.assertNotEqual(original, self.tree[path])
        self.assertEqual(len(original), len(self.tree[path]))
        with self.assertRaisesRegex(Error, "catalog page mismatch"):
            vault.Vault(self.store)

    def test_rehashed_pages_still_require_distinct_rows_and_primary_evidence(self):
        first = decode(self.tree[pages.path(0)])["entries"][0]
        original = self.tree[pages.path(1)]
        for change, message in (("within", "invalid entry"), ("across", "invalid entry"),
                                ("absent", "primary evidence"), ("finding", "primary evidence"),
                                ("bucket", "unsafe asset locator"), ("index", "invalid owner catalog page")):
            page = decode(original)
            rows = page["entries"]
            if change == "within":
                rows[1] = rows[0]
            elif change == "across":
                rows[1] = first
            elif change == "absent":
                rows[1]["evidence"] = ["0" * 64]
            elif change == "finding":
                rows[1]["evidence"] = [rows[0]["sha256"]]
            elif change == "bucket":
                key = rows[1]["sha256"]
                rows[1]["path"] = f"records/finding/{key[0]}/{int(key[:2], 16) ^ 1:02x}/{key}.json"
            else:
                page["index"] = 0
            raw = vault.serialize(page)
            doc = decode(self.tree[vault.CATALOG])
            doc["pages"][1].update(sha256=digest(raw), size=len(raw))
            self.tree[pages.path(1)] = raw
            self.tree[vault.CATALOG] = vault.serialize(doc)
            with self.subTest(change=change), self.assertRaisesRegex(Error, message):
                vault.Vault(self.store)
