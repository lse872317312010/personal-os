"""Integration with QuantOs' own offline CLI. Only its pinned demonstration CSV."""
import copy
import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from ecosystem import archive
from ecosystem.core import Error, decode, encode
from ecosystem.tests.test_registry import Local
from integrations.quantos_costs import CSV, REV, reconcile, register, review


@unittest.skipUnless(os.getenv("QUANTOS_ROOT"), "requires reviewed QuantOs and Backtrader")
class Costs(Local):
    @classmethod
    def setUpClass(cls):
        root = Path(os.environ["QUANTOS_ROOT"]).resolve()
        cls.raw = archive.blob(root, REV, CSV, 10)
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
        cls.results = {}
        with tempfile.TemporaryDirectory() as tmp:
            # Ignore dirty and untracked files in a developer's working tree.
            # A pathspec on a commit can make Git prefetch even unrelated blobs.
            # Start at the actual subtree so a sparse checkout stays offline.
            code = archive.git(root, 20, "archive", "--format=zip", "--prefix=src/quantos/",
                               REV + ":src/quantos")
            with zipfile.ZipFile(io.BytesIO(code)) as pinned:
                for name in pinned.namelist():
                    if name.startswith("src/quantos/") and name.endswith(".py"):
                        pinned.extract(name, tmp)
            env.update(PYTHONPATH=str(Path(tmp) / "src"), PYTHONUTF8="1")
            source = Path(tmp) / "demo.csv"
            source.write_bytes(cls.raw)
            for name, flag, value, code in (("complete", "--fee-bps", "5", 0),
                                            ("partial", "--fee-bps", "600", 1),
                                            ("failed", "--cash", "1", 1)):
                dest = Path(tmp) / (name + ".json")
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "quantos.backtest.cli", "--input", source,
                     "--output", dest, "--compare-costs", flag, value],
                    cwd=tmp, env=env, capture_output=True, timeout=35)
                if proc.returncode != code or not dest.is_file():
                    raise RuntimeError(f"unexpected QuantOs result {name} {proc.returncode} {proc.stderr[:500]}")
                cls.results[name] = decode(dest.read_bytes())

    def test_all_outcomes_are_preserved(self):
        for name, doc in self.results.items():
            with self.subTest(status=name):
                info = register(self.reg, self.raw, doc, name)
                self.assertEqual(info, register(self.reg, self.raw, doc, name))
                check = info["check"]
                self.assertEqual(check["status"], name)
                self.assertEqual(check["rows"], 120)
                self.assertEqual(check, review(self.reg, info["asset"], self.raw, doc))
                self.assertNotIn(b'"equity"', encode(self.reg.payload(info["asset"])))
                rec = self.reg.get("receipt", info["receipt"])
                self.assertEqual(rec["scope"], "demo")
                if name == "complete":
                    self.assertEqual((rec["execution"], rec["verification"]), ("completed", "pending"))
                    config = check["cases"][1]
                    self.assertAlmostEqual(config["strategy"]["final_value"], 10375.56692605)
                    self.assertEqual(config["strategy"]["fills"], 11)
                    self.assertEqual(config["benchmark"]["fills"], 1)
                else:
                    self.assertEqual((rec["execution"], rec["verification"]), ("failed", "unknown"))
                    failures = [c for c in check["cases"] if c["status"] == "failed"]
                    self.assertEqual(len(failures), 1 if name == "partial" else 3)
                    self.assertTrue(all(c["failure"] and "strategy" not in c for c in failures))

    def test_pinned_input_and_review_do_not_allow_cross_substitution(self):
        doc = self.results["complete"]
        info = register(self.reg, self.raw, doc, "a")
        with self.assertRaises(Error):
            review(self.reg, info["asset"], self.raw, self.results["partial"])
        with self.assertRaises(Error):
            register(self.reg, self.raw + b"\n", doc, "changed")
        with self.assertRaises(Error):
            register(self.reg, self.raw, self.results["partial"], "a")
        self.assertEqual(self.reg.status()["records"]["receipt"], 1)

    def test_reject_tampering_in_every_layer(self):
        report = ("cases", 1, "report")
        item = report + ("strategy", "orders", 0)
        for path, value in (
            (("engine_version",), "later"), (("account",), "other"), (("status",), "failed"),
            (("availability",), "checked"), (("settings", "cash"), True),
            (("cases", 2, "multiplier"), 3), (("cases", 0, "fee_bps"), False),
            (report + ("settings", "fast"), 6), (report + ("timestamps", 3), "changed"),
            (report + ("input_sha256",), "0" * 64), (report + ("strategy", "pending"), {}),
            (item + ("signal",), 15), (item + ("fill",), 14), (item + ("price",), 100),
            (item + ("fee",), 0), (item + ("cash",), 0), (item + ("units",), -50),
            (report + ("benchmark", "equity", 33), 0),
            (report + ("strategy", "max_drawdown_pct"), 0),
            (report + ("benchmark", "position"), 0),
        ):
            with self.subTest(field=path), self.assertRaises(Error):
                doc = copy.deepcopy(self.results["complete"])
                field = doc
                for key in path[:-1]:
                    field = field[key]
                field[path[-1]] = value
                reconcile(self.raw, doc)
        bad = copy.deepcopy(self.results["partial"])
        bad["cases"][-1]["error"] = "unexpected text"
        with self.assertRaises(Error):
            reconcile(self.raw, bad)
        self.assertFalse(self.reg.status()["records"])
