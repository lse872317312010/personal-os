"""Local, append-only storage tests. No registry or service is involved."""
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from ecosystem import portable
from ecosystem.core import Error, digest
from ecosystem.portable_store import Directory, _publish

JOB = "pwm-" + "a" * 32
OTHER = "pwm-" + "0" * 32


class Storage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Directory(self.root)

    def slot(self, index):
        return self.root / f"{JOB}.{index}.json"

    def rejects(self, code, function, *args):
        with self.assertRaises(Error) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)

    def test_only_exact_names_and_ordered_history(self):
        ignored = [".pending-any", "artwork", JOB + ".0.json.tmp", "other.5.json", "pwm-xyz.3.json"]
        for name in ignored:
            (self.root / name).touch()
        self.assertEqual(self.store.ids(), [])
        self.assertEqual(self.store.read(JOB), [])
        history = [b"a" * 4096, b"b", b"c", b"d", b"e"]
        for index, raw in enumerate(history):
            prefix = tuple(digest(row) for row in history[:index])
            self.assertIsNone(self.store.append(JOB, index, raw, expected=prefix))
        self.store.append(OTHER, 0, b"new")
        self.assertEqual(self.store.ids(), [OTHER, JOB])
        self.assertEqual(Directory(self.root).read(JOB), history)
        self.assertEqual(len(os.listdir(self.root)), len(ignored) + 6)
        if os.name == "posix":
            self.assertEqual(self.slot(0).stat().st_mode & 0o077, 0)

    def test_bad_arguments_and_no_overwrite(self):
        for job in (None, JOB + "\n", JOB.upper(), JOB[1:], "./" + JOB):
            self.rejects(2, self.store.read, job)
            self.rejects(2, self.store.append, job, 0, b"x")
        for index in (None, False, -1, 10, 0.0, "0"):
            self.rejects(2, self.store.append, JOB, index, b"x")
        for raw in ("x", b"", b"x" * 4097):
            self.rejects(2, self.store.append, JOB, 0, raw)
        self.rejects(4, self.store.append, JOB, 1, b"x")
        self.assertEqual(os.listdir(self.root), [])
        self.store.append(JOB, 0, b"old")
        for raw in (b"old", b"new"):
            self.rejects(4, self.store.append, JOB, 0, raw)
        self.assertEqual(self.store.read(JOB), [b"old"])

    def test_exact_prefix_is_required_even_if_the_last_slot_matches(self):
        self.store.append(JOB, 0, b"one\n")
        self.store.append(JOB, 1, b"two\n", expected=(digest(b"one\n"),))
        for prior in ((), (digest(b"two\n"),), (digest(b"one"), digest(b"two\n"))):
            with self.subTest(prior=prior), self.assertRaises(Error) as caught:
                self.store.append(JOB, 2, b"three", expected=prior)
            self.assertEqual(caught.exception.code, 4)
            self.assertEqual(self.store.read(JOB), [b"one\n", b"two\n"])

    def test_wrong_destination_must_remain_readable(self):
        # A delayed request arrives at an equally long history of the same ID.
        for action in (portable.step, portable.cancel):
            for slot in (1, 3):
                with self.subTest(action=action.__name__, slot=slot):
                    self.check_delivery(action, slot)
        self.check_delivery(portable.step, 2)

    def test_writer_does_not_use_a_cached_observation_as_its_own_check(self):
        portable.submit(self.store, JOB)
        kept = self.store.read(JOB)
        with tempfile.TemporaryDirectory() as folder:
            elsewhere = Directory(Path(folder))
            earlier = portable.submit(elsewhere, JOB)
            with patch.object(self.store, "read", return_value=elsewhere.read(JOB)):
                self.rejects(4, portable.cancel, self.store, JOB, earlier["head"])
        self.assertEqual(self.store.read(JOB), kept)

    def check_delivery(self, action, slot):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            source, other = Directory(Path(a)), Directory(Path(b))
            head = portable.submit(source, JOB)["head"]
            if slot == 1:
                portable.submit(other, JOB)
            else:
                # Shared submission but different attempts at the two destinations.
                other.append(JOB, 0, source.read(JOB)[0])
                if slot == 2:
                    with patch.object(portable, "_run", side_effect=OSError("lost")), self.assertRaises(OSError):
                        portable.step(other, JOB, head)
                else:
                    portable.step(other, JOB, head)
                    head = portable.step(source, JOB, head)["head"]
            original = portable.status(other, JOB)
            saved = other.read(JOB)
            append = source.append

            def deliver(job, index, raw, *, expected):
                target = other.append if index == slot else append
                target(job, index, raw, expected=expected)

            with patch.object(source, "append", deliver), patch.object(portable, "_run", wraps=portable._run) as run:
                self.rejects(4, action, source, JOB, head)
                self.assertEqual(run.call_count, int(slot == 2))
            self.assertEqual(len(saved), slot)
            self.assertEqual(other.read(JOB), saved)
            self.assertEqual(portable.status(other, JOB), original)
            if slot == 2:
                self.assertEqual(original["state"], "claimed")
                self.assertEqual(portable.status(source, JOB)["state"], "claimed")

    def test_fail_closed_for_broken_history(self):
        self.store.append(OTHER, 0, b"independent")
        for index, raw in ((2, b"gap"), ("00", b"alias"), (10, b"bad"), ("-1", b"bad"),
                           ("abc", b"bad"), (0, b""), (0, b"x" * 4097)):
            with self.subTest(index=index, size=len(raw)):
                path = self.slot(index)
                path.write_bytes(raw)
                self.rejects(4, self.store.read, JOB)
                self.rejects(4, self.store.ids)
                self.rejects(4, self.store.append, JOB, 0, b"new")
                self.assertEqual(self.store.read(OTHER), [b"independent"])
                path.unlink()
        self.slot(0).mkdir()
        self.rejects(4, self.store.read, JOB)

    def test_duplicate_slot_and_sparse_directory_listing(self):
        self.store.append(JOB, 0, b"first")
        self.store.append(JOB, 1, b"second", expected=(digest(b"first"),))
        with patch("ecosystem.portable_store.os.listdir", return_value=[self.slot(1).name]):
            self.assertEqual(self.store.read(JOB), [b"first", b"second"])
        with patch("ecosystem.portable_store.os.listdir", return_value=[self.slot(0).name] * 2):
            self.rejects(4, self.store.read, JOB)
        os.link(self.slot(0), self.slot(2))
        self.rejects(4, self.store.read, JOB)

    def test_missing_or_replaced_root(self):
        path = self.root / "missing"
        self.rejects(3, Directory, path)
        self.assertFalse(path.exists())
        path.touch()
        self.rejects(4, Directory, path)
        path.unlink()
        path.mkdir(mode=0o700)
        stored = Directory(path)
        path.rename(self.root / "old")
        path.mkdir(mode=0o700)
        self.rejects(4, stored.append, JOB, 0, b"x")
        self.assertEqual(os.listdir(path), [])

    @unittest.skipUnless(os.name == "posix", "POSIX ownership and file types")
    def test_owner_permissions_links_and_special_files(self):
        for mode in (0o710, 0o704):
            self.root.chmod(mode)
            self.rejects(4, Directory, self.root)
            self.rejects(4, self.store.ids)
        self.root.chmod(0o700)
        with patch("ecosystem.portable_store.os.getuid", return_value=os.getuid() + 1):
            self.rejects(4, Directory, self.root)
        link = self.root / "alias"
        link.symlink_to(self.root, target_is_directory=True)
        self.rejects(4, Directory, link)
        old = self.root / "old"
        old.write_bytes(b"x")
        self.slot(0).symlink_to(old)
        self.rejects(4, self.store.read, JOB)
        self.slot(0).unlink()
        os.mkfifo(self.slot(0))
        self.rejects(4, self.store.read, JOB)

    def test_two_writers_pass_precheck_but_only_one_wins(self):
        self.store.append(JOB, 0, b"submitted")
        barrier = Barrier(2)

        def contend(source, target):
            self.assertEqual(Path(source).parent, self.root)
            self.assertEqual(len(Path(source).read_bytes()), 4096)
            barrier.wait(timeout=10)
            _publish(source, target)

        def claim(raw):
            try:
                Directory(self.root).append(JOB, 1, raw, expected=(digest(b"submitted"),))
                return raw
            except Error as exc:
                return exc.code

        with patch("ecosystem.portable_store._publish", side_effect=contend), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(claim, [b"a" * 4096, b"b" * 4096]))
        self.assertEqual(results.count(4), 1)
        results.remove(4)
        self.assertEqual(self.store.read(JOB), [b"submitted", *results])
        self.assertEqual(len(os.listdir(self.root)), 2)

    def test_lost_ack_before_and_after_publication(self):
        with patch("ecosystem.portable_store.os.fsync", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.store.append(JOB, 0, b"pending")
        self.assertEqual(os.listdir(self.root), [])

        def lost(source, target):
            _publish(source, target)
            self.assertEqual(self.store.read(JOB), [b"accepted"])
            raise OSError("ack lost")

        with patch("ecosystem.portable_store._publish", side_effect=lost):
            with self.assertRaises(OSError):
                self.store.append(JOB, 0, b"accepted")
        self.assertEqual(os.listdir(self.root), [self.slot(0).name])
        self.rejects(4, self.store.append, JOB, 0, b"retry")
        self.assertEqual(self.store.read(JOB), [b"accepted"])

    def test_reader_can_keep_the_published_file_open(self):
        def held(source, target):
            _publish(source, target)
            self.addCleanup(target.open("rb").close)

        with patch("ecosystem.portable_store._publish", side_effect=held):
            self.store.append(JOB, 0, b"published")
        self.assertEqual(self.store.read(JOB), [b"published"])
        self.assertEqual(len(os.listdir(self.root)), 1)
