"""Read the actual public OEAL B1 ledger. It includes a failed attempt."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem.core import Error, decode, digest, encode
from ecosystem.tests import b1_margins
from ecosystem.tests.test_registry import Local
from integrations import oeal_b1 as b1


class Deadline(unittest.TestCase):
    def test_read_summary_without_native_project_or_packages(self):
        run = [sys.executable, "-B", "-S", "ecosystem/tests/b1_rates.py"]
        result = subprocess.run([*run, "review"], capture_output=True, check=True, timeout=15)
        data = decode(result.stdout)["data"]
        self.assertEqual(data["origin"], "published_summary")
        for field in ("simulation_rerun", "raw_samples_checked", "session_reauthenticated"):
            self.assertFalse(data[field])
        cases = {row["bandwidth_per_s"]: row for row in data["cases"]}
        self.assertEqual(len(cases), 25)
        self.assertEqual(sum(row["passed"] for row in cases.values()), 15)
        self.assertEqual(cases[779]["disagreements"], ["sampled"])
        self.assertEqual(cases[780]["disagreements"], ["continuous"])
        self.assertEqual(cases[779.81]["disagreements"], ["continuous", "emf"])
        self.assertEqual([b for b, r in cases.items() if "projected" in r["disagreements"]],
                         [779.8075])
        final = cases[779.8075]
        self.assertEqual(final["batch"], "targeted")
        self.assertTrue(final["passed"])
        self.assertAlmostEqual(final["margin_ua"], .23416849, places=5)
        self.assertAlmostEqual(final["estimated_margin_ua"]["projected"], -.12532363, places=5)
        self.assertEqual(round(final["iq_at_6ms_a"], 6), 4.9)

    def test_modified_summary_or_different_goal_does_not_supply_a_result(self):
        original = decode(b1_margins.SUMMARY.read_bytes())
        goal, source = original["goal_sha256"], original["source_commit"]
        for g, s in ((goal, "0" * 40), ("0" * 64, source)):
            with self.assertRaises(Error):
                b1_margins.review(g, s)
        original["targeted"][0][1] = 4.9
        with patch.object(b1_margins, "SUMMARY") as summary:
            summary.read_bytes.return_value = encode(original)
            with self.assertRaises(Error):
                b1_margins.review(goal, source)


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires OEAL and its pinned public B1 evidence")
class CurrentLoop(Local):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["OEAL_ROOT"])
        cls.files = {}

        def read(root, revision, path, timeout):
            cls.files[path] = blob(root, revision, path, timeout)
            return cls.files[path]

        blob = b1.archive.blob
        with patch.object(b1.archive, "blob", read):
            cls.actual = b1.study(cls.root)

    def test_without_site_packages_keeps_both_cases_and_exact_revisions(self):
        home = self.home / "absent"
        result = subprocess.run(
            [sys.executable, "-B", "-S", "integrations/oeal_b1.py", "--oeal", self.root],
            capture_output=True, env={**os.environ, "POS_HOME": str(home)}, timeout=40, check=True)
        self.assertFalse(home.exists())
        data = decode(result.stdout)["data"]
        self.assertIsNone(data["registration"])
        study = data["study"]
        self.assertEqual(study, self.actual)
        self.assertNotIn(b'"samples":', result.stdout)
        self.assertNotIn(b"source_root", result.stdout)
        self.assertNotIn(b"python_executable", result.stdout)
        self.assertFalse(study["simulation_rerun"])
        self.assertFalse(study["session_reauthenticated"])
        self.assertEqual(study["source_commit"], "6709e916ba91ad9fc2a3cecf027d9e4dd398584d")
        self.assertNotEqual(study["source_commit"], study["archive_commit"])
        first, last = study["cases"]
        self.assertFalse(first["passed"])
        self.assertTrue(last["passed"])
        self.assertIsNone(first["metrics"]["settling_time_s"])
        self.assertAlmostEqual(last["metrics"]["settling_time_s"], 0.0019)
        self.assertEqual([first["points"], last["points"]], [401, 401])
        self.assertNotEqual(last["experiment_sha256"], study["goal_sha256"])
        self.assertEqual([c["proposal"]["bandwidth_per_s"] for c in study["cases"]], [50, 2000])
        for case in study["cases"]:
            path = b1.FOLDER + "/p3/ledger/" + case["run_record"] + ".json"
            record = decode(self.files[path])
            self.assertEqual(digest(encode(record["result"]["samples"])), case["samples_sha256"])

    def test_each_input_is_required_and_any_change_stops_the_read(self):
        self.assertEqual(len(self.files), 9)
        for name in self.files:
            with self.subTest(path=name):
                files = dict(self.files)
                files[name] = b"{}"
                with patch.object(b1.archive, "blob", lambda _r, _v, path, _t, files=files: files[path]):
                    with self.assertRaises(Error):
                        b1.study(self.root)
        self.assertFalse(self.reg.status()["records"])

    def test_registration_is_local_and_never_certifies_a_session(self):
        saved = b1.register(self.reg, self.actual, "b1-a")
        self.assertEqual(saved, b1.register(self.reg, self.actual, "b1-a"))
        other = b1.register(self.reg, self.actual, "b1-b")
        self.assertEqual(other["asset"], saved["asset"])
        self.assertNotEqual(other["receipt"], saved["receipt"])
        self.assertEqual(self.reg.payload(saved["asset"]), self.actual)
        self.assertEqual(self.reg.get("asset", saved["asset"])["verification"], "candidate")
        receipt = self.reg.get("receipt", saved["receipt"])
        self.assertEqual(receipt["scope"], "simulation")
        self.assertEqual(receipt["verification"], "pending")
        self.assertEqual(receipt["artifacts"], [saved["asset"]])
        self.reg.projects[b1.PROJECT]["version"] = "other"
        with self.assertRaises(Error):
            b1.register(self.reg, self.actual, "b1-c")
