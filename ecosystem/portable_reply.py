"""Check canonical plans and historical replies. No store, import, authority or permission."""
import re

from . import handoff, portable
from .core import Error, decode, digest, encode, require

_LIMIT = 8192


def _reply(data):
    return encode(dict(schema="pos.cli/1", ok=True, data=data)) + b"\n"


def _sha(value):
    require(type(value) is str and re.fullmatch(handoff.HEX, value), "expected lowercase SHA-256")
    return value


def check_plan(job, sha256):
    """No plan file needs to cross nodes. A matching digest is not authorization."""
    require(_sha(sha256) == digest(_reply(portable.proposal(job))),
            "different planned task or version", 4)


def _suffix(data, job, first):
    """Recover candidate events, not the original nonce. The normal parser checks all transitions."""
    receipts, cases = data["receipts"], data["cases"]
    require(type(receipts) is list and len(receipts) <= 4 and type(cases) is list and len(cases) <= 2,
            "invalid portable reply counts", 4)
    rows = []

    def head():
        return digest(rows[-1]) if rows else first

    def add(event):
        rows.append(encode(event) + b"\n")

    group, action = 1, "claim"
    for attempt, receipt in enumerate(receipts, 1):
        worker = portable._worker(receipt["node"])
        add(dict(action=action, previous=head(), worker=worker, attempt=attempt))
        if receipt["execution"] == "unknown":
            add(portable._lost(job, head(), attempt, worker, group))
            action = "recheck"
        else:
            failure = receipt["failure"]
            case = cases[group - 1] if failure is None else None
            add(portable._result(job, head(), attempt, worker, group, case, failure))
            group += 1
            action = "claim"
    if data["state"] == "claimed":
        add(dict(action=action, previous=head(), worker=data["worker"], attempt=len(receipts) + 1))
    elif data["state"] == "cancelled":
        add(dict(action="cancel", previous=head()))
    return rows


def read(stream, sha256, *, expected=None, contains=None, timeout=None):
    """Bind a saved reply to its own bytes and optionally the original submission and a prior head."""
    _sha(sha256)
    if expected is not None:
        _sha(expected)
    if contains is not None:
        _sha(contains)
    require(not stream.isatty(), "provide a saved portable reply as a file or closed-ended pipe")
    raw = handoff.read_input(stream, _LIMIT, timeout)
    require(0 < len(raw) <= _LIMIT and digest(raw) == sha256, "portable reply size or digest mismatch", 4)
    sample = portable._sample()
    try:
        data = decode(raw)["data"]
        job, first = data["id"], _sha(data["submitted_head"])
        submitted = portable._after_submit(job, sample, first, [])
        rows = _suffix(data, job, first)
        checked = portable._after_submit(job, sample, first, rows)
        require(raw == _reply(checked), "not a canonical portable reply", 4)
    except (Error, KeyError, IndexError, ValueError, TypeError, AttributeError,
            OverflowError, RecursionError) as exc:
        raise Error("inconsistent saved portable reply", 4) from exc
    submit_sha = digest(_reply(submitted))
    require(expected is None or expected == submit_sha, "different portable submission", 4)
    require(contains is None or contains == first or any(digest(row) == contains for row in rows),
            "prior revision absent from saved reply", 4)

    keys = ("id", "state", "head", "submitted_head", "progress", "attempts", "result_unknown", "cases")
    observed = {key: checked[key] for key in keys}
    observed["receipts"] = [{k: row[k] for k in ("attempt", "execution", "verification", "failure")}
                            for row in checked["receipts"]]
    observed["lost_attempts"] = checked.get("lost_attempts", [])
    return dict(schema="pos.portable-observation/1", scope="historical-only", observed=observed,
                checked_sha256=sha256, submission_sha256=submit_sha, submission_compared=expected is not None,
                compared_head=contains, current_state=None, worker_present=None, origin_authenticated=False,
                first_record_checked=False, recomputed=False, permits_execution=False)
