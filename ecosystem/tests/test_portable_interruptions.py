"""A durable slot may exist even when its writer never received the reply."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from unittest.mock import patch

from ecosystem import portable, verification
from ecosystem.core import Error, digest

JOB = "pwm-" + "abc12345" * 4


class Store:
    """One job. Only creating a previously empty slot changes durable state."""

    def __init__(self):
        self.slots = []
        self.lock = Lock()
        self.fault = None
        self.race_at = None
        self.barrier = Barrier(2, timeout=5)

    def interrupt(self, phase, index):
        if self.fault and self.fault[:2] == (phase, index):
            error = self.fault[2]
            self.fault = None
            raise error

    def read(self, job):
        if job != JOB:
            raise AssertionError(job)
        with self.lock:
            self.interrupt("read", len(self.slots) - 1)
            return self.slots.copy()

    def append(self, job, index, raw, *, expected):
        if job != JOB or type(raw) is not bytes:
            raise AssertionError("unexpected job or slot type")
        if index == self.race_at:
            self.barrier.wait()
        with self.lock:
            if index != len(self.slots) or expected != tuple(digest(row) for row in self.slots):
                raise Error("slot occupied or missing predecessor", 4)
            self.interrupt("before", index)
            self.slots.append(raw)
            self.interrupt("after", index)


class Interruptions(unittest.TestCase):
    def setUp(self):
        verifier = patch.object(verification, "verify_case", wraps=verification.verify_case)
        self.verify = verifier.start()
        self.addCleanup(verifier.stop)

    def observe(self, store, state, done):
        before = store.slots.copy()
        calls = self.verify.call_count
        info = portable.status(store, JOB)
        self.assertEqual(store.slots, before)
        self.assertEqual(self.verify.call_count, calls)
        self.assertEqual((info["id"], info["head"], info["state"]), (JOB, digest(before[-1]), state))
        self.assertEqual(info["progress"], dict(completed=done, total=2))
        self.assertIs(info["result_unknown"], state == "claimed")
        self.assertEqual(len(info["receipts"]), done)
        if state == "claimed":
            self.assertIsNone(info["receipt"])
        elif state in ("paused", "completed"):
            self.assertEqual(info["receipt"]["verification"], "passed" if done == 2 else "pending")
        return info["head"]

    def prepare(self, done):
        self.verify.reset_mock()
        store = Store()
        info = portable.submit(store, JOB)
        self.assertEqual(self.verify.call_count, 0)
        if done:
            info = portable.step(store, JOB, info["head"])
        self.assertEqual(self.verify.call_count, done)
        head = self.observe(store, "paused" if done else "queued", done)
        self.assertEqual(info["head"], head)
        return store, head

    def reject(self, store, *heads):
        before = store.slots.copy()
        calls = self.verify.call_count
        for head in heads:
            for action in (portable.step, portable.cancel):
                with self.assertRaises(Error):
                    action(store, JOB, head)
        self.assertEqual(store.slots, before)
        self.assertEqual(self.verify.call_count, calls)

    def test_lost_submission_can_be_found_without_submitting_again(self):
        store = Store()
        store.fault = ("after", 0, OSError("submission reply lost"))
        with self.assertRaises(OSError):
            portable.submit(store, JOB)
        head = self.observe(store, "queued", 0)
        with self.assertRaises(Error):
            portable.submit(store, JOB)
        self.assertEqual(self.observe(store, "queued", 0), head)
        self.assertEqual(self.verify.call_count, 0)

    def test_interrupted_claim_and_result_at_each_step(self):
        for done in (0, 1):
            claim = 2 * done + 1
            waiting = "paused" if done else "queued"
            finished = "completed" if done else "paused"
            # phase, slot, observed state, number computed, number committed
            for phase, slot, state, calls, saved in (
                    ("before", claim, waiting, done, done),
                    ("after", claim, "claimed", done, done),
                    ("read", claim, "claimed", done, done),
                    ("before", claim + 1, "claimed", done + 1, done),
                    ("after", claim + 1, finished, done + 1, done + 1),
                    ("read", claim + 1, finished, done + 1, done + 1)):
                for error in (OSError("disconnected"), Error("no acknowledgement", 4)):
                    with self.subTest(slot=slot, phase=phase, failure=type(error).__name__):
                        store, old = self.prepare(done)
                        store.fault = (phase, slot, error)
                        with self.assertRaises(type(error)):
                            portable.step(store, JOB, old)
                        self.assertIsNone(store.fault)
                        self.assertEqual(self.verify.call_count, calls)
                        head = self.observe(store, state, saved)
                        if state == waiting:
                            self.assertEqual(head, old)
                            # An explicit new request is safe only if the claim never landed.
                            portable.step(store, JOB, head)
                            self.observe(store, finished, done + 1)
                            self.assertEqual(self.verify.call_count, done + 1)
                        else:
                            self.reject(store, old)
                            if state in ("claimed", "completed"):
                                self.reject(store, head)

    def test_cannot_publish_if_ownership_read_fails_after_computing(self):
        store, old = self.prepare(1)
        verify = verification.verify_case

        def lose_connection(*args):
            case = verify(*args)
            store.fault = ("read", 3, OSError("cannot confirm claim"))
            return case

        with patch.object(verification, "verify_case", lose_connection), self.assertRaises(OSError):
            portable.step(store, JOB, old)
        head = self.observe(store, "claimed", 1)
        self.reject(store, old, head)
        self.assertEqual(self.verify.call_count, 2)

    def test_cancelled_slot_is_final_even_if_reply_was_lost(self):
        for done in (0, 1):
            with self.subTest(done=done):
                store, old = self.prepare(done)
                store.fault = ("after", len(store.slots), OSError("cancel reply lost"))
                with self.assertRaises(OSError):
                    portable.cancel(store, JOB, old)
                head = self.observe(store, "cancelled", done)
                self.reject(store, old, head)
                self.assertEqual(self.verify.call_count, done)

    def test_two_writers_compete_for_the_same_slot(self):
        def run(action):
            try:
                return action(store, JOB, old)
            except Error as exc:
                self.assertEqual(exc.code, 4)
                return None

        for done in (0, 1):
            for rival in (portable.step, portable.cancel):
                with self.subTest(done=done, rival=rival.__name__):
                    store, old = self.prepare(done)
                    store.race_at = len(store.slots)
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        replies = list(pool.map(run, (portable.step, rival)))
                    self.assertEqual(replies.count(None), 1)
                    winner = replies[0] or replies[1]
                    cancelled = rival is portable.cancel and replies[1] is not None
                    state = "cancelled" if cancelled else ("completed" if done else "paused")
                    saved = done if cancelled else done + 1
                    self.assertEqual(winner["head"], self.observe(store, state, saved))
                    self.assertEqual(self.verify.call_count, saved)
                    self.assertEqual(len(store.slots), store.race_at + (1 if cancelled else 2))
                    self.reject(store, old)
