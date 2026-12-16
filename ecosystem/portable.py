"""One synthetic experiment, two explicit foreground calls, one append-only authority.

A step can run only in the process that just published and read back its own
claim. A previous claim without a receipt is never taken over by observation.
No Registry, network, Codex, model process or caller-supplied code is involved.
"""
import re
import secrets
import time

from . import verification
from .core import ROOT, Error, decode, digest, encode, require

SAMPLE = ROOT / "tests" / "synthetic_5ms_linux.json"
SAMPLE_SHA = "19c0806fed7a6c9abafcd5381f1df8c4552c18c7e885eebcfb13b09348789822"
ASSET = "pwm.pulse@d65310667aeec89f1eecb883097b80db02f3d9eb367b5783a4475f48fd9dcffe"
ORIGINAL = "sim-66b81991bbcbd5d66335c6c8d32954cc89d8f4775420d29959670e2ae3dbd23b"
VERSION = "pulse.portable/1"
SECONDS = 30


def _job(job):
    require(type(job) is str and re.fullmatch("pwm-[0-9a-f]{32}", job), "invalid portable task ID")


def _task(job):
    _job(job)
    return dict(schema="pos.portable-pwm/1", id=job, migration="Portable", capability="pulse.portable",
                version=VERSION, input=ASSET, input_receipt=ORIGINAL, fixture_sha256=SAMPLE_SHA,
                goal="复核公开合成 PWM 样本", acceptance="两组各 501 点逐点解析核对",
                tolerance_a=verification.TOLERANCE_A, budget=dict(paid=0, seconds=SECONDS), priority=0,
                environment="python3.10+", permissions="public-fixture-only", preemption="between-steps")


def plan():
    """The prospective ID is public. Keep it before submitting to handle lost replies."""
    return dict(task=_task("pwm-" + secrets.token_hex(16)), persisted=False)


def _sample():
    raw = SAMPLE.read_bytes().replace(b"\r\n", b"\n")
    require(digest(raw) == SAMPLE_SHA, "public sample changed", 4)
    return decode(raw)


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


def _receipt(job, attempt, worker, failure):
    final = attempt == 2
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


def _result(job, previous, attempt, worker, case, failure):
    return dict(action="result", previous=previous, case=case,
                receipt=_receipt(job, attempt, worker, failure))


def _worker(value):
    require(type(value) is str and re.fullmatch("[0-9a-f]{32}", value), "invalid process reference", 4)
    return value


def _parse(job, sample, rows):
    """Replay all slots with strict fields and types. The entire history is at most five records."""
    require(1 <= len(rows) <= 5, "invalid portable history length", 4)
    state, head, worker, receipt = None, None, None, None
    cases, workers, receipts = [], [], []
    for slot, raw in enumerate(rows):
        require(type(raw) is bytes and 0 < len(raw) <= 4096, "bad portable record length", 4)
        record = decode(raw)
        require(type(record) is dict, "invalid portable record", 4)
        if slot == 0:
            expected = dict(action="submit", task=_task(job), instance=_worker(record["instance"]))
            state = "queued"
        elif state in ("queued", "paused"):
            if record.get("action") == "cancel":
                expected = dict(action="cancel", previous=head)
                state = "cancelled"
            else:
                worker = _worker(record["worker"])
                require(worker not in workers, "reused worker reference", 4)
                workers.append(worker)
                expected = dict(action="claim", previous=head, attempt=len(workers), worker=worker)
                state = "claimed"
        else:
            require(state == "claimed", "portable task already closed", 4)
            failure = record["receipt"]["failure"]
            require(failure in (None, "budget", "verification"), "unexpected failure", 4)
            case = None if failure else record["case"]
            expected = _result(job, head, len(workers), worker, case, failure)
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
    return dict(schema="pos.portable-status/1", id=job, head=head, state=state, task=_task(job),
                submitted_head=digest(rows[0]),
                revision=len(rows) - 1, persisted=True, progress=dict(completed=len(cases), total=2),
                attempts=len(workers), worker=worker, worker_present=None, cases=cases, receipts=receipts,
                receipt=None if state in ("claimed", "cancelled") else receipt, result_unknown=state == "claimed",
                scope="simulation", evidence="recorded", origin_authenticated=False)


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
    store.append(job, len(rows), raw)
    actual = store.read(job)
    require(actual[:len(wanted)] == wanted, "write not confirmed: check this task before acting", 4)
    if len(actual) > len(wanted):
        # A later reader could already have consumed a submission or checkpoint.
        _review(job, sample, actual)
        require(event["action"] != "claim", "claim no longer current", 4)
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


def _ready(store, job, expected):
    _job(job)
    require(type(expected) is str and re.fullmatch("[0-9a-f]{64}", expected), "full reviewed head required")
    sample, rows = _sample(), store.read(job)
    current = _review(job, sample, rows)
    require(current["head"] == expected and current["state"] in ("queued", "paused"),
            "changed or unavailable task: check status", 4)
    return sample, rows


def cancel(store, job, expected):
    sample, rows = _ready(store, job, expected)
    return _publish(store, job, sample, rows, dict(action="cancel", previous=expected))


def step(store, job, expected):
    sample, rows = _ready(store, job, expected)
    attempt = len(rows) // 2 + 1
    worker = secrets.token_hex(16)
    event = dict(action="claim", previous=expected, attempt=attempt, worker=worker)
    claim = _publish(store, job, sample, rows, event)
    start = time.monotonic()
    try:
        case = _run(sample, attempt - 1)
        _check_case(sample, attempt - 1, case)
        failure = None
    except Error:
        case, failure = None, "verification"
    if not 0 <= time.monotonic() - start < SECONDS:
        case, failure = None, "budget"
    claimed = [*rows, encode(event) + b"\n"]
    require(store.read(job) == claimed, "ownership changed: check status", 4)
    return _publish(store, job, sample, claimed, _result(job, claim["head"], attempt, worker, case, failure))
