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
from unittest.mock import patch

from ecosystem import archive
from ecosystem.core import Error, decode, encode
from ecosystem.tests.test_registry import Local
from integrations.quantos_costs import (CONDITIONS, CSV, PROJECT, REV, _drawdown, explain, recheck_file,
                                        reconcile, register, review)


@unittest.skipUnless(os.getenv("QUANTOS_ROOT"), "requires reviewed QuantOs and Backtrader")
class Costs(Local):
    @classmethod
    def setUpClass(cls):
        root = Path(os.environ["QUANTOS_ROOT"]).resolve()
        cls.raw = archive.blob(root, REV, CSV, 10)
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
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

            def native(name, code, *options):
                dest = Path(tmp) / (name + ".json")
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "quantos.backtest.cli", "--input", source,
                     "--output", dest, "--compare-costs", *options],
                    cwd=tmp, env=env, capture_output=True, timeout=35)
                if proc.returncode != code or not dest.is_file():
                    raise RuntimeError(f"unexpected QuantOs result {name} {proc.returncode} {proc.stderr[:500]}")
                return decode(dest.read_bytes())

            cls.results = {
                "complete": native("complete", 0, "--fee-bps", "5"),
                "partial": native("partial", 1, "--fee-bps", "600"),
                "failed": native("failed", 1, "--cash", "1"),
            }
            cls.explicit_cash = native("explicit", 0, "--fee-bps", "5", "--cash", "10000")

    def test_equal_amounts_do_not_identify_the_same_native_report(self):
        # The pinned CLI retains the integer default but parses supplied cash as a float.
        default = self.results["complete"]
        explicit = self.explicit_cash
        self.assertEqual(default, explicit)
        self.assertIs(type(default["settings"]["cash"]), int)
        self.assertIs(type(explicit["settings"]["cash"]), float)
        first = register(self.reg, self.raw, default, "original")
        before = self.reg.db.total_changes
        with self.assertRaisesRegex(Error, "version mismatch"):
            review(self.reg, first["asset"], self.raw, explicit)
        with self.assertRaisesRegex(Error, "version mismatch"):
            recheck_file(first["asset"], self.raw, explicit)
        with self.assertRaisesRegex(Error, "key conflict"):
            register(self.reg, self.raw, explicit, "original")
        self.assertEqual(self.reg.db.total_changes, before)

        second = register(self.reg, self.raw, explicit, "separate")
        self.assertNotEqual(first["asset"], second["asset"])
        self.assertEqual(first["check"], second["check"])
        for result, report in ((first, default), (second, explicit)):
            self.assertEqual(review(self.reg, result["asset"], self.raw, report), result["check"])
            receipt = self.reg.get("receipt", result["receipt"])
            self.assertEqual(receipt["artifacts"], [result["asset"]])
            self.assertEqual(receipt["verification"], "pending")

    def test_file_matches_two_recorded_formats_without_claiming_history(self):
        for state, report in self.results.items():
            modern = register(self.reg, self.raw, report, state)["asset"]
            with self.reg.db:
                old = self.reg._projection("quantos.costs", PROJECT, "experiment", "earlier",
                                           REV + ":" + CSV, CONDITIONS, [], report)
            self.assertNotEqual(modern, old)
            for ref, schema in ((modern, "pos.costs/1"), (old, "quantos.costs.v1")):
                with self.subTest(state=state, schema=schema):
                    result = recheck_file(ref, self.raw, report)
                    self.assertEqual(result["matched_ref"], ref)
                    self.assertEqual(result["matched_schema"], schema)
                    self.assertEqual(result["scope"], "demo")
                    self.assertEqual(result["check"], review(self.reg, ref, self.raw, report))
                    for field in ("index_checked", "receipt_verified", "submission_verified",
                                  "original_bytes_verified", "engine_authenticated", "file_origin_authenticated"):
                        self.assertIs(result[field], False)
                    if state == "complete":
                        self.assertEqual(result["explanation"], explain(self.reg, ref, self.raw, report))
                        detail = recheck_file(ref, self.raw, report, drawdowns=True)
                        self.assertEqual(detail["explanation"],
                                         explain(self.reg, ref, self.raw, report, drawdowns=True))
                    else:
                        self.assertIsNone(result["explanation"])
                        self.assertEqual(recheck_file(ref, self.raw, report, drawdowns=True), result)
                    for other, different in self.results.items():
                        if other != state:
                            with self.assertRaisesRegex(Error, "version mismatch"):
                                recheck_file(ref, self.raw, different)
        bad = copy.deepcopy(self.results["complete"])
        bad["cases"][0]["report"]["strategy"]["equity"][50] += 1
        with self.reg.db:
            ref = self.reg._projection("quantos.costs", PROJECT, "experiment", "wrong ledger",
                                       REV + ":" + CSV, CONDITIONS, [], bad)
        with self.assertRaisesRegex(Error, "inconsistent accounting"):
            recheck_file(ref, self.raw, bad)

    def test_recheck_file_needs_no_index_engine_or_packages(self):
        report = self.results["complete"]
        ref = register(self.reg, self.raw, report, "original")["asset"]
        missing = self.home / "absent"
        path = self.home / "costs.json"
        path.write_bytes(encode(report) + b"\n\n")
        data = path.read_bytes()
        env = dict(os.environ, POS_HOME=str(missing))
        command = [sys.executable, "-B", "-S", "integrations/quantos_costs.py", "--quantos",
                   os.environ["QUANTOS_ROOT"], "recheck-file", ref, path]
        run = subprocess.run(command, env=env, capture_output=True, timeout=30, check=True)
        self.assertEqual(decode(run.stdout)["data"], recheck_file(ref, self.raw, report))
        run = subprocess.run([*command, "--drawdowns"], env=env, capture_output=True,
                             timeout=30, check=True)
        self.assertEqual(decode(run.stdout)["data"], recheck_file(ref, self.raw, report, drawdowns=True))
        self.assertEqual(path.read_bytes(), data)
        self.assertFalse(missing.exists())
        path.write_bytes(b" " * 128001)
        bad = subprocess.run(command, env=env, capture_output=True, timeout=30)
        self.assertEqual(bad.returncode, 4)
        self.assertEqual(decode(bad.stdout)["error"], "invalid report size")
        self.assertFalse(missing.exists())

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
                    with self.assertRaisesRegex(Error, "requires three complete scenarios"):
                        explain(self.reg, info["asset"], self.raw, doc)
                    failures = [c for c in check["cases"] if c["status"] == "failed"]
                    self.assertEqual(len(failures), 1 if name == "partial" else 3)
                    self.assertTrue(all(c["failure"] and "strategy" not in c for c in failures))

    def test_explain_checked_gap_without_replay_or_writes(self):
        doc = self.results["complete"]
        ref = register(self.reg, self.raw, doc, "explain")["asset"]
        before = self.reg.db.total_changes
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")):
            result = explain(self.reg, ref, self.raw, doc)
        self.assertEqual(self.reg.db.total_changes, before)
        self.assertEqual((result["scope"], result["asset"], result["gap_definition"]),
                         ("demo", ref, "benchmark_minus_strategy"))
        self.assertEqual(result["zero_cost_gap"], 156)
        self.assertFalse(result["engine_authenticated"])
        self.assertEqual(result["report_sha256"], self.reg.payload(ref)["report_sha256"])
        intervals = result["flat_intervals"]
        self.assertEqual([i["gap"] for i in intervals], [107, -149, -47, 18.5, 116.5, 110])
        self.assertEqual(sum(i["gap"] for i in intervals), result["zero_cost_gap"])
        self.assertEqual((intervals[0]["start"][:10], intervals[0]["end"][:10]),
                         ("2025-04-02", "2025-04-16"))
        zero, configured, double = result["cases"]
        self.assertEqual([c["gap"] for c in result["cases"]], [156, 192.3741156, 228.7482624])
        self.assertEqual([c["extra_cost"] for c in result["cases"]], [0, 36.3741156, 72.7482624])
        self.assertEqual((configured["extra_fees"], configured["extra_slippage"]),
                         (25.9815156, 10.3926))
        self.assertEqual(zero["cost_share_pct"], 0)
        self.assertAlmostEqual(configured["cost_share_pct"], 18.9080092644)
        self.assertAlmostEqual(double["cost_share_pct"], 31.8027606578)
        altered = copy.deepcopy(doc)
        altered["settings"]["fee_bps"] = int(altered["settings"]["fee_bps"])
        with self.assertRaisesRegex(Error, "version mismatch"):
            explain(self.reg, ref, self.raw, altered)
        altered["cases"][1]["report"]["strategy"]["orders"][0]["fee"] += 0.01
        with self.assertRaisesRegex(Error, "inconsistent accounting"):
            explain(self.reg, ref, self.raw, altered)

    def test_drawdowns_preserve_dates_unrecovered_window_and_existing_explanation(self):
        doc = self.results["complete"]
        ref = register(self.reg, self.raw, doc, "peak")["asset"]
        before = self.reg.db.total_changes
        regular = explain(self.reg, ref, self.raw, doc)
        detail = explain(self.reg, ref, self.raw, doc, drawdowns=True)
        self.assertEqual(before, self.reg.db.total_changes)
        times = doc["cases"][0]["report"]["timestamps"]
        for row, expected_cost in zip(detail["cases"], [0, 21.9912245, 43.982498], strict=True):
            windows = row.pop("drawdowns")
            for side, n, peak, low, reset, cost in (
                ("strategy", 56, 85, 112, None, expected_cost),
                ("benchmark", 119, 52, 61, times[81], 0),
            ):
                window = windows[side]
                self.assertEqual((window["held_closes"], window["closes"]), (n, 120))
                self.assertEqual((window["peak_at"], window["trough_at"], window["recovered_at"]),
                                 (times[peak], times[low], reset))
                self.assertEqual(window["window_cost"], cost)
                loss = window["peak_equity"] - window["trough_equity"]
                self.assertAlmostEqual(loss, (517 if side == "strategy" else 565.5) + cost, places=8)
                self.assertAlmostEqual(window["max_drawdown_pct"], 100 * loss / window["peak_equity"])
        self.assertEqual(detail, regular)
        changed = copy.deepcopy(doc)
        changed["cases"][1]["report"]["strategy"]["equity"][112] += 1
        with self.assertRaisesRegex(Error, "inconsistent accounting"):
            recheck_file(ref, self.raw, changed, drawdowns=True)

    def test_drawdown_ties_and_exact_recovery(self):
        book = dict(equity=[10, 10, 8, 8, 10], orders=[])
        window = _drawdown(book, ["a", "b", "c", "d", "e"], [], 20)
        self.assertEqual((window["peak_at"], window["trough_at"], window["recovered_at"]),
                         ("a", "c", "e"))

    def test_read_only_review_of_early_native_reports(self):
        def early(key, report):
            return self.reg.transaction(key, [key], lambda: self.reg._projection(
                "quantos.costs", PROJECT, "experiment", "demo", REV + ":" + CSV, CONDITIONS, [], report))

        for status, report in self.results.items():
            with self.subTest(status=status):
                ref = early(status, report)
                before = self.reg.db.total_changes
                check = review(self.reg, ref, self.raw, report)
                self.assertEqual(check, reconcile(self.raw, report))
                self.assertEqual(check["status"], status)
                self.assertNotIn(b'"equity"', encode(check))
                if status == "complete":
                    self.assertEqual(explain(self.reg, ref, self.raw, report)["zero_cost_gap"], 156)
                else:
                    with self.assertRaisesRegex(Error, "requires three complete scenarios"):
                        explain(self.reg, ref, self.raw, report)
                for other, alt in self.results.items():
                    if other != status:
                        with self.assertRaisesRegex(Error, "version mismatch"):
                            review(self.reg, ref, self.raw, alt)
                self.assertEqual(self.reg.db.total_changes, before)

        original = self.results["complete"]
        ref = early("complete", original)
        changed = copy.deepcopy(original)
        changed["settings"]["fee_bps"] = int(changed["settings"]["fee_bps"])
        self.assertEqual(reconcile(self.raw, changed), reconcile(self.raw, original))
        with self.assertRaisesRegex(Error, "version mismatch"):
            review(self.reg, ref, self.raw, changed)

        # Even byte-identical ledgers must pass independent reconciliation.
        invalid = copy.deepcopy(original)
        invalid["cases"][0]["report"]["strategy"]["equity"][10] = 0
        ref = early("invalid", invalid)
        with self.assertRaisesRegex(Error, "inconsistent accounting"):
            review(self.reg, ref, self.raw, invalid)
        self.assertNotIn("receipt", self.reg.status()["records"])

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
