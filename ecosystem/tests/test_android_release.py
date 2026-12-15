"""Local release projections. Synthetic plumbing checks and an opt-in native replay."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from ecosystem.core import Error, decode, digest, encode
from ecosystem.tests.test_registry import Local
from integrations import android_release as android


@unittest.skipUnless(sys.version_info >= (3, 11), "native file_digest needs Python 3.11")
class Android(Local):
    def setUp(self):
        super().setUp()
        self.files = self.home / "release"
        self.files.mkdir()
        self.xml = self.home / "report.xml"
        self.xml.write_bytes(b"mock-report")
        self.data = dict(schema="synthetic", deviceValidation="not_established")
        self.apk = self.files / "AndroidAutomation-milestone.apk"
        self.apk.write_bytes(b"synthetic apk")
        (self.files / "AndroidAutomation.js").write_bytes(b"sample")
        (self.files / "android-framework.json").write_bytes(encode(self.data) + b"\n")
        hashes = "".join(digest(p.read_bytes()) + "  " + p.name + "\n" for p in self.files.iterdir())
        (self.files / "SHA256SUMS").write_bytes(hashes.encode())
        self.report = dict(schema="milestone-consistency.v1", status="consistent", commit=android.REV,
                           apkSha256=digest(self.apk.read_bytes()), scriptSha256=digest(b"sample"),
                           deviceValidation="not_established", signatureGate="separate_apksigner_check")
        self.mismatch = False
        sources = {name: digest(b"mock") for name in android.SOURCES}
        for change in (patch.multiple(android, CHECKSUMS=digest(hashes.encode()), SOURCES=sources,
                                      JUNIT=digest(self.xml.read_bytes())),
                       patch.object(android, "blob", return_value=b"mock")):
            change.start()
            self.addCleanup(change.stop)
        self.invoke = patch.object(android, "native", side_effect=self.fake)
        self.native = self.invoke.start()
        self.addCleanup(self.invoke.stop)

    def fake(self, root, timeout, command, *args):
        if command == "verify-milestone.py":
            return encode(self.report)
        self.assertEqual(command, "verify-android-results.py")
        data = {} if self.mismatch else self.data
        (root / "rebuilt.json").write_bytes(encode(data) + b"\r\n")
        return b""

    def verify(self, junit=None):
        return android.verify(self.home, self.files, 2, junit)

    def test_local_scope_idempotence_and_optional_evidence(self):
        saved = self.verify()
        first = android.register(self.reg, saved, "one")
        self.assertEqual(android.register(self.reg, self.verify(), "one"), first)
        self.assertNotIn("junit", self.reg.payload(first["asset"]))
        richer = self.verify(self.xml)
        with self.assertRaises(Error):
            android.register(self.reg, richer, "one")
        next_result = android.register(self.reg, richer, "two")
        self.assertNotEqual(next_result["asset"], first["asset"])
        self.assertTrue(self.reg.payload(next_result["asset"])["junit"]["matches_after_lf"])
        for result in (first, next_result):
            record = self.reg.get("asset", result["asset"])
            receipt = self.reg.get("receipt", result["receipt"])
            self.assertEqual((record["verification"], record["sharing"]), ("candidate", "local-only"))
            self.assertEqual((receipt["scope"], receipt["verification"]), ("sample", "pending"))
        self.assertNotIn(b"mock-report", (self.home / "registry.db").read_bytes())

    def test_refuse_replaced_binary_inventory_or_verifier(self):
        extra = self.files / "private"
        extra.write_bytes(b"unused")
        with self.assertRaises(Error):
            self.verify()
        extra.unlink()
        with patch.object(android, "blob", return_value=b"different"), self.assertRaises(Error):
            self.verify()
        self.apk.write_bytes(b"modified")
        with self.assertRaises(Error):
            self.verify()
        (self.files / "SHA256SUMS").write_bytes(b"changed as well")
        with self.assertRaises(Error):
            self.verify()
        self.native.assert_not_called()

    def test_no_device_promotion_or_silent_drop_of_failed_xml(self):
        self.mismatch = True
        with self.assertRaises(Error):
            self.verify(self.xml)
        self.xml.write_bytes(b"unreviewed")
        with self.assertRaises(Error):
            self.verify(self.xml)
        self.report["deviceValidation"] = "passed"
        with self.assertRaises(Error):
            self.verify()
        self.assertFalse(self.reg.status()["records"])

    def test_no_index_on_cli_rejection(self):
        target = self.home / "absent"
        proc = subprocess.run([sys.executable, "integrations/android_release.py", "--project",
                               str(self.home), "--release", str(self.files), "--key", "test"],
                              capture_output=True, timeout=20, env={**os.environ, "POS_HOME": str(target)})
        self.assertEqual(proc.returncode, 4, proc)
        self.assertFalse(decode(proc.stdout)["ok"])
        self.assertFalse(target.exists())


@unittest.skipUnless(all(os.getenv(key) for key in ("ANDROID_AUTOMATION_ROOT", "ANDROID_MILESTONE",
                                                    "ANDROID_JUNIT")) and sys.version_info >= (3, 11),
                     "opt-in public Android milestone and original JUnit XML")
class NativeAndroid(Local):
    def test_pinned_milestone_and_native_framework_evidence(self):
        root, release, xml = (Path(os.environ[key]) for key in
                              ("ANDROID_AUTOMATION_ROOT", "ANDROID_MILESTONE", "ANDROID_JUNIT"))
        proof = android.verify(root, release, 30, xml)
        ref = android.register(self.reg, proof, "framework")["asset"]
        report = self.reg.payload(ref)["framework"]
        self.assertEqual((report["testCount"], report["emulatorApi"]), (11, 30))
        self.assertFalse(report["productionAdapterValidated"])
        self.assertEqual(report["deviceValidation"], "not_established")
        self.assertTrue(proof["junit"]["matches_after_lf"])
        broken = self.home / "changed.xml"
        broken.write_bytes(xml.read_bytes() + b" ")
        with self.assertRaises(Error):
            android.verify(root, release, 30, broken)
