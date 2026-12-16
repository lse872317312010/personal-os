"""Single-index placement for pinned, zero-cost checks. No transfers or remote commands."""
import time

from . import node, verification
from .core import Catalog, Error, decode, digest, encode, require, validate
from .reuse import origin


def submission_receipt(spec):
    reply = dict(persisted=True, id=spec["id"], input=spec["input"])
    if "input_receipt" in spec:
        reply["input_receipt"] = spec["input_receipt"]
    return reply


def require_pin(reg, spec, *, asset=None):
    """A version can describe multiple executions. Never substitute a different one."""
    if "input_receipt" not in spec:
        return
    require(isinstance(spec["input_receipt"], str), "invalid receipt identifier", 4)
    try:
        if asset is None:
            asset, _ = verification.manifests(reg, spec["input"])
        origin(reg, spec["input"], asset["dependencies"][0], receipt_id=spec["input_receipt"])
    except (Error, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise Error("missing or invalid original simulation receipt", 4) from exc


def _input(reg, current, ref):
    try:
        asset, source = verification.manifests(reg, ref)
    except Error as exc:
        if exc.code == 3:
            return "input_missing", None
        if exc.code in (2, 4):
            return "invalid_manifest", None
        raise
    if not verification.available(reg, current, source):
        return "source_unavailable", None
    for address in (ref, asset["dependencies"][0]):
        if not reg.db.execute("SELECT 1 FROM records WHERE kind='payload' AND ref=?",
                              (address,)).fetchone():
            return "input_missing", None
    return None, asset


def require_checkpoint_input(reg, row):
    """One owner-selected paused job, without making it available to queued workers."""
    spec = row["spec"]
    current = Catalog(reg.home)
    require(all("pulse.verify" in c.caps for c in (reg, current)), "capability unavailable", 4)
    why, asset = _input(reg, current, spec["input"])
    require(why is None and asset["sha256"] == row["checkpoint"], "checkpoint input unavailable", 4)
    require_pin(reg, spec, asset=asset)


def _candidates(reg, *, include_held=False):
    """Screen unavailable sources cheaply, then check every potentially eligible task."""
    rows = reg.db.execute("""SELECT id,state,spec,checkpoint FROM jobs
        WHERE state IN ('queued','node_held')
        ORDER BY CASE WHEN json_valid(CAST(spec AS TEXT))
                      THEN json_extract(CAST(spec AS TEXT),'$.priority') END DESC, rowid""")
    current = Catalog(reg.home)
    available = all("pulse.verify" in c.caps for c in (reg, current))
    inputs = {}
    pins = {}
    submissions = None

    def reason(row, spec):
        nonlocal submissions
        if row["state"] == "node_held" and not include_held:
            return "node_held"
        if not available:
            return "capability_unavailable"
        if spec.get("id") != row["id"] or not isinstance(spec.get("input"), str):
            return "invalid_task"
        ref = spec["input"]
        if ref not in inputs:
            inputs[ref] = _input(reg, current, ref)
        why, asset = inputs[ref]
        if why:
            return why
        if asset["sha256"] != row["checkpoint"]:
            return "input_changed"
        if "input_receipt" in spec:
            # Cache input manifests by version, but the execution check by both IDs.
            pair = ref, spec["input_receipt"]
            if pair not in pins:
                try:
                    require_pin(reg, spec, asset=asset)
                    pins[pair] = True
                except Error:
                    pins[pair] = False
            if not pins[pair]:
                return "input_receipt_unavailable"
        validate("task", spec)
        if submissions is None:
            # Read small key/hash pairs once, then only the candidate submission responses.
            submissions = {fingerprint: key for key, fingerprint in
                           reg.db.execute("SELECT key,hash FROM requests")}
        key = submissions.get(digest(encode(spec)))
        if key is None or "job-" + digest(encode(key)) != row["id"]:
            return "submission_mismatch"
        response = reg.db.execute("SELECT response FROM requests WHERE key=?", (key,)).fetchone()[0]
        if encode(decode(response)) != encode(submission_receipt(spec)):
            return "submission_mismatch"
        return None

    for row in rows:
        item = dict(id=row["id"], state=row["state"], priority=None, reason="invalid_task")
        try:
            spec = decode(row["spec"])
            priority = spec.get("priority") if isinstance(spec, dict) else None
            if type(priority) in (float, int) and priority in range(10):
                item["priority"] = int(priority)
                item["reason"] = reason(row, spec)
        except Error as exc:
            if exc.code != 2:
                raise
        except (ValueError, TypeError, RecursionError, OverflowError):
            pass
        yield item


def next_job(reg, *, include_held=False):
    """Called by the worker under the write lock, independent of previous previews."""
    candidates = _candidates(reg, include_held=include_held)
    return next((item["id"] for item in candidates if not item["reason"]), None)


def plan(reg, limit, offset):
    with reg.db:
        reg.db.execute("BEGIN")
        blocked = node.admission_reasons(reg)
        total = reg.db.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','node_held')").fetchone()[0]
        page = []
        selected = None
        for index, item in enumerate(_candidates(reg)):
            if not blocked and not item["reason"] and selected is None:
                selected = item["id"]
            if offset <= index < offset + limit:
                page.append(item)
            if (blocked or selected) and index + 1 >= offset + limit:
                break
        return dict(schema="pos.node-plan/1", scope="local-index", migration="Pinned",
                    capability="pulse.verify", observed_ms=time.time_ns() // 1_000_000,
                    blocked_by=blocked, selected=selected, candidates=page, total=total,
                    offset=offset, limit=limit, more=total > offset + limit)
