"""Owner opt-in for deterministic capture after fixed, locally registered operations.

The marker binds this POS_HOME to one grant. It is never a GitHub credential,
and is not included in a POS database recovery snapshot.
"""
import os
import re
import stat
import sys
import tempfile
from contextlib import contextmanager

from ecosystem import handoff
from ecosystem.core import DATABASE_ERRORS, Error, decode, digest, directory, require
from .owner_store import Store, Unconfirmed
from .vault import Vault, pulse, serialize

MARKER = "owner-vault.json"
PAUSE = "owner-vault.paused"
LOCK = "owner-vault.lock"


def _paused(home):
    try:
        (home / PAUSE).lstat()
        return True
    except FileNotFoundError:
        return False


@contextmanager
def _pause_lock(home):
    """Lock a stable, empty file, never the pause file that gets replaced."""
    path = home / LOCK
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_size == 0 and info.st_nlink == 1
                and os.path.samestat(path.lstat(), info), "invalid pause lock", 4)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # The OS releases the lock on close or process exit.


def _generation(home):
    path = home / PAUSE
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 64,
            "unexpected pause marker", 4)
    raw = path.read_bytes()
    # The legacy empty marker is a real pause. Only absence means active.
    require(len(raw) == info.st_size and (not raw or re.fullmatch(rb"pos\.owner-pause/1 [0-9a-f]{32}\n", raw)),
            "unexpected pause marker", 4)
    return raw


def _stop(home):
    with _pause_lock(home):
        _generation(home)  # Refuse to replace anything except a valid pause.
        tmp = tempfile.NamedTemporaryFile(dir=home, prefix=".owner-pause-", delete=False)
        try:
            with tmp:
                tmp.write(b"pos.owner-pause/1 " + os.urandom(16).hex().encode() + b"\n")
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, home / PAUSE)
        except OSError:
            os.unlink(tmp.name)
            raise
        return _local_status(home)


def _local_status(home):
    marker, paused = _marker(home), _paused(home)
    return dict(schema="pos.owner-local/1", capture_enabled=marker is not None and not paused,
                paused=paused, binding=marker, remote_checked=False)


def _binding(vault):
    return dict(schema="pos.owner-session/1", owner_id=vault.store.owner_id, repo_id=vault.store.repo_id,
                policy_sha256=digest(serialize(vault.grant)))


def _marker(home):
    path = home / MARKER
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 1024 and
            (os.name != "posix" or (info.st_uid == os.getuid() and not info.st_mode & 0o077)),
            "invalid local capture marker", 4)
    raw = path.read_bytes()
    m = decode(raw)
    require(type(m) is dict and m.get("schema") == "pos.owner-session/1" and
            set(m) == {"schema", "repo_id", "owner_id", "policy_sha256"} and
            type(m["owner_id"]) is int and type(m["repo_id"]) is int and
            type(m["policy_sha256"]) is str and len(m["policy_sha256"]) == 64 and raw == serialize(m),
            "invalid local capture binding", 4)
    return m


def _store(marker):
    store = Store(expected_owner_id=marker["owner_id"] if marker is not None else None)
    if marker is not None:
        require((store.owner_id, store.repo_id) == (marker["owner_id"], marker["repo_id"]),
                "different GitHub owner or repository", 4)
    return store


def _guard_writes(store, home, marker):
    """Pause or rebinding between network calls stops the next write, including the ref update."""
    def check():
        require(not _paused(home), "owner capture is paused", 4)
        require(_marker(home) == marker, "local capture binding changed", 4)

    check()
    store.guard = check


def _check_binding(vault, marker):
    require(marker == _binding(vault), "private repository or grant changed; capture is blocked", 4)


def _write_binding(home, vault):
    path, binding = home / MARKER, _binding(vault)
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(serialize(binding))
    except FileExistsError:
        _check_binding(vault, _marker(home))


def _bind(vault):
    home = directory()
    # Serialize activation with stop and local-only release. Otherwise the
    # latter could remove a pause while a stale start is creating the binding.
    with _pause_lock(home):
        if _paused(home):
            return False
        _write_binding(home, vault)
        return True


def _release(home, generation, marker, vault=None):
    """Only release the exact pause seen before the remote check."""
    with _pause_lock(home):
        require(generation is not None and _generation(home) == generation and _marker(home) == marker,
                "pause or binding changed during resume", 4)
        if vault is not None:
            _write_binding(home, vault)
        else:
            require(marker is None, "bound capture requires an online resume", 4)
        (home / PAUSE).unlink()
        return _local_status(home)


def _input(args):
    require(args.demo or (args.pulse is not None) == (args.receipt is not None),
            "use --receipt with --pulse or --demo")
    if args.call is not None:
        require(args.quantos and args.report, "--call requires --quantos and --report")
        from .quant_asset import capture
        return "quantos.costs", capture(directory(True), args.quantos, args.report, args.call)
    require(not args.report and not args.quantos, "--quantos and --report require --call")
    if args.pulse is not None:
        return "pwm.pulse", pulse(directory(True), args.pulse, args.receipt)
    if args.finding:
        from .finding import capture
        require(not sys.stdin.isatty(), "provide one curated finding on stdin")
        raw = handoff.read_input(sys.stdin.buffer, 8192, args.timeout)
        require(0 < len(raw) <= 8192, "invalid finding size")
        return "finding", capture(decode(raw))
    from .engineering_asset import capture_comparison, capture_demo
    if args.demo:
        return "pipeline.demo", capture_demo(directory(True), receipt_id=args.receipt)
    return "pipeline.pulse", capture_comparison(args.comparison)


def execute(args):
    action = args.action
    dry = action == "save" and args.dry_run
    require(not args.read_only or action in ("status", "list", "audit", "recall", "view", "export") or dry,
            "read-only owner vault command", 4)
    offset = getattr(args, "offset", 0)
    limit = getattr(args, "limit", 32)
    last = getattr(args, "last", False)
    require(0 <= offset and 1 <= limit <= 128, "invalid catalog page range")
    require(not offset or getattr(args, "commit", None), "continuation requires the original --commit")
    if action in ("recall", "start"):
        from .owner_search import validate
        check_matches = getattr(args, "check_matches", False)
        require(not check_matches or args.query is not None, "--check-matches requires --query")
        if args.query is not None:
            validate(args.query)
    home = directory(True, catalog_only=True)
    if action == "status":
        return _local_status(home)
    if action == "stop":
        return _stop(directory())
    if action in ("init", "save") and not dry:
        require(not _paused(home), "owner capture is paused", 4)
    if action == "save":
        kind, payload = _input(args)
    current = _marker(home)
    if action == "view":
        from integrations.codex import owner_view
        require(current is not None and not _paused(home), "owner capture is not active", 4)
        require(not sys.stdin.isatty(), "expected minimal Site facts on stdin", 4)
        raw = handoff.read_input(sys.stdin.buffer, 4096, args.timeout)
        require(0 < len(raw) <= 4096, "invalid Site facts size", 4)
        facts = decode(raw)
        owner_view.check(facts)
    if action == "resume":
        paused_at_start = None
        if _paused(home):
            with _pause_lock(home):
                paused_at_start = _generation(home)
        if getattr(args, "local_only", False):
            require(paused_at_start is not None, "no local pause to clear", 4)
            return _release(home, paused_at_start, current)
        require(current is not None or paused_at_start is not None,
                "use start to activate capture for this workspace", 4)
    store = _store(current)
    if action == "init":
        vault = Vault(store, initialize=True, site=args.site)
        if current is not None:
            _check_binding(vault, current)
        _guard_writes(store, home, current)
        return vault.publish()
    vault = Vault(store, commit=getattr(args, "commit", None))
    if current is not None:
        _check_binding(vault, current)
    if action == "view":
        plan = owner_view.prepare(vault, args.expect, facts, with_snapshot=getattr(args, "snapshot", False))
        require(_marker(home) == current and not _paused(home), "owner capture changed", 4)
        return plan
    if action == "resume":
        if paused_at_start is not None:
            local = _release(home, paused_at_start, current, vault)
        else:
            local = _local_status(home)
            require(local["binding"] == current, "local capture binding changed", 4)
        return dict(vault.info(), capture_enabled=local["capture_enabled"])
    if action == "save":
        sha = vault.stage(kind, payload)
        if dry:
            files = sorted(vault.changes()[1])
            return dict(schema="pos.owner-plan/1", commit=vault.base, selected=sha, published=False,
                        files=files, total_after=len(vault.rows))
        _guard_writes(store, home, current)
        return dict(vault.publish(), selected=sha)
    if action in ("recall", "start"):
        result = vault.recall(query=args.query, sha=args.id, check_matches=check_matches,
                              offset=offset, limit=limit, last=last)
        if action == "start":
            result["capture_enabled"] = _bind(vault)
        return result
    if action == "export":
        return vault.export()
    page = vault.info(entries=True, offset=offset, limit=limit, last=last, evidence=getattr(args, "evidence", None))
    if action == "audit":
        for row in page["entries"]:
            vault.inspect(row["sha256"])
        page.update(rechecked=len(page["entries"]), execution_performed=False,
                    complete=page["offset"] == 0 and not page["more"])
    return page


def after(home, kind, result, **params):
    """Preserve the native result even if the owner repository is unreachable.

    Unbound operation has no network calls or extra fields. Read-only commands
    never invoke this hook. No SQL transaction spans the network roundtrip.
    """
    sha = base = store = None
    phase = "local"
    try:
        marker = _marker(home)
        if marker is None or _paused(home):
            return result
        if kind == "pwm.pulse":
            payload = pulse(home, result["asset"], result["receipt"])
        elif kind == "quantos.costs":
            from .quant_asset import capture
            payload = capture(home, params["quantos"], params["report"], result["call"]["id"])
        else:
            from .engineering_asset import capture_demo
            require(kind == "pipeline.demo", "unapproved capture", 4)
            payload = capture_demo(home, receipt_id=result["receipt"])
        sha = digest(serialize(payload))
        phase = "preflight"
        store = _store(marker)
        vault = Vault(store)
        base = vault.base
        _check_binding(vault, marker)
        sha = vault.stage(kind, payload)
        _guard_writes(store, home, marker)
        phase = "publish"
        saved = dict(vault.publish(), selected=sha, state="confirmed")
    except (Error, OSError, ValueError, TypeError, KeyError, AttributeError, IndexError,
            ArithmeticError, RecursionError, *DATABASE_ERRORS) as exc:
        # An interrupted remote response does not mean that the write failed.
        sent = isinstance(exc, Unconfirmed) or (phase == "publish" and getattr(store, "write_attempted", False))
        state = "unconfirmed" if sent else "not_sent"
        check = "pos --read-only vault recall --id " + sha if sha and state == "unconfirmed" else None
        saved = dict(state=state, phase=phase, code=exc.code if isinstance(exc, Error) else 5, check=check,
                     selected=sha, base=base, target=exc.commit if isinstance(exc, Unconfirmed) else None,
                     rerun=False)
    return dict(result, archive=saved)
