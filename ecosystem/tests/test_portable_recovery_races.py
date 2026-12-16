"""Conflicting writers and lost acknowledgements during explicit recovery."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Event
from unittest.mock import DEFAULT, patch

from ecosystem import portable, verification
from ecosystem.core import Error, digest
from ecosystem.tests.test_portable_interruptions import JOB, Store


def reconcile(store, job, head):
    return portable.reconcile(store, job, head, confirm_stopped=True)


def advance_after(store, slot, action):
    """Commit a successor before the original writer reads back its slot."""
    append = store.append

    def publish(job, index, raw, *, expected):
        append(job, index, raw, expected=expected)
        if index == slot:
            action(store, job, digest(raw))

    return patch.object(store, "append", publish)


class RecoveryRaces(unittest.TestCase):
    def setUp(self):
        verifier = patch.object(verification, "verify_case", wraps=verification.verify_case)
        self.verify = verifier.start()
        self.addCleanup(verifier.stop)

    def interrupted(self):
        self.verify.reset_mock()
        store = Store()
        start = portable.submit(store, JOB)
        store.fault = ("after", 1, OSError("claim reply lost"))
        with self.assertRaises(OSError):
            portable.step(store, JOB, start["head"])
        return store, portable.status(store, JOB)["head"]

    def race(self, store, left, right):
        def run(action):
            try:
                return action()
            except Error as exc:
                self.assertEqual(exc.code, 4)
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(run, (left, right), timeout=10))
        self.assertEqual(replies.count(None), 1)
        winner = replies[0] or replies[1]
        self.assertEqual(portable.status(store, JOB), winner)
        return replies[1] is not None, winner

    def test_reconciled_before_claim_readback_never_computes(self):
        store = Store()
        head = portable.submit(store, JOB)["head"]
        for attempt, action in enumerate((portable.step, portable.recheck), 1):
            with self.subTest(action=action.__name__):
                with advance_after(store, len(store.slots), reconcile), self.assertRaises(Error) as caught:
                    action(store, JOB, head)
                self.assertEqual(caught.exception.code, 4)
                info = portable.status(store, JOB, contains=head)
                self.assertEqual((info["state"], info["attempts"]), ("unknown", attempt))
                self.verify.assert_not_called()
                head = info["head"]

    def test_cancel_before_result_readback_preserves_the_first_reply(self):
        store = Store()
        start = portable.submit(store, JOB)
        with advance_after(store, 2, portable.cancel):
            reply = portable.step(store, JOB, start["head"])
        self.assertEqual(reply["head"], digest(store.slots[2]))
        current = portable.status(store, JOB, contains=reply["head"])
        self.assertEqual((reply["state"], current["state"]), ("paused", "cancelled"))
        self.assertEqual(current["receipts"], reply["receipts"])
        self.verify.assert_called_once()

    def test_result_and_reconciliation_compete_for_one_slot(self):
        store, computing = Store(), Event()
        start = portable.submit(store, JOB)
        store.race_at = 2

        def signal(*args):
            computing.set()
            return DEFAULT

        def rival():
            self.assertTrue(computing.wait(5))
            return reconcile(store, JOB, portable.status(store, JOB)["head"])

        self.verify.side_effect = signal
        lost, winner = self.race(store, lambda: portable.step(store, JOB, start["head"]), rival)
        self.assertEqual(winner["state"], "unknown" if lost else "paused")
        self.assertEqual(winner["progress"]["completed"], 0 if lost else 1)
        self.assertEqual(len(winner["receipts"]), 1)
        self.assertEqual(winner["receipt"]["execution"], "unknown" if lost else "completed")
        self.assertEqual(len(store.slots), 3)
        self.assertEqual(self.verify.call_count, 1)

    def test_late_worker_cannot_publish_after_reconciliation_or_recheck(self):
        for retry in (False, True):
            with self.subTest(recheck=retry):
                store = Store()
                start = portable.submit(store, JOB)
                saved = []

                def recover(*args, store=store, saved=saved, retry=retry):
                    # Interleave recovery just before the old verifier returns.
                    self.verify.side_effect = None
                    unknown = reconcile(store, JOB, portable.status(store, JOB)["head"])
                    if retry:
                        portable.recheck(store, JOB, unknown["head"])
                    saved.extend(store.read(JOB))
                    return DEFAULT

                self.verify.reset_mock()
                self.verify.side_effect = recover
                with patch.object(store, "append", wraps=store.append) as append:
                    with self.assertRaises(Error) as caught:
                        portable.step(store, JOB, start["head"])
                    self.assertEqual(caught.exception.code, 4)
                    self.assertEqual(append.call_count, len(saved) - 1)
                self.assertEqual(store.slots, saved)
                self.assertEqual(portable.status(store, JOB)["state"], "paused" if retry else "unknown")
                self.assertEqual(self.verify.call_count, 2 if retry else 1)

    def test_only_winning_recheck_may_compute(self):
        for rival in (portable.recheck, portable.cancel):
            with self.subTest(rival=rival.__name__):
                store, claim = self.interrupted()
                head = reconcile(store, JOB, claim)["head"]
                store.race_at = 3
                rival_won, winner = self.race(store, partial(portable.recheck, store, JOB, head),
                                              partial(rival, store, JOB, head))
                cancelled = rival_won and rival is portable.cancel
                self.assertEqual(winner["state"], "cancelled" if cancelled else "paused")
                self.assertEqual(self.verify.call_count, 0 if cancelled else 1)
                self.assertEqual(winner["attempts"], 1 if cancelled else 2)
                self.assertEqual(winner["progress"]["completed"], 0 if cancelled else 1)
                self.assertEqual(len(store.slots), 4 if cancelled else 5)

    def test_lost_acknowledgements_allow_observation_but_not_replay(self):
        for phase in ("after", "read"):
            for slot, state, calls in ((2, "unknown", 0), (3, "claimed", 0), (4, "paused", 1)):
                with self.subTest(phase=phase, slot=slot):
                    store, claim = self.interrupted()
                    action = reconcile if slot == 2 else portable.recheck
                    head = claim if slot == 2 else reconcile(store, JOB, claim)["head"]
                    store.fault = (phase, slot, OSError("reply lost"))
                    with self.assertRaises(OSError):
                        action(store, JOB, head)
                    saved = store.read(JOB)
                    info = portable.status(store, JOB, contains=head)
                    self.assertEqual(info["state"], state)
                    self.assertEqual(info["attempts"], 1 if slot == 2 else 2)
                    self.assertEqual(info["progress"]["completed"], calls)
                    self.assertEqual([r["attempt"] for r in info["receipts"]], [1, 2] if calls else [1])
                    with self.assertRaises(Error):
                        action(store, JOB, head)
                    self.assertEqual(len(saved), slot + 1)
                    self.assertEqual(store.slots, saved)
                    self.assertEqual(self.verify.call_count, calls)
