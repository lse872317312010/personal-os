"""Synthetic GitHub responses only. Exercise the CLI boundary, including lost replies."""
import base64
import hashlib
import subprocess
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ecosystem.core import Error, decode, encode
from integrations.github import owner_session, owner_store, vault
from integrations.github.owner_store import Store

REPO = "repos/reader/personal-os-assets"
GIT = REPO + "/git/"
REF = GIT + "ref/heads/main"
UPDATE = GIT + "refs/heads/main"
BASE, NEXT, LATER = (c * 40 for c in "abc")
RECORD = "records/pwm.test-run/" + "f" * 64 + ".json"
STUDY = "experiments/pwm.pulse/" + "0" * 64 + ".json"
PAGE = "catalog/pages/0000af03.json"
BUCKET = "records/finding/a/ab/" + "ab" * 32 + ".json"
START = {"README.md": b"old", "other.txt": b"keep", STUDY: b"study"}
WRITES = {"README.md": "资产\n".encode(), "catalog.json": b"[]", "policy.json": b"{}",
          RECORD: b'{"note":"fixture"}', STUDY: START[STUDY]}


class OwnerStore(unittest.TestCase):
    def setUp(self):
        self.user = dict(login="reader", id=7)
        self.repo = dict(name="personal-os-assets", owner=self.user.copy(), id=42, private=True,
                         default_branch="main", visibility="private", fork=False, archived=False,
                         disabled=False, permissions=dict(push=True))
        self.ref = dict(ref="refs/heads/main", object=dict(type="commit", sha=BASE))
        self.replies = {"user": self.user, REPO: self.repo, REF: self.ref, UPDATE: self.ref}
        self.raw_blobs, self.raw_requests = {}, []
        self.snapshot(BASE, START)
        self.snapshot(NEXT, START | WRITES)
        self.events, self.requests = {}, []
        self.after_update = NEXT
        mock = patch("integrations.github.owner_store.subprocess.run", self.gh)
        mock.start()
        self.addCleanup(mock.stop)

    def snapshot(self, commit, files, *, cutoff=None):
        """Build real Git tree IDs from synthetic files and serve both listing formats."""
        root = {}
        for path, raw in files.items():
            node = root
            *parents, name = path.split("/")
            for directory in parents:
                node = node.setdefault(directory, {})
            node[name] = raw

        def tree_id(node):
            children, full, binary = [], [], bytearray()
            truncated = False
            for name in sorted(node, key=lambda n: n + ("/" if isinstance(node[n], dict) else "")):
                raw = node[name]
                if isinstance(raw, dict):
                    oid = tree_id(raw)
                    item = dict(path=name, type="tree", mode="040000", sha=oid)
                else:
                    oid = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
                    item = dict(path=name, type="blob", mode="100644", size=len(raw), sha=oid)
                    url = GIT + "blobs/" + oid
                    self.raw_blobs[url] = raw
                    self.replies[url] = dict(sha=oid, encoding="base64", size=len(raw),
                                             content=base64.encodebytes(raw).decode())
                binary.extend(f"{int(item['mode'])} {name}\0".encode() + bytes.fromhex(oid))
                children.append(item)
                if truncated or cutoff is not None and len(full) >= cutoff:
                    truncated = True
                    continue
                full.append(item)
                if item["type"] == "tree":
                    sub = self.replies[GIT + "trees/" + oid + "?recursive=1"]
                    if sub["truncated"] or cutoff is not None and len(full) + len(sub["tree"]) > cutoff:
                        truncated = True
                    else:
                        full.extend(dict(r, path=name + "/" + r["path"]) for r in sub["tree"])
            oid = hashlib.sha1(f"tree {len(binary)}\0".encode() + binary, usedforsecurity=False).hexdigest()
            url = GIT + "trees/" + oid
            self.replies[url] = dict(sha=oid, truncated=False, tree=children)
            self.replies[url + "?recursive=1"] = dict(sha=oid, truncated=truncated, tree=full)
            return oid

        tree = tree_id(root)
        info = dict(sha=commit, tree=dict(sha=tree), parents=[dict(sha=BASE)])
        self.replies[GIT + "commits/" + commit] = info
        if commit == BASE:
            self.tree = tree
        if commit == NEXT:
            self.new_tree = tree
            self.replies[GIT + "trees"] = dict(sha=tree)
            self.replies[GIT + "commits"] = info

    def gh(self, command, *, input, capture_output, timeout):
        self.assertTrue(capture_output and 0 < timeout <= 60)
        method, url = command[5:7]
        expected = {GIT + "trees": "POST", GIT + "commits": "POST", UPDATE: "PATCH"}
        self.assertEqual(method, expected.get(url, "GET"))
        flags = ["--input", "-"] if url in expected else []
        raw = method == "GET" and len(command) > 7
        if raw:
            self.assertIn(url, self.raw_blobs)
            self.assertEqual(timeout, 30)
            flags = ["-H", "Accept: application/vnd.github.raw+json"]
            self.raw_requests.append(url)
        self.assertEqual(command, ["gh", "api", "--hostname", "github.com", "--method", method, url] + flags)
        if method == "GET":
            self.assertEqual(input, b"")
        self.requests.append((url, decode(input) if input else None))
        if url == UPDATE:
            self.ref["object"]["sha"] = self.after_update
        if url in self.events:
            self.events[url]()
        reply = self.raw_blobs[url] if raw else self.replies[url]
        if type(reply) is subprocess.CompletedProcess:
            return reply
        return subprocess.CompletedProcess(command, 0, reply if raw else encode(reply), b"")

    def writes(self):
        return [(path, args) for path, args in self.requests if args is not None]

    def test_bound_account_switch_stops_before_any_repository_request(self):
        with self.assertRaisesRegex(Error, "different GitHub owner"):
            owner_session._store(dict(owner_id=8, repo_id=42))
        self.assertEqual(self.requests, [("user", None)])

    def test_history_checks_ancestry_before_loading_any_historical_files(self):
        store = Store()
        store.require_history(BASE, BASE)
        self.assertEqual(len(self.requests), 2)
        with self.assertRaises(Error):
            store.require_history("HEAD", BASE)
        url = f"{REPO}/compare/{NEXT}...{BASE}?per_page=1"
        valid = dict(status="ahead", base_commit=dict(sha=NEXT), merge_base_commit=dict(sha=NEXT),
                     ahead_by=2, behind_by=0)
        self.replies[url] = valid
        store.require_history(NEXT, BASE)
        for delta in (dict(status="behind"), dict(status="diverged"), dict(merge_base_commit=dict(sha=LATER)),
                      dict(base_commit=dict(sha=LATER)), dict(ahead_by=True), dict(behind_by=1)):
            self.replies[url] = valid | delta
            with self.subTest(delta=delta), self.assertRaisesRegex(Error, "outside main history"):
                vault.Vault(store, commit=NEXT)
            self.assertEqual(self.requests[-1], (url, None))
        self.assertFalse(self.writes())

    def capture_fixture(self):
        """Give the simulated gh CLI an enrolled tree and one new public sample receipt."""
        from ecosystem.tests.test_owner_vault import Memory, sample
        memory = Memory()
        memory.login, memory.owner_id, memory.repo_id = "reader", 7, 42
        initial = vault.Vault(memory, initialize=True)
        initial.publish()
        self.binding = owner_session._binding(initial)
        self.paused = False
        self.receipt = "sim-" + "4" * 64
        self.payload = sample(self.receipt)
        capture = vault.Vault(memory)
        capture.stage("pwm.pulse", self.payload)
        capture.publish()
        self.snapshot(BASE, memory.history[-2])
        self.snapshot(NEXT, memory.history[-1])

    def capture(self, action=None):
        with (patch.object(owner_session, "_marker", side_effect=lambda home: self.binding),
              patch.object(owner_session, "_paused", side_effect=lambda home: self.paused),
              patch.object(owner_session, "pulse", return_value=self.payload),
              patch.object(owner_session, "_input", return_value=("pwm.pulse", self.payload)),
              patch.object(owner_session, "directory", return_value=MagicMock())):
            if action:
                return owner_session.execute(SimpleNamespace(action=action, read_only=False, dry_run=False))
            native = dict(asset="synthetic", receipt=self.receipt)
            return owner_session.after(None, "pwm.pulse", native)["archive"]

    def test_account_permissions_vs_uncertain_remote_results(self):
        self.capture_fixture()
        self.repo["permissions"]["push"] = False
        denied = self.capture()
        self.assertEqual((denied["state"], denied["check"]), ("not_sent", None))
        self.assertFalse(self.writes())
        self.repo["permissions"]["push"] = True
        self.events[GIT + "trees"] = self.timeout
        interrupted = self.capture()
        self.assertEqual((interrupted["state"], interrupted["target"]), ("unconfirmed", None))
        self.assertEqual(len(self.writes()), 1)
        self.events.clear()
        self.events[UPDATE] = self.timeout
        self.after_update = BASE
        lost = self.capture()
        self.assertEqual((lost["state"], lost["target"]), ("unconfirmed", NEXT))
        self.assertIn(lost["selected"], lost["check"])
        self.assertEqual(sum(p == UPDATE for p, _ in self.requests), 1)

    def test_recheck_pause_or_binding_before_every_remote_write(self):
        self.capture_fixture()
        original = self.binding

        def interrupt():
            if len([p for p, _ in self.requests if p == REF]) > 1:
                if change == "pause":
                    self.paused = True
                else:
                    self.binding = dict(original, repo_id=43)

        for change in ("pause", "owner"):
            for count, event in enumerate((REF, GIT + "trees", GIT + "commits")):
                self.events = {event: interrupt}
                for action in (None, "save"):
                    with self.subTest(change=change, event=event, action=action):
                        self.requests.clear()
                        self.binding, self.paused = original, False
                        if action:
                            with self.assertRaises(Error):
                                self.capture(action)
                        else:
                            outcome = self.capture()
                            self.assertEqual(outcome["state"], "unconfirmed" if count else "not_sent")
                        self.assertEqual(len(self.writes()), count)
                        self.assertEqual(self.ref["object"]["sha"], BASE)

    def test_inflight_resume_cannot_lift_a_new_pause(self):
        self.capture_fixture()
        self.events[REF] = lambda: setattr(self, "paused", True)
        self.assertFalse(self.capture("resume")["capture_enabled"])
        self.assertFalse(self.writes())

    def test_one_commit_exact_tree_stdin_and_duplicate_replay(self):
        store = Store()
        self.assertEqual((store.login, store.owner_id, store.repo_id), ("reader", 7, 42))
        base = store.head()
        listing = store.files(base)
        self.assertEqual(listing.keys(), START.keys())
        self.assertEqual(listing[STUDY]["size"], len(START[STUDY]))
        listing[STUDY]["sha"] = self.tree
        self.assertEqual(store.read(BASE, STUDY), START[STUDY])
        self.assertEqual(store.publish(base, WRITES), NEXT)
        self.assertEqual(store.publish(NEXT, WRITES), NEXT)
        self.assertEqual(store.publish(NEXT, {}), NEXT)
        self.assertEqual(sum(url.endswith(self.tree + "?recursive=1") for url, _ in self.requests), 1)
        (trees, body), (commits, commit), update = self.writes()
        self.assertEqual((trees, body["base_tree"], commits), (GIT + "trees", self.tree, GIT + "commits"))
        self.assertEqual(body["tree"], [dict(path=p, mode="100644", type="blob", content=b.decode())
                                       for p, b in sorted(WRITES.items()) if p != STUDY])
        self.assertEqual((commit["parents"], commit["tree"]), ([BASE], self.new_tree))
        self.assertEqual(update, (UPDATE, dict(sha=NEXT, force=False)))

    def test_truncated_root_and_branch_refetch_only_complete_immutable_subtrees(self):
        # Both kinds reference one identical directory. The complete child
        # recursion includes the bucket, so it needs no separate HTTP request.
        alias = BUCKET.replace("finding", "demo")
        files = {"catalog.json": b"old", BUCKET: b"same", alias: b"same"}
        writes = {"catalog.json": b"new"}
        self.snapshot(BASE, files, cutoff=3)
        self.snapshot(NEXT, files | writes, cutoff=3)
        root = GIT + "trees/" + self.tree
        child = GIT + "trees/" + self.replies[root]["tree"][1]["sha"]
        kind = GIT + "trees/" + self.replies[child]["tree"][0]["sha"]
        for url in (root, child):
            partial = self.replies[url + "?recursive=1"]
            self.assertTrue(partial["truncated"])
            partial["tree"] = [{"path": "untrusted partial data"}]
            self.replies[url]["tree"].reverse()  # Canonical Git order is reconstructed.
        store = Store()
        self.assertEqual(list(store.files(BASE)), ["catalog.json", alias, BUCKET])
        self.assertEqual(store.read(BASE, BUCKET), b"same")
        self.events[UPDATE] = self.timeout
        self.assertEqual(store.publish(BASE, writes), NEXT)
        target = GIT + "trees/" + self.new_tree
        self.assertEqual([u for u, _ in self.requests if u.startswith(GIT + "trees/")],
                         [root + "?recursive=1", root, child, kind + "?recursive=1", target, target])
        self.assertEqual(sum(u == UPDATE for u, _ in self.requests), 1)

    def test_large_single_type_tree_needs_one_request_per_complete_first_level_bucket(self):
        files = {}
        for n in range(20_000):
            raw = f'{{"synthetic":{n}}}'.encode()
            sha = hashlib.sha256(raw).hexdigest()
            files[f"records/finding/{sha[0]}/{sha[:2]}/{sha}.json"] = raw
        self.snapshot(BASE, files, cutoff=3000)
        store = Store()
        self.assertEqual(store.files(BASE).keys(), files.keys())
        self.assertEqual(store.read(BASE, next(iter(files))), next(iter(files.values())))
        # Only the root receives a partial response. Walk records and finding
        # directly, then fetch the 16 complete first-level subtrees.
        calls = [p for p, _ in self.requests if p.startswith(GIT + "trees/")]
        self.assertEqual(len(calls), 20)
        self.assertEqual([p for p in calls if self.replies[p]["truncated"]],
                         [GIT + "trees/" + self.tree + "?recursive=1"])
        self.assertFalse(self.writes())

    def test_broken_fallback_never_returns_partial_files(self):
        self.snapshot(BASE, START, cutoff=1)
        root = GIT + "trees/" + self.tree
        direct = self.replies[root]
        folder = next(r for r in direct["tree"] if r["type"] == "tree")
        child = GIT + "trees/" + folder["sha"]
        nested = self.replies[child]
        entry = nested["tree"][0]
        for delta in (dict(truncated=True), dict(truncated=0), dict(sha=LATER), dict(tree=[]),
                      dict(tree=[entry, entry]), dict(tree=[entry | {"path": "a/b"}]),
                      dict(tree=[entry | {"path": ".."}]), dict(tree=[entry | {"path": "pwm.other"}]),
                      dict(tree=[entry | {"mode": "100644"}]), dict(tree=[entry | {"sha": LATER}])):
            self.replies[child] = nested | delta
            with self.subTest(delta=delta), self.assertRaises(Error):
                Store().files(BASE)
        self.replies[child] = nested
        self.events[child] = self.timeout
        store = Store()
        with self.assertRaises(Error):
            store.files(BASE)
        self.events.clear()
        self.assertEqual(store.files(BASE).keys(), START.keys())
        self.assertFalse(self.writes())

    def test_recursion_cannot_hide_a_removed_or_modified_child(self):
        url = GIT + "trees/" + self.tree + "?recursive=1"
        response = self.replies[url]
        leaf = next(r for r in response["tree"] if r["path"] == STUDY)
        remaining = [r for r in response["tree"] if r is not leaf]
        for change in ([], [leaf | {"mode": "100755"}], [leaf | {"sha": LATER}]):
            self.replies[url] = response | {"tree": remaining + change}
            with self.assertRaisesRegex(Error, "tree content mismatch"):
                Store().files(BASE)
        self.assertFalse(self.writes())

    def test_total_entry_directory_and_depth_limits_cross_subtree_boundaries(self):
        self.snapshot(BASE, START, cutoff=1)
        for key, limit in (("MAX_ENTRIES", 4), ("MAX_DIRECTORIES", 1), ("MAX_DEPTH", 2)):
            with self.subTest(key=key), patch.object(owner_store, key, limit), self.assertRaises(Error):
                Store().files(BASE)
        for key, limit in (("MAX_ENTRIES", 5), ("MAX_DIRECTORIES", 2)):
            with self.subTest(key=key), patch.object(owner_store, key, limit), self.assertRaises(Error):
                Store().publish(BASE, {PAGE: b"[]"})
        self.assertFalse(self.writes())

    def test_page_overwrite_bucket_immutability_and_exact_paths(self):
        files = START | {PAGE: b"old", "policy.json": b"policy"}
        writes = {PAGE: b"new", "catalog/pages/00000000.json": b"[]", BUCKET: b"record",
                  "catalog.json": b"index", "policy.json": b"policy"}
        self.snapshot(BASE, files, cutoff=3)
        self.snapshot(NEXT, files | writes, cutoff=3)
        store = Store()
        self.assertEqual(store.publish(BASE, writes), NEXT)
        entries = store.files(NEXT)
        self.assertCountEqual(self.raw_requests, [GIT + "blobs/" + entries[p]["sha"]
                                                  for p in (PAGE, "catalog/pages/00000000.json")])
        self.assertEqual(store.read(NEXT, PAGE), b"new")
        self.assertEqual(store.read(NEXT, BUCKET), b"record")
        self.assertEqual(store.publish(NEXT, writes), NEXT)
        for path in (BUCKET, "policy.json", PAGE.replace("af", "AF"), "catalog/pages/1000000.json",
                     "catalog/pages/000000000.json", "catalog/pages/a/00000000.json",
                     "catalog/manifest.json", "catalog/00000000.json", BUCKET.replace("/ab/", "/cd/"),
                     BUCKET.replace("/ab/", "/a/"), BUCKET.replace("/ab/", "/AB/"),
                     BUCKET.replace("/ab/", "/ab/ab/"), BUCKET.replace("finding/a", "a/finding"),
                     BUCKET.replace("/a/ab/", "/ab/"), BUCKET.replace("/a/", "/b/"),
                     BUCKET.replace("/a/", "/A/"), BUCKET.replace("/a/", "/ab/"),
                     STUDY.replace("pulse/", "pulse/0/00/"), BUCKET.replace("finding", "x"*256)):
            with self.subTest(path=path), self.assertRaises(Error):
                store.publish(NEXT, {path: b"overwrite"})
            self.assertFalse(store.write_attempted)
        self.assertEqual(len(self.writes()), 3)

    def test_batch_file_and_encoded_request_budgets_checked_before_any_write(self):
        store = Store()
        for writes in ({f"catalog/pages/{i:08x}.json": b"[]" for i in range(owner_store.MAX_WRITES + 1)},
                       {"policy.json": b"x" * (owner_store.MAX_POLICY_BYTES + 1)},
                       {PAGE: b"x" * (owner_store.MAX_FILE_BYTES + 1)}, {BUCKET: b""}):
            with self.assertRaises(Error):
                store.publish(BASE, writes)
            self.assertFalse(store.write_attempted)
        writes = {PAGE: b'"\n' * 32}
        self.snapshot(NEXT, START | writes)
        request = dict(base_tree=self.tree, tree=[dict(path=PAGE, mode="100644", type="blob",
                                                      content=writes[PAGE].decode())])
        ceiling = len(encode(request))
        with patch.object(owner_store, "MAX_REQUEST_BYTES", ceiling - 1), \
                self.assertRaisesRegex(Error, "encoded Git tree"):
            store.publish(BASE, writes)
        self.assertFalse(store.write_attempted)
        self.assertFalse(self.writes())
        with patch.object(owner_store, "MAX_REQUEST_BYTES", ceiling):
            self.assertEqual(store.publish(BASE, writes), NEXT)

    def test_nonrecursive_truncation_stops_before_ref_or_reports_unconfirmed_once(self):
        self.snapshot(NEXT, START | WRITES, cutoff=1)
        direct = self.replies[GIT + "trees/" + self.new_tree]
        direct["truncated"] = True
        with self.assertRaisesRegex(Error, "incomplete nonrecursive"):
            Store().publish(BASE, WRITES)
        self.assertEqual([p for p, _ in self.writes()], [GIT + "trees"])
        self.requests.clear()
        direct["truncated"] = False
        self.events[UPDATE] = lambda: direct.update(truncated=True)
        with self.assertRaises(owner_store.Unconfirmed) as caught:
            Store().publish(BASE, WRITES)
        self.assertEqual(caught.exception.commit, NEXT)
        self.assertEqual([p for p, _ in self.writes()], [GIT + "trees", GIT + "commits", UPDATE])

    def test_state_changes_while_verifying_split_tree_prevent_commit_and_ref_update(self):
        self.snapshot(NEXT, START | WRITES, cutoff=1)
        url = GIT + "trees/" + self.new_tree
        paused = {"local": False}

        def check():
            if paused["local"]:
                raise Error("paused", 4)

        for state, change in ((self.ref["object"], dict(sha=LATER)), (self.user, dict(id=8)),
                              (self.repo["permissions"], dict(push=False)), (paused, dict(local=True))):
            with self.subTest(change=change), patch.dict(state):
                self.requests.clear()
                store = Store()
                store.guard = check
                self.events[url] = lambda state=state, change=change: state.update(change)
                with self.assertRaises(Error):
                    store.publish(BASE, WRITES)
                self.assertEqual([p for p, _ in self.writes()], [GIT + "trees"])

    def test_reject_oversized_read_before_requesting_blob(self):
        self.snapshot(BASE, {"policy.json": b"x" * (owner_store.MAX_POLICY_BYTES + 1)})
        with self.assertRaisesRegex(Error, "invalid owner asset size"):
            Store().read(BASE, "policy.json")
        self.assertFalse(any(url.startswith(GIT + "blobs/") for url, _ in self.requests))

    def test_raw_get_depends_on_page_path_even_when_blob_is_shared(self):
        payload = '["资产"]\n'.encode()
        paths = (PAGE, "catalog.json", "README.md", "policy.json", STUDY, RECORD, BUCKET)
        self.snapshot(BASE, dict.fromkeys(paths, payload))
        store = Store()
        url = GIT + "blobs/" + store.files(BASE)[PAGE]["sha"]
        for path in paths:
            with self.subTest(path=path):
                self.requests.clear()
                self.raw_requests.clear()
                self.assertEqual(store.read(BASE, path), payload)
                self.assertEqual(self.requests, [(url, None)])
                self.assertEqual(self.raw_requests, [url] if path == PAGE else [])

    def test_raw_page_must_match_tree_size_even_with_correct_git_id(self):
        self.snapshot(BASE, {PAGE: b"[]"})
        rows = self.replies[GIT + "trees/" + self.tree + "?recursive=1"]["tree"]
        next(row for row in rows if row["path"] == PAGE)["size"] = 1
        with self.assertRaisesRegex(Error, "Git blob mismatch"):
            Store().read(BASE, PAGE)
        self.assertEqual(len(self.raw_requests), 1)

    def test_page_batch_pins_one_snapshot_and_returns_input_order(self):
        pages = {f"catalog/pages/{i:08x}.json": f"page-{i}".encode() for i in range(5)}
        self.snapshot(BASE, pages)
        store = Store()
        entries = store.files(BASE)
        paths = [f"catalog/pages/{i:08x}.json" for i in (3, 1, 0, 2)]
        first = entries[paths[0]]["sha"]
        expected = [pages[p] for p in paths]
        urls = [GIT + "blobs/" + entries[p]["sha"] for p in paths]
        self.requests.clear()
        # All four reads must overlap. Hold the first until the last has verified.
        together = threading.Barrier(4, action=paths.clear, timeout=5)
        last = threading.Event()
        read_blob = owner_store._read_blob

        def get(route, sha, size, *, page):
            together.wait()
            if sha == first:
                self.assertTrue(last.wait(5))
            raw = read_blob(route, sha, size, page=page)
            if raw == expected[-1]:
                last.set()
            return raw

        with (patch.object(owner_store, "_read_blob", get),
              patch.object(store, "_snapshot", wraps=store._snapshot) as snapshot):
            self.assertEqual(store.read_pages(BASE, paths), expected)
            snapshot.assert_called_once_with(BASE)
        self.assertCountEqual(self.requests, [(url, None) for url in urls])
        self.assertCountEqual(self.raw_requests, urls)
        self.assertFalse(store.write_attempted)

    def test_single_page_and_shared_blob_use_one_synchronous_get(self):
        other = "catalog/pages/00000000.json"
        third = "catalog/pages/00000001.json"
        self.snapshot(BASE, {PAGE: b"[]", other: b"[]", third: b"[1]"})
        store = Store()
        entries = store.files(BASE)
        url = GIT + "blobs/" + entries[PAGE]["sha"]
        with patch.object(owner_store, "ThreadPoolExecutor", side_effect=AssertionError("unexpected pool")):
            for paths in ([PAGE], [PAGE, other, PAGE]):
                self.requests.clear()
                self.raw_requests.clear()
                self.assertEqual(store.read_pages(BASE, paths), [b"[]"] * len(paths))
                self.assertEqual(self.requests, [(url, None)])
                self.assertEqual(self.raw_requests, [url])
        self.requests.clear()
        self.assertEqual(store.read_pages(BASE, [PAGE, third, other]), [b"[]", b"[1]", b"[]"])
        self.assertCountEqual(self.requests, [(url, None), (GIT + "blobs/" + entries[third]["sha"], None)])

    def test_page_batch_validates_every_path_and_size_before_getting_blobs(self):
        other, folder, missing = [f"catalog/pages/{i:08x}.json" for i in range(3)]
        self.snapshot(BASE, {PAGE: b"[]", other: b"long", folder + "/file": b"x"})
        store = Store()
        self.requests.clear()
        for paths in (None, PAGE, (PAGE,), [], [PAGE] * 5, [PAGE, None], [PAGE, "catalog.json"],
                      [PAGE, RECORD], [PAGE, PAGE.upper()], [PAGE, "catalog/pages/0000000.json"]):
            with self.subTest(paths=paths), self.assertRaises(Error):
                store.read_pages(BASE, paths)
        with self.assertRaises(Error):
            store.read_pages("main", [PAGE])
        self.assertEqual(self.requests, [])
        with patch.object(owner_store, "MAX_FILE_BYTES", 3):
            for path in (other, folder, missing):
                with self.subTest(path=path), self.assertRaises(Error):
                    store.read_pages(BASE, [PAGE, path])
        self.snapshot(NEXT, {PAGE: b"[]", other: b"[]"})
        rows = self.replies[GIT + "trees/" + self.new_tree + "?recursive=1"]["tree"]
        next(row for row in rows if row["path"] == other)["size"] = 1
        with self.assertRaisesRegex(Error, "conflicting Git blob sizes"):
            store.read_pages(NEXT, [PAGE, other])
        self.assertFalse(any(url.startswith(GIT + "blobs/") for url, _ in self.requests))
        self.assertFalse(self.writes())

    def test_page_batch_never_retries_or_returns_partial_results(self):
        other = "catalog/pages/00000000.json"
        self.snapshot(BASE, {PAGE: b"good", other: b"bad"})
        store = Store()
        entries = store.files(BASE)
        urls = [GIT + "blobs/" + entries[p]["sha"] for p in (PAGE, other)]
        envelope = encode(self.replies[urls[1]])
        failed = subprocess.CompletedProcess(["gh"], 1, b"bad", b"secret")
        for reply in (b"abc", b"ba", b"bad\n", b"", envelope, failed, None):
            self.requests.clear()
            self.raw_requests.clear()
            if reply is None:
                self.events[urls[1]] = self.timeout
            else:
                self.raw_blobs[urls[1]] = reply
            with self.subTest(reply=reply), self.assertRaises(Error) as caught:
                store.read_pages(BASE, [PAGE, other])
            self.assertEqual(caught.exception.code, 5 if reply is None or reply is failed else 4)
            self.assertNotIn("secret", str(caught.exception))
            self.assertEqual(self.raw_requests.count(urls[1]), 1)
            self.assertEqual(self.requests.count((urls[1], None)), 1)
            self.assertLessEqual(self.requests.count((urls[0], None)), 1)
            self.assertLessEqual(set(self.requests), {(url, None) for url in urls})
        self.requests.clear()
        with (patch.object(owner_store, "ThreadPoolExecutor", side_effect=RuntimeError("secret")),
              self.assertRaises(Error) as caught):
            store.read_pages(BASE, [PAGE, other])
        self.assertEqual(caught.exception.code, 5)
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(self.requests, [])
        self.assertFalse(store.write_attempted)

    def test_owner_and_repository_required(self):
        for change in (dict(private=False), dict(visibility="public"), dict(fork=True),
                       dict(name="another"), dict(id=True), dict(default_branch="next"),
                       dict(owner=dict(login="reader", id=2)), dict(owner=None)):
            self.replies[REPO] = self.repo | change
            with self.subTest(change=change), self.assertRaises(Error):
                Store()
        for login in ("../reader", "-r", "", None):
            self.user["login"] = login
            with self.assertRaises(Error):
                Store()
        self.assertFalse(self.writes())

    def test_invalid_references_tree_and_blob(self):
        url = GIT + "trees/" + self.tree + "?recursive=1"
        tree = self.replies[url]
        row = tree["tree"][0]
        for change in (dict(sha=BASE), dict(truncated=1), dict(tree=[row, row]),
                       dict(tree=[row | dict(mode="120000")]), dict(tree=[row | dict(size=True)]),
                       dict(tree=[row | dict(type="commit", mode="160000")]),
                       dict(tree=[row | dict(path="../x")]), dict(tree=[row | dict(path="a/b")])):
            self.replies[url] = tree | change
            with self.subTest(change=change), self.assertRaises(Error):
                Store().files(BASE)
        self.replies[url] = tree
        store = Store()
        for invalid in ("HEAD", BASE + "/", None):
            with self.assertRaises(Error):
                store.files(invalid)
        blob_url = GIT + "blobs/" + store.files(BASE)["README.md"]["sha"]
        blob = self.replies[blob_url]
        for change in (dict(sha=BASE), dict(size=False), dict(size=1), dict(encoding="utf8"),
                       dict(content="?"), dict(content=""), dict(content="YmFk")):
            self.replies[blob_url] = blob | change
            with self.assertRaises(Error):
                store.read(BASE, "README.md")
        self.assertFalse(self.writes())

    def test_path_and_immutable_conflicts_before_staging(self):
        store = Store()
        for path in (STUDY, "other.txt", ".github/workflows/x.yml", "../README.md",
                     "records/../" + "0" * 64 + ".json", RECORD.upper(), RECORD + "/x",
                     RECORD.replace("/", "\\"), RECORD.replace("pwm.", "pwm..")):
            with self.subTest(path=path), self.assertRaises(Error):
                store.publish(BASE, {"catalog.json": b"[]", path: b"change"})
        with self.assertRaises(Error):
            store.read(BASE, "other.txt")
        with self.assertRaises(Error):
            store.publish(BASE, {"README.md": b"\xff"})
        self.snapshot(BASE, START | {"records": b"collision"})
        with self.assertRaises(Error):
            Store().publish(BASE, WRITES)
        self.ref["object"]["sha"] = NEXT
        for path in ("policy.json", RECORD):
            with self.assertRaises(Error):
                Store().publish(NEXT, {path: b"change"})
        self.assertFalse(self.writes())

    def test_staged_tree_and_commit_cannot_expand_scope(self):
        self.snapshot(NEXT, (START | WRITES) | {"other.txt": b"changed"})
        with self.assertRaises(Error):
            Store().publish(BASE, WRITES)
        self.assertEqual([path for path, _ in self.writes()], [GIT + "trees"])
        self.snapshot(NEXT, START | WRITES)
        self.replies[GIT + "commits"]["parents"] = [dict(sha=LATER)]
        with self.assertRaises(Error):
            Store().publish(BASE, WRITES)
        self.assertNotIn(UPDATE, dict(self.writes()))

    def test_identity_permissions_and_concurrent_head_rechecked_before_update(self):
        for obj, delta in ((self.user, dict(id=8)), (self.user, dict(login="reader2")),
                           (self.repo, dict(id=43)), (self.repo, dict(permissions=dict(push=False))),
                           (self.repo, dict(private=False)), (self.ref["object"], dict(sha=LATER))):
            with self.subTest(delta=delta), patch.dict(obj):
                self.events[GIT + "commits"] = lambda obj=obj, delta=delta: obj.update(delta)
                with self.assertRaises(Error):
                    Store().publish(BASE, WRITES)
                self.assertEqual(self.writes()[-1][0], GIT + "commits")
        self.ref["object"]["sha"] = LATER
        self.requests.clear()
        with self.assertRaises(Error):
            Store().publish(BASE, WRITES)
        self.assertFalse(self.writes())

    @staticmethod
    def timeout():
        raise subprocess.TimeoutExpired(["gh"], 30, stderr=b"secret")

    def test_ambiguous_update_only_checked_by_reads(self):
        self.events[UPDATE] = self.timeout
        for self.after_update in (NEXT, BASE, LATER):
            self.requests.clear()
            self.ref["object"]["sha"] = BASE
            if self.after_update == NEXT:
                self.assertEqual(Store().publish(BASE, WRITES), NEXT)
            else:
                with self.assertRaises(Error) as caught:
                    Store().publish(BASE, WRITES)
                self.assertEqual(caught.exception.code, 5)
                self.assertNotIn("secret", str(caught.exception))
            self.assertEqual([p for p, _ in self.writes()], [GIT + "trees", GIT + "commits", UPDATE])
            reads = self.requests[self.requests.index(self.writes()[-1]) + 1:]
            self.assertIn((REF, None), reads)

    def test_changes_during_blob_reads_do_not_pass_as_current(self):
        store = Store()
        url = GIT + "blobs/" + store.files(BASE)[STUDY]["sha"]
        self.events[url] = lambda: self.ref["object"].update(sha=LATER)
        with self.assertRaises(Error):
            store.publish(BASE, {STUDY: START[STUDY]})
        self.ref["object"]["sha"] = BASE
        self.events[url] = lambda: self.repo["permissions"].update(push=False)
        with self.assertRaises(Error):
            store.publish(BASE, WRITES)
        self.assertFalse(self.writes())
        self.repo["permissions"]["push"] = True
        self.events.clear()
        url = GIT + "blobs/" + store.files(NEXT)[RECORD]["sha"]
        self.events[url] = lambda: self.ref["object"].update(sha=LATER)
        with self.assertRaises(Error) as caught:
            store.publish(BASE, WRITES)
        self.assertEqual(caught.exception.code, 5)
        self.assertEqual(sum(p == UPDATE for p, _ in self.requests), 1)

    def test_success_ack_without_valid_blob_is_unconfirmed(self):
        url = GIT + "blobs/" + Store().files(NEXT)[RECORD]["sha"]
        self.replies[url]["content"] = "eA=="
        with self.assertRaises(Error) as caught:
            Store().publish(BASE, WRITES)
        self.assertEqual(caught.exception.code, 5)
        self.assertEqual(sum(p == UPDATE for p, _ in self.requests), 1)

    def test_page_confirmation_rejects_json_envelope_without_retry(self):
        writes = {PAGE: b"[]"}
        self.snapshot(NEXT, START | writes)
        store = Store()
        url = GIT + "blobs/" + store.files(NEXT)[PAGE]["sha"]
        self.raw_blobs[url] = encode(self.replies[url])
        with self.assertRaises(owner_store.Unconfirmed) as caught:
            store.publish(BASE, writes)
        self.assertEqual(caught.exception.commit, NEXT)
        self.assertEqual(self.raw_requests, [url])
        self.assertEqual(self.requests.count((url, None)), 1)
        self.assertEqual([p for p, _ in self.writes()], [GIT + "trees", GIT + "commits", UPDATE])

    def test_account_or_repository_changed_during_blob_confirmation_with_same_head(self):
        url = GIT + "blobs/" + Store().files(NEXT)[RECORD]["sha"]
        for obj, change in ((self.user, dict(id=8)), (self.user, dict(login="new-reader")),
                            (self.repo, dict(id=43)), (self.repo, dict(private=False)),
                            (self.repo, dict(visibility="public")), (self.repo, dict(fork=True))):
            with self.subTest(change=change), patch.dict(obj):
                self.ref["object"]["sha"] = BASE
                self.requests.clear()
                self.events[url] = lambda obj=obj, change=change: obj.update(change)
                with self.assertRaises(owner_store.Unconfirmed) as caught:
                    Store().publish(BASE, WRITES)
                self.assertEqual(caught.exception.commit, NEXT)
                self.assertEqual(self.ref["object"]["sha"], NEXT)
                self.assertEqual([p for p, _ in self.writes()], [GIT + "trees", GIT + "commits", UPDATE])

    def test_transport_and_malformed_responses_do_not_echo_private_data(self):
        for rc, stdout in ((1, b"secret"), (0, b"secret"), (0, b'{"id":7,"id":8}')):
            self.replies["user"] = subprocess.CompletedProcess(["gh"], rc, stdout, b"secret")
            with self.assertRaises(Error) as caught:
                Store()
            self.assertNotIn("secret", str(caught.exception))
        self.events["user"] = self.timeout
        with self.assertRaises(Error) as caught:
            Store()
        self.assertEqual(caught.exception.code, 5)
        self.assertFalse(self.writes())
