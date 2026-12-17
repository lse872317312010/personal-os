"""Both public demonstrations can be checked without the original machine or a Git remote."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import oeal, portable, verification
from ecosystem.core import Error, decode, digest, encode
from ecosystem.tests.test_registry import Local
from integrations import pipeline_demo as demo
from integrations import pipeline_pulse as pulse
from integrations.github import engineering_asset as engineering

QUOTE = ["人工核对报价、范围和交期，确认后再对外沟通。"]
WARNING = ["演示记录校验已完成，未进行真机测试，不能用于客户验收。"]


def register_demo(reg, key):
    plan = dict(stage="quote_review", order_sha256=demo.ORDER, actions=QUOTE,
                estimate=dict(hours=[14, 24], cny=[2420, 4020]))
    review = dict(plan, stage="demo_review", revision="d" * 40, actions=WARNING)
    return demo.register(reg, plan, review, key)


def public_comparison():
    """The fixed Linux CLI data. Do not derive the saved measurement from the reader's libm."""
    binding = digest(encode([portable.ASSET, portable.ORIGINAL]))
    host, bench = [digest(encode(pulse.demo_order(binding, bench=b))) for b in (False, True)]
    estimate = dict(hours=[1, 2], cny=[160, 320])
    plan = dict(stage="quote_review", order_sha256=host, estimate=estimate, actions=QUOTE)
    report = dict(
        schema=pulse.METHOD, pipeline=demo.REV, original=portable.ASSET, original_receipt=portable.ORIGINAL,
        commit=None, projection_sha256=engineering.PROJECTION_SHA, conditions=pulse.SCOPE,
        simulation_rerun=False, unknowns=pulse.UNKNOWN,
        metric=dict(method="host", scope="simulation", cases=2, points=1002, max_error_a=2.029043599804936e-12),
        host_plan=plan, host_review=dict(plan, stage="demo_review", revision=oeal.REV, actions=WARNING),
        bench_plan=dict(stage="renegotiate", order_sha256=bench, estimate=estimate,
                        actions=["验收需要台架，请落实样板或远程台架，再评估交期。"]),
        bench_review=None)
    return dict(comparison=report, registration=None, rechecked="supplied_projection", matches_catalog=None)


def offline(payload, home):
    script = """
import sys
from ecosystem.core import decode, encode
from integrations.github.engineering_asset import inspect_asset
sys.stdout.buffer.write(encode(inspect_asset(decode(sys.stdin.buffer.read()))))
"""
    result = subprocess.run([sys.executable, "-B", "-S", "-c", script], input=encode(payload),
                            env={**os.environ, "POS_HOME": str(home), "PATH": str(home)},
                            capture_output=True, check=True, timeout=20)
    return decode(result.stdout)


class Demo(Local):
    def test_read_only_original_registration_without_secrets_or_overlays(self):
        first = register_demo(self.reg, "private-key-1")
        register_demo(self.reg, "private-key-2")
        (self.home / "private.json").write_bytes(b"unrelated overlay")
        index = self.home / "registry.db"
        before = index.read_bytes()
        payload = engineering.capture_demo(self.home)
        self.assertEqual(index.read_bytes(), before)
        self.assertNotIn(b"private-key", encode(payload))
        self.assertNotIn(str(self.home).encode(), encode(payload))
        self.assertEqual(payload["receipt"], self.reg.get("receipt", first["receipt"]))
        self.assertEqual(payload["asset"], self.reg.get("asset", first["asset"]))
        answer = offline(payload, self.home / "missing")
        self.assertFalse((self.home / "missing").exists())
        self.assertEqual(answer["original"], first["asset"])
        self.assertEqual(answer["original_receipt"], first["receipt"])
        self.assertEqual(answer["sharing"], "owner-private")
        self.assertEqual(answer["receipt_sha256"], digest(encode(payload["receipt"])))
        self.assertEqual(answer["result"], "quote_review → demo_review")
        self.assertEqual(answer["receipt_verification"], "pending")
        self.assertEqual(answer["verification"], "candidate")
        self.assertEqual(answer["professional_acceptance"], "unknown")
        self.assertEqual(answer["unknowns"], ["客户验收", "台架实测", "实际成本"])
        self.assertFalse(answer["origin_authenticated"])

    def test_exact_demo_receipt_singles_out_one_registration_of_the_same_asset(self):
        first = register_demo(self.reg, "A")["receipt"]
        second = register_demo(self.reg, "B")["receipt"]
        default = engineering.capture_demo(self.home)
        self.assertEqual(encode(default), encode(engineering.capture_demo(self.home, receipt_id=first)))
        selected = engineering.capture_demo(self.home, receipt_id=second)
        self.assertEqual(selected["asset"], default["asset"])
        self.assertEqual(engineering.inspect_asset(selected)["original_receipt"], second)
        self.assertNotEqual(selected["receipt_sha256"], default["receipt_sha256"])
        for missing in ("review-" + "f" * 64, "", "review-", False):
            with self.subTest(receipt=missing), self.assertRaises(Error):
                engineering.capture_demo(self.home, receipt_id=missing)
        # A detached receipt remains in records, but the original request no longer matches.
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET key='rebound' WHERE key='B'")
        with self.assertRaises(Error):
            engineering.capture_demo(self.home, receipt_id=second)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests WHERE key='rebound'")
        with self.assertRaises(Error):
            engineering.capture_demo(self.home, receipt_id=second)
        self.assertEqual(default, engineering.capture_demo(self.home))

    @unittest.skipUnless(os.name == "posix", "POSIX owner-only directory permissions")
    def test_reject_non_private_index_directory(self):
        register_demo(self.reg, "sample")
        self.home.chmod(0o750)
        self.addCleanup(self.home.chmod, 0o700)
        with self.assertRaises(Error):
            engineering.capture_demo(self.home)

    def test_missing_or_rebound_request_never_falls_back_to_a_receipt(self):
        missing = self.home / "absent"
        with self.assertRaises(Error):
            engineering.capture_demo(missing)
        self.assertFalse(missing.exists())
        register_demo(self.reg, "original")
        other = register_demo(self.reg, "other")
        with self.reg.db:
            self.reg.db.execute("UPDATE requests SET response=? WHERE key='original'", (encode(other),))
        with self.assertRaises(Error):
            engineering.capture_demo(self.home)
        with self.reg.db:
            self.reg.db.execute("DELETE FROM requests")
        with self.assertRaises(Error):
            engineering.capture_demo(self.home)

    def test_reject_unapproved_content_even_when_the_local_digest_is_updated(self):
        receipt = register_demo(self.reg, "demo")["receipt"]
        payload = engineering.capture_demo(self.home)
        for section, changes in (("asset", dict(location="customer/private.json")),
                                 ("receipt", dict(id="client")), ("receipt", dict(attempt=True)),
                                 ("receipt", dict(id="review-" + "0" * 64)),
                                 ("receipt", dict(verification="passed")), ("receipt", dict(note="private"))):
            with self.subTest(changes=changes), self.assertRaises(Error):
                engineering.inspect_asset({**payload, section: dict(payload[section], **changes)})
        raw = encode(dict(payload["receipt"], unknowns=[]))
        for sha in ("0" * 64, digest(raw)):
            with self.reg.db:
                self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE ref=?", (raw, sha, receipt))
            with self.assertRaises(Error):
                engineering.capture_demo(self.home)


class Comparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "comparison.json"
        self.raw = encode(dict(schema="pos.cli/1", ok=True, data=public_comparison())) + b"\n"
        self.file.write_bytes(self.raw)

    def test_preserve_the_demo_boundary_and_recheck_every_public_sample(self):
        data = public_comparison()
        payload = engineering.capture_comparison(self.file)
        self.assertEqual(payload, engineering.from_comparison(data))
        data["comparison"]["metric"]["points"] = 0
        self.assertEqual(payload["comparison"]["metric"]["points"], 1002)
        with patch.object(verification, "measured", wraps=verification.measured) as measured:
            answer = engineering.inspect_asset(payload)
            self.assertEqual(measured.call_count, 1002)
        fresh = self.file.parent / "missing"
        self.assertEqual(offline(payload, fresh), answer)
        self.assertFalse(fresh.exists())
        self.assertEqual(answer["original"], portable.ASSET)
        self.assertEqual(answer["original_receipt"], portable.ORIGINAL)
        self.assertEqual(answer["sharing"], "owner-private")
        self.assertEqual(answer["host_plan"]["stage"], "quote_review")
        self.assertEqual(answer["host_review"]["stage"], "demo_review")
        self.assertEqual(answer["bench_plan"]["stage"], "renegotiate")
        self.assertIsNone(answer["bench_review"])
        self.assertFalse(answer["simulation_rerun"])
        self.assertEqual(answer["verification"], "candidate")
        self.assertEqual(answer["professional_acceptance"], "unknown")
        self.assertEqual(answer["unknowns"], pulse.UNKNOWN)
        self.assertEqual([c["duty_pct"] for c in answer["cases"]], [40, 80])
        self.assertEqual([c["points"] for c in answer["cases"]], [501, 501])
        self.assertNotIn(b"traces", encode(payload))
        self.assertNotIn(str(self.file).encode(), encode(payload))

    def test_reject_incomplete_non_native_or_unbound_comparisons(self):
        data = public_comparison()
        for raw in (b"", b" " * 4097, self.raw[:-1], self.raw + b" ", self.raw.replace(b'"ok":true', b'"ok":1'),
                    self.raw.replace(b'"ok":true', b'"ok":true,"ok":true'), encode(data)):
            self.file.write_bytes(raw)
            with self.assertRaises(Error):
                engineering.capture_comparison(self.file)
        for changes in (dict(registration={}), dict(matches_catalog=False),
                        dict(rechecked="committed_projection"), dict(file="client")):
            with self.assertRaises(Error):
                engineering.from_comparison(dict(data, **changes))
        payload = engineering.from_comparison(data)
        report = data["comparison"]
        for changes in (dict(original_receipt="sim-" + "0" * 64), dict(original="pwm.pulse@" + "0" * 64),
                        dict(projection_sha256="1" * 64), dict(bench_review=report["host_review"]),
                        dict(host_review=dict(report["host_review"], actions=["已验收"])),
                        dict(bench_plan=dict(report["bench_plan"], customer="private")),
                        dict(metric=dict(report["metric"], points=1002.0)), dict(simulation_rerun=0),
                        dict(metric=dict(report["metric"], max_error_a=0)), dict(unknowns=[])):
            altered = dict(report, **changes)
            with self.subTest(changes=changes), self.assertRaises(Error):
                engineering.from_comparison(dict(data, comparison=altered))
            with self.assertRaises(Error):
                engineering.inspect_asset(dict(payload, comparison=altered))
        for bad in (None, {}, dict(payload, audience="public"), dict(payload, path="private")):
            with self.assertRaises(Error):
                engineering.inspect_asset(bad)
        with patch.object(portable, "SAMPLE", self.file), self.assertRaises(Error):
            engineering.inspect_asset(payload)
