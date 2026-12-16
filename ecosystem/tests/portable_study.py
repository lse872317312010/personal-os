"""A fixed Linux numerical sample, rechecked in a separate Python installation."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ecosystem.core import digest, encode
from ecosystem.study import pulse_receipt
from ecosystem.tests.test_handoff import git


class PortableStudy(unittest.TestCase):
    def test_public_trial_starts_when_cpython_omits_the_sqlite_extension(self):
        # Keep the CLI process independent of the test runner's loaded modules.
        entry = ("import runpy,sys;sys.modules['_sqlite3']=None;"
                 "sys.argv[0]='pos';runpy.run_path('pos',run_name='__main__')")
        with tempfile.TemporaryDirectory() as root:
            home = Path(root) / "untouched"
            env = {**os.environ, "POS_HOME": str(home), "PYTHONUTF8": "1"}

            def run(*args, code=0):
                result = subprocess.run([sys.executable, "-B", "-S", "-c", entry, *args],
                                        env=env, input=b"", timeout=20, capture_output=True)
                self.assertEqual(result.returncode, code, result)
                self.assertFalse(result.stderr)
                self.assertFalse(home.exists())
                reply = json.loads(result.stdout)
                self.assertIs(reply["ok"], code == 0)
                return reply.get("data", reply)

            info = run("--read-only", "portable", "check")
            self.assertEqual(info["status_schemas"], ["pos.portable-status/1", "pos.portable-status/2"])
            self.assertEqual(info["reconcile_schema"], "pos.portable-reconcile/1")
            self.assertEqual(info["points"], [501, 501])
            self.assertFalse(info["sqlite_required"])
            self.assertFalse(info["store_checked"])
            self.assertFalse(info["recomputed"])
            self.assertFalse(info["permits_execution"])
            self.assertIn("SQLite", run("status", code=5)["error"])
            self.assertIn("SQLite", run("snapshot", "save", home, code=5)["error"])

    def test_stalled_input_never_uses_a_partial_study_or_answer(self):
        ref = "pwm.pulse@" + "a" * 64
        with tempfile.TemporaryDirectory() as scratch:
            empty = Path(scratch) / "absent"
            env = {**os.environ, "POS_HOME": str(empty), "PYTHONUTF8": "1"}
            for command in (
                ["pos", "--read-only", "--timeout", "1", "reuse", "--from-stdin", "b" * 64, "--ref", ref],
                ["integrations/codex/answer.py", "check", "--input-timeout", "1", "--from-git", empty,
                 "--ref", ref, "--commit", "c" * 40, "--receipt", "sim-" + "d" * 64],
            ):
                with self.subTest(command=command[0]), subprocess.Popen(
                    [sys.executable, "-B", "-S", *command], env=env, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                ) as proc:
                    try:
                        proc.stdin.write(b'{"incomplete":')
                        proc.stdin.flush()
                        self.assertEqual(proc.wait(timeout=8), 5)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                        output, errors = proc.communicate(timeout=5)
                    self.assertFalse(errors)
                    self.assertEqual(json.loads(output), dict(schema="pos.cli/1", ok=False,
                                                              error="input pipe timed out", code=5))
                    self.assertFalse(empty.exists())

    def test_lookup_in_a_clean_checkout_without_packages(self):
        with tempfile.TemporaryDirectory() as scratch:
            empty = Path(scratch) / "no-index"
            env = {**os.environ, "POS_HOME": str(empty), "PYTHONUTF8": "1"}
            proc = subprocess.run([sys.executable, "-B", "-S", "pos", "--read-only",
                                   "discover", "--project", "回测"], env=env, timeout=20,
                                  check=True, capture_output=True)
            result = json.loads(proc.stdout)["data"]
            self.assertEqual([p["id"] for p in result["projects"]], ["QuantOs"])
            self.assertTrue(result["capabilities"])
            self.assertEqual(result["index"], "missing")
            self.assertIsNone(result["assets"])
            # The current work can be discovered without inheriting a queue or execution rights.
            direct = subprocess.run([sys.executable, "-B", "-S", "pos", "--read-only", "intent"],
                                    env=env, timeout=20, check=True, capture_output=True)
            intent = json.loads(direct.stdout)["data"]
            self.assertEqual(result["intent"], intent)
            self.assertEqual(intent["schema"], "pos.intent/1")
            self.assertEqual(intent["priority"], "E3")
            self.assertTrue(intent["goal"].strip())
            self.assertIs(intent["unattended_research"], False)
            self.assertEqual(intent["paid_budget"], 0)
            self.assertIn("按次运行", intent["constraints"])
            self.assertFalse(empty.exists())

    def test_a_new_workspace_reports_the_missing_queue_without_registry_packages(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root) / "missing"
            env = {**os.environ, "POS_HOME": str(home), "PYTHONUTF8": "1"}
            ticket = encode(dict(schema="pos.cli/1", ok=True, data=dict(
                persisted=True, id="job-" + "a" * 64, input="pwm.pulse@" + "b" * 64)))

            def check(args, expected):
                result = subprocess.run([sys.executable, "-B", "-S", "pos", *args],
                                        input=ticket, env=env, timeout=20, capture_output=True)
                self.assertEqual(result.returncode, expected, result)
                self.assertFalse(result.stderr)
                message = json.loads(result.stdout)
                self.assertEqual(message["code"], expected)
                if expected == 3:
                    self.assertEqual(message["error"], "no index")

            for create in (False, True):
                if create:
                    home.mkdir(mode=0o700)
                check(["worker", "--from-submit"], 3)
                check(["--read-only", "outcome", "--from-submit"], 3)
                check(["tasks", "--open", "--query", "PWM"], 3)
                self.assertEqual(home.exists(), create)
            self.assertEqual(list(home.iterdir()), [])
            # No shortcut around validation for a private overlay or an existing DB.
            overlay = home / "private.json"
            overlay.write_bytes(b"[]")
            check(["worker", "--from-submit"], 5)
            overlay.rename(home / "unused")
            index = home / "registry.db"
            index.write_bytes(b"")
            check(["worker", "--from-submit"], 5)
            self.assertEqual(index.read_bytes(), b"")

    def test_recheck_1002_linux_samples_offline(self):
        # These are two synthetic step inputs. Reconstruct the test envelope locally
        # and compare the complete bytes with the digest measured on the producer.
        vector = json.loads(Path(__file__).with_name("synthetic_5ms_linux.json").read_bytes())
        ref = "pwm.pulse@d65310667aeec89f1eecb883097b80db02f3d9eb367b5783a4475f48fd9dcffe"
        source = "pwm.frames@21b018d7f0c8e72e6ad1931644b3de516597987ee65e2f9a82390ff44a103c7a"
        rid = "sim-66b81991bbcbd5d66335c6c8d32954cc89d8f4775420d29959670e2ae3dbd23b"
        expected = "3371155ec24fbb720e87ee915c888c6d85ad65c6196ee79affafaa05b8d5dd62"
        projection = dict(vector, receipt=pulse_receipt(rid, source, ref),
                          schema="pos.pulse-handoff/1", audience="owner-private")
        raw = encode(dict(schema="pos.cli/1", ok=True, data=projection)) + b"\n"
        self.assertEqual(digest(raw), expected)

        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        reader, store = root / "reader", root / "实验 5ms"
        (reader / "ecosystem").mkdir(parents=True)
        (reader / "integrations").mkdir()
        for path in [Path("pos"), *Path("ecosystem").glob("*.py")]:
            if path.name != "simulate.py":
                shutil.copyfile(path, reader / path)
        for name in ("oeal_periodic.py", "oeal_compare.py", "pulse_basis.py"):
            shutil.copyfile(Path("integrations") / name, reader / "integrations" / name)
        dest = store / "experiments/pwm.pulse" / (ref.split("@")[1] + ".json")
        dest.parent.mkdir(parents=True)
        git(store, "init", "-q")
        git(store, "config", "core.autocrlf", "false")
        dest.write_bytes(raw)
        git(store, "add", ".")
        git(store, "commit", "-qm", "synthetic 5ms")
        commit = git(store, "rev-parse", "HEAD")
        dest.write_bytes(b"changed working copy")
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
        env.update(POS_HOME=str(root / "missing"), PYTHONUTF8="1")

        def read(*command, receipt=rid, code=0):
            args = [sys.executable, "-B", "-S", *command, "--from-git", store,
                    "--query", "PWM", "--commit", commit, "--receipt", receipt]
            proc = subprocess.run(args, cwd=reader, env=env, timeout=30, capture_output=True)
            self.assertEqual(proc.returncode, code, proc)
            return json.loads(proc.stdout).get("data")

        reuse = ["pos", "--read-only", "reuse"]
        answer = read(*reuse)
        self.assertIsNone(read(*reuse, receipt="sim-" + "0" * 64, code=4))
        self.assertEqual((answer["asset"], answer["source"], answer["receipt"]), (ref, source, rid))
        self.assertEqual((answer["commit"], answer["sha256"]), (commit, expected))
        self.assertFalse(answer["origin_authenticated"])
        supplied = subprocess.run([sys.executable, "-B", "-S", *reuse, "--from-stdin", expected,
                                   "--ref", ref, "--receipt", rid],
                                  env={**env, "PATH": str(root / "no-tools")}, cwd=reader,
                                  input=raw, timeout=30, capture_output=True, check=True)
        self.assertEqual(json.loads(supplied.stdout)["data"],
                         dict(answer, rechecked="supplied_projection", commit=None, file=None))
        self.assertEqual(answer["scope"], "simulation")
        self.assertEqual([c["duty_pct"] for c in answer["cases"]], [40, 80])
        self.assertEqual([c["points"] for c in answer["cases"]], [501, 501])
        for case, initial in zip(answer["cases"], vector["check"]["cases"], strict=True):
            self.assertEqual(case["final_id_a"], initial["final_id_a"])
            self.assertLessEqual(case["max_error_a"], 1e-8)

        # Independent reference: integrate both smooth segments of OEAL cycle 24
        # at 5 microseconds. The reader has only the first cycle, no solver.
        result = read("integrations/oeal_periodic.py")
        self.assertIsNone(result["registration"])
        analysis = result["analysis"]
        self.assertEqual((analysis["original"], analysis["original_receipt"]), (ref, rid))
        self.assertEqual(analysis["projection_sha256"], expected)
        self.assertFalse(analysis["simulation_rerun"])
        offline = [sys.executable, "-B", "-S", "integrations/oeal_periodic.py",
                   "--from-stdin", expected, "--ref", ref, "--receipt", rid]
        for options, code in (([], 0), (["--key", "no-import"], 2), (["--commit", commit], 2),
                              (["--input-timeout", "0"], 2)):
            proc = subprocess.run([*offline, *options], cwd=reader, env={**env, "PATH": str(root / "no-tools")},
                                  input=raw, timeout=15, capture_output=True)
            self.assertEqual(proc.returncode, code, proc)
            if code:
                self.assertNotIn("data", json.loads(proc.stdout))
            else:
                self.assertEqual(json.loads(proc.stdout)["data"],
                                 dict(result, rechecked="supplied_projection",
                                      analysis=dict(analysis, commit=None)))
        for case, rms in zip(analysis["cases"], [1.39654604091451, 2.68113955036023], strict=True):
            self.assertAlmostEqual(case["pulse_rms_a"], rms, delta=1e-8)
        self.assertFalse((root / "missing").exists())
