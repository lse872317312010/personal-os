"""Historical byte contracts from the public, synthetic PWM trial. No user history."""
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ecosystem import cli, portable, portable_reply
from ecosystem.portable_store import Directory


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Compatibility(unittest.TestCase):
    def read_cli(self, *args):
        output = io.BytesIO()
        with patch.object(sys, "argv", ["pos", "--read-only", "portable", *args]), \
                patch.object(sys, "stdout", SimpleNamespace(buffer=output)):
            self.assertEqual(cli.main(), 0)
        return output.getvalue()

    def history(self, interrupted):
        # Fix identities and use the public reference values, independent of host libm.
        with tempfile.TemporaryDirectory() as tmp, patch.object(portable, "secrets") as source:
            source.token_hex.side_effect = [digit * 32 for digit in "01234"]
            plan = self.read_cli("plan")
            self.assertEqual(sha(plan), "2de97512f53df2cc18fa593dc4804b3da98ce8e0d9e8c695e5ab6475553ad300")
            job = json.loads(plan)["data"]["task"]["id"]
            store = Directory(Path(tmp))
            ticket = portable.submit(store, job)
            cases = portable._sample()["check"]["cases"]
            with patch.object(portable, "_run", return_value=cases[0]):
                first = portable.step(store, job, ticket["head"])
            if interrupted:
                with patch.object(portable, "_run", side_effect=OSError), self.assertRaises(OSError):
                    portable.step(store, job, first["head"])
                claimed = portable.status(store, job)
                first = portable.reconcile(store, job, claimed["head"], confirm_stopped=True)
            finish = portable.recheck if interrupted else portable.step
            with patch.object(portable, "_run", return_value=cases[1]):
                self.assertEqual(finish(store, job, first["head"])["state"], "completed")
            return job, store.read(job)

    def check_format(self, interrupted, records_sha, replies_sha):
        self.addCleanup(os.umask, os.umask(0o077))
        job, rows = self.history(interrupted)
        self.assertEqual(sha(b"".join(rows)), records_sha)
        replies = []
        with tempfile.TemporaryDirectory() as folder:
            for index, row in enumerate(rows):
                (Path(folder) / f"{job}.{index}.json").write_bytes(row)
                raw = self.read_cli("--store", folder, "status", job, "--contains", sha(rows[0]))
                replies.append(raw)
                evidence = portable_reply.read(io.BytesIO(raw), sha(raw), expected=sha(replies[0]),
                                               contains=sha(row))
                self.assertEqual(evidence["observed"]["head"], sha(row))
                self.assertIsNone(evidence["current_state"])
                self.assertFalse(evidence["permits_execution"])
        self.assertEqual(sha(b"".join(replies)), replies_sha)

    # Pins independently derived at d173d1b (#208) and 01364bd (#210).
    # Include each LF. Preserve these checks when introducing another format.
    def test_original_five_records(self):
        self.check_format(False, "047a71e8d42c545fe399ea53918109abd7a25b00220439de1cae354ba1548799",
                          "8c7d159700eda95d3a5054be8c80c53e5c5a791211316194e7b493b7f521d70b")

    def test_loss_and_recheck_seven_records(self):
        self.check_format(True, "69fb79c285cd730f098739536c42885b64ffa84b4d01e6fcdc33401a77fcfc9d",
                          "9635c28318dd448cd83760dd0fcd759cffc4c30a7ba6e3b3a7c474ec277dc909")
