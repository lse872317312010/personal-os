"""Readback integrity only. Native rendering and local rclone are tested separately."""
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem.core import Error, decode, digest, encode
from ecosystem.tests.test_registry import Local
from integrations import media_archive as media


class Archive(Local):
    def setUp(self):
        super().setUp()
        self.render = self.home / "render"
        self.restore = self.home / "restored"
        self.reports = self.home / "reports"
        for folder in (self.render, self.restore, self.reports):
            folder.mkdir()
        self.timeline = self.render / "timeline.json"
        self.timeline.write_bytes(encode(dict(size=[320, 180], fps=24,
            shots=[dict(motion="push", frames=24, source="unavailable-not-read",
                        audio="not-stored", subtitle="private-text")])))
        # Arbitrary bytes intentionally do not prove a playable video.
        for i, name in enumerate(media.FILES):
            raw = b"fixture-byte-string" + bytes([i]) + (b"x" * 1_100_000 if i == 0 else b"")
            for folder in (self.render, self.restore):
                (folder / name).write_bytes(raw)
            report = dict(name=name, attempt=str(i) * 32, size_bytes=len(raw),
                          sha256=digest(raw), contents_verified=True)
            (self.reports / (name + ".verify.json")).write_bytes(encode(report))
        self.report = self.reports / "episode.srt.verify.json"
        self.deadline = time.monotonic() + 30

    def save(self, key="copy1", *, reported_names=False):
        return media.register(self.reg, self.timeline, self.render, self.restore, self.reports,
                              key, self.deadline, reported_names=reported_names)

    def status(self, key, *, home=None, code=0):
        command = [sys.executable, "integrations/media_archive.py", "status", "--key", key]
        proc = subprocess.run(command, env={**os.environ, "POS_HOME": str(home or self.home)},
                              capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, code, proc)
        return decode(proc.stdout).get("data")

    def test_recover_exact_attempts_before_remounting_any_files(self):
        original = self.save()
        self.report.write_bytes(encode({**decode(self.report.read_bytes()), "attempt": "a" * 32}))
        wanted = self.save("lost")
        self.report.write_bytes(encode({**decode(self.report.read_bytes()), "attempt": "b" * 32}))
        latest = self.save("later")
        self.assertEqual(len({x["asset"] for x in (original, wanted, latest)}), 3)
        self.assertEqual(len({x["export"] for x in (original, wanted, latest)}), 1)
        for folder in (self.render, self.restore, self.reports):
            folder.rename(folder.with_suffix(".offline"))
        before = (self.home / "registry.db").read_bytes()
        found = self.status("lost")
        self.assertEqual(found["registration"], wanted)
        self.assertEqual(found["receipt"]["id"], wanted["receipt"])
        self.assertEqual(found["receipt"]["verification"], "pending")
        self.assertEqual(found["rechecked"], "stored_metadata")
        self.assertIsNone(found["bytes_match"])
        self.assertFalse(found["device_verified"])
        self.assertEqual([(x["name"], x["attempt"]) for x in found["reports"]],
                         [(media.FILES[0], "0" * 32), (media.FILES[1], "a" * 32)])
        self.assertNotIn(b"private-text", encode(found))
        self.assertEqual(before, (self.home / "registry.db").read_bytes())
        missing = self.home / "missing"
        self.assertIsNone(self.status("lost", home=missing, code=3))
        self.assertFalse(missing.exists())

    def test_status_rejects_unrelated_requests_and_swapped_receipts(self):
        self.assertIsNone(self.status("missing", code=3))
        self.reg.transaction("elsewhere", ["other"], lambda: {"asset": "unrelated"})
        with self.assertRaisesRegex(Error, "expected a media"):
            media.status(self.reg, "elsewhere")
        first = self.save()
        second = self.save("same-files")
        self.assertEqual(first["asset"], second["asset"])
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET response=? WHERE key='copy1'", (encode(second),))
        with self.assertRaisesRegex(Error, "receipt mismatch"):
            media.status(self.reg, "copy1")
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET response=?,hash='wrong' WHERE key='copy1'",
                                (encode(first),))
        with self.assertRaisesRegex(Error, "request mismatch"):
            media.status(self.reg, "copy1")
        record = self.reg.get("receipt", second["receipt"])
        raw = encode(dict(record, verification="passed"))
        with self.reg.db:
            self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind='receipt' AND ref=?",
                                (raw, digest(raw), second["receipt"]))
        with self.assertRaisesRegex(Error, "receipt mismatch"):
            media.status(self.reg, "same-files")

    def test_fresh_process_needs_only_index_and_restored_files(self):
        result = self.save()
        self.assertEqual(result, self.save())
        self.assertEqual(self.cli("receipt", result["receipt"])["verification"], "pending")
        chain = self.cli("trace", result["asset"])
        self.assertEqual([a["project"] for a in chain], [media.DRIVE, media.STUDIO])
        self.assertTrue(all(a["verification"] == "candidate" for a in chain))
        for term in (b"fixture-byte-string", b"private-text", b"unavailable-not-read", b"not-stored",
                     str(self.home).encode()):
            self.assertNotIn(term, (self.home / "registry.db").read_bytes())
        self.render.rename(self.home / "offline")
        self.reports.rename(self.home / "saved")
        command = [sys.executable, "integrations/media_archive.py", "review", result["asset"],
                   "--restored", self.restore]
        before = (self.home / "registry.db").read_bytes()
        proc = subprocess.run(command, env={**os.environ, "POS_HOME": str(self.home)},
                              capture_output=True, check=True, timeout=20)
        data = decode(proc.stdout)["data"]
        self.assertTrue(data["bytes_match"])
        self.assertFalse(data["device_verified"])
        self.assertEqual(data["declared"]["shots"], [dict(frames=24, motion="push")])
        self.assertEqual(before, (self.home / "registry.db").read_bytes())
        with self.assertRaises(Error):
            media.review(self.reg, result["export"], self.restore, self.deadline)
        (self.restore / "episode.srt").write_bytes(b"fixture-byte-string2")
        with self.assertRaises(Error):
            media.review(self.reg, result["asset"], self.restore, self.deadline)

    def test_exact_native_reports_and_two_distinct_attempts(self):
        doc = decode(self.report.read_bytes())
        for change in (dict(contents_verified=1), dict(contents_verified=False), dict(attempt="0" * 32),
                       dict(attempt="wrong"), dict(sha256="0" * 64), dict(name="../episode.srt"),
                       dict(size_bytes=1), dict(size_bytes=float(doc["size_bytes"])), dict(notes="extra")):
            self.report.write_bytes(encode({**doc, **change}))
            with self.subTest(change=change), self.assertRaises(Error):
                self.save()
        for raw in (b'{"name":"a","name":"b"}', b"x" * 8193):
            self.report.write_bytes(raw)
            with self.assertRaises(Error):
                self.save()
        self.assertFalse(self.reg.status()["records"])

    def test_new_attempt_keeps_old_evidence_without_duplicating_export(self):
        original = self.save()
        self.report.write_bytes(encode({**decode(self.report.read_bytes()), "attempt": "b" * 32}))
        with self.assertRaises(Error):
            self.save()
        updated = self.save("copy2")
        self.assertNotEqual(original["asset"], updated["asset"])
        self.assertEqual(original["export"], updated["export"])
        self.assertEqual(len(self.reg.find("asset", "", 10, 0)), 3)

    def test_each_numbered_copy_uses_its_own_report_and_no_fallback(self):
        original = self.save()
        names = ["episode (2).mp4", "episode (13).srt"]
        for index, (name, dest) in enumerate(zip(media.FILES, names, strict=True)):
            (self.restore / dest).write_bytes((self.restore / name).read_bytes())
            path = self.reports / (name + ".verify.json")
            path.write_bytes(encode(dict(decode(path.read_bytes()), name=dest,
                                         attempt=str(index + 2) * 32)))
        with self.assertRaisesRegex(Error, "--reported-names"):
            self.save("revision")
        with self.assertRaises(Error):
            self.save(reported_names=True)
        revised = self.save("revision", reported_names=True)
        self.assertEqual(revised, self.save("revision", reported_names=True))
        self.assertEqual(revised["export"], original["export"])
        self.assertNotEqual(revised["asset"], original["asset"])
        self.assertEqual([r["name"] for r in media.status(self.reg, "revision")["reports"]], names)
        with self.assertRaisesRegex(Error, "--reported-names"):
            media.review(self.reg, revised["asset"], self.restore, self.deadline)
        checked = media.review(self.reg, revised["asset"], self.restore, self.deadline,
                               reported_names=True)
        self.assertEqual([f["name"] for f in checked["files"]], names)
        subtitle = self.restore / names[1]
        subtitle.write_bytes(subtitle.read_bytes()[:-1] + b"!")
        with self.assertRaisesRegex(Error, "different export"):
            media.review(self.reg, revised["asset"], self.restore, self.deadline, reported_names=True)
        subtitle.rename(self.restore / "episode (14).srt")
        with self.assertRaises(FileNotFoundError):
            self.save("missing", reported_names=True)
        self.assertTrue(media.review(self.reg, original["asset"], self.restore,
                                     self.deadline)["bytes_match"])

    def test_reject_unrelated_or_aliased_copy_before_registration(self):
        doc = decode(self.report.read_bytes())
        for name in ("episode (0).srt", "episode (02).srt", "episode (２).srt",
                     "episode (2).mp4", "episode.srt (2)", "episode (2) (3).srt",
                     "../episode (2).srt", "edition/episode (2).srt",
                     "episode (" + "9" * 255 + ").srt", "episode (2).srt" + "\n", 2):
            self.report.write_bytes(encode(dict(doc, name=name)))
            with self.subTest(name=name), self.assertRaisesRegex(Error, "filename"):
                self.save(reported_names=True)
        name = "episode (2).srt"
        self.report.write_bytes(encode(dict(doc, name=name)))
        os.link(self.render / "episode.srt", self.restore / name)
        with self.assertRaisesRegex(Error, "distinct"):
            self.save(reported_names=True)
        self.assertFalse(self.reg.status()["records"])

    def test_reject_alias_bytes_mismatch_and_bad_timeline(self):
        with self.assertRaises(Error):
            media.register(self.reg, self.timeline, self.render, self.render, self.reports,
                           "wrong", self.deadline)
        subtitle = self.restore / "episode.srt"
        original = subtitle.read_bytes()
        subtitle.write_bytes(original[:-1] + b"!")
        with self.assertRaises(Error):
            self.save()
        subtitle.write_bytes(original)
        data = decode(self.timeline.read_bytes())
        for change in (dict(shots=[]), dict(fps=True), dict(size=[320, False]),
                       dict(shots=[dict(motion="new", frames=24)])):
            self.timeline.write_bytes(encode({**data, **change}))
            with self.assertRaises(Error):
                self.save()
        self.assertFalse(self.reg.status()["records"])

    def test_no_partial_receipt_or_read_after_deadline(self):
        with patch.object(self.reg, "receipt", side_effect=Error("rejected")), self.assertRaises(Error):
            self.save()
        self.assertFalse(self.reg.status()["records"])
        self.deadline = time.monotonic() - 1
        with self.assertRaisesRegex(Error, "budget expired"):
            self.save()

    def test_same_length_change_via_handle_or_path_is_rejected(self):
        path = self.restore / "episode.mp4"
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
        before = path.lstat()
        for obj, name, first in ((media.os, "fstat", opened), (type(path), "lstat", before)):
            changed = SimpleNamespace(st_dev=first.st_dev, st_ino=first.st_ino,
                                      st_size=first.st_size, st_ctime_ns=first.st_ctime_ns,
                                      st_mtime_ns=first.st_mtime_ns + 1)
            reads = [first, changed] if name == "fstat" else [first, first, changed]
            with self.subTest(name=name), patch.object(obj, name, side_effect=reads), \
                    self.assertRaisesRegex(Error, "file changed while reading"):
                media.inspect(path, self.deadline)
