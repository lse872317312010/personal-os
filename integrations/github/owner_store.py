"""One authenticated owner's existing private asset repository, via GitHub CLI."""
import base64
import hashlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed

from ecosystem.core import Error, decode, encode, require

REPOSITORY = "personal-os-assets"
PROJECTIONS = {"catalog.json", "README.md"}
PAGE = re.compile(r"catalog/pages/[0-9a-f]{8}\.json")
RECORD = re.compile(r"(?:experiments/pwm\.pulse|records/[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*"
                    r"(?:/(?P<bucket>[0-9a-f]/[0-9a-f]{2}))?)/(?P<digest>[0-9a-f]{64})\.json")

# Local budgets for one complete snapshot and one inline Git tree mutation.
MAX_ENTRIES = 200_000
MAX_DIRECTORIES = 4096
MAX_DEPTH = 32
MAX_WRITES = 64
MAX_REQUEST_BYTES = 6_000_000
MAX_FILE_BYTES = 2_000_000
MAX_POLICY_BYTES = 65_536


def _projection(path):
    return path in PROJECTIONS or PAGE.fullmatch(path) is not None


def _managed(path):
    if type(path) is not str or len(path) > 1024:
        return False
    if _projection(path) or path == "policy.json":
        return True
    match = RECORD.fullmatch(path)
    return match is not None and match["bucket"] in (None, match["digest"][0] + "/" + match["digest"][:2])


def _check_size(path, size):
    limit = MAX_POLICY_BYTES if path == "policy.json" else MAX_FILE_BYTES
    require(0 < size <= limit, "invalid owner asset size", 4)


def _object(value):
    require(type(value) is dict, "invalid GitHub response", 4)
    return value


def _sha(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{40}", value),
            "invalid Git object ID", 4)
    return value


def _git_id(kind, raw):
    h = hashlib.sha1(kind + b" %d\0" % len(raw), usedforsecurity=False)
    h.update(raw)
    return h.hexdigest()


def _check_path(path):
    require(type(path) is str and len(path) <= 1024 and path.isprintable() and "\\" not in path
            and path.count("/") < MAX_DEPTH and len(path.encode()) <= 1024
            and all(name not in ("", ".", "..") and len(name.encode()) <= 255 for name in path.split("/")),
            "invalid Git path", 4)


def _checked_tree(sha, rows, recursive):
    """Rebuild each complete Git tree object. A directory sorts as if suffixed by '/'."""
    entries, trees = {}, {"": (sha, bytearray())}
    for row in rows:
        path = _object(row).get("path")
        _check_path(path)
        require(path not in entries and (recursive or "/" not in path), "invalid Git tree entry", 4)
        oid, mode, size = _sha(row.get("sha")), row.get("mode"), row.get("size")
        if row.get("type") == "tree" and mode == "040000":
            require(len(trees) <= MAX_DIRECTORIES, "too many Git directories", 4)
            trees[path] = oid, bytearray()
        else:
            require(row.get("type") == "blob" and mode in ("100644", "100755")
                    and type(size) is int and size >= 0, "expected regular Git file", 4)
        entries[path] = mode, oid, size
    # API row order is not authoritative. Verify the canonical bytes, including
    # every child name, mode and object ID, against the SHA pinned by its parent.
    ordered = sorted(entries.items(), key=lambda pair: pair[0] + ("/" if pair[0] in trees else "\0"))
    for path, (mode, oid, _) in ordered:
        parent, _, name = path.rpartition("/")
        require(parent in trees, "missing Git directory", 4)
        trees[parent][1].extend(mode.lstrip("0").encode() + b" " + name.encode() + b"\0" + bytes.fromhex(oid))
    for path, (expected, raw) in trees.items():
        if recursive or not path:
            require(_git_id(b"tree", raw) == expected, "Git tree content mismatch", 4)
    return ordered


def _request(endpoint, method, body=None, *, raw=False):
    command = ["gh", "api", "--hostname", "github.com", "--method", method, endpoint]
    if raw:
        command.extend(["-H", "Accept: application/vnd.github.raw+json"])
    if body is not None:
        command.extend(["--input", "-"])
    try:
        result = subprocess.run(command, input=encode(body) if body is not None else b"",
                                capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise Error("GitHub CLI unavailable or timed out", 5) from None
    require(result.returncode == 0, "check GitHub connection and access", 5)
    return result.stdout


def _api(endpoint, method="GET", body=None):
    data = _request(endpoint, method, body)
    try:
        return _object(decode(data))
    except (Error, ValueError, OverflowError, RecursionError):
        raise Error("invalid GitHub response", 4) from None


def _user():
    user = _api("user")
    login, owner = user.get("login"), user.get("id")
    require(type(login) is str and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login)
            and type(owner) is int and owner > 0, "invalid GitHub owner", 4)
    return login, owner


def _blob_spec(entries, path):
    item = entries.get(path)
    require(item, "owner asset missing", 3)
    _, sha, size = item
    _check_size(path, size)
    return sha, size


def _decode_blob(blob, sha, size):
    require(blob.get("sha") == sha and type(blob.get("size")) is int and blob["size"] == size
            and blob.get("encoding") == "base64" and type(blob.get("content")) is str,
            "invalid Git blob metadata", 4)
    try:
        return base64.b64decode("".join(blob["content"].splitlines()), validate=True)
    except ValueError:
        raise Error("invalid Git blob encoding", 4) from None


def _read_blob(route, sha, size, *, page=False):
    endpoint = f"{route}/git/blobs/{sha}"
    raw = _request(endpoint, "GET", raw=True) if page else _decode_blob(_api(endpoint), sha, size)
    require(len(raw) == size and _git_id(b"blob", raw) == sha, "Git blob mismatch", 4)
    return raw


class Unconfirmed(Error):
    def __init__(self, commit):
        self.commit = commit
        super().__init__(f"cannot confirm asset update {commit}. Check main before retrying", 5)


class Store:
    def __init__(self, *, expected_owner_id=None):
        self.login, self.owner_id = _user()
        require(expected_owner_id is None or
                (type(expected_owner_id) is int and expected_owner_id == self.owner_id),
                "different GitHub owner", 4)
        self._route = f"repos/{self.login}/{REPOSITORY}"
        self.repo_id = self._repository()
        self._cache = None
        self._subtrees = {}
        self._cached_entries = 0
        self._split_root = False
        self.guard = None
        self.write_attempted = False

    def _repository(self, write=False):
        repo = _api(self._route)
        owner, number = _object(repo.get("owner")), repo.get("id")
        require(type(number) is int and number > 0 and repo.get("name") == REPOSITORY
                and owner.get("login") == self.login and type(owner.get("id")) is int
                and owner["id"] == self.owner_id and repo.get("private") is True
                and repo.get("visibility") == "private" and repo.get("fork") is False
                and repo.get("default_branch") == "main", "wrong private asset repository", 4)
        if write:
            require(_object(repo.get("permissions")).get("push") is True
                    and repo.get("archived") is False and repo.get("disabled") is False,
                    "owner repository is not writable", 4)
        return number

    def head(self, *, write=False):
        require(_user() == (self.login, self.owner_id) and self._repository(write) == self.repo_id,
                "GitHub owner or repository changed", 4)
        return self._main()

    def _main(self):
        ref = _api(self._route + "/git/ref/heads/main")
        obj = _object(ref.get("object"))
        require(ref.get("ref") == "refs/heads/main" and obj.get("type") == "commit",
                "expected main commit", 4)
        return _sha(obj.get("sha"))

    def require_history(self, commit, main):
        """A Git object may exist after an unsuccessful ref update. Require ancestry."""
        if _sha(commit) == _sha(main):
            return
        result = _api(f"{self._route}/compare/{commit}...{main}?per_page=1")
        require(result.get("status") == "ahead"
                and _object(result.get("base_commit")).get("sha") == commit
                and _object(result.get("merge_base_commit")).get("sha") == commit
                and type(result.get("ahead_by")) is int and result["ahead_by"] > 0
                and type(result.get("behind_by")) is int and result["behind_by"] == 0,
                "owner commit outside main history", 4)

    def _page(self, sha, prefix):
        # Always fetch the root. Only immutable subtrees are shared between
        # the base, staging and confirmation reads in this Store instance.
        root = not prefix
        if not root and sha in self._subtrees:
            return self._subtrees[sha]
        url = f"{self._route}/git/trees/{sha}"
        # After a truncated root, walk the record types and finding buckets
        # directly. Repeating the large failed recursive request at every
        # ancestor can download megabytes that must be discarded. During a
        # write still refetch the complete root for each independent check.
        direct = prefix in ("records/", "records/finding/") or (root and self._split_root and self.write_attempted)
        for recursive in ((False,) if direct else (True, False)):
            result = _api(url + ("?recursive=1" if recursive else ""))
            rows = result.get("tree")
            require(result.get("sha") == sha and type(result.get("truncated")) is bool
                    and type(rows) is list and len(rows) <= MAX_ENTRIES, "invalid Git tree response", 4)
            if result["truncated"]:
                # Even recursive=0 enables recursion on GitHub. A direct
                # request omits that field. Never use rows from a partial tree.
                if root and recursive:
                    self._split_root = True
                del result, rows
                continue
            page = recursive, _checked_tree(sha, rows, recursive)
            if (not root and len(self._subtrees) < MAX_DIRECTORIES
                    and self._cached_entries + len(rows) <= MAX_ENTRIES):
                self._subtrees[sha] = page
                self._cached_entries += len(rows)
            return page
        raise Error("incomplete nonrecursive Git tree", 4)

    def _tree(self, sha):
        entries = {}
        directories = 0

        def visit(oid, prefix):
            nonlocal directories
            recursive, page = self._page(oid, prefix)
            for relative, item in page:
                path = prefix + relative
                if prefix:
                    _check_path(path)
                require(path not in entries and len(entries) < MAX_ENTRIES, "invalid Git tree extent", 4)
                if item[0] == "040000":
                    directories += 1
                    require(directories <= MAX_DIRECTORIES, "too many Git directories", 4)
                    entries[path] = None
                    if not recursive:
                        visit(item[1], path + "/")
                else:
                    entries[path] = item

        visit(sha, "")
        return entries

    def _snapshot(self, commit):
        _sha(commit)
        cached = self._cache
        if not cached or cached[0] != commit:
            info = _api(f"{self._route}/git/commits/{commit}")
            require(info.get("sha") == commit, "commit mismatch", 4)
            tree = _sha(_object(info.get("tree")).get("sha"))
            cached = commit, tree, self._tree(tree)
            self._cache = cached
        return cached[1:]

    def files(self, commit):
        _, entries = self._snapshot(commit)
        return {path: dict(sha=item[1], size=item[2]) for path, item in entries.items() if item}

    def read(self, commit, path):
        require(_managed(path), "unexpected owner asset path", 4)
        sha, size = _blob_spec(self._snapshot(commit)[1], path)
        return _read_blob(self._route, sha, size, page=PAGE.fullmatch(path) is not None)

    def read_pages(self, commit, paths):
        """Resolve one bounded batch on the caller thread. Workers only GET pinned blobs."""
        paths = tuple(paths) if type(paths) is list else ()
        require(1 <= len(paths) <= 4, "invalid owner page batch", 4)
        require(all(type(p) is str and PAGE.fullmatch(p) for p in paths), "invalid owner page path", 4)
        route, entries = self._route, self._snapshot(commit)[1]
        order, sizes = [], {}
        for path in paths:
            sha, size = _blob_spec(entries, path)
            require(sizes.setdefault(sha, size) == size, "conflicting Git blob sizes", 4)
            order.append(sha)
        if len(sizes) == 1:
            return [_read_blob(route, order[0], sizes[order[0]], page=True)] * len(order)

        try:
            pool = ThreadPoolExecutor(max_workers=len(sizes))
            try:
                jobs = {pool.submit(_read_blob, route, sha, size, page=True): sha for sha, size in sizes.items()}
                results = {jobs[job]: job.result() for job in as_completed(jobs)}
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
        except (OSError, RuntimeError):
            raise Error("owner page workers unavailable", 5) from None
        return [results[sha] for sha in order]

    def _before_write(self, base):
        # A split tree may take many requests to verify. Recheck both remote
        # and local state immediately before each subsequent mutation.
        require(self.head(write=True) == base, "asset main changed", 4)
        if self.guard is not None:
            self.guard()
        self.write_attempted = True

    def publish(self, base, writes):
        """Stage one exact tree, fast-forward once, then confirm by independent reads."""
        self.write_attempted = False
        _sha(base)
        require(type(writes) is dict and len(writes) <= MAX_WRITES, "invalid owner write batch", 4)
        writes = writes.copy()
        for path, raw in writes.items():
            require(_managed(path) and type(raw) is bytes, "invalid asset write", 4)
            _check_path(path)
            _check_size(path, len(raw))
        require(sum(map(len, writes.values())) <= MAX_REQUEST_BYTES, "owner write batch too large", 4)
        require(self._main() == base, "asset main changed", 4)
        tree, entries = self._snapshot(base)
        expected, changes = entries.copy(), []
        for path, raw in sorted(writes.items()):
            oid = _git_id(b"blob", raw)
            if path in entries:
                old = entries[path]
                require(old, "asset path is a directory", 4)
                if old[1:] == (oid, len(raw)) and self.read(base, path) == raw:
                    continue
                require(_projection(path), "immutable asset conflict", 4)
            parent = path.rpartition("/")[0]
            while parent:
                require(expected.setdefault(parent, None) is None, "asset directory conflict", 4)
                parent = parent.rpartition("/")[0]
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise Error("expected UTF-8 owner asset", 4) from None
            changes.append(dict(path=path, mode="100644", type="blob", content=content))
            expected[path] = "100644", oid, len(raw)
        require(len(expected) <= MAX_ENTRIES and sum(v is None for v in expected.values()) <= MAX_DIRECTORIES,
                "owner Git tree too large", 4)
        body = dict(base_tree=tree, tree=changes)
        require(len(encode(body)) <= MAX_REQUEST_BYTES, "encoded Git tree request too large", 4)
        if not changes:
            require(self.head(write=True) == base, "asset main changed", 4)
            return base

        git = self._route + "/git/"
        self._before_write(base)
        staged = _api(git + "trees", "POST", body)
        target = _sha(staged.get("sha"))
        require(self._tree(target) == expected, "unexpected staged tree", 4)
        self._before_write(base)
        commit = _api(git + "commits", "POST", dict(message="Update owner assets",
                                                     tree=target, parents=[base]))
        sha, parents = _sha(commit.get("sha")), commit.get("parents")
        require(sha != base and _object(commit.get("tree")).get("sha") == target
                and type(parents) is list and len(parents) == 1
                and _object(parents[0]).get("sha") == base, "unexpected staged commit", 4)
        self._before_write(base)
        try:
            _api(git + "refs/heads/main", "PATCH", dict(sha=sha, force=False))
        except Error:
            # A lost reply may follow a successful update. Never retry the mutation.
            pass
        try:
            require(self.head() == sha and self._snapshot(sha) == (target, expected)
                    and all(self.read(sha, p) == raw for p, raw in writes.items())
                    and self.head() == sha,
                    "unconfirmed owner asset update", 5)
        except Error:
            raise Unconfirmed(sha) from None
        return sha
