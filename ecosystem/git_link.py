"""Local Git references. Never copy a payload or promote it to verified evidence."""
import hashlib
import re
import subprocess
import threading

from .archive import git, git_call
from .core import digest, encode, require


def pinned_blob(repo, commit, path, timeout):
    require(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit), "full Git commit required")
    require(all(part not in ("", ".", "..") for part in path.split("/"))
            and not re.search(r"[:\\\x00-\x1f]", path), "expected a relative Git file path")
    require(repo.is_dir(), "local repository missing", 3)
    require(git(repo, timeout, "rev-parse", "--show-prefix").strip() == b"", "use repository root")
    require(git(repo, timeout, "cat-file", "-t", commit).strip() == b"commit", "not a commit", 4)
    entry = git(repo, timeout, "--literal-pathspecs", "ls-tree", "-z", commit, "--", path)
    meta, _, name = entry.partition(b"\t")
    require(name == path.encode() + b"\0" and meta.startswith((b"100644 blob ", b"100755 blob ")),
            "regular file missing in pinned commit", 3)
    return meta.split()[-1].decode("ascii")


def measure(repo, commit, path, timeout):
    oid = pinned_blob(repo, commit, path, timeout)
    h = hashlib.sha256()
    size = 0
    with subprocess.Popen(**git_call(repo, "cat-file", "blob", oid),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        try:
            for block in iter(lambda: child.stdout.read(1024 * 1024), b""):
                if not size:
                    require(not block.startswith(b"version https://git-lfs.github.com/spec/"),
                            "LFS pointer only; original content required", 4)
                h.update(block)
                size += len(block)
            require(child.wait() == 0, "Git blob unavailable or timed out", 5)
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()
            timer.join()
    return h.hexdigest(), size


def manifest(project, commit, path, sha, title, conditions, parents):
    doc = dict(schema="pos.asset/1", id="git.file", project=project, kind="evidence",
               title=title, source=commit, location="git:" + path, sha256=sha,
               conditions=conditions, dependencies=sorted(set(parents)),
               sharing="local-only", verification="candidate")
    return dict(doc, version=digest(encode(doc)))


def register(reg, args):
    require(args.project in reg.projects, "unknown project", 3)
    sha, size = measure(args.repo, args.commit, args.path, args.timeout)
    doc = manifest(args.project, args.commit, args.path, sha, args.title,
                   args.conditions, args.depends_on)
    result = reg.transaction(args.key, ["link", doc], lambda: dict(ref=reg.asset(doc)))
    return dict(result, manifest=doc, bytes=size)


def check(reg, args):
    doc = reg.get("asset", args.ref)
    path = doc["location"].removeprefix("git:")
    require(doc == manifest(doc["project"], doc["source"], path, doc["sha256"],
                            doc["title"], doc["conditions"], doc["dependencies"]),
            "not a canonical Git reference", 4)
    sha, size = measure(args.repo, doc["source"], path, args.timeout)
    require(sha == doc["sha256"], "Git file digest mismatch", 4)
    return dict(ref=args.ref, manifest=doc, bytes=size, integrity="matched")
