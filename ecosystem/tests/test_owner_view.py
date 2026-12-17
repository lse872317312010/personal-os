"""Offline contract between the owner Git adapter and the native Site host."""
import base64
import io
import os
import sys
import tempfile
from unittest.mock import patch

from ecosystem import cli
from ecosystem.core import Error, decode, digest, encode
from ecosystem.tests.test_owner_vault import Memory, SITE
from ecosystem.tests.test_registry import Local
from integrations.codex import owner_view
from integrations.github import owner_session, vault


def current():
    project = "appgprj_1234567890"
    target = dict(project=project, origin=SITE, version=project + "~appgver_9876543210",
                  source="1" * 40, archive="sha256:" + "2" * 64)
    return dict(**target, role="owner", access="custom", active=True, users=1, others=0, latest=3,
                number=3, revision=1, pin=owner_view.fingerprint(target))


class OwnerView(Local):
    def setUp(self):
        super().setUp()
        self.store = Memory()
        for fake in (patch.object(owner_session, "Store", return_value=self.store),
                     patch.dict(os.environ, POS_HOME=str(self.home))):
            fake.start()
            self.addCleanup(fake.stop)
        vault.Vault(self.store, initialize=True, site=SITE).publish()
        self.head = self.store.head()
        self.reader = vault.Vault(self.store)

    def plan(self, payload, expect=None, *, snapshot=False):
        inp = io.TextIOWrapper(tempfile.TemporaryFile())
        inp.buffer.write(payload)
        inp.buffer.seek(0)
        args = ["pos", "--read-only", "vault", "view", "--expect", expect or self.head]
        with inp, patch.object(sys, "stdin", inp), patch.object(
                sys, "argv", args + (["--snapshot"] if snapshot else [])):
            return cli.execute()

    def test_typed_snapshot_round_trip_across_512_and_1024(self):
        from ecosystem.tests.test_owner_pages import note
        key = next(iter(self.reader.rows))
        for n in range(1024):
            self.reader.stage("finding", note(key, n))
        result = self.reader.publish()
        self.assertTrue(result["site"].endswith("/#assets/v2-" + result["catalog_sha256"]))
        owner_session._bind(self.reader)
        small = self.plan(encode(current()), result["commit"])
        self.assertNotIn("navigation", small)
        self.assertNotIn("snapshot", small)
        self.assertLess(len(encode(small)), 1024)
        expanded = self.plan(encode(current()), result["commit"], snapshot=True)
        image = base64.b64decode(expanded.pop("snapshot"), validate=True)
        self.assertEqual(expanded, small)
        self.assertEqual(len(image), small["snapshot_bytes"])
        self.assertEqual(digest(image), small["snapshot_sha256"])
        self.assertEqual(image[:8], b"POSNAV2\n")
        self.assertEqual(image[8:40].hex(), result["catalog_sha256"])
        self.assertEqual(int.from_bytes(image[40:44], "big"), 1025)
        first = self.reader.rows[key]
        self.assertEqual(image[44:78], b"\0" + bytes.fromhex(first["path"].split("/")[-1][:-5]) + b"\0")
        for i, sha in enumerate(list(self.reader.rows)[1:], 1):
            pos = 78 + (i - 1) * 38
            code = 8 if i < vault.INLINE_ROWS else 24
            self.assertEqual(image[pos:pos+38], bytes([code]) + bytes.fromhex(sha) + b"\1\0\0\0\0")
        self.assertEqual(len(image), 78 + 1024 * 38)
        self.assertNotIn("样本复核".encode(), image)
        self.assertEqual(self.store.writes, 2)

    def test_signal_is_per_change_and_never_claims_site_delivery(self):
        for configured in (SITE, None):
            store = Memory()
            first = vault.Vault(store, initialize=True, site=configured).publish()
            if configured:
                self.assertEqual(first["view_update"], dict(state="needs_host", expect=first["commit"],
                                origin=configured, catalog_sha256=first["catalog_sha256"], deployed=False))
            else:
                self.assertNotIn("view_update", first)
            self.assertNotIn("view_update", vault.Vault(store).publish())
            self.assertNotIn("view_update", vault.Vault(store).info())

    def test_only_typed_navigation_and_current_binding(self):
        raw = encode(current())
        with patch.object(owner_session, "Store", side_effect=AssertionError("unbound workspace")), \
                self.assertRaises(Error):
            self.plan(raw)
        owner_session._bind(self.reader)
        reply = self.plan(raw)
        self.assertFalse(reply["deployed"])
        self.assertFalse(reply["permits_execution"])
        data = decode(reply["navigation"].encode())
        self.assertEqual(data[0], 1)
        self.assertEqual(data[1], self.reader.info()["catalog_sha256"])
        self.assertEqual(len(data[2]), 1)
        self.assertEqual(data[2][0][0], 0)
        self.assertEqual(data[2][0][-1], [])
        for banned in (b"title", b"receipt", b"@", b"owner_id", b"origin", b"pin", b"secret",
                       b"https", b"pwm", b"login", b"body", b"token"):
            self.assertNotIn(banned, encode(reply))
        self.assertEqual(self.store.writes, 1)
        self.assertFalse((self.home / owner_session.PAUSE).exists())

    def test_no_private_access_for_ambiguous_or_changed_view(self):
        owner_session._bind(self.reader)
        variants = [current() | {key: value} for key, value in (
            ("origin", "https://different.owner.chatgpt.site"), ("pin", "x"*64), ("users", True),
            ("role", "editor"), ("access", "workspace_all"), ("active", 1), ("users", 2), ("others", 1),
            ("revision", 0), ("latest", 4), ("project", "appgprj_diff1234"), ("version", "other"),
            ("archive", "sha256:" + "f"*64), ("source", "a"*40), ("unexpected", "ignore"))]
        variants.extend([[], None, {"pin": "x"}])
        with patch.object(owner_session, "Store", side_effect=AssertionError("remote access")):
            for data in variants:
                with self.subTest(data=data), self.assertRaises(Error):
                    self.plan(encode(data))
            for invalid in (b" ", b"", b"{"*4100):
                with self.assertRaises((Error, ValueError)):
                    self.plan(invalid)
            owner_session._stop(self.home)
            with self.assertRaises(Error):
                self.plan(encode(current()))

    def test_pause_or_newer_head_during_preflight_stops_the_plan(self):
        owner_session._bind(self.reader)
        raw = encode(current())
        with self.assertRaises(Error):
            self.plan(raw, "0"*40)
        with patch.object(self.store, "head", side_effect=[self.head, "a"*40]), self.assertRaises(Error):
            self.plan(raw)

        def pause():
            owner_session._stop(self.home)
            return self.head

        with patch.object(self.store, "head", side_effect=pause), self.assertRaises(Error):
            self.plan(raw)
        self.assertEqual(self.store.writes, 1)

    def test_no_unpublished_navigation_on_a_valid_commit(self):
        from ecosystem.tests.test_owner_vault import sample
        self.reader.stage("pwm.pulse", sample("sim-" + "4" * 64))
        with self.assertRaisesRegex(Error, "unpublished"):
            owner_view.prepare(self.reader, self.head, current())
        self.reader.pending.clear()
        with self.assertRaisesRegex(Error, "unpublished"):
            owner_view.prepare(self.reader, self.head, current())
        self.assertEqual(self.store.writes, 1)

    def test_mismatching_owner_grant_pinned_history_and_size_limit(self):
        facts = current()
        with patch.dict(self.reader.grant, site="https://different.owner.chatgpt.site"), self.assertRaises(Error):
            owner_view.prepare(self.reader, self.head, facts)
        with self.assertRaises(Error):
            owner_view.prepare(vault.Vault(self.store, commit=self.head), self.head, facts)
        with patch.object(owner_view, "MAX_NAV_BYTES", 12), self.assertRaises(Error):
            owner_view.prepare(self.reader, self.head, facts)
        self.assertEqual(self.store.writes, 1)
