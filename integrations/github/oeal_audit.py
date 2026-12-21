"""Offline verification of indexed OEAL Git objects. Never check out or persist file data."""
import hashlib
import re
import subprocess
import threading
from collections import Counter, defaultdict
from contextlib import contextmanager
from time import monotonic
from urllib.parse import unquote

from ecosystem.archive import git, git_call
from ecosystem.core import require
from .oeal_index import MAX_TEXT, PROJECT, check_manifest, release_manifest
from .oeal_selection import scan


def _locate(repo, by_commit, timeout, record_result):
    """Resolve regular files by exact tree entry, once per source commit."""
    by_blob = defaultdict(list)
    if not by_commit:
        return by_blob
    require(repo.is_dir(), "local repository missing", 3)
    require(not git(repo, timeout, "rev-parse", "--show-prefix").strip(), "use repository root")
    raw = subprocess.run(**git_call(repo, "cat-file", "--batch-check"),
                         input=b"".join(c.encode() + b"\n" for c in by_commit),
                         capture_output=True, check=True, timeout=timeout).stdout.splitlines()
    require(len(raw) == len(by_commit), "incomplete Git commit lookup", 5)
    for (commit, group), header in zip(by_commit.items(), raw):
        if header.split()[:2] != [commit.encode(), b"commit"]:
            for record in group:
                record_result("unavailable_commit", record)
            continue
        try:
            tree = git(repo, timeout, "ls-tree", "-rz", commit)
        except subprocess.CalledProcessError:
            for record in group:
                record_result("unavailable_tree", record)
            continue
        files = {}
        for entry in tree.split(b"\0"):
            if entry.startswith((b"100644 blob ", b"100755 blob ")):
                meta, name = entry.split(b"\t", 1)
                files[name] = meta.split()[-1]
        for record in group:
            path = record[1]["location"][4:].encode()
            oid = files.get(path)
            if oid is None:
                record_result("missing_or_nonregular_file", record)
            else:
                by_blob[oid].append(record)
    return by_blob


def _measure(child, oid):
    """Request one raw blob at a time to keep both pipes bounded."""
    require(re.fullmatch(b"[0-9a-f]{40}", oid), "invalid OEAL blob ID", 4)
    child.stdin.write(oid + b"\n")
    child.stdin.flush()
    header = child.stdout.readline(256).split()
    if header == [oid, b"missing"]:
        return None, 0, "unavailable_blob"
    require(len(header) == 3 and header[:2] == [oid, b"blob"] and header[2].isdigit(),
            "incomplete Git object header", 5)
    size = remaining = int(header[2])
    checksum = hashlib.sha256()
    first = b""
    while remaining:
        block = child.stdout.read(min(remaining, 1024 * 1024))
        require(block, "incomplete Git object", 5)
        if remaining == size:
            first = block
        checksum.update(block)
        remaining -= len(block)
    require(child.stdout.read(1) == b"\n", "incomplete Git object framing", 5)
    if first.startswith(b"version https://git-lfs.github.com/spec/"):
        return None, size, "lfs_pointer"
    if size > MAX_TEXT:
        kind = "large"
    else:
        try:
            first.decode("utf-8")
            kind = "binary" if b"\0" in first else "text"
        except UnicodeDecodeError:
            kind = "binary"
    return checksum.hexdigest(), size, kind


@contextmanager
def _batch(repo, timeout):
    with subprocess.Popen(**git_call(repo, "cat-file", "--batch"), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        try:
            yield child
            child.stdin.close()
            require(child.wait() == 0, "incomplete Git audit or timeout", 5)
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()
            timer.join()


def _verify(repo, by_blob, timeout, record_result):
    matched = Counter()
    total_bytes = checked = processed = 0
    pending = iter(by_blob.items())
    while processed < len(by_blob):
        with _batch(repo, timeout) as child:
            # --timeout is per subprocess. Retire a healthy batch between files
            # with headroom for a final large object, even on a slow disk.
            rotate = monotonic() + timeout / 2
            for oid, group in pending:
                actual, size, kind = _measure(child, oid)
                processed += 1
                total_bytes += size
                checked += kind != "unavailable_blob"
                for record in group:
                    if actual is None:
                        record_result(kind, record)
                    elif actual != record[1]["sha256"]:
                        record_result("sha256_mismatch", record)
                    else:
                        matched[kind] += 1
                        record_result("matched", record)
                if monotonic() >= rotate:
                    break
    return matched, checked, total_bytes


def _releases(groups, files, record_result):
    # Only open explicit file arguments. Never interpret an indexed URL as a local path.
    paths = {path.name: path for path in files}
    require(len(paths) == len(files), "duplicate release file name")
    require(paths.keys() <= groups.keys(), "no selected release with that file name")
    matched = measured = 0
    for name, group in groups.items():
        if name not in paths:
            for record in group:
                record_result("release_unchecked", record)
            continue
        path = paths[name]
        require(path.is_file() and not path.is_symlink(), "regular release file required", 3)
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)
                measured += len(block)
        for record in group:
            if checksum.hexdigest() == record[1]["sha256"]:
                matched += 1
                record_result("matched", record)
            else:
                record_result("release_sha256_mismatch", record)
    return matched, measured


def audit(reg, repo, filters, expected, timeout, release_files, *, report=False):
    info, records, _ = scan(reg, PROJECT, filters, expected=expected)
    by_commit = defaultdict(list)
    releases = defaultdict(list)
    issues = Counter()
    examples = defaultdict(list)

    outcomes = {}

    def record_result(reason, record):
        ref, doc = record
        if report:
            require(ref not in outcomes, "duplicate audit result", 5)
            outcomes[ref] = reason
        if reason == "matched":
            return
        issues[reason] += 1
        if not report and len(examples[reason]) < 3:
            examples[reason].append(dict(ref=ref, source=doc["source"], location=doc["location"]))

    for record in records:
        _, doc = record
        if doc["id"] == "git.file":
            check_manifest(doc)
            by_commit[doc["source"]].append(record)
        elif doc["id"] == "github.release":
            require(doc == release_manifest(doc), "invalid release manifest", 4)
            name = unquote(doc["location"].rsplit("/", 1)[-1], errors="strict")
            releases[name].append(record)
        else:
            record_result("unsupported_reference", record)

    require(not by_commit or repo is not None, "offline audit needs --repo or POS_OEAL_REPO")
    release_matched, release_bytes = _releases(releases, release_files, record_result)
    by_blob = _locate(repo, by_commit, timeout, record_result)
    kinds, checked, measured = _verify(repo, by_blob, timeout, record_result)
    git_refs = sum(map(len, by_commit.values()))
    git_matched = sum(kinds.values())
    matched = git_matched + release_matched
    require(matched + sum(issues.values()) == len(records), "incomplete local audit", 5)
    if report:
        from .oeal_reports import make_report
        require(len(outcomes) == len(records), "missing audit results", 5)
        return make_report(PROJECT, filters, info["match_set_sha256"], outcomes)
    return dict(info, transport="local", git_refs=git_refs, source_commits=len(by_commit),
                release_refs=sum(map(len, releases.values())), release_matched=release_matched,
                release_bytes_hashed=release_bytes, git_matched=git_matched,
                matched=matched, git_complete=bool(git_refs and git_matched == git_refs),
                all_matched=bool(records and matched == len(records)), blobs_hashed=checked,
                bytes_hashed=measured, matched_by_access=dict(kinds), issue_counts=dict(issues),
                issue_examples=dict(examples))
