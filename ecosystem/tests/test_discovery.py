"""Discovery by literal text or by membership in the matching projects."""
import json
import os
import shutil
import subprocess
import sys
from unittest.mock import patch

from ecosystem.cli import discover, dispatch, parser
from ecosystem.core import (PUBLIC_CATALOG_SHA256, ROOT, Catalog, Error, Registry,
                            decode, encode, public_catalog_digest, validate)
from ecosystem.tests.test_registry import Local, candidate


class Discovery(Local):
    def test_handoff_terms_distinguish_pinned_work_from_the_public_trial(self):
        catalog = Catalog(self.home, lookup_only=True)
        for term in ("接手", "接续", "原会话", "断点"):
            report = dispatch(catalog, parser().parse_args(["discover", "--query", term]))
            self.assertEqual(report["index"], "missing")
            self.assertIsNone(report["assets"])
            matches = {c["id"]: c for c in report["capabilities"]}
            self.assertIn("原权威索引", matches["pulse.verify"]["acceptance"])
            self.assertIn("合成", matches["pulse.portable"]["inputs"])
        historical = discover(catalog, "历史摘要", 10, 0)
        self.assertIn("离线核对历史进度", next(row["acceptance"] for row in historical["capabilities"]
                                        if row["id"] == "pulse.verify"))
        interrupted = discover(catalog, "断电", 10, 0)
        self.assertIn("另获授权", next(row["acceptance"] for row in interrupted["capabilities"]
                                   if row["id"] == "pulse.portable"))
        lean = discover(catalog, "ARM64", 10, 0)
        self.assertIn("portable check", next(row["environment"] for row in lean["capabilities"]
                                             if row["id"] == "pulse.portable"))
        saved = discover(catalog, "状态回复", 10, 0)
        self.assertIn("portable inspect", next(row["outputs"] for row in saved["capabilities"]
                                               if row["id"] == "pulse.portable"))
        fixed = discover(catalog, "固定执行端", 10, 0)
        self.assertIn("--expect-plan", next(row["permissions"] for row in fixed["capabilities"]
                                            if row["id"] == "pulse.portable"))

    def test_public_catalog_pin_matches_fully_validated_manifests(self):
        # Local constructs a regular Registry without a private overlay. Validate
        # every item even if the CLI would recognize this exact distribution.
        with patch("ecosystem.core.validate", wraps=validate) as validate_item:
            checked = Catalog(self.home)
        projects, caps = list(checked.projects.values()), list(checked.caps.values())
        self.assertEqual(validate_item.call_count, len(projects) + len(caps))
        self.assertTrue(projects and caps)
        self.assertEqual(public_catalog_digest(projects, caps, checked.intent), PUBLIC_CATALOG_SHA256)

    def test_only_unchanged_public_lookup_can_reuse_validation(self):
        root = self.home / "copy"
        for name in ("contracts", "catalog"):
            shutil.copytree(ROOT / name, root / name)
        with patch("ecosystem.core.ROOT", root), \
                patch("ecosystem.core.validate", side_effect=Error("validation required")):
            def needs_validator():
                with self.assertRaisesRegex(Error, "validation required"):
                    Catalog(self.home, lookup_only=True)

            self.assertEqual(Catalog(self.home, lookup_only=True).projects, self.reg.projects)
            with self.assertRaisesRegex(Error, "validation required"):
                Registry(self.home, readonly=True)
            for filename in ("catalog/projects", "catalog/capabilities", "catalog/intent",
                             "contracts/project.v1", "contracts/capability.v1"):
                path = root / (filename + ".json")
                original = path.read_bytes()
                doc = decode(original)
                if isinstance(doc, list):
                    doc.reverse()
                else:
                    doc["title"] = "changed"
                path.write_bytes(encode(doc))
                needs_validator()
                path.write_bytes(original)
            (self.home / "private.json").write_bytes(b"[]")
            needs_validator()

    def test_no_local_index_is_not_no_results(self):
        empty = self.home / "not-created"
        proc = subprocess.run([sys.executable, "pos", "discover", "--query", "QuantOs"],
                              env={**os.environ, "POS_HOME": str(empty)},
                              check=True, capture_output=True, timeout=20)
        report = json.loads(proc.stdout)["data"]
        self.assertEqual(report["schema"], "pos.discovery/1")
        self.assertEqual(report["index"], "missing")
        self.assertIsNone(report["assets"])
        self.assertFalse(empty.exists())
        self.assertEqual(report["projects"][0]["id"], "QuantOs")
        self.assertTrue(report["capabilities"])

        actual = self.cli("discover", "--query", "QuantOs")
        self.assertEqual(actual["index"], "available")
        self.assertEqual(actual["assets"], [])
        self.assertEqual(actual["projects"], report["projects"])

    def test_public_study_references_are_findable_with_no_index(self):
        catalog = Catalog(self.home / "missing", lookup_only=True)
        for term, skill, path in (("调节时间", "oeal.b1", "docs/OEAL_B1.md"),
                                  ("换机", "oeal.audit", "ecosystem/README.md"),
                                  ("audit-check", "oeal.audit", "ecosystem/README.md"),
                                  ("空仓", "quantos.costs", "docs/QUANTOS.md"),
                                  ("初始转速", "oeal.placement", "docs/PWM_PERIODIC.md")):
            with self.subTest(term=term):
                result = discover(catalog, term, 20, 0)
                self.assertEqual(result["index"], "missing")
                self.assertIsNone(result["assets"])
                notes = {row["id"]: row["acceptance"] for row in result["capabilities"]}
                self.assertIn(path + "#", notes[skill])
                anchor = notes[skill].split(path + "#", 1)[1]
                lines = (ROOT.parent / path).read_text(encoding="utf-8").splitlines()
                self.assertIn(anchor, {s.lstrip("# ").lower().replace(" ", "-")
                                       for s in lines if s.startswith("##")})
        self.assertFalse(catalog.home.exists())

    def test_separate_queries_are_equal_and_leave_snapshot_unchanged(self):
        with self.reg.db:
            self.reg.asset(candidate("quantos.costs", title="sample", project="QuantOs"))
        before = (self.home / "registry.db").read_bytes()
        report = self.cli("--read-only", "discover", "--query", "qUanTos")
        self.assertEqual(report["intent"], self.cli("--read-only", "intent"))
        self.assertFalse(report["more"])
        for key in ("projects", "capabilities", "assets"):
            self.assertEqual(report[key], self.cli("--read-only", key, "--query", "qUanTos"))
        self.assertEqual(report["assets"][0]["verification"], "candidate")
        self.assertEqual(before, (self.home / "registry.db").read_bytes())

    def test_distinct_lengths_use_same_offset_and_indicate_more(self):
        with self.reg.db:
            for n in range(3):
                self.reg.asset(candidate("test-" + str(n), title="QUANTOS"))
        def query(offset):
            return dispatch(self.reg, parser().parse_args(["discover", "--query", "QuantOs",
                                                           "--limit", "1", "--offset", str(offset)]))
        pages = [query(i) for i in range(3)]
        available = self.cli("capabilities", "--query", "QuantOs")
        for i, page in enumerate(pages):
            self.assertEqual(page["capabilities"], available[i:i+1])
            self.assertEqual("capabilities" in page["more"], i + 1 < len(available))
            self.assertEqual("assets" in page["more"], i < 2)
        self.assertEqual(pages[1]["projects"], [])
        self.assertEqual([p["assets"][0]["id"] for p in pages], ["test-0", "test-1", "test-2"])

    def test_literal_search_never_runs_manifest_or_reads_body(self):
        with self.reg.db:
            self.reg.asset(candidate("literal", title="100%[_]", location="manual:do-not-open"))
        args = parser().parse_args(["discover", "--query", "%[_]"])
        with patch.object(self.reg, "payload", side_effect=AssertionError("unexpected payload")), \
                patch.object(subprocess, "run", side_effect=AssertionError("unexpected tool call")):
            self.assertEqual(dispatch(self.reg, args)["assets"][0]["id"], "literal")
        self.assertEqual(self.cli("discover", "--query", "%wildcard%")["assets"], [])

    def test_missing_index_still_requires_valid_overlay_and_query(self):
        bad = self.home / "bad"
        bad.mkdir()
        (bad / "private.json").write_bytes(encode([dict(id="invalid")]))
        with self.assertRaises(Error):
            Catalog(bad)
        for flags in ([], ["--query", " "], ["--query", "q" * 257],
                      ["--query", "x", "--limit", "101"], ["--query", "x", "--offset", "-1"]):
            with self.assertRaises(Error):
                dispatch(self.reg, parser().parse_args(["discover", *flags]))

    def test_corrupt_index_or_record_never_reported_as_missing(self):
        with self.reg.db:
            self.reg.asset(candidate("quantos"))
            self.reg.db.execute("UPDATE records SET digest='broken' WHERE kind='asset'")
        self.cli("discover", "--query", "QuantOs", code=4)
        broken = self.home / "broken"
        broken.mkdir(mode=0o700)
        (broken / "registry.db").write_bytes(b"invalid database")
        proc = subprocess.run([sys.executable, "pos", "discover", "--query", "QuantOs"],
                              env={**os.environ, "POS_HOME": str(broken)},
                              capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 5)
        self.assertFalse(json.loads(proc.stdout)["ok"])

    def test_project_role_finds_only_owned_assets_and_capabilities(self):
        with self.reg.db:
            self.reg.asset(candidate("opaque", project="QuantOs"))
            self.reg.asset(candidate("red-herring", title="量化 QuantOs"))
        before = (self.home / "registry.db").read_bytes()
        result = self.cli("--read-only", "discover", "--project", "回测")
        self.assertEqual(result["match"], "project")
        self.assertEqual(result["query"], "回测")
        self.assertEqual([p["id"] for p in result["projects"]], ["QuantOs"])
        self.assertEqual([c["id"] for c in result["capabilities"]],
                         [c["id"] for c in self.reg.caps.values() if c["project"] == "QuantOs"])
        self.assertEqual([a["id"] for a in result["assets"]], ["opaque"])
        self.assertEqual(self.cli("discover", "--query", "量化")["assets"][0]["id"], "red-herring")
        self.assertEqual((self.home / "registry.db").read_bytes(), before)

    def test_project_links_are_resolved_before_pagination(self):
        with self.reg.db:
            self.reg.asset(candidate("first", project="local-motion-comic"))
            self.reg.asset(candidate("second", project="android-pocket-nas"))
            self.reg.asset(candidate("third", project="android-pocket-nas"))
        def page(offset):
            return dispatch(self.reg, parser().parse_args(["discover", "--project", "成片", "--limit",
                                                           "1", "--offset", str(offset)]))
        with patch.object(self.reg, "payload", side_effect=AssertionError("unexpected payload")), \
                patch.object(subprocess, "run", side_effect=AssertionError("unexpected tool call")):
            pages = [page(i) for i in range(3)]
        self.assertEqual([p["assets"][0]["id"] for p in pages], ["first", "second", "third"])
        self.assertEqual([p["more"] for p in pages],
                         [["projects", "capabilities", "assets"], ["assets"], []])
        self.assertEqual(pages[-1]["projects"], [])
        self.assertEqual(pages[-1]["capabilities"], [])

    def test_project_terms_exclude_protocol_urls_and_undeclared_actions(self):
        for term, ids in (("pos", {"personal-os"}), ("V2.0", {"personal-os"}),
                          ("oEaL", {"open-engineering-agent-lab"}),
                          ("github.com", set()), ("[%_]", set()),
                          ("微信", {"wechat-ext", "WeChat-AI-AutoReply"})):
            result = dispatch(self.reg, parser().parse_args(["discover", "--project", term]))
            self.assertEqual({p["id"] for p in result["projects"]}, ids)
            if term == "V2.0":
                project, = result["projects"]
                self.assertEqual(project["entry"], project["repository"] + "/blob/" +
                                 project["version"] + "/README.md")
            if term == "微信" or not ids:
                self.assertEqual(result["capabilities"], [])
        for flags in (["--project", " "], ["--project", "x" * 257],
                      ["--project", "POS", "--query", "QuantOs"]):
            with self.assertRaises(Error):
                dispatch(self.reg, parser().parse_args(["discover", *flags]))

    def test_project_filter_never_claims_missing_or_corrupt_history_is_empty(self):
        empty = self.home / "missing"
        proc = subprocess.run([sys.executable, "pos", "discover", "--project", "接单"],
                              env={**os.environ, "POS_HOME": str(empty)},
                              check=True, capture_output=True, timeout=20)
        report = json.loads(proc.stdout)["data"]
        self.assertEqual(report["projects"][0]["id"], "embedded-project-pipeline")
        self.assertIsNone(report["assets"])
        self.assertEqual(report["index"], "missing")
        self.assertFalse(empty.exists())
        with self.reg.db:
            self.reg.asset(candidate("broken", project="QuantOs"))
            self.reg.db.execute("UPDATE records SET digest='broken' WHERE kind='asset'")
        self.cli("discover", "--project", "量化", code=4)
