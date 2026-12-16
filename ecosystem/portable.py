"""One synthetic experiment, two groups, one append-only authority.

A step can run only in the process that just published and read back its own
claim. A previous claim without a receipt is never taken over by observation.
No Registry, network, Codex, model process or caller-supplied code is involved.
"""
import re
import secrets
import sys
import time

from . import verification
from .core import ROOT, Error, decode, digest, encode, require

SAMPLE = ROOT / "tests" / "synthetic_5ms_linux.json"
SAMPLE_SHA = "19c0806fed7a6c9abafcd5381f1df8c4552c18c7e885eebcfb13b09348789822"
ASSET = "pwm.pulse@d65310667aeec89f1eecb883097b80db02f3d9eb367b5783a4475f48fd9dcffe"
ORIGINAL = "sim-66b81991bbcbd5d66335c6c8d32954cc89d8f4775420d29959670e2ae3dbd23b"
VERSION = "pulse.portable/1"
TASK = "pos.portable-pwm/1"
STATUS = "pos.portable-status/1"
RECOVERED_STATUS = "pos.portable-status/2"
RECONCILE = "pos.portable-reconcile/1"
SECONDS = 30


def _job(job):
    require(type(job) is str and re.fullmatch("pwm-[0-9a-f]{32}", job), "invalid portable task ID")


def _task(job):
    _job(job)
    return dict(schema=TASK, id=job, migration="Portable", capability="pulse.portable",
                version=VERSION, input=ASSET, input_receipt=ORIGINAL, fixture_sha256=SAMPLE_SHA,
                goal="复核公开合成 PWM 样本", acceptance="两组各 501 点逐点解析核对",
                tolerance_a=verification.TOLERANCE_A, budget=dict(paid=0, seconds=SECONDS), priority=0,
                environment="python3.10+", permissions="public-fixture-only", preemption="between-steps")


def proposal(job):
    """The complete pre-submission data is reproducible from the ID and this version."""
    return dict(task=_task(job), persisted=False)


def plan():
    """The prospective ID is public. Keep it before submitting to handle lost replies."""
    return proposal("pwm-" + secrets.token_hex(16))


def _sample():
    raw = SAMPLE.read_bytes().replace(b"\r\n", b"\n")
    require(digest(raw) == SAMPLE_SHA, "public sample changed", 4)
    return decode(raw)


def check():
    """Identify this offline reader and the actual pinned sample before moving any disk."""
    sample = _sample()
    return dict(schema="pos.portable-check/1", task_schema=TASK, version=VERSION,
                status_schemas=[STATUS, RECOVERED_STATUS], reconcile_schema=RECONCILE,
                input=ASSET, input_receipt=ORIGINAL, fixture_sha256=SAMPLE_SHA,
                points=[len(case) for case in sample["traces"]],
                python=".".join(map(str, sys.version_info[:3])), platform=sys.platform,
                sqlite_required=False, store_checked=False, recomputed=False, permits_execution=False)


def _run(sample, index):
    """Only the selected trace is expanded and evaluated."""
    frame = sample["evidence"]["frames"][index]
    case = dict(frame=frame["id"], trace=[[*pair, 0.0, 0.0, 0.0, 0.0] for pair in sample["traces"][index]])
    return verification.verify_case(frame, case, sample)


def _check_case(sample, index, case):
    # Apply the existing per-value and libm rounding rules without recalculating a previous step.
    reference = sample["check"]
    require(type(case) is dict and type(case.get("max_error_a")) in (int, float), "invalid case", 4)
    cases = reference["cases"].copy()
    cases[index] = case
    # match_report validates the errors in the first argument.
    verification.match_report(dict(reference, cases=cases), reference)


def _receipt(job, attempt, worker, group, failure):
    final = group == 2
    if failure:
        verdict = "unknown" if failure == "budget" else "failed"
    else:
        verdict = "passed" if final else "pending"
    return dict(schema="pos.receipt/1", id=f"{job}.{attempt}", capability="pulse.portable",
                version=VERSION, node=worker, attempt=attempt, execution="failed" if failure else "completed",
                verification=verdict,
                scope="simulation", artifacts=[ASSET], failure=failure,
                result=failure or ("两组均已复核" if final else "第一组已复核，第二组待验"),
                unknowns=["真机、实际开关及负载行为"])


def _result(job, previous, attempt, worker, group, case, failure):
    return dict(action="result", previous=previous, case=case,
                receipt=_receipt(job, attempt, worker, group, failure))


def _lost(job, head, attempt, worker, group):
    receipt = dict(schema="pos.receipt/1", id=f"{job}.{attempt}", capability="pulse.portable",
                   version=VERSION, node=worker, attempt=attempt, execution="unknown",
                   verification="unknown", scope="simulation", artifacts=[], failure=None,
                   result="缺少本次核验回执", unknowns=["本次计算是否完成及结果"])
    return dict(action="reconcile", schema=RECONCILE, previous=head,
                group=group, stopped_confirmed_by_owner=True, receipt=receipt)


def _worker(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{32}", value), "invalid process reference", 4)
    return value


def _parse(job, sample, rows):
    """One submission, at most two attempts per group and an optional cancellation."""
    require(1 <= len(rows) <= 10, "invalid portable history length", 4)
    raw = rows[0]
    require(type(raw) is bytes and 0 < len(raw) <= 4096, "bad portable submission length", 4)
    first = dict(action="submit", task=_task(job), instance=_worker(decode(raw)["instance"]))
    require(raw == encode(first) + b"\n", "inconsistent portable submission", 4)
    return _after_submit(job, sample, digest(raw), rows[1:])


def _after_submit(job, sample, submitted_head, rows):
    """Validate the exact suffix. Only the authority can inspect the original instance."""
    require(len(rows) <= 9, "invalid portable history length", 4)
    state, head, worker, receipt = "queued", submitted_head, None, None
    cases, workers, receipts = [], [], []
    losses, rechecked = [], set()
    for raw in rows:
        require(type(raw) is bytes and 0 < len(raw) <= 4096, "bad portable record length", 4)
        record = decode(raw)
        require(type(record) is dict, "invalid portable record", 4)
        group = len(cases) + 1
        if state in ("queued", "paused", "unknown"):
            if record.get("action") == "cancel":
                expected = dict(action="cancel", previous=head)
                state = "cancelled"
            else:
                worker = _worker(record["worker"])
                require(worker not in workers, "reused worker reference", 4)
                workers.append(worker)
                if state == "unknown":
                    require(group not in rechecked, "group already rechecked", 4)
                    rechecked.add(group)
                    expected = dict(action="recheck", previous=head, attempt=len(workers), worker=worker)
                else:
                    expected = dict(action="claim", previous=head, attempt=len(workers), worker=worker)
                state = "claimed"
        elif state == "claimed" and record.get("action") == "reconcile":
            expected = _lost(job, head, len(workers), worker, group)
            receipt = expected["receipt"]
            receipts.append(receipt)
            losses.append(dict(attempt=len(workers), group=group))
            state = "unknown"
        else:
            require(state == "claimed", "portable task already closed", 4)
            failure = record["receipt"]["failure"]
            require(failure in (None, "budget", "verification"), "unexpected failure", 4)
            case = None if failure else record["case"]
            expected = _result(job, head, len(workers), worker, group, case, failure)
            receipt = expected["receipt"]
            receipts.append(receipt)
            if failure:
                state = "failed"
            else:
                _check_case(sample, len(cases), case)
                cases.append(case)
                state = "completed" if len(cases) == 2 else "paused"
        require(raw == encode(expected) + b"\n", "inconsistent portable history", 4)
        head = digest(raw)
    result = dict(schema=STATUS, id=job, head=head, state=state, task=_task(job),
                  submitted_head=submitted_head,
                  revision=len(rows), persisted=True, progress=dict(completed=len(cases), total=2),
                  attempts=len(workers), worker=worker, worker_present=None, cases=cases, receipts=receipts,
                  receipt=None if state in ("claimed", "cancelled") else receipt,
                  result_unknown=state in ("claimed", "unknown"),
                  scope="simulation", evidence="recorded", origin_authenticated=False)
    if losses:
        result.update(schema=RECOVERED_STATUS, lost_attempts=losses,
                      recheck_available=state == "unknown" and len(cases) + 1 not in rechecked)
    return result


def _review(job, sample, rows):
    require(rows, "no portable submission", 3)
    try:
        return _parse(job, sample, rows)
    except (Error, KeyError, IndexError, ValueError, TypeError, AttributeError,
            OverflowError, RecursionError) as exc:
        raise Error("inconsistent portable task history", 4) from exc


def _publish(store, job, sample, rows, event):
    # The store atomically creates a previously absent slot. A conflict or a missing
    # acknowledgment must propagate even when a later read finds identical bytes.
    raw = encode(event) + b"\n"
    wanted = [*rows, raw]
    result = _review(job, sample, wanted)
    store.append(job, len(rows), raw, expected=tuple(digest(row) for row in rows))
    actual = store.read(job)
    require(actual[:len(wanted)] == wanted, "write not confirmed: check this task before acting", 4)
    if len(actual) > len(wanted):
        # A later reader could already have consumed a submission or checkpoint.
        _review(job, sample, actual)
        require(event["action"] not in ("claim", "recheck"), "claim no longer current", 4)
    return result


def submit(store, job):
    task = _task(job)
    require(not store.read(job), "task already exists: check status", 4)
    return _publish(store, job, _sample(), [], dict(action="submit", task=task, instance=secrets.token_hex(16)))


def status(store, job, *, contains=None):
    _job(job)
    rows = store.read(job)
    result = _review(job, _sample(), rows)
    if contains is not None:
        require(type(contains) is str and re.fullmatch("[0-9a-f]{64}", contains), "full prior head required")
        require(any(digest(raw) == contains for raw in rows), "prior revision absent from this history", 4)
    return result


def _ready(store, job, expected, states):
    _job(job)
    require(type(expected) is str and re.fullmatch("[0-9a-f]{64}", expected), "full reviewed head required")
    sample, rows = _sample(), store.read(job)
    current = _review(job, sample, rows)
    require(current["head"] == expected and current["state"] in states,
            "changed or unavailable task: check status", 4)
    return sample, rows, current


def cancel(store, job, expected):
    sample, rows, _ = _ready(store, job, expected, ("queued", "paused", "unknown"))
    return _publish(store, job, sample, rows, dict(action="cancel", previous=expected))


def reconcile(store, job, expected, *, confirm_stopped=False):
    """Only a separate owner decision may close a claim. Race the original result in one slot."""
    require(confirm_stopped is True, "confirm the previous executor has stopped", 4)
    sample, rows, current = _ready(store, job, expected, ("claimed",))
    event = _lost(job, expected, current["attempts"], current["worker"], len(current["cases"]) + 1)
    return _publish(store, job, sample, rows, event)


def step(store, job, expected, *, group=None):
    return _execute(store, job, expected, again=False, requested=group)


def recheck(store, job, expected, *, group=None):
    return _execute(store, job, expected, again=True, requested=group)


def _execute(store, job, expected, *, again, requested):
    states = ("unknown",) if again else ("queued", "paused")
    sample, rows, current = _ready(store, job, expected, states)
    require(not again or current["recheck_available"], "group already rechecked", 4)
    attempt = current["attempts"] + 1
    group = len(current["cases"]) + 1
    require(requested is None or (type(requested) is int and requested == group),
            "reviewed group is not the next group", 4)
    worker = secrets.token_hex(16)
    event = dict(action="recheck" if again else "claim", previous=expected, attempt=attempt, worker=worker)
    claim = _publish(store, job, sample, rows, event)
    start = time.monotonic()
    try:
        case = _run(sample, group - 1)
        _check_case(sample, group - 1, case)
        failure = None
    except Error:
        case, failure = None, "verification"
    if not 0 <= time.monotonic() - start < SECONDS:
        case, failure = None, "budget"
    claimed = [*rows, encode(event) + b"\n"]
    require(store.read(job) == claimed, "ownership changed: check status", 4)
    return _publish(store, job, sample, claimed, _result(job, claim["head"], attempt, worker, group, case, failure))
