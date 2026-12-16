"""Fresh workers on private pipes. Only the test coordinator has a task directory."""
import multiprocessing
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from ecosystem import portable
from ecosystem.core import Error
from ecosystem.portable_store import Directory


def receive(pipe):
    if not pipe.poll(15):
        raise AssertionError("missing trial message")
    return pipe.recv()


def attempt(pipe, job, head, group, again):
    class Client:
        def read(self, job):
            pipe.send(("read", job))
            return receive(pipe)

        def append(self, job, index, raw, *, expected):
            pipe.send(("append", job, index, raw, expected))
            if not receive(pipe):
                raise Error("conflicting append", 4)

    run = portable._run

    def count(sample, index):
        pipe.send(("compute", index + 1))
        return run(sample, index)

    with pipe, patch.object(portable, "_run", count):
        execute = portable.recheck if again else portable.step
        try:
            result = execute(Client(), job, head, group=group)
            pipe.send(("result", result))
        except Error as exc:
            pipe.send(("error", exc.code))


@contextmanager
def worker(job, head, group, *, again=False, interrupt=False):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    with parent, child:
        process = ctx.Process(target=attempt, args=(child, job, head, group, again))
        process.start()
        child.close()
        try:
            yield parent
            if interrupt:
                if not process.is_alive():
                    raise AssertionError("expected a worker waiting for a reply")
                process.terminate()
            process.join(10)
            if process.exitcode is None or (process.exitcode == 0) == interrupt:
                raise AssertionError(f"unexpected worker exit {process.exitcode}")
        finally:
            if process.is_alive():
                process.kill()
                process.join(10)
            process.close()


class Nodes(unittest.TestCase):
    def test_claim_competition_partition_and_delayed_result(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        job = portable.plan()["task"]["id"]
        ticket = portable.submit(Directory(root), job)

        def read(pipe):
            self.assertEqual(receive(pipe), ("read", job))
            pipe.send(Directory(root).read(job))

        def pending(pipe, slot):
            message = receive(pipe)
            self.assertEqual(message[:3], ("append", job, slot))
            return message

        def commit(message):
            _, key, slot, raw, prefix = message
            Directory(root).append(key, slot, raw, expected=prefix)

        def compute(pipe, group):
            pipe.send(True)
            read(pipe)
            self.assertEqual(receive(pipe), ("compute", group))
            read(pipe)

        # Both see the same initial submission. The loser must never compute.
        head = ticket["head"]
        with worker(job, head, 1, interrupt=True) as left, worker(job, head, 1) as right:
            read(left)
            read(right)
            first, second = pending(left, 1), pending(right, 1)
            commit(first)
            with self.assertRaises(Error):
                commit(second)
            right.send(False)
            self.assertEqual(receive(right), ("error", 4))
            compute(left, 1)
            commit(pending(left, 2))
            # Drop the confirmation and close both executors.

        paused = portable.status(Directory(root), job, contains=head)
        self.assertEqual((paused["state"], paused["progress"]["completed"]), ("paused", 1))
        with worker(job, paused["head"], 2, interrupt=True) as old:
            read(old)
            commit(pending(old, 3))
            compute(old, 2)
            delayed = pending(old, 4)
            claim = portable.status(Directory(root), job)
            self.assertTrue(claim["result_unknown"])
            with self.assertRaises(Error):
                portable.step(Directory(root), job, paused["head"], group=2)

        # Only after joining the old process does this trial allow one recheck.
        unknown = portable.reconcile(Directory(root), job, claim["head"], confirm_stopped=True)
        with worker(job, unknown["head"], 2, again=True) as new:
            read(new)
            commit(pending(new, 5))
            with self.assertRaises(Error):
                commit(delayed)
            compute(new, 2)
            commit(pending(new, 6))
            new.send(True)
            read(new)
            final = portable.status(Directory(root), job, contains=paused["head"])
            self.assertEqual(receive(new), ("result", final))

        with self.assertRaises(Error):
            commit(delayed)
        self.assertEqual(portable.status(Directory(root), job, contains=head), final)
        self.assertEqual((final["state"], final["attempts"]), ("completed", 3))
        self.assertEqual(final["receipts"][0], paused["receipt"])
        self.assertEqual([r["verification"] for r in final["receipts"]], ["pending", "unknown", "passed"])
