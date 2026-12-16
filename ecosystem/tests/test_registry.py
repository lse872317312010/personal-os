import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem.cli import execute, read_submission
from ecosystem.core import Error, Registry, decode, encode, validator
from integrations.pipeline_demo import ORDER, register


def candidate(name="note", **changes):
    original = dict(schema="pos.asset/1", id=name, version="1", kind="hypothesis", title="温升",
                    source="lab:1", location="manual:note", sha256="1" * 64, conditions="sample",
                    dependencies=[], sharing="local-only", verification="candidate",
                    project="personal-os")
    return {**original, **changes}


class Local(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.reg = Registry(self.home)
        self.addCleanup(self.reg.db.close)

    def abandoned_claim(self):
        """Leave a live lease but no live worker. The test runner itself stays alive."""
        script = """from ecosystem import jobs
from ecosystem.core import Registry, directory, encode
import sys
sys.stdout.buffer.write(encode(jobs.claim(Registry(directory()))))
"""
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True,
                              env={**os.environ, "POS_HOME": str(self.home)}, timeout=30, check=True)
        return decode(proc.stdout)

    def cli(self, *args, code=0, home=None, stdin=None):
        result = subprocess.run([sys.executable, "pos", *args], capture_output=True, input=stdin,
                                env={**os.environ, "POS_HOME": str(home or self.home)})
        self.assertEqual(result.returncode, code, result)
        response = json.loads(result.stdout)
        self.assertEqual(response["schema"], "pos.cli/1")
        self.assertEqual(response["ok"], code == 0)
        return response.get("data", response)


class TestRegistry(Local):
    def test_brief_modes_are_exclusive_before_registry_or_input_access(self):
        pin = "a" * 64
        with patch("ecosystem.cli._open_registry", side_effect=AssertionError("index read")), \
                patch("ecosystem.cli.brief.read", side_effect=AssertionError("stdin read")):
            for args in (["--key", "task", "--expect-submit", pin],
                         ["--job", "a", "--brief", "--admission-snapshot", pin],
                         ["--from-submit", "--brief", "--recorded-cases"],
                         ["--from-brief", pin, "--from-submit"],
                         ["--from-brief", pin, "--brief"],
                         ["--from-brief", pin, "--recorded-cases"],
                         ["--from-brief", pin, "--admission-key", "key"]):
                with self.subTest(args=args), patch.object(sys, "argv", ["pos", "outcome", *args]), \
                        self.assertRaises(Error):
                    execute()

    def test_submit_reply_requires_a_single_complete_cli_envelope(self):
        ticket = dict(persisted=True, id="job-" + "a" * 64, input="pwm.pulse@" + "b" * 64)
        reply = dict(schema="pos.cli/1", ok=True, data=ticket)
        raw = encode(reply)
        self.assertEqual(read_submission(io.BytesIO(raw), None), ticket)
        for invalid in (b"", raw + b" " * 8192, raw.replace(b'"ok":true', b'"ok":true,"ok":true'),
                        encode(dict(reply, ok=1)), encode(dict(reply, data=dict(ticket, persisted=1))),
                        encode(dict(reply, extra=123)), encode(dict(reply, schema="pos.cli/2"))):
            with self.assertRaises(Error):
                read_submission(io.BytesIO(invalid), None)

    def test_missing_targets_never_turn_unknown_history_into_an_empty_index(self):
        fresh = self.home / "new"
        ref = "pwm.pulse@" + "a" * 64
        submit = ("submit", ref, "--receipt", "sim-" + "b" * 64, "--key", "check")
        commands = [(cmd, ref) for cmd in ("show", "trace", "payload", "receipt", "verify",
                                           "task", "attempts")]
        for args in [*commands, submit, ("control", "pause", "job", "--key", "hold"),
                     ("outcome", "--job", "job-" + "a" * 64), ("worker", "--expect", "job")]:
            with self.subTest(command=args[0]):
                self.cli(*args, home=fresh, code=3)
                self.assertFalse(fresh.exists())
        report = self.cli("discover", "--query", "PWM", home=fresh)
        self.assertEqual((report["index"], report["assets"]), ("missing", None))

    def test_missing_index_keeps_validation_and_list_initialization(self):
        fresh = self.home / "new"
        fresh.mkdir(mode=0o700)
        for args in (("submit", "note@1", "--receipt", "bad", "--key", "x"),
                     ("control", "pause", "job", "--key", " "),
                     ("attempts", "job", "--limit", "0")):
            self.cli(*args, home=fresh, code=2)
        self.cli("--read-only", "assets", home=fresh, code=3)
        self.assertEqual(list(fresh.iterdir()), [])
        self.assertEqual(self.cli("assets", home=fresh), [])
        self.assertEqual(self.cli("--read-only", "status", home=fresh)["records"], {})
        self.cli("--read-only", "submit", "note@1", "--key", "x", home=fresh, code=4)

    def test_existing_only_operations_do_not_repair_an_uninitialized_index(self):
        fresh = self.home / "new"
        fresh.mkdir(mode=0o700)
        index = fresh / "registry.db"
        for raw in (b"", b"not a database"):
            index.write_bytes(raw)
            for args in (("verify", "note@1"), ("submit", "note@1", "--key", "x"),
                         ("worker", "--expect", "job")):
                self.cli(*args, home=fresh, code=5)
                self.assertEqual(index.read_bytes(), raw)

    def test_existing_only_never_recreates_an_index_lost_before_sqlite_opens_it(self):
        fresh = self.home / "测试 #1"
        fresh.mkdir(mode=0o700)
        index = fresh / "registry.db"
        moved = fresh / "stopped"
        Registry(fresh).db.close()
        connect = sqlite3.connect

        def after_move(*args, **kwargs):
            index.rename(moved)
            return connect(*args, **kwargs)

        for readonly in (True, False):
            with self.subTest(readonly=readonly):
                Registry(fresh, readonly=readonly, existing_only=True).db.close()
                with patch.object(sqlite3, "connect", after_move), self.assertRaises(sqlite3.OperationalError):
                    Registry(fresh, readonly=readonly, existing_only=True)
                self.assertFalse(index.exists())
                moved.rename(index)

    def test_pure_measurement_releases_index_and_serializes_other_experiments(self):
        other = Registry(self.home, timeout=0)
        self.addCleanup(other.db.close)
        calls = []

        def run():
            self.assertFalse(self.reg.db.in_transaction)
            self.assertEqual(other.transaction("control", [], lambda: "ok"), "ok")
            with self.assertRaises(sqlite3.OperationalError):
                other.compute("experiment", [1], self.fail, self.fail)
            calls.append("run")
            return 7

        def publish(result):
            self.assertTrue(self.reg.db.in_transaction)
            return self.reg.asset(candidate(version=str(result)))

        ref = self.reg.compute("experiment", [1], run, publish)
        self.assertEqual(ref, "note@7")
        self.assertEqual(other.compute("experiment", [1], run, publish), ref)
        with self.assertRaises(Error):
            other.compute("experiment", [2], run, publish)
        self.assertEqual(calls, ["run"])

    def test_measurement_cannot_replace_an_intervening_command(self):
        other = Registry(self.home)
        self.addCleanup(other.db.close)

        def intervene():
            other.transaction("shared", ["control"], lambda: "stopped")

        with self.assertRaisesRegex(Error, "idempotency key conflict"):
            self.reg.compute("shared", ["experiment"], intervene, self.fail)
        self.assertEqual(self.reg.transaction("shared", ["control"], self.fail), "stopped")

    def test_failure_and_read_only_do_not_publish_or_hold_compute_lock(self):
        readonly = Registry(self.home, readonly=True)
        self.addCleanup(readonly.db.close)
        with self.assertRaises(Error):
            readonly.compute("key", [], self.fail, self.fail)
        self.assertFalse((self.home / "compute.lock").exists())

        def abort(result=None):
            if result:
                self.reg.asset(candidate())
            raise Error("interrupted")

        for measure in (abort, lambda: True):
            with self.assertRaisesRegex(Error, "interrupted"):
                self.reg.compute("key", [], measure, abort)
            self.assertEqual(self.reg.find("asset", "", 1, 0), [])
        self.assertEqual(self.reg.compute("key", [1], lambda: 3, str), "3")

    def test_contracts_and_catalog(self):
        for kind in ("asset", "receipt", "project", "capability", "task"):
            validator(kind)
        self.assertIn("oeal.pulse", self.reg.caps)
        self.assertFalse(self.reg.intent["unattended_research"])

    def test_duplicate_json_and_nonfinite(self):
        for raw in ['{"k":2,"k":3}', '{"k":NaN}', '[1e777]']:
            with self.assertRaises(Error):
                decode(raw)

    def test_reject_downgrade_and_claims(self):
        for changes in [dict(version="../0"), dict(sharing="public"), dict(kind="none"),
                        dict(project="missing"), dict(verification="verified"), dict(extra=True),
                        dict(location="pos:note@1"), dict(dependencies=["other@1"]),
                        dict(dependencies=["note@1"]), dict(schema="pos.asset/2")]:
            with self.assertRaises(Error):
                self.reg.asset(candidate(**changes))
        self.assertFalse(self.reg.status()["records"])

    def test_immutable_graph(self):
        self.reg.asset(candidate())
        self.reg.asset(candidate(version="2", dependencies=["note@1"]))
        self.assertEqual([d["version"] for d in self.reg.trace("note@2")], ["2", "1"])
        with self.assertRaises(Error):
            self.reg.asset(candidate(title="changed"))
        self.assertEqual(self.reg.find("asset", "温升", 1, 1)[0]["version"], "2")

    def test_atomic_rollback(self):
        def conflict():
            self.reg.asset(candidate())
            self.reg.asset(candidate(conditions="other"))
        with self.assertRaises(Error):
            self.reg.transaction("key", [], conflict)
        self.assertEqual(self.reg.find("asset", "", 10, 0), [])
        self.assertEqual(self.reg.transaction("key", [1], lambda: "ok"), "ok")

    def test_external_receipt_cannot_pass(self):
        doc = dict(schema="pos.receipt/1", id="check", capability="pulse.verify", node="local",
                   version="1", attempt=1, execution="completed", verification="passed",
                   scope="device", result="reported", failure=None, artifacts=[], unknowns=[])
        with self.assertRaises(Error):
            self.reg.receipt(doc)
        with self.assertRaises(Error):
            self.reg.receipt({**doc, "execution": "unknown", "verification": "pending"})
        self.reg.receipt({**doc, "verification": "pending"})

    def test_cli_idempotency_reopen_and_read_only(self):
        path = self.home / "input"
        path.write_bytes(encode(candidate()))
        argv = ("register", "asset", str(path), "--key", "my-key")
        self.assertEqual(self.cli(*argv), self.cli(*argv))
        path.write_bytes(encode(candidate("changed")))
        self.cli(*argv, code=4)
        self.cli("--read-only", *argv, code=4)
        self.assertEqual(len(self.cli("--read-only", "assets")), 1)
        self.cli("assets", "--limit", "0", code=2)
        self.cli("show", "unknown", code=3)

    def test_private_overlay_cannot_override(self):
        (self.home / "private.json").write_bytes(encode([self.reg.projects["personal-os"]]))
        with self.assertRaises(Error):
            Registry(self.home)

    def test_pipeline_only_demo(self):
        plan = dict(stage="quote_review", order_sha256=ORDER, estimate=dict(hours=[14, 24],
                    cny=[2420, 4020]), actions=["人工核对报价、范围和交期，确认后再对外沟通。"])
        review = dict(plan, stage="demo_review", revision="d"*40,
                      actions=["演示记录校验已完成，未进行真机测试，不能用于客户验收。"])
        info = register(self.reg, plan, review, "sample")
        self.assertEqual(self.reg.get("receipt", info["receipt"])["verification"], "pending")
        for change in (dict(stage="delivery_review"), dict(actions=[]), dict(actions=["已验收"]),
                       dict(approval=True), dict(estimate=dict(hours=[14.0, 24], cny=[2420, 4020]))):
            with self.subTest(change=change), self.assertRaises(Error):
                register(self.reg, plan, dict(review, **change), "real")
        with self.assertRaises(Error):
            register(self.reg, dict(plan, actions=[]), review, "altered")
        self.assertEqual(self.reg.status()["records"]["receipt"], 1)
