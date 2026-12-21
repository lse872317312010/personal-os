"""Metadata-only OEAL index. The owner's main vault and its policy are independent."""
import base64
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

from ecosystem.archive import git
from ecosystem.core import Error, Registry, decode, digest, directory, encode, require
from ecosystem.git_link import manifest, pinned_blob
from . import oeal_selection
from .owner_store import Store, _api, _check_path, _sha

PROJECT = "open-engineering-agent-lab"
SOURCE = "lse872317312010/" + PROJECT
BRANCH = "indexes/oeal"
STATE = "oeal-pages.json"
MAX_TEXT = 512000


def retry_read(operation, *args):
    """Retry one transient read. Publication requests must never go through this helper."""
    try:
        return operation(*args)
    except Error as exc:
        if exc.code != 5:
            raise
        return operation(*args)


def contents(repo, rev, path, limit):
    _check_path(path)
    endpoint = f"repos/{repo}/contents/{quote(path)}?ref={_sha(rev)}"
    item = retry_read(_api, endpoint)
    require(item["type"] == "file" and item["path"] == path and item["encoding"] == "base64"
            and 0 <= item["size"] <= limit, "expected a small regular file; use a local checkout", 4)
    raw = base64.b64decode("".join(item["content"].splitlines()), validate=True)
    require(len(raw) == item["size"], "incomplete file", 4)
    return raw


def release_manifest(row):
    require(row["location"].startswith(f"https://github.com/{SOURCE}/releases/download/")
            and re.fullmatch("GitHub release asset [0-9]+", row["source"]), "invalid release", 4)
    doc = dict(schema="pos.asset/1", project=PROJECT, id="github.release", kind="evidence",
               source=row["source"], title=row["title"], conditions=row["conditions"],
               location=row["location"], sha256=row["sha256"], dependencies=[],
               sharing="local-only", verification="candidate")
    return dict(doc, version=digest(encode(doc)))


def unpack(row):
    name, version = row["ref"].split("@")
    location = row["location"]
    require(re.fullmatch("[0-9a-f]{64}", row["sha256"]) and type(row["bytes"]) is int
            and row["bytes"] >= 0, "invalid locator", 4)
    if name == "git.file":
        require(location.startswith("git:") and row["kind"] == "evidence", "invalid Git locator", 4)
        _check_path(location[4:])
        _sha(row["blob"])
        doc = manifest(PROJECT, _sha(row["source"]), location[4:], row["sha256"],
                       row["title"], row["conditions"], [])
    else:
        require(name == "github.release", "invalid release", 4)
        doc = release_manifest(row)
    require(doc["version"] == version, "locator version mismatch", 4)
    return doc


def validate_catalog(catalog):
    pages = catalog["pages"]
    require(catalog["schema"] == "oeal-locators/1" and catalog["repository"] == SOURCE
            and type(pages) is dict and 0 < len(pages) <= 1000
            and all(re.fullmatch(r"index/part-[0-9]{4}\.json", p)
                    and re.fullmatch("[0-9a-f]{64}", h) for p, h in pages.items()),
            "unexpected OEAL catalog", 4)


def snapshot():
    store = retry_read(Store)
    repo = store.login + "/personal-os-assets"
    head = _sha(retry_read(_api, f"repos/{repo}/git/ref/heads/{BRANCH}")["object"]["sha"])
    catalog = decode(contents(repo, head, "catalog.json", 950000))
    validate_catalog(catalog)
    return repo, head, catalog


def checked(raw, sha):
    require(digest(raw) == sha, "index page checksum mismatch", 4)
    rows = decode(raw)
    require(type(rows) is list and 0 < len(rows) <= 1000, "invalid index page", 4)
    for row in rows:
        unpack(row)
    return rows


def page(repo, head, path, sha):
    raw = ((repo / sha).read_bytes() if isinstance(repo, Path)
           else contents(repo, head, path, 950000))
    return checked(raw, sha)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def stage(folder):
    repo, head, catalog = snapshot()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(not folder.is_symlink(), "unsafe cache directory", 4)

    def fetch(item):
        path, sha = item
        dest = folder / sha
        if dest.is_file() and not dest.is_symlink() and digest(dest.read_bytes()) == sha:
            return 0
        raw = contents(repo, head, path, 950000)
        checked(raw, sha)
        atomic(dest, raw)
        return 1

    with ThreadPoolExecutor(max_workers=4) as pool:
        count = sum(pool.map(fetch, catalog["pages"].items()))
    atomic(folder / "snapshot.json", encode(dict(commit=head, catalog=catalog)))
    return dict(commit=head, downloaded_pages=count, total=catalog["count"])


def source():
    path = os.environ.get("POS_OEAL_CACHE")
    if not path:
        return snapshot()
    folder = Path(path)
    doc = decode((folder / "snapshot.json").read_bytes())
    validate_catalog(doc["catalog"])
    return folder, _sha(doc["commit"]), doc["catalog"]


def cached(home):
    path = home / STATE
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        doc = decode(path.read_bytes())
        return doc if type(doc) is dict else {}
    except (ValueError, Error):
        return {}


def restore(reg, repo, head, catalog):
    # A cache hit requires every manifest in the page to still be present and intact.
    local = {r["ref"]: r["digest"] for r in reg.db.execute(
        "SELECT ref,body,digest FROM records WHERE kind='asset'") if digest(r["body"]) == r["digest"]}
    old = cached(reg.home)
    state, missing = {}, []
    for path, sha in catalog["pages"].items():
        rows = old.get(sha)
        if rows and type(rows) is dict and all(k in local and local[k] == v for k, v in rows.items()):
            state[sha] = rows
        else:
            missing.append(path)

    def download(path):
        sha = catalog["pages"][path]
        return sha, page(repo, head, path, sha)

    with ThreadPoolExecutor(max_workers=4) as pool:
        changes = list(pool.map(download, missing))
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        before = reg.db.total_changes
        for sha, rows in changes:
            state[sha] = {}
            for row in rows:
                doc = unpack(row)
                ref = reg.asset(doc)
                state[sha][ref] = digest(encode(doc))
        refs = {ref for rows in state.values() for ref in rows}
        require(len(refs) == sum(map(len, state.values())) == catalog["count"],
                "incomplete or duplicate OEAL index", 4)
        added = reg.db.total_changes - before
    if missing:
        atomic(reg.home / STATE, encode(state))
    return dict(commit=head, total=len(refs), added=added, downloaded_pages=len(changes))


def check_manifest(doc):
    path = doc["location"][4:]
    require(doc == manifest(PROJECT, _sha(doc["source"]), path, doc["sha256"],
                            doc["title"], doc["conditions"], doc["dependencies"]),
            "expected OEAL Git reference", 4)
    _check_path(path)


def pinned(reg, ref, expected):
    doc = reg.get("asset", ref)
    check_manifest(doc)
    require(expected is None or expected == doc["sha256"], "handoff digest mismatch", 4)
    return doc


def read(reg, ref, *, repo=None, expected=None, timeout=30):
    return _read_pinned(ref, pinned(reg, ref, expected), repo=repo, timeout=timeout)


def _read_pinned(ref, doc, *, repo, timeout):
    path = doc["location"][4:]
    if repo is not None:
        oid = pinned_blob(repo, doc["source"], path, timeout)
        size = int(git(repo, timeout, "cat-file", "-s", oid))
        require(size <= MAX_TEXT, "large file; use check-link with local checkout", 4)
        raw = git(repo, timeout, "cat-file", "blob", oid)
    else:
        url = f"https://raw.githubusercontent.com/{SOURCE}/{doc['source']}/{quote(path)}"
        with urlopen(url, timeout=timeout) as response:
            raw = response.read(MAX_TEXT + 1)
    require(len(raw) <= MAX_TEXT, "large file; use check-link with local checkout", 4)
    require(not raw.startswith(b"version https://git-lfs.github.com/spec/"), "LFS pointer only", 4)
    require(digest(raw) == doc["sha256"], "OEAL source checksum mismatch", 4)
    require(b"\0" not in raw, "binary file; use check-link with a local checkout", 4)
    return dict(ref=ref, source=doc["source"], path=path, sha256=doc["sha256"],
                transport="local-git" if repo is not None else "github",
                integrity="matched", text=raw.decode("utf-8"))


def compare(reg, a, repo):
    # Check both identities and all independent pins before consulting either source.
    require(a.left != a.right, "choose two different references")
    left = pinned(reg, a.left, a.expect_left_sha256)
    right = pinned(reg, a.right, a.expect_right_sha256)
    require(left["location"] == right["location"], "expected the same OEAL Git path", 4)
    options = dict(repo=repo, timeout=a.timeout if repo else 30)
    first = _read_pinned(a.left, left, **options)
    second = _read_pinned(a.right, right, **options)
    return oeal_selection.difference(first, second)


def execute(a):
    local_action = a.action in ("read", "compare", "audit")
    require(not a.read_only or local_action or a.action == "search", "read-only request", 4)
    if a.action == "cache":
        return stage(a.path)
    if a.action in ("search", "audit"):
        filters = oeal_selection.selectors(a)
    if a.action == "sync":
        from .oeal_update import update
        update_info = update(a.repo, a.publish, a.timeout)
        if not a.publish:
            return update_info
    readonly = a.read_only or local_action
    reg = Registry(directory(readonly), a.timeout, readonly=readonly)
    with closing(reg.db):
        if local_action:
            repo = a.repo
            if repo is None and "POS_OEAL_REPO" in os.environ:
                local = os.environ["POS_OEAL_REPO"]
                require(local.strip(), "empty POS_OEAL_REPO")
                repo = Path(local)
            if a.action == "audit":
                from .oeal_audit import audit
                return audit(reg, repo, filters, a.expect_set, a.timeout, a.release_file, report=a.report)
            if a.action == "compare":
                return compare(reg, a, repo)
            return read(reg, a.ref, repo=repo, expected=a.expect_sha256, timeout=a.timeout if repo else 30)
        info = {} if readonly else restore(reg, *(snapshot() if a.action == "sync" else source()))
        if a.action == "sync":
            return dict(info, update=update_info)
        if a.action == "restore":
            return info
        return dict(info, **oeal_selection.search(reg, PROJECT, filters, limit=a.limit, offset=a.offset,
                                                  expected=a.expect_set))
