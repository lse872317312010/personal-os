"""Check one reviewed Android milestone locally. No device, APK execution or network."""
import hashlib
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem.archive import blob
from ecosystem.cli import Parser, respond
from ecosystem.core import Registry, decode, digest, directory, encode, require

PROJECT = "android-automation"
REV = "cc30d3e56fe20170c1819104fe9e8e40d9edcd39"
CHECKSUMS = "cfc89608cdde648c812f26c5e1b26fcdb56971aa5ea52a439e4fef890bd9a6a5"
JUNIT = "d0211fa6e9ab4faa4943eec7cc0981ecc351e84a5e264450a89b62fb6353347d"
SOURCES = {
    "tool/verify-milestone.py": "aaccf6e0650b16312477e088ae71ab2bc83e3550599e3ebe59bd75ffaf0608b9",
    "tool/verify-android-results.py": "630b4711549d77d6559504855007a8260affd430288d56f457e154f02a348383",
    "dist/AndroidAutomation.js": "1625fbcffb614e8f177e0abe9e668d3c97d91a740f2a9ab1604247c367f9cd8c",
}
SCOPE = "仅核对公开预发布包及 API 30 模拟器框架回执。未运行 APK，未验签、验证生产适配器或 Redmi 真机。"


def copy_pinned(source, target, expected, limit):
    """Give the native verifier an immutable input selection in a private scratch directory."""
    def local(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    require(stat.S_ISREG(source.lstat().st_mode), "expected a regular file", 4)
    checksum = hashlib.sha256()
    with open(source, "rb", opener=local) as src, target.open("xb") as dst:
        require(stat.S_ISREG(os.fstat(src.fileno()).st_mode), "expected a regular file", 4)
        while chunk := src.read(1024 * 1024):
            limit -= len(chunk)
            require(limit >= 0, "file too large", 4)
            checksum.update(chunk)
            dst.write(chunk)
    require(checksum.hexdigest() == expected, "unexpected release bytes", 4)


def native(root, timeout, *arguments):
    proc = subprocess.run([sys.executable, "-IBS", *arguments], cwd=root,
                          capture_output=True, timeout=timeout)
    require(proc.returncode == 0, "Android evidence validation failed", 4)
    return proc.stdout


def verify(project, release, timeout, junit=None):
    require(sys.version_info >= (3, 11), "native verifier requires Python 3.11 or newer")
    require(release.is_dir() and not release.is_symlink(), "expected local release directory", 4)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        files = root / "release"
        files.mkdir()
        copy_pinned(release / "SHA256SUMS", files / "SHA256SUMS", CHECKSUMS, 4096)
        # Parse only the reviewed, digest-pinned list. The tag alone can change.
        lines = (files / "SHA256SUMS").read_text(encoding="ascii").splitlines()
        hashes = {name: sha for sha, name in (line.split("  ") for line in lines)}
        require({p.name for p in release.iterdir()} == {*hashes, "SHA256SUMS"},
                "unexpected release inventory", 4)
        for name, sha in hashes.items():
            copy_pinned(release / name, files / name, sha, 64 * 1024 * 1024)
        for path, sha in SOURCES.items():
            raw = blob(project, REV, path, timeout)
            require(digest(raw) == sha, "unexpected Android project file", 4)
            (root / Path(path).name).write_bytes(raw)
        result = decode(native(root, timeout, "verify-milestone.py", "--directory", "release",
                               "--commit", REV, "--source-bundle", "AndroidAutomation.js"))
        expected = dict(schema="milestone-consistency.v1", status="consistent", commit=REV,
                        apkSha256=hashes["AndroidAutomation-milestone.apk"],
                        scriptSha256=hashes["AndroidAutomation.js"],
                        deviceValidation="not_established", signatureGate="separate_apksigner_check")
        require(encode(result) == encode(expected), "unexpected native verification scope", 4)
        report = (files / "android-framework.json").read_bytes()
        evidence = dict(schema="pos.android-framework/1", checksums_sha256=CHECKSUMS,
                        native=result, framework=decode(report), conditions=SCOPE)
        if junit is not None:
            (root / "junit").mkdir()
            copy_pinned(junit, root / "junit/report.xml", JUNIT, 65536)
            native(root, timeout, "verify-android-results.py", "--results", "junit",
                   "--bundle", "AndroidAutomation.js", "--commit", REV, "--api", "30",
                   "--output", "rebuilt.json")
            # The project's text-mode JSON writer emits CRLF on Windows.
            require((root / "rebuilt.json").read_bytes().replace(b"\r\n", b"\n") == report,
                    "framework receipt differs from JUnit", 4)
            evidence["junit"] = dict(run=48978862437, sha256=JUNIT, matches_after_lf=True)
        return evidence


def register(reg, evidence, key):
    project = reg.projects[PROJECT]
    require(project["version"] == REV and project["level"] in ("L2", "L3"),
            "unexpected Android project revision", 4)

    def insert():
        ref = reg._projection("android.framework", PROJECT, "evidence", "Android 模拟器框架回执核对",
                              REV + ":android-framework.json", SCOPE, [], evidence)
        receipt = dict(schema="pos.receipt/1", id="android-" + digest(encode(key)),
                       capability="android.framework", node="local", version=REV, attempt=1,
                       execution="completed", verification="pending", scope="sample",
                       result="本地对账完成，真机待验", artifacts=[ref], failure=None,
                       unknowns=["APK 签名和签发者身份", "生产适配器、真机与实际执行结果"])
        return dict(asset=ref, receipt=reg.receipt(receipt), conditions=SCOPE)

    return reg.transaction(key, ["android.framework/1", REV, evidence], insert)


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--junit", type=Path, help="also check the original API 30 JUnit XML")
    parser.add_argument("--timeout", type=int, default=30, help="seconds per subprocess or DB lock")
    parser.add_argument("--key", help="also register a local candidate with this idempotency key")
    args = parser.parse_args()
    require(1 <= args.timeout <= 300, "timeout must be 1..300")
    evidence = verify(args.project, args.release, args.timeout, args.junit)
    if args.key is None:
        return evidence
    reg = Registry(directory(), timeout=args.timeout)
    try:
        return register(reg, evidence, args.key)
    finally:
        reg.db.close()


if __name__ == "__main__":
    sys.exit(respond(main))
