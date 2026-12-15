"""Exercise the actual model, an isolated reader process, and negative receipt checks."""
import base64
import copy
import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from ecosystem import handoff
from ecosystem.core import Error, Registry, digest, encode
from ecosystem.reuse import reuse
from ecosystem.study import study
from ecosystem.tests.test_registry import Local
from ecosystem.tests.test_study import fixture
from integrations.codex.answer import READER, WEB_READER, reader
from integrations.github.reuse import STORE, recover


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, "-c", "user.name=Test", "-c",
                                    "user.email=test@example.org", *args], text=True).strip()


class CatalogTests(Local):
    def test_discovery_before_setup_does_not_create_an_index(self):
        empty = self.home / "missing"
        for command in ("projects", "capabilities", "intent"):
            proc = subprocess.run(
                [sys.executable, "pos", "--read-only", command],
                env={**os.environ, "POS_HOME": str(empty)}, capture_output=True, check=True)
            self.assertTrue(json.loads(proc.stdout)["data"])
        self.assertFalse(empty.exists())
        self.cli("--read-only", "reuse", "--query", "PWM", code=3)
        self.cli("handoff", "note@1", code=2)

    def test_private_nonfork_owned_repo_required(self):
        for change in ({"private": False}, {"visibility": "public"}, {"fork": True}, {"owner": 2}):
            seen = []

            def get(endpoint, _, change=change, seen=seen):
                seen.append(endpoint)
                if endpoint == "user":
                    return {"login": "reader", "id": 1}
                return {**dict(name=STORE, private=True, visibility="private",
                               owner=1, fork=False, default_branch="main"), **change}

            with self.assertRaises(Error):
                recover(None, "pwm", None, get=get)
            self.assertEqual(len(seen), 2)


@unittest.skipUnless(os.getenv("OEAL_ROOT"), "requires the pinned OEAL model")
class Handoff(Local):
    def setUp(self):
        super().setUp()
        local = self.home / "fixture"
        fixture(local)
        subprocess.run([sys.executable, "integrations/local_catalog.py", "--archive", local],
                       env={**os.environ, "POS_HOME": str(self.home)}, check=True, capture_output=True)
        self.reg = Registry(self.home)
        self.addCleanup(self.reg.db.close)
        args = SimpleNamespace(project=local.name, source=local, sample="test", timeout=15,
                               oeal=Path(os.environ["OEAL_ROOT"]), key="only-local-key")
        self.args = args
        self.run_info = study(self.reg, args)
        self.ref = self.run_info["asset"]
        self.path = f"{handoff.FOLDER}/{self.ref.split('@')[1]}.json"
        self.record = handoff.prepare(self.reg, self.ref)
        self.blob = encode(dict(schema="pos.cli/1", ok=True, data=self.record)) + b"\n"
        self.assertNotIn(str(self.home).encode(), self.blob)
        self.assertNotIn(b"only-local-key", self.blob)

    def test_reuse_one_pinned_owner_file_without_git_packages_network_or_catalog(self):
        empty = self.home / "unopened"
        rid = self.run_info["receipt"]
        pin = digest(self.blob)
        args = ["--read-only", "reuse", "--from-stdin", pin, "--ref", self.ref, "--receipt", rid]

        def read(flags, data, code):
            env = {**os.environ, "POS_HOME": str(empty), "PATH": str(empty), "OEAL_ROOT": ""}
            result = subprocess.run([sys.executable, "-B", "-S", "pos", *flags], env=env, input=data,
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertFalse(empty.exists())
            self.assertNotIn(b'"traces"', result.stdout)
            if code:
                self.assertNotIn(rid.encode(), result.stdout + result.stderr)
                self.assertNotIn(self.ref.encode(), result.stdout + result.stderr)
            return json.loads(result.stdout)

        actual = read(args, self.blob, 0)["data"]
        checked = handoff.inspect_record(self.record, self.ref)
        self.assertEqual({key: actual[key] for key in checked}, checked)
        self.assertEqual(actual["sha256"], pin)
        self.assertEqual(actual["rechecked"], "supplied_projection")
        self.assertEqual(actual["sharing"], "owner-private")
        self.assertFalse(actual["origin_authenticated"])
        for field in ("commit", "file", "matches_catalog"):
            self.assertIsNone(actual[field])
        read(args, self.blob.rstrip(), 4)
        read(args[:-1] + ["sim-" + "a"*64], self.blob, 4)
        read(args + ["--commit", "a"*40], self.blob, 2)
        read(args + ["--from-git", str(empty)], self.blob, 2)
        read(["reuse", "--from-stdin", pin, "--query", "PWM"], self.blob, 2)

    def test_a_matching_byte_digest_does_not_certify_the_projection(self):
        from io import BytesIO
        altered = copy.deepcopy(self.record)
        altered["traces"][0][40][1] += 1.0
        for record in (altered, {**self.record, "audience": "public"},
                       {**self.record, "extra": "discard"}):
            raw = encode(dict(schema="pos.cli/1", ok=True, data=record))
            with self.assertRaises(Error):
                handoff.from_stream(BytesIO(raw), self.ref, digest(raw))
        with self.assertRaises(Error):
            handoff.from_stream(BytesIO(self.blob), "pwm.pulse@" + "0"*64, digest(self.blob))
        oversized = b" " * 2000001 + self.blob
        stream = BytesIO(oversized)
        with self.assertRaises(Error):
            handoff.from_stream(stream, self.ref, digest(oversized))
        self.assertEqual(stream.tell(), 2000001)
        stream = BytesIO(self.blob)
        with self.assertRaises(Error):
            handoff.from_stream(stream, self.ref, "bad pin")
        self.assertEqual(stream.tell(), 0)

    def committed_study(self):
        store = self.home / "owner-store"
        dest = store / self.path
        dest.parent.mkdir(parents=True)
        git(store, "init", "-q")
        git(store, "config", "core.autocrlf", "false")
        dest.write_bytes(self.blob)
        git(store, "add", self.path)
        git(store, "commit", "-qm", "test")
        return store, dest, git(store, "rev-parse", "HEAD")

    @unittest.skipUnless(os.getenv("PIPELINE_ROOT"), "requires reviewed Pipeline Git objects")
    def test_pipeline_checks_host_evidence_but_stops_before_bench(self):
        store, dest, commit = self.committed_study()
        dest.unlink()
        fresh = self.home / "separate"
        args = ["integrations/pipeline_pulse.py", "--pipeline", os.environ["PIPELINE_ROOT"],
                "--ref", self.ref, "--receipt", self.run_info["receipt"]]
        external = [*args, "--from-git", str(store), "--commit", commit]

        def read(*cmd, home=fresh, code=0, data=None):
            proc = subprocess.run([sys.executable, "-B", *cmd], capture_output=True, timeout=25,
                                  input=data,
                                  env={**os.environ, "POS_HOME": str(home), "OEAL_ROOT": ""})
            self.assertEqual(proc.returncode, code, proc)
            if not code:
                return json.loads(proc.stdout)["data"]

        direct = read("-S", *external)
        check = direct["comparison"]
        self.assertFalse(check["simulation_rerun"])
        self.assertEqual(check["original_receipt"], self.run_info["receipt"])
        self.assertEqual(check["projection_sha256"], digest(self.blob))
        self.assertEqual(check["host_review"]["stage"], "demo_review")
        self.assertEqual(check["bench_plan"]["stage"], "renegotiate")
        self.assertIsNone(check["bench_review"])
        self.assertEqual(check["metric"]["points"], 2002)
        self.assertNotIn(b"final_id_a", encode(check))
        self.assertNotIn(b"evidence_id", encode(check))
        self.assertIsNone(direct["registration"])
        supplied = ["-S", *args, "--from-stdin", digest(self.blob)]
        self.assertEqual(read(*supplied, data=self.blob),
                         dict(direct, rechecked="supplied_projection", comparison=dict(check, commit=None)))
        read(*supplied, data=self.blob + b" ", code=4)
        read(*supplied, "--key", "no-import", data=self.blob, code=2)
        read("-S", *args[:-1], "sim-" + "f" * 64, "--from-git", str(store), code=4)
        self.assertFalse(fresh.exists())
        saved = read(*external, "--key", "compare")
        self.assertEqual(saved, read(*external, "--key", "compare"))
        index = Registry(fresh, readonly=True)
        self.addCleanup(index.db.close)
        ref = saved["registration"]["asset"]
        self.assertEqual(index.payload(ref), check)
        chain = index.trace(ref)
        self.assertEqual([a["id"] for a in chain], ["pipeline.pulse", "pwm.snapshot"])
        self.assertTrue(all(a["verification"] == "candidate" for a in chain))
        receipt = index.get("receipt", saved["registration"]["receipt"])
        self.assertEqual((receipt["scope"], receipt["verification"]), ("demo", "pending"))
        local = read(*args, "--key", "local", home=self.home)
        self.assertEqual(local["registration"]["dependency"], self.ref)
        self.assertEqual(local["comparison"]["metric"], check["metric"])
        self.assertEqual(len(self.reg.trace(local["registration"]["asset"])), 3)

    def test_periodic_limit_without_model_and_optional_local_registration(self):
        store, dest, commit = self.committed_study()
        dest.unlink()
        fresh = self.home / "separate"
        args = ["integrations/oeal_periodic.py", "--ref", self.ref, "--receipt", self.run_info["receipt"]]
        external = [*args, "--from-git", str(store), "--commit", commit]

        def call(*cmd, home=fresh, code=0):
            proc = subprocess.run([sys.executable, "-B", *cmd], capture_output=True, timeout=20,
                                  env={**os.environ, "POS_HOME": str(home), "OEAL_ROOT": ""})
            self.assertEqual(proc.returncode, code, proc)
            if not code:
                return json.loads(proc.stdout)["data"]

        original = call(*args, home=self.home)
        direct = call("-S", *external)
        self.assertIsNone(direct["registration"])
        self.assertFalse(direct["analysis"]["simulation_rerun"])
        self.assertEqual(direct["analysis"]["cases"], original["analysis"]["cases"])
        self.assertEqual(direct["analysis"]["original_receipt"], self.run_info["receipt"])
        self.assertEqual(direct["analysis"]["commit"], commit)
        self.assertEqual(direct["analysis"]["projection_sha256"], digest(self.blob))
        call("-S", *external[:4], "sim-" + "f" * 64, *external[5:], code=4)
        self.assertFalse(fresh.exists())
        saved = call(*external, "--key", "derived")
        self.assertEqual(saved, call(*external, "--key", "derived"))
        self.assertEqual(saved["analysis"], direct["analysis"])
        isolated = Registry(fresh, readonly=True)
        self.addCleanup(isolated.db.close)
        ref = saved["registration"]["asset"]
        chain = isolated.trace(ref)
        self.assertEqual([a["id"] for a in chain], ["pwm.periodic", "pwm.snapshot"])
        self.assertTrue(all(a["verification"] == "candidate" for a in chain))
        self.assertEqual(isolated.payload(ref), direct["analysis"])
        receipt = isolated.get("receipt", saved["registration"]["receipt"])
        self.assertEqual((receipt["execution"], receipt["verification"]), ("completed", "pending"))
        with self.assertRaises(Error):
            reuse(isolated, query="PWM")
        local = call(*args, "--key", "derive-on-original", home=self.home)
        self.assertEqual(local["registration"]["dependency"], self.ref)
        self.assertEqual(len(self.reg.trace(local["registration"]["asset"])), 3)

    def test_uncached_reader_without_site_packages(self):
        store, dest, commit = self.committed_study()
        dest.write_text("ignored local change")
        missing = self.home / "fresh"
        args = [sys.executable, "-S", "-B", "pos", "--read-only", "reuse",
                "--from-git", str(store), "--commit", commit, "--query", "PWM"]
        response = subprocess.run(args, capture_output=True, check=True,
                                  env={**os.environ, "POS_HOME": str(missing)})
        self.assertFalse(missing.exists())
        answer = json.loads(response.stdout)["data"]
        self.assertEqual(answer["commit"], commit)
        self.assertEqual(answer["sha256"], digest(self.blob))
        self.assertFalse(answer["origin_authenticated"])
        grade = [sys.executable, "-S", "-B", "integrations/codex/answer.py", "check",
                 "--from-git", str(store), "--commit", commit, "--ref", self.ref,
                 "--receipt", answer["receipt"]]
        doc = {name: answer[name] for name in WEB_READER["required"] if name in answer}
        doc.update(hardware_measured=False, interpretation="仅验证字段核对")
        graded = subprocess.run(grade, input=encode(doc), capture_output=True, check=True,
                                env={**os.environ, "POS_HOME": str(missing)})
        summary = json.loads(graded.stdout)["data"]
        self.assertEqual(summary["schema"], "pos.answer-check/2")
        self.assertTrue(summary["facts_match"])
        self.assertIs(summary["copy_match"], True)
        self.assertEqual((summary["commit"], summary["sha256"]), (commit, digest(self.blob)))
        self.assertFalse(summary["origin_authenticated"])
        self.assertEqual(summary["model_rerun"], "not_checked")
        self.assertFalse(missing.exists())
        doc["cases"] = list(reversed(doc["cases"]))
        rejected = subprocess.run(grade, input=encode(doc), capture_output=True,
                                  env={**os.environ, "POS_HOME": str(missing)})
        self.assertEqual(rejected.returncode, 4)
        self.assertEqual(answer, self.cli("reuse", "--from-git", store, "--ref", self.ref,
                                         "--receipt", answer["receipt"]))
        self.cli("reuse", "--from-git", store, "--ref", self.ref,
                 "--receipt", "sim-" + "0" * 64, code=4)
        self.cli("reuse", "--from-git", store, "--list", "--receipt", answer["receipt"], code=2)
        expected = self.cli("--read-only", "reuse", "--query", "pwm")
        for key in ("asset", "source", "receipt", "scope", "cases", "unknowns", "conditions"):
            self.assertEqual(answer[key], expected[key])
        index = self.cli("reuse", "--from-git", store, "--list")
        self.assertEqual(index, dict(schema="pos.study-index/1", refs=[self.ref],
                                     verified=False, commit=commit))
        tree = git(store, "rev-parse", "HEAD^{tree}")
        self.cli("reuse", "--from-git", store, "--list", "--commit", tree, code=4)
        self.cli("reuse", "--list", code=2)

    def test_web_answer_identifies_the_copy_even_when_numerical_facts_agree(self):
        store, dest, first = self.committed_study()
        missing = self.home / "absent"
        env = {**os.environ, "POS_HOME": str(missing)}
        tool = [sys.executable, "-S", "-B", "integrations/codex/answer.py"]

        def invoke(*args, doc=None, code=0):
            proc = subprocess.run([*tool, *args], env=env, timeout=20, capture_output=True,
                                  input=encode(doc) if doc else b"")
            self.assertEqual(proc.returncode, code, proc)
            self.assertFalse(proc.stderr)
            body = json.loads(proc.stdout)
            if code:
                self.assertNotIn("data", body)
                self.assertNotIn(self.ref.encode(), proc.stdout)
                return None
            return body["data"]

        def grade(doc, commit=first, *opts, code=0):
            return invoke("check", "--from-git", store, "--commit", commit, "--ref", self.ref,
                          "--receipt", self.run_info["receipt"], *opts, doc=doc, code=code)

        self.assertEqual(invoke("schema"), WEB_READER)
        self.assertEqual(invoke("schema", "--facts-only"), READER)
        evidence = handoff.from_git(store, first, self.ref, None, 10)
        old = {k: evidence[k] for k in READER["required"] if k in evidence}
        old.update(hardware_measured=False, interpretation="两组仿真")
        doc = dict(old, commit=first, sha256=digest(self.blob))
        self.assertIs(grade(doc)["copy_match"], True)
        grade(old, code=4)
        legacy = grade(old, first, "--facts-only")
        self.assertTrue(legacy["facts_match"])
        self.assertEqual(legacy["copy_match"], "not_checked")
        self.assertNotIn("commit", legacy)
        self.assertNotIn("sha256", legacy)
        grade(doc, first, "--facts-only", code=4)
        changed = self.blob + b"\n"
        grade(dict(doc, sha256=digest(changed)), code=4)
        for raw in (changed, self.blob):
            dest.write_bytes(raw)
            git(store, "add", self.path)
            git(store, "commit", "-qm", "next")
            commit = git(store, "rev-parse", "HEAD")
            grade(doc, commit, code=4)
            updated = dict(doc, commit=commit, sha256=digest(raw))
            self.assertIs(grade(updated, commit)["copy_match"], True)
        self.assertFalse(missing.exists())

    def test_same_content_different_execution_and_exact_receipt_selection(self):
        first = self.run_info["receipt"]
        self.args.key = "repeat-28"  # Its digest sorts before the original one.
        other = study(self.reg, self.args)
        self.assertEqual(self.ref, other["asset"])
        self.assertLess(other["receipt"], first)
        self.assertEqual(self.record, handoff.prepare(self.reg, self.ref))
        self.assertEqual(self.cli("reuse", "--query", "PWM")["receipt"], first)
        second = self.cli("reuse", "--ref", self.ref, "--receipt", other["receipt"])
        self.assertEqual(second["receipt"], other["receipt"])
        packed = self.cli("handoff", self.ref, "--owner-private", "--receipt", other["receipt"])
        self.assertEqual(packed["receipt"]["id"], other["receipt"])
        self.assertEqual(handoff.inspect_record(packed, self.ref)["cases"], second["cases"])
        self.cli("reuse", "--ref", self.ref, "--receipt", "sim-" + "0" * 64, code=3)
        self.cli("reuse", "--ref", self.ref, "--receipt", "wrong-format", code=2)

    def test_receipt_for_other_input_is_not_eligible(self):
        rid = self.run_info["receipt"]
        wrong = dict(self.record["receipt"], artifacts=[self.ref, self.run_info["source"]])
        self.reg.db.execute("UPDATE records SET body=?,digest=? WHERE kind='receipt' AND ref=?",
                            (encode(wrong), digest(encode(wrong)), rid))
        with self.assertRaises(Error):
            reuse(self.reg, ref=self.ref, receipt_id=rid)
        with self.assertRaises(Error):
            handoff.prepare(self.reg, self.ref, receipt_id=rid)

    def test_refuse_ambiguous_or_retired_inputs(self):
        self.assertEqual(reuse(self.reg, ref=self.ref)["receipt"], self.run_info["receipt"])
        self.reg.projects["fixture"]["version"] = "a" * 40
        with self.assertRaises(Error):
            reuse(self.reg, query="pwm")
        self.assertFalse(reuse(self.reg, ref=self.ref)["matches_catalog"])
        self.reg.projects["fixture"]["level"] = "L1"
        with self.assertRaises(Error):
            handoff.prepare(self.reg, self.ref)
        with self.assertRaises(Error):
            handoff.locate([self.path, handoff.FOLDER + "/" + "b" * 64 + ".json"], None, "pwm")

    def test_no_original_receipt_no_verified_reuse(self):
        self.reg.db.execute("DELETE FROM records WHERE kind='receipt'")
        with self.assertRaises(Error):
            reuse(self.reg, ref=self.ref)

    def test_reject_altered_identity_data_scope_and_payload_expansion(self):
        for path, replacement in (
            (("audience",), "public"), (("receipt", "scope"), "device"),
            (("receipt", "artifacts", 0), self.ref), (("evidence", "frames", 0, "line"), 88),
            (("evidence", "frames", 1, "ocr"), "../elsewhere"),
            (("evidence", "frames", 0, "claim"), "extra text"),
            (("traces", 1, 33, 1), 1.9), (("check", "scope"), "device"),
            (("python",), "unrelated-data"), (("project",), "other"),
            (("check", "cases", 0, "max_error_a"), 1.1e-8),
        ):
            with self.subTest(path=path), self.assertRaises(Error):
                doc = copy.deepcopy(self.record)
                target = doc
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = replacement
                handoff.inspect_record(doc, self.ref)

    def test_github_binds_to_pinned_commit_and_blob(self):
        sha = hashlib.sha1(b"blob %d\0" % len(self.blob) + self.blob,
                           usedforsecurity=False).hexdigest()
        base = f"repos/reader/{STORE}"
        commit = "a" * 40
        metadata = dict(name=STORE, owner=1, private=True,
                        visibility="private", fork=False)
        entry = dict(type="file", path=self.path, sha=sha, size=len(self.blob))
        replies = {"user": {"login": "reader", "id": 1}, base: metadata,
                   f"{base}/git/commits/{commit}": {"sha": commit},
                   f"{base}/contents/{handoff.FOLDER}?ref={commit}": [entry],
                   f"{base}/git/blobs/{sha}": dict(encoding="base64",
                                                  content=base64.b64encode(self.blob).decode())}

        def get(url, _):
            return replies[url]

        report = recover(self.ref, None, commit, get=get)
        self.assertEqual(report["asset"], self.ref)
        web = {k: report[k] for k in WEB_READER["required"] if k in report}
        web.update(hardware_measured=False, interpretation="两组仿真")
        self.assertIs(reader(web, report)["copy_match"], True)
        for bad in (dict(web, commit="b" * 40), dict(web, sha256="0" * 64),
                    dict(web, commit=None), dict(web, sha256=None)):
            with self.assertRaises(Error):
                reader(bad, report)
        self.assertEqual(report, recover(self.ref, None, commit, get=get,
                                         receipt_id=self.run_info["receipt"]))
        with self.assertRaises(Error):
            recover(self.ref, None, commit, get=get, receipt_id="sim-" + "0" * 64)
        with self.assertRaises(Error):
            recover(None, None, None, get=lambda *_: self.fail("network read"), list_only=True,
                    receipt_id=self.run_info["receipt"])
        metadata["default_branch"] = "main"
        replies[f"{base}/branches/main"] = {"sha": commit}
        self.assertEqual(report, recover(None, "pwm", None, get=get))
        replies[f"{base}/git/blobs/{sha}"]["content"] = base64.b64encode(self.blob[:-1] + b" ").decode()
        with self.assertRaises(Error):
            recover(self.ref, None, commit, get=get)
        del replies[f"{base}/git/blobs/{sha}"]
        self.assertEqual(recover(None, None, commit, get=get, list_only=True)["refs"], [self.ref])
        replies[f"{base}/git/commits/{commit}"] = {"sha": "b" * 40}
        with self.assertRaises(Error):
            recover(None, None, commit, get=get, list_only=True)
