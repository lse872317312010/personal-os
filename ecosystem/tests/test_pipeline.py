"""Exercise the fixed Pipeline CLI, including decisions that block further work."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem import archive
from ecosystem.core import Error, decode, digest, encode, require
from ecosystem.tests.test_registry import Local
from integrations import pipeline_demo as demo
from integrations import pipeline_pulse as adapter


def cli(stage, *args, code=0):
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    proc = subprocess.run([sys.executable, "-B", "-E", "-S", "-X", "utf8", "-m", "pipeline",
                           *args, "--json"], cwd=stage, capture_output=True, env=env, timeout=10)
    require(proc.returncode == code, "unexpected Pipeline exit", 4)
    return decode(proc.stdout)


def plan_cli(stage, order, name, expected):
    raw = encode(order)
    (stage / name).write_bytes(raw)
    response = cli(stage, "plan", name, code=int(expected == "renegotiate"))
    require(response["stage"] == expected and response["order_sha256"] == digest(raw),
            "Pipeline decision or baseline mismatch", 4)
    return response


@unittest.skipUnless(os.getenv("PIPELINE_ROOT"), "requires reviewed Pipeline Git objects")
class Pipeline(Local):
    def setUp(self):
        super().setUp()
        self.stage = self.home / "trial"
        self.stage.mkdir()
        self.root = Path(os.environ["PIPELINE_ROOT"])
        adapter.prepare(self.root, self.stage)

    def test_actual_demo_and_rejection_of_changed_logs(self):
        for name in ("order.json", "lead.json", "evidence.demo.json", "logs/bus.txt", "logs/replay.txt"):
            dest = self.stage / name
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(archive.blob(self.root, demo.REV, "examples/" + name, 10))

        def verify(code):
            return cli(self.stage, "verify", "order.json", "evidence.demo.json", code=code)

        incomplete = cli(self.stage, "plan", "lead.json", code=1)
        self.assertEqual(incomplete["stage"], "clarify")
        self.assertIsNone(incomplete["estimate"])
        plan = cli(self.stage, "plan", "order.json")
        result = demo.register(self.reg, plan, verify(0), "demo")
        self.assertEqual(result["asset"], "pipeline.demo@" + demo.PAIR)
        (self.stage / "logs/bus.txt").write_bytes(b"changed")
        rejected = verify(1)
        self.assertEqual(rejected["stage"], "rework")
        with self.assertRaises(Error):
            demo.register(self.reg, plan, rejected, "other")

    def test_host_log_cannot_substitute_for_a_device_measurement(self):
        order = adapter.demo_order("test", bench=True)
        order["hardware"] = "available"  # Hypothetical access, still no measurement.
        plan = plan_cli(self.stage, order, "order.json", "quote_review")
        raw = encode(dict(scope="simulation", points=2))
        (self.stage / "log.json").write_bytes(raw)
        trace = dict(method="host", value=0, unit="A", file="log.json", sha256=digest(raw))
        results = dict(TRACE=trace, DEVICE=dict(trace, value=2, unit="组"))
        evidence = dict(kind="demo", revision=adapter.oeal.REV,
                        order_sha256=plan["order_sha256"], results=results)
        (self.stage / "evidence.json").write_bytes(encode(evidence))
        result = cli(self.stage, "verify", "order.json", "evidence.json", code=1)
        self.assertEqual(result["stage"], "rework")
        self.assertEqual(result["actions"], ["DEVICE 测试方法或单位不符"])
        order["budget_cny"] += 1
        plan_cli(self.stage, order, "order.json", "quote_review")
        with self.assertRaises(Error):
            cli(self.stage, "verify", "order.json", "evidence.json", code=1)

    def test_code_pin_and_simulation_gate_before_processing(self):
        with patch.object(archive, "blob", return_value=b"invalid source"), self.assertRaises(Error):
            adapter.prepare(self.root, self.home)
        with patch.object(adapter, "native", side_effect=AssertionError("wrong scope")):
            with self.assertRaises(Error):
                adapter.compare(self.root, {"schema": "pos.reuse/1", "scope": "device"})

    def test_isolated_api_matches_independent_commands_including_log_failure(self):
        first = adapter.demo_order("x", bench=False)
        second = adapter.demo_order("x", bench=True)
        host = plan_cli(self.stage, first, "host.json", "quote_review")
        bench = plan_cli(self.stage, second, "bench.json", "renegotiate")
        raw = encode(dict(scope="simulation", max_error_a=1e-12))
        trace = dict(method="host", value=1e-12, unit="A", file="error.json", sha256=digest(raw))
        evidence = dict(kind="demo", revision=adapter.oeal.REV, order_sha256=host["order_sha256"],
                        results=dict(TRACE=trace))
        (self.stage / "evidence.json").write_bytes(encode(evidence))
        for data, code in ((raw, 0), (raw + b" ", 1)):
            (self.stage / "error.json").write_bytes(data)
            review = cli(self.stage, "verify", "host.json", "evidence.json", code=code)
            self.assertEqual(adapter.native(self.stage, first, second, evidence), [host, bench, review])
