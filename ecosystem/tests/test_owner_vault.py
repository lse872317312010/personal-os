"""Chained, content-addressed owner records without any live GitHub calls."""
import base64
import os
import sys
from unittest.mock import patch

from ecosystem import cli, handoff, portable
from ecosystem.core import Error, decode, require
from ecosystem.study import pulse_receipt
from ecosystem.tests.test_engineering_asset import public_comparison, register_demo
from ecosystem.tests.test_registry import Local
from integrations.github import engineering_asset, finding, owner_session, vault
from integrations.github.owner_store import Unconfirmed

SITE = "https://lab.owner.chatgpt.site"
PATH = f"{handoff.FOLDER}/{portable.ASSET.split('@')[1]}.json"


def sample(receipt=portable.ORIGINAL):
    doc = dict(portable._sample(), schema=handoff.FORMAT, audience="owner-private",
               receipt=pulse_receipt(receipt, engineering_asset.FRAMES, portable.ASSET))
    return dict(schema="pos.cli/1", ok=True, data=doc)


class Memory:
    login = "owner"
    owner_id = 1
    repo_id = 10

    def __init__(self):
        self.history = [{PATH: vault.serialize(sample())}]
        self.writes = 0

    def head(self):
        return f"{len(self.history):040x}"

    def require_history(self, commit, main):
        require(0 < int(commit, 16) <= int(main, 16), "not on main", 4)

    def files(self, commit):
        return {p: dict(sha=vault._blob(raw), size=len(raw)) for p, raw in
                self.history[int(commit, 16)-1].items()}

    def read(self, commit, path):
        return self.history[int(commit, 16)-1][path]

    def publish(self, base, writes):
        assert base == self.head()
        self.writes += 1
        self.history.append(self.history[-1] | writes)
        return self.head()


class OwnerVault(Local):
    def setUp(self):
        super().setUp()
        self.store = Memory()
        for obj in (patch.object(owner_session, "Store", return_value=self.store),
                    patch.dict(os.environ, POS_HOME=str(self.home))):
            obj.start()
            self.addCleanup(obj.stop)
        self.call("init", "--site", SITE)

    def call(self, *args, read=False):
        with patch.object(sys, "argv", ["pos"] + (["--read-only"] if read else []) + ["vault", *args]):
            return cli.execute()

    def test_bootstrap_is_immutable_and_reads_need_no_original_workspace(self):
        self.assertEqual(self.store.read(self.store.head(), PATH), self.store.history[0][PATH])
        self.assertFalse(self.call("init", "--site", SITE)["changed"])
        self.assertEqual(self.store.writes, 1)
        fresh = self.home / "new"
        with patch.dict(os.environ, POS_HOME=str(fresh)):
            info = self.call("recall", "--query", "上周的 PWM 占空比", read=True)
            self.assertEqual(info["result"]["receipt"], portable.ORIGINAL)
            self.assertEqual(info["state"], "rechecked")
            self.assertEqual(info["result"]["commit"], info["commit"])
            self.assertEqual(info["result"]["file"], PATH)
            self.assertFalse(info["reexecuted"])
            self.assertFalse(fresh.exists())
            self.assertEqual(self.call("recall", "--query", "音频", read=True)["state"], "no_match")
            self.assertTrue(self.call("start", "--query", "PWM")["capture_enabled"])
            self.assertEqual({f.name for f in fresh.iterdir()}, {owner_session.MARKER, owner_session.LOCK})

    def test_only_ancestors_with_the_current_grant_are_readable(self):
        old = self.store.head()
        with self.assertRaisesRegex(Error, "not on main"):
            self.call("list", "--commit", "a"*40, read=True)
        self.store.history.append(self.store.history[-1] | {"policy.json": b"{}"})
        with self.assertRaisesRegex(Error, "current policy"):
            self.call("list", "--commit", old, read=True)

    def test_multiple_run_receipts_require_selection_without_replacing_first(self):
        old = self.store.head()
        v = vault.Vault(self.store)
        receipt = "sim-" + "1"*64
        key = v.stage("pwm.pulse", sample(receipt))
        saved = v.publish()
        self.assertEqual(saved["added"], [key])
        wire = saved["site"].split("#assets/")[-1]
        nav = decode(base64.urlsafe_b64decode(wire + "="*(-len(wire) % 4)))
        self.assertIn([10, key, []], nav[2])
        self.assertEqual(self.store.history[-1][PATH], self.store.history[0][PATH])
        self.assertEqual(self.call("recall", "--query", "PWM")["state"], "multiple")
        self.assertEqual(self.call("recall", "--id", key)["result"]["receipt"], receipt)
        self.assertEqual(self.call("recall", "--query", "PWM", "--commit", old)["state"], "rechecked")
        with self.assertRaises(Error):
            vault.Vault(self.store, commit=old).stage("pwm.pulse", sample())

    def test_wrong_experiment_cannot_bind_a_fresh_workspace_or_substitute_an_unrelated_file(self):
        fresh = self.home / "new"
        absent = "pwm.pulse@" + "0" * 64
        with patch.dict(os.environ, POS_HOME=str(fresh)):
            with self.assertRaisesRegex(Error, "study not found"):
                self.call("start", "--ref", absent)
            self.assertFalse(fresh.exists())
            # Even a directory and README that agree on the wrong filename
            # must not make different experiment contents pass inspection.
            reader = vault.Vault(self.store)
            other = PATH.replace(portable.ASSET.split("@")[1], "0" * 64)
            reader.rows[next(iter(reader.rows))]["path"] = other
            root = vault._directory(reader.rows, reader.grant)
            files = self.store.history[-1].copy()
            files[other] = files.pop(PATH)
            files[vault.CATALOG] = vault.serialize(root)
            files["README.md"] = vault._readme(reader.grant, root)
            self.store.history.append(files)
            with self.assertRaisesRegex(Error, "owner asset differs from catalog"):
                self.call("start", "--ref", absent)
            self.assertFalse(fresh.exists())
            self.store.history.pop()
            self.assertTrue(self.call("start", "--ref", portable.ASSET)["capture_enabled"])
            self.call("stop")
            self.assertFalse(self.call("start", "--ref", portable.ASSET)["capture_enabled"])
            self.assertEqual(self.store.writes, 1)

    def test_notes_require_valid_primary_evidence_and_only_ids_in_the_site_link(self):
        v = vault.Vault(self.store)
        parent = v.stage("pipeline.pulse", engineering_asset.from_comparison(public_comparison()))
        after = v.publish()
        self.assertEqual(len(after["added"]), 2)
        report = self.call("recall", "--query", "台架实测", read=True)
        self.assertEqual(report["selected"], parent)
        self.assertIsNone(report["result"]["bench_review"])
        self.assertEqual(report["findings"][0]["result"]["verification"], "candidate")
        note = report["findings"][0]["sha256"]
        self.assertEqual(self.call("recall", "--id", note)["supporting"][0]["sha256"], parent)
        wire = after["site"].split("#assets/")[-1]
        decoded = base64.urlsafe_b64decode(wire + "="*(-len(wire) % 4))
        self.assertEqual(decode(decoded)[1], after["catalog_sha256"])
        self.assertNotIn(b"receipt", decoded)
        self.assertNotIn("台架".encode(), decoded)
        for missing in ("1"*64, note):
            data = dict(kind="question", title="补充测量", statement="后续验证", limits="未验收",
                        next="核对", conditions="固定样例", evidence=[missing])
            with self.assertRaises(Error):
                v.stage("finding", finding.capture(data))
        self.assertEqual(self.call("audit", read=True)["rechecked"], 3)

    def test_check_matches_keeps_ambiguity_and_rechecks_shared_sources_once(self):
        v = vault.Vault(self.store)
        first = next(iter(v.rows))
        second = v.stage("pwm.pulse", sample("sim-" + "4"*64))
        bench = v.stage("pipeline.pulse", engineering_asset.from_comparison(public_comparison()))
        data = {"title": "比较两次计算", "kind": "method", "statement": "逐条复算",
                "conditions": "公开样本", "limits": "未实测", "next": "核对轨迹"}
        shared = v.stage("finding", finding.capture(dict(data, evidence=[first, second])))
        v.stage("finding", finding.capture(dict(data, evidence=[first, bench])))
        v.publish()
        self.assertNotIn("checked", self.call("recall", "--query", "PWM", read=True))
        writes = self.store.writes
        with patch.object(self.store, "read", wraps=self.store.read) as reader:
            result = self.call("recall", "--check-matches", "--query", "电流研究", read=True)
        self.assertEqual(result["state"], "multiple")
        self.assertIsNone(result["selected"])
        self.assertEqual([r["sha256"] for r in result["checked"]], sorted((first, second)))
        for r in result["checked"]:
            self.assertEqual(r["result"]["commit"], result["commit"])
        self.assertFalse(result["reexecuted"])
        self.assertFalse(result["permits_execution"])
        self.assertEqual([r["sha256"] for r in result["findings"]], [shared])
        self.assertTrue(result["more_findings"])
        paths = [call.args[1] for call in reader.call_args_list]
        self.assertCountEqual(paths, ["policy.json", "catalog.json", PATH,
                                      v.rows[second]["path"], v.rows[shared]["path"]])
        self.assertEqual(self.store.writes, writes)
        with patch.object(self.store, "read", wraps=self.store.read) as reader:
            single = self.call("recall", "--id", first, read=True)
        self.assertEqual(single["findings"], [])
        self.assertTrue(single["more_findings"])
        self.assertCountEqual([c.args[1] for c in reader.call_args_list], ["policy.json", "catalog.json", PATH])
        self.assertEqual(len(self.call("recall", "--id", shared, read=True)["supporting"]), 2)
        with patch.object(self.store, "read", wraps=self.store.read) as reader:
            single = self.call("recall", "--query", "台架，不看卡片", read=True)
        self.assertEqual(single["findings"], [])
        self.assertEqual(single["selected"], bench)
        self.assertEqual(reader.call_count, 3)
        with patch.object(owner_session, "Store", side_effect=AssertionError):
            with self.assertRaisesRegex(Error, "requires --query"):
                self.call("recall", "--check-matches", "--id", first, read=True)
            with self.assertRaisesRegex(Error, "invalid research question"):
                self.call("start", "--query", " ")
        # A bad child cannot silently turn a multi-result check into a single hit.
        actual = self.store.read

        def wrong_bytes(commit, path):
            return b"{}" if path == v.rows[second]["path"] else actual(commit, path)

        with patch.object(self.store, "read", side_effect=wrong_bytes), self.assertRaises(Error):
            self.call("recall", "--check-matches", "--query", "PWM", read=True)

    def test_many_matches_require_explicit_selection_and_start_keeps_pause(self):
        v = vault.Vault(self.store)
        for i in range(1, 5):
            v.stage("pwm.pulse", sample(f"sim-{i:064x}"))
        v.publish()
        self.call("stop")
        with patch.object(self.store, "read", wraps=self.store.read) as reader:
            result = self.call("start", "--query", "脉冲", "--check-matches")
        self.assertFalse(result["capture_enabled"])
        self.assertEqual(len(result["matches"]), 5)
        self.assertEqual(result["checked"], [])
        self.assertIsNone(result["selected"])
        self.assertEqual(reader.call_count, 2)

    def test_auto_hook_follows_exact_registration_and_lost_reply_is_recoverable(self):
        register_demo(self.reg, "a")
        b = register_demo(self.reg, "b")
        self.assertEqual(owner_session.after(self.home, "pipeline.demo", b), b)
        self.call("start", "--query", "接单")
        with patch.object(self.store, "publish", side_effect=Unconfirmed("a"*40)):
            result = owner_session.after(self.home, "pipeline.demo", b)
        self.assertEqual(result["receipt"], b["receipt"])
        attempt = result["archive"]
        self.assertEqual(attempt["state"], "unconfirmed")
        self.assertIn(attempt["selected"], attempt["check"])
        self.assertEqual(attempt["target"], "a"*40)
        self.assertEqual(self.store.writes, 1)
        self.assertEqual(self.call("recall", "--query", "接单")["state"], "no_match")
        plan = self.call("save", "--demo", "--receipt", b["receipt"], "--dry-run")
        self.assertEqual(plan["selected"], attempt["selected"])
        confirmed = owner_session.after(self.home, "pipeline.demo", b)["archive"]
        self.assertEqual(confirmed["state"], "confirmed")
        self.assertEqual(confirmed["selected"], attempt["selected"])
        self.assertEqual(self.call("recall", "--id", confirmed["selected"])["result"]["original_receipt"],
                         b["receipt"])
        self.assertFalse(owner_session.after(self.home, "pipeline.demo", b)["archive"]["changed"])
        self.assertEqual(self.store.writes, 2)

    def test_local_pause_holds_across_starts_and_account_switches_do_not_export(self):
        result = register_demo(self.reg, "demo")
        self.call("start", "--query", "PWM")
        self.assertTrue(self.call("stop")["paused"])
        self.assertFalse(self.call("start", "--query", "PWM")["capture_enabled"])
        with patch.object(owner_session, "Store", side_effect=AssertionError):
            self.assertEqual(owner_session.after(self.home, "pipeline.demo", result), result)
        self.call("resume")
        self.store.owner_id = 12
        with patch.object(self.store, "head", side_effect=AssertionError("read other repository")):
            report = owner_session.after(self.home, "pipeline.demo", result)
            for action in ("start", "recall"):
                with self.assertRaisesRegex(Error, "different GitHub owner"):
                    self.call(action, "--query", "接单")
        self.assertEqual(report["archive"]["state"], "not_sent")
        self.assertEqual(self.store.writes, 1)

    def test_fails_closed_on_tampering_or_untracked_assets(self):
        for path, raw in ((PATH, b"{}"), (vault.POLICY, b"{}"), ("README.md", b"owner edit"),
                          ("records/pulse/x.json", b"{}"), (vault.CATALOG, b"{}")):
            self.store.history.append(self.store.history[1] | {path: raw})
            with self.subTest(path=path), self.assertRaises(Error):
                self.call("audit")
        self.assertEqual(self.store.writes, 1)

    def test_dry_run_and_explicit_read_only_have_no_side_effects(self):
        register_demo(self.reg, "a")
        plan = self.call("save", "--demo", "--dry-run", read=True)
        self.assertFalse(plan["published"])
        self.assertEqual(plan["files"][:2], ["README.md", "catalog.json"])
        with patch.object(owner_session, "Store", side_effect=AssertionError):
            for cmd in (["stop"], ["resume"], ["save", "--demo"], ["init"], ["start", "--query", "x"]):
                with self.subTest(cmd=cmd), self.assertRaises(Error):
                    self.call(*cmd, read=True)
        self.assertFalse(self.call("status", read=True)["capture_enabled"])
        self.assertEqual(self.store.writes, 1)

    def test_reject_untrusted_title_in_the_directory_itself(self):
        self.store.history[-1]["catalog.json"] = self.store.history[-1]["catalog.json"].replace(
            "PWM 单周期电流仿真".encode(), b"unexpected text")
        with self.assertRaisesRegex(Error, "unexpected catalog title"):
            self.call("list")

    def test_invalid_input_is_local_only(self):
        self.call("start", "--query", "PWM")
        with patch.object(owner_session, "Store", side_effect=AssertionError):
            reply = owner_session.after(self.home, "pipeline.demo", dict(receipt="invalid"))
        self.assertEqual(reply["archive"]["state"], "not_sent")
        self.assertEqual(reply["archive"]["phase"], "local")
        self.assertIsNone(reply["archive"]["check"])

    def test_pause_before_first_start(self):
        with patch.dict(os.environ, POS_HOME=str(self.home / "fresh")):
            self.assertTrue(self.call("stop")["paused"])
            self.assertFalse(self.call("start", "--query", "PWM")["capture_enabled"])
            self.assertTrue(self.call("resume")["capture_enabled"])

    def test_newer_stop_wins_during_remote_resume_check(self):
        self.call("start", "--query", "PWM")
        self.call("stop")
        flag = self.home / owner_session.PAUSE
        first = flag.read_bytes()
        head = self.store.head

        def overlap():
            self.assertTrue(self.call("stop")["paused"])
            return head()

        with patch.object(self.store, "head", side_effect=overlap), \
                self.assertRaisesRegex(Error, "changed during resume"):
            self.call("resume")
        self.assertNotEqual(first, flag.read_bytes())
        status = self.call("status", read=True)
        self.assertTrue(status["paused"])
        self.assertFalse(status["capture_enabled"])
        self.assertTrue(self.call("resume")["capture_enabled"])

    def test_binding_checks_and_activation_share_the_pause_lock(self):
        from contextlib import contextmanager

        inside = False
        original = owner_session._pause_lock
        write = owner_session._write_binding

        @contextmanager
        def monitored(home):
            nonlocal inside
            with original(home):
                inside = True
                try:
                    yield
                finally:
                    inside = False

        activation_pauses = []

        def check(home, grant):
            self.assertTrue(inside)
            activation_pauses.append(owner_session._paused(home))
            return write(home, grant)

        with patch.object(owner_session, "_pause_lock", monitored), \
                patch.object(owner_session, "_write_binding", check):
            self.assertTrue(self.call("start", "--query", "PWM")["capture_enabled"])
            self.call("stop")
            self.assertFalse(self.call("start", "--query", "PWM")["capture_enabled"])
            self.assertTrue(self.call("resume")["capture_enabled"])
        # Resume rechecks the binding before it removes the accepted pause.
        self.assertEqual(activation_pauses, [False, True])

    def test_unbound_local_resume_does_not_contact_remote_or_enable_capture(self):
        fresh = self.home / "fresh"
        with patch.dict(os.environ, POS_HOME=str(fresh)):
            with patch.object(owner_session, "Store", side_effect=AssertionError("unexpected network")):
                self.call("stop")
                with self.assertRaises(Error):
                    self.call("init")
                with self.assertRaises(Error):
                    self.call("resume", "--local-only", read=True)
                self.assertTrue(self.call("status")["paused"])
                local = self.call("resume", "--local-only")
                self.assertEqual(local, dict(schema="pos.owner-local/1", capture_enabled=False, paused=False,
                                             binding=None, remote_checked=False))
                self.assertEqual(self.call("status"), local)
                with self.assertRaises(Error):
                    self.call("resume", "--local-only")
            self.assertFalse((fresh / "registry.db").exists())
            self.assertFalse((fresh / owner_session.MARKER).exists())
            with patch.object(owner_session, "Store", return_value=Memory()):
                self.assertTrue(self.call("init")["changed"])
                self.assertFalse(self.call("status")["capture_enabled"])

    def test_legacy_empty_pause_and_no_offline_reactivation_of_bound_capture(self):
        flag = self.home / owner_session.PAUSE
        flag.touch(mode=0o600)
        self.assertFalse(self.call("start", "--query", "PWM")["capture_enabled"])
        self.assertTrue(self.call("resume")["capture_enabled"])
        flag.touch(mode=0o600)
        self.call("stop")
        generation = flag.read_bytes()
        self.assertTrue(generation)
        with patch.object(owner_session, "Store", side_effect=AssertionError("unexpected network")), \
                self.assertRaisesRegex(Error, "online resume"):
            self.call("resume", "--local-only")
        self.assertEqual(flag.read_bytes(), generation)
        self.assertFalse(self.call("status")["capture_enabled"])

    def test_failed_stop_replacement_preserves_previous_pause(self):
        self.call("stop")
        flag = self.home / owner_session.PAUSE
        previous = flag.read_bytes()
        with patch.object(os, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.call("stop")
        self.assertEqual(flag.read_bytes(), previous)
        self.assertFalse(list(self.home.glob(".owner-pause-*")))
        flag.write_bytes(b"unexpected")
        for args in (("stop",), ("resume",), ("resume", "--local-only")):
            with self.subTest(args=args), self.assertRaisesRegex(Error, "unexpected pause marker"):
                self.call(*args)
            self.assertEqual(flag.read_bytes(), b"unexpected")
