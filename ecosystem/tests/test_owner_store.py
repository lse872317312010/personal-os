"""Synthetic GitHub responses only. Exercise the CLI boundary, including lost replies."""
import base64
import hashlib
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ecosystem.core import Error, decode, encode
from integrations.github import owner_session, vault
from integrations.github.owner_store import Store

REPO = "repos/reader/personal-os-assets"
GIT = REPO + "/git/"
REF = GIT + "ref/heads/main"
UPDATE = GIT + "refs/heads/main"
BASE, NEXT, LATER, TREE, NEW_TREE = (c * 40 for c in "abcde")
RECORD = "records/pwm.test-run/" + "f" * 64 + ".json"
STUDY = "experiments/pwm.pulse/" + "0" * 64 + ".json"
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
        self.replies = {"user": self.user, REPO: self.repo, REF: self.ref, UPDATE: self.ref,
                        GIT + "trees": dict(sha=NEW_TREE)}
        self.snapshot(BASE, TREE, START)
        self.snapshot(NEXT, NEW_TREE, START | WRITES)
        self.replies[GIT + "commits"] = self.replies[GIT + "commits/" + NEXT]
        self.events, self.requests = {}, []
        self.after_update = NEXT
        mock = patch("integrations.github.owner_store.subprocess.run", self.gh)
        mock.start()
        self.addCleanup(mock.stop)

    def snapshot(self, commit, tree, files):
        self.replies[GIT + "commits/" + commit] = dict(sha=commit, tree=dict(sha=tree),
                                                       parents=[dict(sha=BASE)])
        rows = {}
        for path, raw in files.items():
            parent = path.rpartition("/")[0]
            while parent:
                rows[parent] = dict(path=parent, mode="040000", type="tree", sha="1" * 40)
                parent = parent.rpartition("/")[0]
            sha = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
            rows[path] = dict(path=path, mode="100644", type="blob", size=len(raw), sha=sha)
            self.replies[GIT + "blobs/" + sha] = dict(sha=sha, encoding="base64", size=len(raw),
                                                      content=base64.encodebytes(raw).decode())
        self.replies[GIT + "trees/" + tree + "?recursive=1"] = dict(
            sha=tree, truncated=False, tree=list(rows.values()))

    def gh(self, command, *, input, capture_output, timeout):
        self.assertTrue(capture_output and 0 < timeout <= 60)
        method, url = command[5:7]
        expected = {GIT + "trees": "POST", GIT + "commits": "POST", UPDATE: "PATCH"}
        self.assertEqual(method, expected.get(url, "GET"))
        self.assertEqual(command, ["gh", "api", "--hostname", "github.com", "--method",
                                   method, url] + (["--input", "-"] if url in expected else []))
        if method == "GET":
            self.assertEqual(input, b"")
        self.requests.append((url, decode(input) if input else None))
        if url == UPDATE:
            self.ref["object"]["sha"] = self.after_update
        if url in self.events:
            self.events[url]()
        reply = self.replies[url]
        if type(reply) is subprocess.CompletedProcess:
            return reply
        return subprocess.CompletedProcess(command, 0, encode(reply), b"")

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
        self.snapshot(BASE, TREE, memory.history[-2])
        self.snapshot(NEXT, NEW_TREE, memory.history[-1])
        self.replies[GIT + "commits"] = self.replies[GIT + "commits/" + NEXT]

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
        listing[STUDY]["sha"] = TREE
        self.assertEqual(store.read(BASE, STUDY), START[STUDY])
        self.assertEqual(store.publish(base, WRITES), NEXT)
        self.assertEqual(store.publish(NEXT, WRITES), NEXT)
        self.assertEqual(store.publish(NEXT, {}), NEXT)
        self.assertEqual(sum(url.endswith(TREE + "?recursive=1") for url, _ in self.requests), 1)
        (trees, body), (commits, commit), update = self.writes()
        self.assertEqual((trees, body["base_tree"], commits), (GIT + "trees", TREE, GIT + "commits"))
        self.assertEqual(body["tree"], [dict(path=p, mode="100644", type="blob", content=b.decode())
                                       for p, b in sorted(WRITES.items()) if p != STUDY])
        self.assertEqual((commit["parents"], commit["tree"]), ([BASE], NEW_TREE))
        self.assertEqual(update, (UPDATE, dict(sha=NEXT, force=False)))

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
        url = GIT + "trees/" + TREE + "?recursive=1"
        tree = self.replies[url]
        row = tree["tree"][0]
        for change in (dict(sha=BASE), dict(truncated=True), dict(tree=[row, row]),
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
        self.snapshot(BASE, TREE, START | {"records": b"collision"})
        with self.assertRaises(Error):
            Store().publish(BASE, WRITES)
        self.ref["object"]["sha"] = NEXT
        for path in ("policy.json", RECORD):
            with self.assertRaises(Error):
                Store().publish(NEXT, {path: b"change"})
        self.assertFalse(self.writes())

    def test_staged_tree_and_commit_cannot_expand_scope(self):
        self.snapshot(NEXT, NEW_TREE, (START | WRITES) | {"other.txt": b"changed"})
        with self.assertRaises(Error):
            Store().publish(BASE, WRITES)
        self.assertEqual([path for path, _ in self.writes()], [GIT + "trees"])
        self.snapshot(NEXT, NEW_TREE, START | WRITES)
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
