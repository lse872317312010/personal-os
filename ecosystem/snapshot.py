"""Local recovery copies of the POS index. Never sync, replace an index or start work."""
import hashlib
import os
import re
import sqlite3
import stat
import tempfile
import time
from contextlib import closing
from pathlib import Path

from . import attempts, checkpoint, jobs, node, resources, scheduling, snapshot_exits
from .core import Error, Registry, decode, digest, directory, encode, require, validate

SCHEMA = "pos.local-snapshot/1"
# Different names prevent a backup from being accidentally used as a live POS_HOME.
FILES = {"index.sqlite3": "registry.db", "catalog.json": "private.json"}
MANIFEST = "manifest.json"


def _owner(folder):
    info = folder.lstat()
    require(stat.S_ISDIR(info.st_mode), "expected a local directory", 4)
    if os.name == "posix":
        require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "owner-only directory required", 4)


def _tick(deadline):
    if time.monotonic() >= deadline:
        raise Error("snapshot time budget exhausted", 5)


def _file(path, deadline, target=None):
    require(stat.S_ISREG(path.lstat().st_mode), "expected a regular file", 4)
    sha = hashlib.sha256()
    count = 0
    with path.open("rb") as source:
        while True:
            _tick(deadline)
            part = source.read(1024 * 1024)
            if not part:
                break
            sha.update(part)
            count += len(part)
            if target is not None:
                target.write(part)
    return dict(size=count, sha256=sha.hexdigest())


def _sync(folder):
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _publish(folder, pairs):
    """Exclusive directory, no overwrites. Publish the manifest or held DB last."""
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise Error("destination already exists", 4) from exc
    for source, name in pairs:
        with source.open("rb+") as f:
            os.fsync(f.fileno())
        os.link(source, folder / name)
        _sync(folder)
    _sync(folder.parent)


def _audit(home, timeout, deadline):
    """Check physical integrity, record hashes, links, payloads and current task inputs."""
    reg = Registry(home, timeout, readonly=True)
    with closing(reg.db) as db:
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)
        require(db.execute("PRAGMA user_version").fetchone()[0] == 1 and
                [r[0] for r in db.execute("PRAGMA integrity_check")] == ["ok"],
                "index integrity check failed", 4)
        admissions = {}
        grants, decisions, revoked, starts = set(), set(), set(), set()
        recoveries, recovery_inputs = set(), set()
        for kind, ref in db.execute("SELECT kind,ref FROM records"):
            _tick(deadline)
            doc = reg.get(kind, ref)
            if kind == "asset":
                for parent in doc["dependencies"]:
                    reg.get("asset", parent)
                if doc["location"].startswith("pos:"):
                    reg.payload(ref)
            elif kind == "receipt":
                for asset in doc["artifacts"]:
                    reg.get("asset", asset)
            elif kind == "work.resume":
                admissions[ref] = doc["sha256"]
            elif kind == "work.recovery":
                recoveries.add(ref)
            elif kind == "node.control":
                require(doc["sha256"] == digest(encode(reg.get("node.policy", ref))),
                        "node control policy mismatch", 4)
            elif kind == "work.grant":
                grants.add(ref)
            elif kind == "work.grant-use":
                decisions.add(ref)
            elif kind == "work.grant-revoke":
                revoked.add(ref)
            elif kind == "work.start" and "checkpoint_grant" in doc:
                starts.add((doc["checkpoint_grant"], ref))
        submissions = set()
        for key, fingerprint, raw in db.execute("SELECT key,hash,response FROM requests"):
            _tick(deadline)
            reply = decode(raw)
            require(isinstance(key, str) and key.strip() and len(key) <= 128 and
                    re.fullmatch("[0-9a-f]{64}", fingerprint), "invalid stored request", 4)
            if isinstance(reply, dict) and "node_control_sha256" in reply:
                node.check_control_reply(key, fingerprint, reply)
            if isinstance(reply, dict) and "task_control_sha256" in reply:
                jobs.check_control_reply(key, fingerprint, reply)
            if fingerprint == jobs.RECOVER_FINGERPRINT:
                jobs.check_recovery(reg, key, fingerprint, reply, audit_inputs=recovery_inputs)
                recoveries.discard(jobs.recovery_ref(key))
            if isinstance(reply, dict) and reply.get("schema") == checkpoint.SCHEMA:
                result = checkpoint.status(reg, key=key)
                ref = result["grant"]["id"]
                require(ref in grants, "checkpoint grant mismatch", 4)
                grants.remove(ref)
                if result["state"] in ("claimed", "revoked"):
                    decisions.discard(ref)
                if result["state"] == "revoked":
                    revoked.discard(ref)
                if result["claimed_attempt"] is not None:
                    starts.discard((ref, result["claimed_attempt"]["id"]))
            elif isinstance(reply, dict) and reply.get("persisted") is True and "input" in reply:
                row = jobs.submission(reg, key, fingerprint, reply)
                jobs.latest_outcome(reg, row)
                submissions.add(row["id"])
            if isinstance(reply, dict) and reply.get("schema") == "pos.resume-admission/1":
                jobs.check_admission(key, fingerprint, reply, admissions.pop(reply["snapshot"], None))
        require(not admissions, "missing resume admission", 4)
        require(not recoveries, "missing lease recovery request", 4)
        if recovery_inputs:
            # Every job is required to have a checked submission below. Also
            # reject ambiguous matches without rescanning requests once per attempt.
            for fingerprint, in db.execute("SELECT hash FROM requests GROUP BY hash HAVING count(*)>1"):
                _tick(deadline)
                require(fingerprint not in recovery_inputs, "ambiguous recovery submission", 4)
        require(not (grants or decisions or revoked or starts), "orphan checkpoint record", 4)
        for job, in db.execute("SELECT id FROM jobs"):
            _tick(deadline)
            row = jobs.get(reg, job)
            spec = row["spec"]
            validate("task", spec)
            scheduling.require_pin(reg, spec)
            require(job in submissions and spec["id"] == job and
                    reg.get("asset", spec["input"])["sha256"] == row["checkpoint"],
                    "task input differs from checkpoint", 4)
        node.policy(reg)
        status = reg.status()
        return dict(records=status["records"], tasks=status["tasks"],
                    requests=db.execute("SELECT count(*) FROM requests").fetchone()[0])


def save(home, destination, timeout, *, record_exits=False):
    """Use the SQLite backup API, including committed WAL pages, with no source writes."""
    deadline = time.monotonic() + timeout
    _owner(home)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)
        overlay = home / "private.json"
        if overlay.exists() or overlay.is_symlink():
            with (stage / "private.json").open("xb") as out:
                original = _file(overlay, deadline, out)
        else:
            original = None
        reg = Registry(home, timeout, readonly=True)
        with closing(reg.db) as source, closing(sqlite3.connect(stage / "registry.db")) as target:
            source.backup(target, pages=64, progress=lambda *_: _tick(deadline), sleep=0.05)
            # The snapshot must stand alone even if the source uses WAL.
            require(target.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete",
                    "cannot seal index", 4)
        if record_exits:
            copy = Registry(stage, timeout, existing_only=True)
            with closing(copy.db), copy.db:
                require(not node._active(copy) and (jobs.paused_versions(copy) or jobs.first_queued(copy)),
                        "need an idle node with a pinned checkpoint or queue head", 4)
                snapshot_exits.capture(copy, home, node.policy(copy), lambda: _tick(deadline))
        current = _file(overlay, deadline) if overlay.exists() or overlay.is_symlink() else None
        require(current == original, "project overlay changed during backup", 4)
        counts = _audit(stage, timeout, deadline)
        pairs = [(stage / local, name) for name, local in FILES.items() if (stage / local).exists()]
        files = {name: _file(path, deadline) for path, name in pairs}
        manifest = dict(schema=SCHEMA, index_version=1, created_ms=time.time_ns() // 1_000_000,
                        counts=counts, files=files)
        raw = encode(manifest)
        (stage / MANIFEST).write_bytes(raw)
        _publish(destination, [*pairs, (stage / MANIFEST, MANIFEST)])
    return dict(saved=True, sha256=digest(raw), **manifest)


def check(folder, pin, deadline, stage=None):
    """Use only fixed file names and a separately retained manifest digest."""
    _owner(folder)
    require(re.fullmatch("[0-9a-f]{64}", pin), "expected a SHA-256 digest")
    path = folder / MANIFEST
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 65536, "invalid manifest", 4)
    raw = path.read_bytes()
    require(digest(raw) == pin, "wrong snapshot or manifest changed", 4)
    manifest = decode(raw)
    files = manifest["files"]
    require(set(manifest) == {"schema", "index_version", "created_ms", "counts", "files"} and
            manifest["schema"] == SCHEMA and manifest["index_version"] == 1 and
            type(files) is dict and {"index.sqlite3"} <= files.keys() <= FILES.keys(),
            "unsupported snapshot", 4)
    for name, expected in files.items():
        if stage is None:
            actual = _file(folder / name, deadline)
        else:
            with (stage / FILES[name]).open("xb") as out:
                actual = _file(folder / name, deadline, out)
        require(encode(actual) == encode(expected), "snapshot file has changed", 4)
    return dict(bytes_match=True, sha256=pin, **manifest)


def _unconfirmed(reg, deadline):
    """A settled worker from an older CLI may still be delivering its reply."""
    waiting = []
    watched = set(node.policy(reg)["watched"])
    for ref, start in reg.records("work.start", ""):
        _tick(deadline)
        if ref not in watched and resources.process_sample(start, home=reg.home)["present"] is not False:
            waiting.append(ref)
    return waiting


def restore(folder, pin, destination, timeout):
    """Quarantine a new local copy before making registry.db visible."""
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)
        report = check(folder, pin, deadline, stage)
        require(_audit(stage, timeout, deadline) == report["counts"], "snapshot counts differ", 4)
        reg = Registry(stage, timeout)
        with closing(reg.db) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                source = node.policy(reg)
                source_paused = source["paused"]
                binding = snapshot_exits.bind(reg, source, pin)
                active = [r[0] for r in db.execute(
                    "SELECT id FROM jobs WHERE state IN (?,?,?) ORDER BY id", attempts.ACTIVE)]
                for job in active:
                    _tick(deadline)
                    jobs.finish(reg, jobs.get(reg, job), "unknown",
                                "snapshot of active work: check the original outcome before rechecking")
                versions = jobs.paused_versions(reg)
                first = {}
                if not (source_paused or active) and snapshot_exits.complete_history(reg):
                    first = jobs.first_queued(reg)
                if binding:
                    require(not active and (versions or first), "ineligible exit evidence", 4)
                unconfirmed = _unconfirmed(reg, deadline) if versions or first else []
            held = node.control(reg, "pause", "hold-copy-" + pin)["policy"]
            require(held["paused"] and held == node.policy(reg), "restored node is not paused", 4)
            with db:
                reg._store("snapshot.restore", pin,
                           dict(sha256=pin, at_ms=jobs.now_ms(), reconciled=active,
                                source_paused=source_paused,
                                held_generation=held["generation"], paused_versions=versions,
                                unconfirmed=unconfirmed, **first, **({"exit_binding": binding} if binding else {})))
        counts = _audit(stage, timeout, deadline)
        require(not any(counts["tasks"].get(state) for state in (*attempts.ACTIVE, "queued")),
                "active work in restored copy", 4)
        pairs = [(stage / name, name) for name in ("private.json", "registry.db")
                 if (stage / name).exists()]
        _publish(destination, pairs)
    return dict(restored=True, sha256=pin, paused=True, reconciled=active, counts=counts)


def execute(args):
    if args.action == "check":
        return check(args.folder, args.sha256, time.monotonic() + args.timeout)
    require(not args.read_only, "read-only request", 4)
    if args.action == "save":
        return save(directory(True), args.folder, args.timeout, record_exits=args.record_exits)
    return restore(args.folder, args.sha256, args.to, args.timeout)
