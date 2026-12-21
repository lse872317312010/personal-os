"""Single-owner local catalog and immutable, versioned records. No domain imports."""
import hashlib
import json
import math
import os
import stat
from contextlib import closing
from functools import lru_cache
from pathlib import Path

# Some small CPython builds omit the SQLite extension. Portable verification,
# projection checks and public discovery have no database dependency.
try:
    import sqlite3
except ImportError:
    sqlite3 = None

DATABASE_ERRORS = (sqlite3.Error,) if sqlite3 is not None else ()
ROOT = Path(__file__).resolve().parent
# Canonical public manifests + their schemas. CI validates the exact set against
# Draft 2020-12 before release. Only read-only discovery may use this result.
PUBLIC_CATALOG_SHA256 = "0965f7bce1fa856c487bd11e9d6211e28a096a8b3f1cadd105d1b3c0535699da"


class Error(Exception):
    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


def require(ok, message, code=2):
    if not ok:
        raise Error(message, code)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def content_version(project, source, conditions, dependencies, sha256):
    """Identity of a POS-owned projection. Caller-supplied versions are separate."""
    return digest(encode([project, source, conditions, dependencies, sha256]))


def decode(data):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "duplicate JSON field")
        return result

    def number(text):
        value = float(text)
        require(math.isfinite(value), "non-finite number")
        return value

    return json.loads(data, object_pairs_hook=pairs, parse_float=number, parse_constant=number)


def _schema(kind):
    return decode((ROOT / "contracts" / (kind + ".v1.json")).read_bytes())


@lru_cache
def validator(kind):
    # A read-only handoff from a clean checkout has no catalog or database.
    # Keep that path usable with a stock interpreter. Never skip schema checks.
    try:
        from jsonschema import Draft202012Validator
    except ModuleNotFoundError as exc:
        raise Error("install ecosystem/requirements.txt for registry commands", 5) from exc
    schema = _schema(kind)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate(kind, doc):
    error = next(validator(kind).iter_errors(doc), None)
    if error:
        raise Error(f"{kind}/1 contract violation at {error.json_path} ({error.validator})")


def validate_key(key):
    require(isinstance(key, str) and key.strip() and len(key) <= 128, "invalid key")


def require_sqlite():
    require(sqlite3 is not None, "Python SQLite support required for index and snapshot commands", 5)


def directory(readonly=False, *, catalog_only=False):
    path = Path(os.environ.get("POS_HOME", ROOT.parent / ".pos"))
    if readonly and not path.exists() and not path.is_symlink():
        if catalog_only:
            return path
        raise Error("no index", 3)
    if not readonly:
        require_sqlite()
        path.mkdir(exist_ok=True, mode=0o700, parents=True)
    require(not path.is_symlink() and path.is_dir(), "invalid local directory", 4)
    if os.name == "posix":
        info = path.stat()
        require(info.st_uid == os.getuid() and not stat.S_IMODE(info.st_mode) & 0o077,
                "require owner-only POS_HOME (0700)", 4)
    return path


def public_catalog_digest(projects, capabilities, intent):
    return digest(encode([projects, capabilities, intent, _schema("project"), _schema("capability")]))


def catalog(path, *, lookup_only=False):
    def load(name):
        return decode((ROOT / "catalog" / (name + ".json")).read_bytes())

    def index(kind, records):
        result = {}
        require(isinstance(records, list), "expected manifest list")
        for item in records:
            if not prechecked:
                validate(kind, item)
            require(item["id"] not in result, "duplicate catalog id", 4)
            result[item["id"]] = item
        return result

    projects, caps, intent = load("projects"), load("capabilities"), load("intent")
    prechecked = False
    overlay = path / "private.json"
    try:
        mode = overlay.lstat().st_mode
    except FileNotFoundError:
        if lookup_only:
            prechecked = public_catalog_digest(projects, caps, intent) == PUBLIC_CATALOG_SHA256
    else:
        require(stat.S_ISREG(mode), "unsafe project overlay", 4)
        records = decode(overlay.read_bytes())
        require(isinstance(records, list), "expected private project array")
        projects.extend(records)
    projects = index("project", projects)
    caps = index("capability", caps)
    require(all(c["project"] in projects for c in caps.values()), "unknown project")
    return projects, caps, intent


class Catalog:
    def __init__(self, home, *, lookup_only=False):
        self.projects, self.caps, self.intent = catalog(home, lookup_only=lookup_only)
        self.home = home


class Registry(Catalog):
    def __init__(self, home, timeout=10, readonly=False, *, existing_only=False):
        require_sqlite()
        path = home / "registry.db"
        if readonly or existing_only:
            try:
                path.lstat()
            except FileNotFoundError:
                # Check the pinned public catalog even on a stock interpreter.
                # Never open a DB which appeared while checking a missing one.
                super().__init__(home, lookup_only=True)
                raise Error("no index", 3) from None
        super().__init__(home)
        self.timeout = timeout
        self.readonly = readonly
        require(not path.is_symlink(), "unsafe index", 4)
        if readonly or existing_only:
            if not path.is_file():
                require(not existing_only or not path.exists(), "invalid index", 5)
                raise Error("no index", 3)
            # A writable command targeting an existing record must not recreate a lost DB.
            mode = "ro" if readonly else "rw"
            self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=timeout)
        else:
            self.db = sqlite3.connect(path, timeout=timeout)
        try:
            self._prepare(existing_only)
        except Exception:
            self.db.close()
            raise

    def _prepare(self, existing_only):
        self.db.row_factory = sqlite3.Row
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        require(version in (0, 1), "incompatible index version", 4)
        if existing_only:
            require(version == 1, "uninitialized index", 5)
        elif not self.readonly:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS records(
                    kind TEXT, ref TEXT, body BLOB NOT NULL, digest TEXT NOT NULL,
                    created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind,ref));
                CREATE TABLE IF NOT EXISTS requests(
                    key TEXT PRIMARY KEY, hash TEXT NOT NULL, response BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, spec BLOB NOT NULL, state TEXT NOT NULL,
                    attempt INTEGER DEFAULT 0, checkpoint TEXT, receipt TEXT,
                    updated TEXT DEFAULT CURRENT_TIMESTAMP);
            """)
            # Reassigning even the same value changes the file header on every replay.
            if version == 0:
                self.db.execute("PRAGMA user_version=1")

    @staticmethod
    def _fingerprint(key, request):
        validate_key(key)
        return digest(encode(request))

    def _prior(self, key, fingerprint):
        row = self.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
        if row:
            require(row["hash"] == fingerprint, "idempotency key conflict", 4)
        return row

    def transaction(self, key, request, action):
        fingerprint = self._fingerprint(key, request)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self._prior(key, fingerprint)
            if row:
                return decode(row["response"])
            reply = action()
            self.db.execute("INSERT INTO requests VALUES(?,?,?)", (key, fingerprint, encode(reply)))
            return reply

    def compute(self, key, request, measure, publish):
        """Serialize pure foreground experiments without blocking owner controls."""
        require(not self.readonly and not self.db.in_transaction, "need an idle writable registry", 4)
        fingerprint = self._fingerprint(key, request)
        prior = self._prior(key, fingerprint)
        if prior:
            return decode(prior["response"])
        # A separate SQLite lock has no tables or persistent state. It is released
        # on process exit. Never use this for commands with external effects.
        path = self.home / "compute.lock"
        require(not path.is_symlink(), "invalid computation lock", 4)
        with closing(sqlite3.connect(path, timeout=self.timeout)) as gate:
            gate.execute("BEGIN IMMEDIATE")
            prior = self._prior(key, fingerprint)
            if prior:
                return decode(prior["response"])
            result = measure()
            # A different command may have committed the same key during measurement.
            return self.transaction(key, request, lambda: publish(result))

    def _checked_record(self, kind, ref):
        row = self.db.execute("SELECT body,digest FROM records WHERE kind=? AND ref=?", (kind, ref)).fetchone()
        require(row is not None, "unknown reference", 3)
        require(digest(row["body"]) == row["digest"], "record digest mismatch", 4)
        return row

    def get(self, kind, ref):
        doc = decode(self._checked_record(kind, ref)["body"])
        if kind in ("asset", "receipt"):
            validate(kind, doc)
            identity = doc["id"] + ("@" + doc["version"] if kind == "asset" else "")
            require(identity == ref, "record identity mismatch", 4)
        return doc

    def records(self, kind, prefix, *, insertion_order=False):
        """Read checked records in one namespace. Prefix is literal, never a pattern."""
        for row in self.db.execute(
            "SELECT ref FROM records WHERE kind=? AND instr(ref,?)=1 ORDER BY " +
            ("rowid" if insertion_order else "ref"),
            (kind, prefix),
        ):
            yield row["ref"], self.get(kind, row["ref"])

    def find(self, kind, query, limit, offset, *, projects=None):
        # Search literal text only. Reading a URI or running a manifest is never implicit.
        hits = []
        term = query.casefold()
        for row in self.db.execute("SELECT ref,body,digest FROM records WHERE kind=? ORDER BY ref", (kind,)):
            if term and term not in row["body"].decode().casefold():
                continue
            if projects is not None:
                require(digest(row["body"]) == row["digest"], "record digest mismatch", 4)
                if decode(row["body"])["project"] not in projects:
                    continue
            if offset:
                offset -= 1
                continue
            hits.append(self.get(kind, row["ref"]))
            if len(hits) == limit:
                break
        return hits

    def _store(self, kind, ref, doc):
        raw = encode(doc)
        previous = self.db.execute("SELECT body,digest FROM records WHERE kind=? AND ref=?",
                                   (kind, ref)).fetchone()
        if previous:
            require(previous["body"] == raw and previous["digest"] == digest(raw),
                    "immutable reference conflict", 4)
        else:
            self.db.execute("INSERT INTO records(kind,ref,body,digest) VALUES(?,?,?,?)",
                            (kind, ref, raw, digest(raw)))
        return ref

    def asset(self, doc):
        return self._asset(doc, payload=None)

    def _asset(self, doc, *, payload):
        validate("asset", doc)
        require(doc["project"] in self.projects, "unknown project", 3)
        ref = doc["id"] + "@" + doc["version"]
        require(ref not in doc["dependencies"], "self reference")
        for parent in doc["dependencies"]:
            self.get("asset", parent)
        if payload is None:
            require(not doc["id"].startswith("pwm."), "reserved study id", 4)
            require(doc["verification"] == "candidate", "external input must be a candidate", 4)
            require(not doc["location"].startswith("pos:"), "reserved location", 4)
        else:
            require(doc["location"] == "pos:" + ref and digest(encode(payload)) == doc["sha256"],
                    "payload mismatch", 4)
            self._store("payload", ref, payload)
        return self._store("asset", ref, doc)

    def _projection(self, name, project, kind, title, source, conditions, parents, data, *,
                    verification="candidate"):
        """Content-addressed records for reviewed adapters, never external manifests."""
        sha = digest(encode(data))
        version = content_version(project, source, conditions, parents, sha)
        ref = name + "@" + version
        doc = dict(schema="pos.asset/1", id=name, version=version, project=project, kind=kind,
                   title=title, source=source, location="pos:" + ref, sha256=sha,
                   conditions=conditions, dependencies=parents, sharing="local-only",
                   verification=verification)
        return self._asset(doc, payload=data)

    def payload(self, ref, *, recheck=False):
        """Recheck a previously decoded version without parsing a large trajectory twice."""
        doc = self.get("asset", ref)
        require(doc["location"] == "pos:" + ref, "no local payload", 3)
        expected = content_version(doc["project"], doc["source"], doc["conditions"],
                                   doc["dependencies"], doc["sha256"])
        require(doc["version"] == expected, "content version mismatch", 4)
        record = self._checked_record("payload", ref)
        if recheck and record["digest"] == doc["sha256"]:
            return None
        # Retain the original content check even for differently formatted JSON.
        payload = decode(record["body"])
        require(digest(encode(payload)) == doc["sha256"], "content hash mismatch", 4)
        return None if recheck else payload

    def receipt(self, doc):
        return self._receipt(doc, internal=False)

    def _receipt(self, doc, *, internal):
        validate("receipt", doc)
        require(doc["capability"] in self.caps, "unknown capability", 3)
        if not internal:
            require(not doc["id"].startswith(("job-", "sim-")), "reserved receipt", 4)
            require(doc["verification"] in ("pending", "unknown"), "external claim unverified", 4)
        require(doc["execution"] == "completed" or doc["failure"] is not None, "missing failure")
        if doc["verification"] == "passed":
            require(doc["execution"] == "completed" and doc["artifacts"] and
                    not doc["failure"] and doc["scope"] != "unknown", "invalid pass", 4)
        if doc["execution"] == "unknown":
            require(doc["verification"] == "unknown" and doc["unknowns"], "unknown outcome required")
        for ref in doc["artifacts"]:
            self.get("asset", ref)
        return self._store("receipt", doc["id"], doc)

    def trace(self, ref):
        seen, pending, records = set(), [ref], []
        while pending:
            current = pending.pop()
            if current not in seen:
                item = self.get("asset", current)
                records.append(item)
                pending.extend(item["dependencies"])
                seen.add(current)
        return records

    def status(self):
        # One SQLite statement sees both sides of a worker commit at the same instant.
        counts = {"records": {}, "tasks": {}}
        for section, name, total in self.db.execute("""
            SELECT 'records', kind, count(*) FROM records GROUP BY kind
            UNION ALL
            SELECT 'tasks', state, count(*) FROM jobs GROUP BY state
        """):
            counts[section][name] = total
        return {"projects": len(self.projects), "capabilities": len(self.caps), **counts}
