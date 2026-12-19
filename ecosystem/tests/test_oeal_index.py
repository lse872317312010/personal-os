import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem.core import Error, Registry, digest, encode
from ecosystem.git_link import manifest
from integrations.github import oeal_index as index, oeal_update as update


def row(path):
    doc = manifest(index.PROJECT, "a"*40, path, digest(path.encode()), path, "test", [])
    return update.locator(doc, len(path), "heads/main", blob="b"*40, category="experiment")


class Sync(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reg = Registry(self.root)
        self.addCleanup(self.reg.db.close)
        self.catalog = dict(pages={}, count=0, refs={"heads/main": "a"*40})
        self.add("examples/first.json")

    def add(self, path):
        raw = encode([row(path)])
        sha = digest(raw)
        (self.root / sha).write_bytes(raw)
        self.catalog["pages"][f"index/part-{self.catalog['count']:04d}.json"] = sha
        self.catalog["count"] += 1
        return self.root / sha

    def restore(self):
        return index.restore(self.reg, self.root, "c"*40, self.catalog)

    def test_replay_delta_and_repair(self):
        self.assertEqual(self.restore()["added"], 1)
        self.assertEqual(self.restore()["downloaded_pages"], 0)
        self.add("examples/second.json")
        result = self.restore()
        self.assertEqual((result["downloaded_pages"], result["added"]), (1, 1))
        with self.reg.db:
            self.reg.db.execute("DELETE FROM records WHERE ref=?", (row("examples/first.json")["ref"],))
        self.assertEqual(self.restore()["added"], 1)
        self.assertEqual(list(self.reg.records("payload", "")), [])

    def test_atomic_failure(self):
        self.restore()
        self.add("docs/new.md")
        self.add("docs/bad.md").write_bytes(b"[]")
        with self.assertRaisesRegex(Error, "checksum"):
            self.restore()
        self.assertEqual(len(list(self.reg.records("asset", ""))), 1)

    def test_conflict_keeps_prior_records(self):
        self.restore()
        self.add("docs/new.md")
        self.catalog["count"] += 1
        with self.assertRaisesRegex(Error, "incomplete"):
            self.restore()
        self.assertEqual(len(list(self.reg.records("asset", ""))), 1)

    def test_source_integrity(self):
        self.restore()
        ref = row("examples/first.json")["ref"]
        with patch.object(index, "urlopen") as remote:
            remote.return_value.__enter__.return_value.read.return_value = b"wrong content"
            with self.assertRaisesRegex(Error, "checksum"):
                index.read(self.reg, ref)

    def test_only_new_versions(self):
        old = row("examples/first.json")
        refs = {"heads/main": "d"*40}
        listing = (b"100644 blob "+b"b"*40+b"\texamples/first.json\0"
                   b"100644 blob "+b"c"*40+b"\texamples/new.json\0"
                   b"100644 blob "+b"e"*40+b"\t.gitignore\0")
        with patch.object(update, "git", side_effect=[b"commit", listing]), \
                patch.object(update, "measure", return_value=("f"*64, 32)) as measure:
            new = update.additions(self.root, self.catalog["refs"], refs, [old], [], 10)
        self.assertEqual([r["location"] for r in new], ["git:examples/new.json"])
        self.assertEqual(measure.call_count, 1)

    def test_remote_race(self):
        with patch.object(update, "Store") as store, patch.object(update, "_api") as api:
            store.return_value.login = "owner"
            store.return_value.repo_id = store.return_value._repository.return_value = 12
            api.return_value = {"object": {"sha": "d"*40}}
            with self.assertRaisesRegex(Error, "moved"):
                update.publish("owner/personal-os-assets", "a"*40, {})
            self.assertEqual(api.call_count, 1)

    def test_publish_appends_page_and_other_client_imports_only_delta(self):
        self.restore()
        new = row("docs/added.md")
        previous = self.catalog["pages"].copy()
        with patch.object(update, "snapshot", return_value=(self.root, "c"*40, self.catalog)), \
                patch.object(update, "published", return_value={"heads/main": "d"*40}), \
                patch.object(update, "releases", return_value=[]), \
                patch.object(update, "additions", return_value=[new]), \
                patch.object(update, "publish", return_value="e"*40) as push:
            self.assertEqual(update.update(self.root, False, 10)["new"], 1)
            push.assert_not_called()
            self.assertTrue(update.update(self.root, True, 10)["published"])
            files = push.call_args.args[2]
            self.assertEqual(set(files), {"catalog.json", "index/part-0001.json"})
            self.assertEqual(self.catalog["pages"]["index/part-0000.json"], next(iter(previous.values())))
            raw = files["index/part-0001.json"]
            (self.root / digest(raw)).write_bytes(raw)
            result = self.restore()
            self.assertEqual((result["downloaded_pages"], result["added"]), (1, 1))
            self.assertFalse(update.update(self.root, True, 10)["published"])
            push.assert_called_once()
