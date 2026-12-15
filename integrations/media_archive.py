"""Compare an explicitly selected local export, Pocket NAS reports and a restored pair."""
import hashlib
import os
import re
import stat
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosystem.cli import Parser, respond
from ecosystem.core import Error, Registry, decode, digest, directory, encode, require

STUDIO = "local-motion-comic"
DRIVE = "android-pocket-nas"
ASSEMBLY = "060a05a90265f9cd0deb8f0ecf0e2b0650c64042"
VERIFY = "7b1ada069d4e4e50f0330de957f22634dc8b3cc4"
FILES = ("episode.mp4", "episode.srt")
EXPORT = "指定分镜中的声明参数和本地导出摘要。未验证渲染来源、画质或字幕内容。"
COPY = "本地原件、指定回读报告和取回文件逐项对账。未认证设备、持久性或发布权。"


def inspect(path, deadline, *, limit=None):
    """Hash media as a stream. Only small, explicit metadata files are parsed."""
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and (limit is None or 0 < before.st_size <= limit),
            "expected a regular file within size limits", 4)
    sha = hashlib.sha256()
    raw = bytearray()
    count = 0

    def unchanged(first, last):
        require(os.path.samestat(first, last) and last.st_size == first.st_size and
                last.st_mtime_ns == first.st_mtime_ns and last.st_ctime_ns == first.st_ctime_ns,
                "file changed while reading", 4)

    def local(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    with open(path, "rb", opener=local) as stream:
        # Windows path and descriptor stat use different metadata APIs. Compare
        # each with its own before/after sample, retaining the POSIX cross-check.
        opened = os.fstat(stream.fileno())
        require(stat.S_ISREG(opened.st_mode) and opened.st_size == before.st_size,
                "file changed before reading", 4)
        if os.name == "posix":
            unchanged(before, opened)
        unchanged(before, path.lstat())
        while True:
            if time.monotonic() >= deadline:
                raise Error("read budget expired", 5)
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            count += len(chunk)
            require(count <= before.st_size, "file grew during read", 4)
            sha.update(chunk)
            if limit is not None:
                raw.extend(chunk)
        unchanged(opened, os.fstat(stream.fileno()))
    unchanged(before, path.lstat())
    require(count == before.st_size, "incomplete read", 4)
    info = dict(name=path.name, size_bytes=count, sha256=sha.hexdigest())
    return (info, decode(raw)) if limit is not None else info


def declared(path, deadline):
    meta, timeline = inspect(path, deadline, limit=2_000_000)
    size, fps, shots = timeline["size"], timeline["fps"], timeline["shots"]
    require(type(size) is list and len(size) == 2 and
            all(type(n) is int and 1 <= n <= 16384 for n in size)
            and type(fps) is int and 1 <= fps <= 240
            and type(shots) is list and 1 <= len(shots) <= 4096, "unsupported timeline")
    recipe = []
    for shot in shots:
        motion, frames = shot["motion"], shot["frames"]
        require(motion in ("hold", "push", "pan", "h3", "draw") and
                type(frames) is int and 0 < frames <= 10**7, "unsupported shot")
        # Never resolve source, audio or prompt fields.
        recipe.append(dict(motion=motion, frames=frames))
    return dict(timeline_sha256=meta["sha256"], size=size, fps=fps, shots=recipe)


def exported(folder, deadline, names=FILES):
    require(folder.is_dir() and not folder.is_symlink(), "expected a local export directory", 4)
    files = [inspect(folder / name, deadline) for name in names]
    require(files[0]["size_bytes"] > 0, "empty media", 4)
    return files


def validate_reports(reports, files):
    """Bind each exported role to the exact local name chosen by Pocket NAS."""
    require(type(reports) is list and len(reports) == len(FILES), "incomplete report set", 4)
    require(type(files) is list and [f["name"] for f in files] == list(FILES),
            "unexpected media pair", 4)
    attempts = set()
    expected = []
    for report, item in zip(reports, files, strict=True):
        attempt = report["attempt"]
        require(isinstance(attempt, str) and re.fullmatch("[0-9a-f]{32}", attempt) and
                attempt not in attempts, "missing or repeated upload attempt", 4)
        attempts.add(attempt)
        # The fixed export names are short, so drive_names.numbered_name never
        # needs its long-name fallback. The number is independent for each file.
        stem, suffix = item["name"].rsplit(".", 1)
        name = report["name"]
        require(isinstance(name, str) and len(name) <= 255 and
                (name == item["name"] or
                 re.fullmatch(rf"{stem} \([1-9][0-9]*\)\.{suffix}", name)),
                "unexpected Pocket NAS filename", 4)
        target = dict(item, name=name)
        require(encode(report) == encode(dict(**target, attempt=attempt, contents_verified=True)),
                "readback report does not match file", 4)
        expected.append(target)
    return expected


def _readback(restored, expected, deadline, reported_names):
    names = tuple(item["name"] for item in expected)
    require(names == FILES or reported_names,
            "numbered copy: confirm the report names and use --reported-names", 4)
    files = exported(restored, deadline, names)
    require(encode(files) == encode(expected), "different export version", 4)
    return files


def _receipt(key, ref, parent):
    return dict(schema="pos.receipt/1", id="media-" + digest(encode(key)),
                capability="media.readback", node="local", version=VERIFY, attempt=1,
                execution="completed", verification="pending", scope="sample",
                result="两项本地文件摘要、长度与给定回读报告一致", artifacts=[ref, parent],
                failure=None, unknowns=["报告来源与实际设备", "长期可用性", "创作及发布验收"])


def _request(media, proof):
    return ["media.readback/1", ASSEMBLY, VERIFY, media, proof]


def register(reg, timeline, original, restored, reports, key, deadline, *, reported_names=False):
    for project, rev in ((STUDIO, ASSEMBLY), (DRIVE, VERIFY)):
        require(reg.projects[project]["version"] == rev and
                reg.projects[project]["level"] in ("L2", "L3"), "unexpected project revision", 4)
    require(reports.is_dir() and not reports.is_symlink(), "expected local reports", 4)
    plan = declared(timeline, deadline)
    files = exported(original, deadline)
    checks = [inspect(reports / (name + ".verify.json"), deadline, limit=8192)[1] for name in FILES]
    expected = validate_reports(checks, files)
    copies = _readback(restored, expected, deadline, reported_names)
    require(all(not (original / name).samefile(restored / copy["name"])
                for name, copy in zip(FILES, copies, strict=True)),
            "expected a distinct byte-identical restored pair", 4)
    media = dict(schema="pos.media-export/1", declared=plan, files=files)
    proof = dict(schema="pos.media-readback/1", reports=checks)

    def insert():
        parent = reg._projection("media.export", STUDIO, "workflow", "分镜参数及成片和字幕摘要",
                                 ASSEMBLY + ":assemble.py", EXPORT, [], media)
        ref = reg._projection("media.readback", DRIVE, "evidence", "成片与字幕的取回核对",
                              VERIFY + ":scripts/drive_verify.py", COPY, [parent], proof)
        receipt = _receipt(key, ref, parent)
        return dict(asset=ref, export=parent, receipt=reg.receipt(receipt))

    return reg.transaction(key, _request(media, proof), insert)


def _stored(reg, ref):
    def read(address, name, project, source, scope):
        doc = reg.get("asset", address)
        require(doc["id"] == name and doc["project"] == project and doc["source"] == source and
                doc["conditions"] == scope and doc["verification"] == "candidate",
                "wrong media reference", 4)
        return reg.payload(address), doc["dependencies"]

    proof, parents = read(ref, "media.readback", DRIVE, VERIFY + ":scripts/drive_verify.py", COPY)
    require(len(parents) == 1 and proof["schema"] == "pos.media-readback/1", "missing export", 4)
    media, inputs = read(parents[0], "media.export", STUDIO, ASSEMBLY + ":assemble.py", EXPORT)
    require(not inputs and media["schema"] == "pos.media-export/1", "invalid export", 4)
    expected = validate_reports(proof["reports"], media["files"])
    return parents[0], media, proof, expected


def status(reg, key):
    """Recover the exact pair of upload attempts without reading or transferring files."""
    require(isinstance(key, str) and key.strip() and len(key) <= 128, "invalid key")
    with reg.db:
        reg.db.execute("BEGIN")
        row = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
        require(row, "unknown media registration", 3)
        saved = decode(row["response"])
        require(type(saved) is dict and saved.keys() == {"asset", "export", "receipt"} and
                all(isinstance(v, str) for v in saved.values()), "expected a media registration", 4)
        ref = saved["asset"]
        parent, media, proof, _ = _stored(reg, ref)
        require(saved["export"] == parent and row["hash"] == digest(encode(_request(media, proof))),
                "media request mismatch", 4)
        receipt = reg.get("receipt", saved["receipt"])
        require(encode(receipt) == encode(_receipt(key, ref, parent)), "media receipt mismatch", 4)
        return dict(schema="pos.media-status/1", registration=saved, receipt=receipt,
                    reports=proof["reports"], rechecked="stored_metadata",
                    bytes_match=None, device_verified=False)


def review(reg, ref, restored, deadline, *, reported_names=False):
    parent, media, _, expected = _stored(reg, ref)
    files = _readback(restored, expected, deadline, reported_names)
    return dict(asset=ref, export=parent, files=files, declared=media["declared"],
                bytes_match=True, device_verified=False, verification="candidate")


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=60)
    sub = parser.add_subparsers(dest="command", required=True)
    save = sub.add_parser("register")
    for name in ("timeline", "original", "restored", "reports"):
        save.add_argument("--" + name, type=Path, required=True)
    save.add_argument("--key", required=True)
    read = sub.add_parser("review")
    read.add_argument("ref")
    read.add_argument("--restored", type=Path, required=True)
    for cmd in (save, read):
        cmd.add_argument("--reported-names", action="store_true",
                         help="Read the exact Pocket NAS copy names from the verified report pair")
    lookup = sub.add_parser("status", help="Find the original upload attempts by registration key")
    lookup.add_argument("--key", required=True)
    args = parser.parse_args()
    require(1 <= args.timeout <= 300, "timeout must be 1..300")
    deadline = time.monotonic() + args.timeout
    readonly = args.command in ("review", "status")
    reg = Registry(directory(readonly), timeout=args.timeout, readonly=readonly)
    try:
        if args.command == "status":
            return status(reg, args.key)
        if args.command == "review":
            return review(reg, args.ref, args.restored, deadline, reported_names=args.reported_names)
        return register(reg, args.timeline, args.original, args.restored, args.reports,
                        args.key, deadline, reported_names=args.reported_names)
    finally:
        reg.db.close()


if __name__ == "__main__":
    sys.exit(respond(main))
