"""One local Linux index can be visible to processes with different PID views."""
import errno
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from ecosystem import resources, worker_lifetime as life
from ecosystem.core import Error


@unittest.skipUnless(life.LINUX, "Linux PID namespaces")
class Lifetime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / "worker.lock"

    @contextmanager
    def holder(self):
        # Emulate the standalone CLI here. Only a separate process can see
        # whether we inadvertently released the kernel lock.
        with patch.object(life, "_command_pid", None), patch.object(life, "_held", None):
            life.enter_cli()
            try:
                yield life.record(self.home)
            finally:
                if life._held:
                    os.close(life._held[1])

    def other_process(self, marker):
        code = """from ecosystem import worker_lifetime
from pathlib import Path
import json, sys
print(json.dumps(worker_lifetime.occupied(Path(sys.argv[1]), json.load(sys.stdin))))
"""
        raw = subprocess.check_output([sys.executable, "-B", "-c", code, str(self.home)],
                                      input=json.dumps(marker).encode(), timeout=15)
        return json.loads(raw)

    def test_observing_another_attempt_does_not_unlock_our_own(self):
        with patch.object(life.secrets, "randbits", return_value=2**31 - 1), self.holder() as info:
            marker = info["worker_lock"]
            self.assertEqual(self.path.stat().st_size, 0)
            self.assertFalse(os.get_inheritable(life._held[1]))
            self.assertIs(life.occupied(self.home, info), True)
            self.assertIs(life.occupied(self.home, dict(worker_lock=dict(marker, offset=0))), False)
            with self.assertRaises(Error):
                life.record(self.home)
            self.assertIs(self.other_process(info), True)
        before = self.path.stat()
        self.assertIs(self.other_process(info), False)
        self.assertEqual(self.path.stat().st_mtime_ns, before.st_mtime_ns)

    def test_embedded_calls_and_unobservable_proc_do_not_guess(self):
        self.assertNotIn("worker_lock", life.record(self.home))
        with patch.object(os, "readlink", return_value="different"):
            self.assertIsNone(life.scope())
        with patch.object(os, "readlink", side_effect=PermissionError):
            self.assertIsNone(life.scope())
        self.assertFalse(self.path.exists())

    @unittest.skipIf(resources.psutil is None, "requires process observation")
    def test_never_look_up_a_hidden_pid_or_treat_missing_evidence_as_exit(self):
        legacy = dict(pid=os.getpid(), process_birth=resources.process_birth())
        with self.holder() as info:
            start = dict(legacy, **info)
            with patch.object(resources.psutil, "Process") as proc:
                for view in (None, [-1, -1]):
                    with patch.object(life, "scope", return_value=view):
                        self.assertIsNone(resources.process_sample(legacy, home=self.home)["present"])
                        self.assertEqual(resources.process_sample(start, home=self.home),
                                         dict(present=True, rss_bytes=None))
                proc.assert_not_called()
            # A missing PID, lost access, or a missing library
            # cannot override positive evidence that the worker is still here.
            for failure in (resources.psutil.NoSuchProcess(1), resources.psutil.AccessDenied()):
                with patch.object(resources.psutil, "Process", side_effect=failure):
                    self.assertIs(resources.process_sample(start, home=self.home)["present"], True)
            with patch.object(resources, "psutil", None):
                self.assertIs(resources.process_sample(start, home=self.home)["present"], True)
            self.assertIs(resources.process_sample(dict(start, process_birth=None),
                                                   home=self.home)["present"], True)
        with patch.object(life, "scope", return_value=[-1, -1]), \
                patch.object(resources.psutil, "Process") as proc:
            self.assertIs(resources.process_sample(start, home=self.home)["present"], False)
            self.path.rename(self.home / "old")
            self.assertIsNone(resources.process_sample(start, home=self.home)["present"])
            self.assertFalse(self.path.exists())
            self.path.touch(mode=0o600)
            self.assertIsNone(resources.process_sample(start, home=self.home)["present"])
            proc.assert_not_called()

    def test_bad_offsets_io_errors_and_replaced_files_are_unknown(self):
        with self.holder() as info:
            other = self.home / "old"
            self.path.rename(other)
            self.path.touch(mode=0o600)
            new = dict(file=life._identity(self.path.stat()), offset=0)
            with patch.object(os, "open", side_effect=AssertionError):
                self.assertIsNone(life.occupied(self.home, dict(worker_lock=new)))
            self.assertIsNone(self.other_process(info))
        with self.holder() as info:
            marker = info["worker_lock"]
        for offset in (True, -1, 2**31, None, 0.5):
            self.assertIsNone(life.occupied(self.home, dict(worker_lock=dict(marker, offset=offset))))
        with patch.object(os, "lockf", side_effect=OSError(errno.EIO, "unavailable")):
            self.assertIsNone(life.occupied(self.home, info))
        self.path.chmod(0o644)
        self.assertIsNone(life.occupied(self.home, info))
        self.reject_alias()
        self.path.unlink()
        self.path.symlink_to(other)
        self.reject_alias()
        self.path.unlink()
        os.link(other, self.path)
        self.reject_alias()
        self.assertEqual(other.stat().st_size, 0)

    def reject_alias(self):
        with self.assertRaises(Error), self.holder():
            self.fail("unsafe lock accepted")
