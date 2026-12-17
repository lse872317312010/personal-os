"""The owner's portable QuantOs evidence must stand on its own, including failures."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from ecosystem.core import Error, Registry, decode, digest, encode
from integrations import quantos_call as calls
from integrations import quantos_costs as costs
from integrations.github.quant_asset import capture, inspect_asset


@unittest.skipUnless(os.getenv("QUANTOS_ROOT"), "requires reviewed QuantOs and Backtrader for fixtures")
class QuantAsset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.root = Path(os.environ["QUANTOS_ROOT"]).resolve()
        cls.index = cls.folder / "index"
        cls.index.mkdir(mode=0o700)
        cls.runs = {}
        reg = Registry(cls.index)
        with closing(reg.db):
            for name, profile in (("first", "standard"), ("other", "standard"),
                                  ("limit", "fee-limit"), ("cash", "insufficient-cash")):
                path = cls.folder / ("private-" + name + ".json")
                run = calls.run(reg, "private-key-" + name, cls.root, profile, path)
                cls.runs[name] = (path, run)

    def setUp(self):
        # Each test gets its own copy of the original index. Never alter a shared receipt.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.db = self.home / "registry.db"
        shutil.copyfile(self.index / self.db.name, self.db)
        self.report, self.run_info = self.runs["first"]

    def capture(self, name="first"):
        path, info = self.runs[name]
        with patch.object(calls, "launch", side_effect=AssertionError("unexpected replay")):
            return capture(self.home, self.root, path, info["receipt"])

    def test_exact_evidence_and_independent_read_without_site_git_or_index(self):
        original, before = self.report.read_bytes(), self.db.read_bytes()
        payload = self.capture()
        raw = encode(payload)
        self.assertEqual(raw, encode(self.capture()))
        summary = inspect_asset(payload)
        self.assertEqual(encode(payload), raw)
        self.assertEqual(summary["ref"], self.run_info["asset"])
        for name in ("receipt", "execution", "native_exit", "verification", "failure",
                     "report_sha256", "check"):
            self.assertEqual(summary[name], self.run_info[name])
        self.assertEqual((summary["asset_verification"], summary["verification"]), ("candidate", "pending"))
        receipt = self._original("receipt", summary["receipt"])
        self.assertEqual(summary["receipt_sha256"], digest(encode(receipt)))
        self.assertTrue(summary["receipt_digest_matched"])
        for field in ("index_checked", "submission_verified", "receipt_verified", "original_bytes_verified",
                      "file_origin_authenticated", "engine_authenticated"):
            self.assertIs(summary[field], False)
        detail = summary["explanation"]
        self.assertEqual([c["gap"] for c in detail["cases"]], [156, 192.3741156, 228.7482624])
        self.assertEqual([i["gap"] for i in detail["flat_intervals"]], [107, -149, -47, 18.5, 116.5, 110])
        self.assertIsNone(detail["cases"][1]["drawdowns"]["strategy"]["recovered_at"])
        self.assertNotIn(b'"timestamps"', raw)
        self.assertNotIn(b'"equity"', encode(summary))
        for private in ("private-key-", self.report.name, str(self.home), str(self.root),
                        "target_sha256", self.run_info["call"]["target_sha256"]):
            self.assertNotIn(private.encode(), raw + encode(summary))

        with tempfile.TemporaryDirectory() as empty:
            script = """
import subprocess, sys
sys.path.insert(0, sys.argv[1])
sys.modules["sqlite3"] = None
def denied(*args, **kwargs):
    raise AssertionError("offline inspection started a program")
subprocess.Popen = denied
from ecosystem.core import decode, encode
from integrations.github.quant_asset import inspect_asset
sys.stdout.buffer.write(encode(inspect_asset(decode(sys.stdin.buffer.read()))))
"""
            command = [sys.executable, "-B", "-S", "-c", script, Path(__file__).resolve().parents[2]]
            proc = subprocess.run(command, cwd=empty, capture_output=True, timeout=20, input=raw, check=True,
                                  env={**os.environ, "POS_HOME": str(Path(empty) / "missing"),
                                       "QUANTOS_ROOT": "", "PYTHONPATH": ""})
            self.assertEqual(proc.stdout, encode(summary))
            self.assertFalse(list(Path(empty).iterdir()))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.report.read_bytes(), original)

    def _original(self, kind, ref):
        reg = Registry(self.index, readonly=True)
        with closing(reg.db):
            return reg.get(kind, ref)

    def test_partial_and_failed_calls_preserve_the_actual_rejections(self):
        for name, status, count in (("limit", "partial", 1), ("cash", "failed", 3)):
            with self.subTest(name=name):
                info = self.runs[name][1]
                review = inspect_asset(self.capture(name))
                self.assertEqual(review["check"], info["check"])
                self.assertEqual(review["check"]["status"], status)
                self.assertEqual(review["failure"], info["failure"])
                self.assertEqual((review["execution"], review["native_exit"], review["verification"]),
                                 ("failed", 1, "unknown"))
                self.assertEqual(review["asset_verification"], "candidate")
                self.assertIsNone(review["explanation"])
                failed = [c for c in review["check"]["cases"] if c["status"] == "failed"]
                self.assertEqual(len(failed), count)
                self.assertTrue(all(c["failure"] and "strategy" not in c for c in failed))

    def test_same_report_does_not_make_two_invocations_interchangeable(self):
        one, two = self.capture(), self.capture("other")
        self.assertEqual(one["ref"], two["ref"])
        self.assertNotEqual(one["receipt"], two["receipt"])
        self.assertNotEqual(digest(encode(one)), digest(encode(two)))
        with self.assertRaises(Error):
            inspect_asset(dict(one, receipt=two["receipt"]))
        with self.assertRaises(Error):
            capture(self.home, self.root, self.report, two["receipt"])

    def test_rejects_nested_extensions_wrong_versions_ledger_changes_and_overrides(self):
        raw = encode(self.capture())
        book = ("report", "cases", 1, "report")
        for path, value in (
            (("audience",), "public"), (("account",), "private"), (("verification",), "passed"),
            (("version",), "0" * 40), (("source_sha256",), "0" * 64), (("input_sha256",), "0" * 64),
            (("profile",), "fee-limit"), (("receipt_sha256",), "0" * 64), (("receipt",), None),
            (("ref",), "quantos.costs@" + "0" * 64), (("csv",), "secret"), (("report",), []),
            (("report", "settings", "cash"), 10000.0), (("report", "account"), "secret"),
            (book + ("timestamps",), []), (book + ("engine",), costs.META["engine"]),
            (book + ("strategy", "orders", 0, "customer"), "secret"),
            (book + ("benchmark", "equity", 5), 0),
        ):
            changed = doc = decode(raw)
            for key in path[:-1]:
                changed = changed[key]
            changed[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(Error):
                inspect_asset(doc)

    def test_never_adopts_a_changed_report_or_a_pre_publication_check_alone(self):
        with patch.object(costs, "report_bytes", return_value=self.report.read_bytes() + b" "), \
                self.assertRaisesRegex(Error, "changed during capture"):
            self.capture()
        reg = Registry(self.home)
        with closing(reg.db), reg.db:
            reg.db.execute("DELETE FROM records WHERE ref=? AND kind IN (?,?)",
                           (self.run_info["receipt"], calls.CAP, "receipt"))
        before = self.db.read_bytes()
        with self.assertRaisesRegex(Error, "committed"):
            self.capture()
        self.assertEqual(self.db.read_bytes(), before)

    def test_even_rehashed_local_extensions_and_promotions_are_refused(self):
        rid, ref = self.run_info["receipt"], self.run_info["asset"]
        receipt = dict(self._original("receipt", rid), unknowns=["private"])
        end = self._original(calls.CAP, rid)
        asset = self._original("asset", ref)
        for kind, key, item in (("asset", ref, dict(asset, title="private")),
                                ("asset", ref, dict(asset, verification="verified")),
                                (calls.CAP, rid, dict(end, note="private")),
                                ("receipt", rid, receipt)):
            shutil.copyfile(self.index / self.db.name, self.db)
            replacements = [(kind, key, item)]
            if kind == "receipt":
                replacements.append((calls.CAP, rid, dict(end, receipt_sha256=digest(encode(item)))))
            reg = Registry(self.home)
            with closing(reg.db), reg.db:
                for name, ident, record in replacements:
                    reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind=? AND ref=?",
                                   (encode(record), digest(encode(record)), name, ident))
            with self.subTest(kind=kind), self.assertRaises(Error):
                self.capture()
