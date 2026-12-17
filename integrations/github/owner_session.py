"""Owner opt-in for deterministic capture after fixed, locally registered operations.

The marker binds this POS_HOME to one grant. It is never a GitHub credential,
and is not included in a POS database recovery snapshot.
"""
import os
import stat
import sys

from ecosystem import handoff
from ecosystem.core import DATABASE_ERRORS, Error, decode, digest, directory, require
from .owner_store import Store, Unconfirmed
from .vault import Vault, pulse, serialize

MARKER = "owner-vault.json"
PAUSE = "owner-vault.paused"


def _paused(home):
    try:
        (home / PAUSE).lstat()
        return True
    except FileNotFoundError:
        return False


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


def _bind(vault):
    home = directory()
    if _paused(home):
        return False
    path, binding = home / MARKER, _binding(vault)
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(serialize(binding))
    except FileExistsError:
        _check_binding(vault, _marker(home))
    return not _paused(home)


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
    require(not args.read_only or action in ("status", "list", "audit", "recall") or dry,
            "read-only owner vault command", 4)
    home = directory(True, catalog_only=True)
    if action in ("status", "stop"):
        marker = _marker(home)
        if action == "stop" and not _paused(home):
            home = directory()
            try:
                os.close(os.open(home / PAUSE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            except FileExistsError:
                pass
        paused = _paused(home)
        return dict(schema="pos.owner-local/1", capture_enabled=marker is not None and not paused,
                    paused=paused, binding=marker, remote_checked=False)
    if action in ("init", "save") and not dry:
        require(not _paused(home), "owner capture is paused", 4)
    if action == "save":
        kind, payload = _input(args)
    current = _marker(home)
    if action == "resume":
        flag = home / PAUSE
        paused_at_start = flag.lstat() if _paused(home) else None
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
    if action == "resume":
        if paused_at_start is not None:
            info = flag.lstat()
            require(os.path.samestat(paused_at_start, info) and paused_at_start.st_ctime_ns == info.st_ctime_ns
                    and stat.S_ISREG(info.st_mode) and info.st_size == 0 and info.st_nlink == 1
                    and _marker(home) == current,
                    "unexpected pause marker", 4)
            flag.unlink()
        return dict(vault.info(), capture_enabled=_bind(vault))
    if action == "save":
        sha = vault.stage(kind, payload)
        if dry:
            files = sorted([*vault.pending, "README.md", "catalog.json"]) if vault.pending else []
            return dict(schema="pos.owner-plan/1", commit=vault.base, selected=sha, published=False,
                        files=files, total_after=len(vault.rows))
        _guard_writes(store, home, current)
        return dict(vault.publish(), selected=sha)
    if action in ("recall", "start"):
        result = vault.recall(query=args.query, sha=args.id)
        if action == "start":
            result["capture_enabled"] = _bind(vault)
        return result
    if action == "audit":
        for key in vault.rows:
            vault.inspect(key)
        return dict(vault.info(entries=True), rechecked=len(vault.rows), execution_performed=False)
    return vault.info(entries=True)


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
