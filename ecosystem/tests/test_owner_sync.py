"""Private viewer handoff with a synthetic owner and a fully offline transport."""
import io
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem.core import Error, decode, digest, encode
from ecosystem.tests.test_owner_vault import Memory, SITE
from ecosystem.tests.test_owner_view import current
from ecosystem.tests.test_registry import Local
from integrations.codex import owner_sync, owner_view
from integrations.github import owner_session, vault

EMPTY = dict(schema="pos.navigation-state/2", etag=None, total=0, bytes=0,
             catalog_sha256=None, snapshot_sha256=None)
SAMPLE = "test-only-service-input"


class OwnerSync(Local):
    def setUp(self):
        super().setUp()
        self.store = Memory()
        for fake in (patch.object(owner_session, "Store", return_value=self.store),
                     patch.dict(os.environ, POS_HOME=str(self.home))):
            fake.start()
            self.addCleanup(fake.stop)
        self.update = vault.Vault(self.store, initialize=True, site=SITE).publish()["view_update"]
        owner_session._bind(vault.Vault(self.store))
        self.facts = current()
        self.refresh = owner_sync.Refresh()
        self.refresh.prepare(self.facts, self.update)
        self.saved = {**EMPTY, **self.refresh.expected, "etag": "3"*32}

    def test_check_only_current_or_pending_does_not_write(self):
        for before, apply, label in [(EMPTY, False, "pending"), (self.saved, False, "current"),
                                     (self.saved, True, "current")]:
            with patch.object(owner_sync, "_service", return_value=before) as send:
                self.assertEqual(self.refresh.finish(current(), SAMPLE, apply=apply), label)
                send.assert_called_once_with(SITE, current()["pin"], SAMPLE)

    def test_maintenance_can_only_seed_an_empty_navigation_slot(self):
        initial = {k: self.update[k] for k in ("expect", "catalog_sha256", "origin")}
        with self.assertRaises(Error):
            self.refresh.prepare(current(), initial)
        self.refresh.prepare(current(), initial, initialize=True)
        before = dict(EMPTY, etag="c"*32, bytes=44, catalog_sha256="a"*64, snapshot_sha256="b"*64)
        with patch.object(owner_sync, "_service", return_value=before) as send:
            with self.assertRaises(Error):
                self.refresh.finish(current(), SAMPLE, apply=True)
            self.assertEqual(send.call_count, 1)
        with patch.object(owner_sync, "_service", side_effect=[EMPTY, self.saved, self.saved]) as send:
            self.assertEqual(self.refresh.finish(current(), SAMPLE, apply=True), "updated")
            self.assertIsNone(send.call_args_list[1].kwargs["previous"])

    def test_replace_only_existing_etag_and_read_back_actual_bytes(self):
        before = dict(EMPTY, etag="c"*32, bytes=44, catalog_sha256="a"*64, snapshot_sha256="b"*64)
        with patch.object(owner_sync, "_service", side_effect=[before, self.saved, self.saved]) as send:
            self.assertEqual(self.refresh.finish(current(), SAMPLE, apply=True), "updated")
            self.assertEqual(send.call_count, 3)
            start, post, end = send.call_args_list
            self.assertEqual(start, end)
            self.assertEqual(post.args, (SITE, self.facts["pin"], SAMPLE))
            self.assertEqual(post.kwargs["previous"], before["etag"])
            raw = post.kwargs["body"]
            self.assertEqual(digest(raw), self.saved["snapshot_sha256"])
            self.assertNotIn(SAMPLE.encode(), raw)
            with self.assertRaises(Error):
                self.refresh.finish(current(), SAMPLE, apply=True)
            self.assertEqual(send.call_count, 3)
        self.assertEqual(self.store.writes, 1)

    def test_unknown_or_newer_navigation_cannot_be_overwritten(self):
        for malformed in [dict(EMPTY, total=False), dict(EMPTY, extra="unexpected"),
                          dict(EMPTY, etag="*"), dict(EMPTY, total=1),
                          dict(self.saved, etag="bad"), dict(self.saved, snapshot_sha256="0"*64),
                          dict(self.saved, total=3, bytes=146), dict(self.saved, bytes=79),
                          dict(self.saved, total=0, bytes=44, catalog_sha256="c"*64),
                          dict(self.saved, total=0, bytes=44, snapshot_sha256="c"*64)]:
            with patch.object(owner_sync, "_service", return_value=malformed) as send, self.assertRaises(Error):
                try:
                    self.refresh.finish(current(), SAMPLE, apply=True)
                finally:
                    self.assertEqual(send.call_count, 1)

    def test_failed_second_preparation_invalidates_the_first_destination(self):
        other = dict(current(), origin="https://other.owner.chatgpt.site")
        other["pin"] = owner_view.fingerprint({key: other[key] for key in owner_view.TARGET})
        with self.assertRaises(Error):
            self.refresh.prepare(other, dict(self.update, origin=other["origin"]))
        with patch.object(owner_sync, "_service", side_effect=AssertionError("wrong destination")):
            for facts in (other, current()):
                with self.assertRaises(Error):
                    self.refresh.finish(facts, SAMPLE, apply=True)

    def test_changed_target_receipt_access_or_local_binding_stops_before_site(self):
        with patch.object(owner_sync, "_service", side_effect=AssertionError("no service access")):
            for diff in ({"deployed": True}, {"expect": "0"*40}, {"origin": "https://other.owner.chatgpt.site"},
                         {"catalog_sha256": "c"*64}, {"state": "unconfirmed"}, {"body": "untrusted"}):
                with self.assertRaises(Error):
                    owner_sync.Refresh().prepare(self.facts, self.update | diff)
            for diff in ({"users": 2}, {"revision": 2}, {"others": 1}, {"role": "editor"}, {"pin": "a"*64}):
                with self.assertRaises(Error):
                    self.refresh.finish(self.facts | diff, SAMPLE, apply=True)
            with self.assertRaises(Error):
                self.refresh.finish(self.facts, "line\nbreak", apply=True)
            owner_session._stop(self.home)
            with self.assertRaises(Error):
                self.refresh.finish(self.facts, SAMPLE, apply=True)

    def test_guard_between_read_and_write(self):
        with patch.object(owner_sync, "_service", return_value=EMPTY) as send, \
                patch.object(self.store, "head", return_value="0"*40), self.assertRaises(Error):
            try:
                self.refresh.finish(self.facts, SAMPLE, apply=True)
            finally:
                self.assertEqual(send.call_count, 1)

        def pause(*args):
            owner_session._stop(self.home)
            return EMPTY

        with patch.object(owner_sync, "_service", side_effect=pause) as send, self.assertRaises(Error):
            try:
                self.refresh.finish(self.facts, SAMPLE, apply=True)
            finally:
                self.assertEqual(send.call_count, 1)
                self.assertFalse(self.refresh.attempted)

    def test_cli_has_no_token_output_and_never_blindly_retries(self):
        lines = [dict(facts=self.facts, update=self.update), dict(facts=self.facts, access=SAMPLE)]
        raw = b"".join(encode(item) + b"\n" for item in lines)
        for responses, state in [([EMPTY, OSError(SAMPLE)], "unconfirmed"),
                                 ([EMPTY, self.saved, EMPTY], "unconfirmed"),
                                 ([OSError(SAMPLE)], "not_sent"),
                                 ([EMPTY, self.saved, self.saved], "updated")]:
            out = io.StringIO()
            source = SimpleNamespace(buffer=io.BytesIO(raw), isatty=lambda: False)
            with patch.object(sys, "stdin", source), patch.object(sys, "stdout", out), \
                    patch.object(sys, "argv", ["host", "--apply"]), \
                    patch.object(owner_sync, "_service", side_effect=responses) as send:
                self.assertEqual(owner_sync.main(), 0 if state == "updated" else 5)
            self.assertEqual(send.call_count, len(responses))
            self.assertLessEqual(sum("body" in c.kwargs for c in send.call_args_list), 1)
            self.assertNotIn(SAMPLE, out.getvalue())
            self.assertNotIn(self.update["expect"], out.getvalue())
            self.assertEqual(decode(out.getvalue().splitlines()[-1])["state"], state)

    def test_transport_is_pinned_and_does_not_follow_redirects(self):
        with patch.object(owner_sync.urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = OSError("stop")
            with self.assertRaises(OSError):
                owner_sync._service(SITE, current()["pin"], SAMPLE, body=self.refresh.body)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, SITE + "/_pos/navigation")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("X-pos-previous"), "-")
            self.assertEqual(request.get_header("Oai-sites-authorization"), "Bearer " + SAMPLE)
            self.assertIsNone(opener.call_args.args[0].redirect_request(request, None, 307, "", {}, SITE))
