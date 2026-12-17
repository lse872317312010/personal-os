"""One authenticated owner's existing private asset repository, via GitHub CLI."""
import base64
import hashlib
import re
import subprocess

from ecosystem.core import Error, decode, encode, require

REPOSITORY = "personal-os-assets"
PROJECTIONS = {"catalog.json", "README.md"}
RECORD = re.compile(r"(?:experiments/pwm\.pulse|records/[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*)"
                    r"/[0-9a-f]{64}\.json")


def _managed(path):
    return type(path) is str and (path in PROJECTIONS or path == "policy.json" or
                                  RECORD.fullmatch(path) is not None)


def _object(value):
    require(type(value) is dict, "invalid GitHub response", 4)
    return value


def _sha(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{40}", value),
            "invalid Git object ID", 4)
    return value


def _blob_id(raw):
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()


def _api(endpoint, method="GET", body=None):
    command = ["gh", "api", "--hostname", "github.com", "--method", method, endpoint]
    if body is not None:
        command.extend(["--input", "-"])
    try:
        result = subprocess.run(command, input=encode(body) if body is not None else b"",
                                capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise Error("GitHub CLI unavailable or timed out", 5) from None
    require(result.returncode == 0, "check GitHub connection and access", 5)
    try:
        return _object(decode(result.stdout))
    except (Error, ValueError, OverflowError, RecursionError):
        raise Error("invalid GitHub response", 4) from None


def _user():
    user = _api("user")
    login, owner = user.get("login"), user.get("id")
    require(type(login) is str and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login)
            and type(owner) is int and owner > 0, "invalid GitHub owner", 4)
    return login, owner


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

    def _tree(self, sha):
        result = _api(f"{self._route}/git/trees/{sha}?recursive=1")
        require(result.get("sha") == sha and result.get("truncated") is False
                and type(result.get("tree")) is list, "incomplete Git tree", 4)
        entries = {}
        for row in result["tree"]:
            path = _object(row).get("path")
            require(type(path) is str and not {"", ".", ".."}.intersection(path.split("/"))
                    and "\\" not in path and "\0" not in path and path not in entries,
                    "invalid Git path", 4)
            oid, mode, size = _sha(row.get("sha")), row.get("mode"), row.get("size")
            if row.get("type") == "tree" and mode == "040000":
                entries[path] = None
            else:
                require(row.get("type") == "blob" and mode in ("100644", "100755")
                        and type(size) is int and size >= 0, "expected regular Git file", 4)
                entries[path] = mode, oid, size
        for path in entries:
            parent = path.rpartition("/")[0]
            require(not parent or entries.get(parent, False) is None, "missing Git directory", 4)
        return entries

    def _snapshot(self, commit):
        _sha(commit)
        if not self._cache or self._cache[0] != commit:
            info = _api(f"{self._route}/git/commits/{commit}")
            require(info.get("sha") == commit, "commit mismatch", 4)
            tree = _sha(_object(info.get("tree")).get("sha"))
            self._cache = commit, tree, self._tree(tree)
        return self._cache[1:]

    def files(self, commit):
        _, entries = self._snapshot(commit)
        return {path: dict(sha=item[1], size=item[2]) for path, item in entries.items() if item}

    def read(self, commit, path):
        require(_managed(path), "unexpected owner asset path", 4)
        item = self._snapshot(commit)[1].get(path)
        require(item, "owner asset missing", 3)
        _, sha, size = item
        blob = _api(f"{self._route}/git/blobs/{sha}")
        require(blob.get("sha") == sha and type(blob.get("size")) is int and blob["size"] == size
                and blob.get("encoding") == "base64" and type(blob.get("content")) is str,
                "invalid Git blob metadata", 4)
        try:
            raw = base64.b64decode("".join(blob["content"].splitlines()), validate=True)
        except ValueError:
            raise Error("invalid Git blob encoding", 4) from None
        require(len(raw) == size and _blob_id(raw) == sha, "Git blob mismatch", 4)
        return raw

    def _before_write(self):
        if self.guard is not None:
            self.guard()
        self.write_attempted = True

    def publish(self, base, writes):
        """Stage one exact tree, fast-forward once, then confirm by independent reads."""
        self.write_attempted = False
        _sha(base)
        require(type(writes) is dict and all(_managed(p) and type(b) is bytes
                                             for p, b in writes.items()), "invalid asset write", 4)
        require(self._main() == base, "asset main changed", 4)
        tree, entries = self._snapshot(base)
        expected, changes = entries.copy(), []
        for path, raw in sorted(writes.items()):
            oid = _blob_id(raw)
            if path in entries:
                old = entries[path]
                require(old, "asset path is a directory", 4)
                if old[1:] == (oid, len(raw)) and self.read(base, path) == raw:
                    continue
                require(path in PROJECTIONS, "immutable asset conflict", 4)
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
        require(self.head(write=True) == base, "asset main changed", 4)
        if not changes:
            return base

        git = self._route + "/git/"
        self._before_write()
        staged = _api(git + "trees", "POST", dict(base_tree=tree, tree=changes))
        target = _sha(staged.get("sha"))
        require(self._tree(target) == expected, "unexpected staged tree", 4)
        self._before_write()
        commit = _api(git + "commits", "POST", dict(message="Update owner assets",
                                                     tree=target, parents=[base]))
        sha, parents = _sha(commit.get("sha")), commit.get("parents")
        require(sha != base and _object(commit.get("tree")).get("sha") == target
                and type(parents) is list and len(parents) == 1
                and _object(parents[0]).get("sha") == base, "unexpected staged commit", 4)
        require(self.head(write=True) == base, "asset main changed", 4)
        self._before_write()
        try:
            _api(git + "refs/heads/main", "PATCH", dict(sha=sha, force=False))
        except Error:
            # A lost reply may follow a successful update. Never retry the mutation.
            pass
        try:
            require(self.head() == sha and self._snapshot(sha) == (target, expected)
                    and all(self.read(sha, p) == raw for p, raw in writes.items())
                    and self._main() == sha,
                    "unconfirmed owner asset update", 5)
        except Error:
            raise Unconfirmed(sha) from None
        return sha
