"""One private, historical observation of a pinned PWM task. Never a submission."""
import re

from . import attempts, handoff, jobs
from .core import decode, digest, encode, require

_LIMIT = 8192
_WAITING = ("queued", "node_held", "paused", "cancelled")
_RECEIPTED = ("completed", "failed", "unknown")


def _reply(data):
    return encode(dict(schema="pos.cli/1", ok=True, data=data)) + b"\n"


def _number(value):
    return type(value) is int and 0 <= value < 2**63


def _build(start, end, job, ref, pin, state, number, last, completed, reused):
    """Reconstruct every field. No free text, process, lease, grant or caller key."""
    require(_number(start) and _number(end) and start <= end, "invalid observation interval", 4)
    require(type(job) is str and re.fullmatch("job-" + handoff.HEX, job)
            and type(ref) is str and re.fullmatch(r"pwm\.pulse@" + handoff.HEX, ref)
            and (pin is None or (type(pin) is str and re.fullmatch("sim-" + handoff.HEX, pin))),
            "invalid brief references", 4)
    require(_number(number) and _number(completed) and _number(reused)
            and reused <= completed <= attempts.STEPS and (not reused or number > 1),
            "invalid brief progress", 4)
    submission = dict(persisted=True, id=job, input=ref)
    if pin is not None:
        submission["input_receipt"] = pin
    attempt = receipt = None
    if not number:
        require(state in _WAITING and last is None and not completed, "invalid unstarted brief", 4)
    else:
        require(last in (*attempts.ACTIVE, *_RECEIPTED, "paused", "cancelled")
                and (last == state or (last in ("paused", "failed", "unknown") and state in _WAITING))
                and (last != "completed" or completed == attempts.STEPS),
                "inconsistent brief outcome", 4)
        rid = f"{job}.{number}"
        attempt = dict(id=rid, number=number, state=last)
        if last in _RECEIPTED:
            receipt = dict(id=rid, execution=last, verification="passed" if last == "completed" else last,
                           scope="simulation")
    observed = dict(from_ms=start, through_ms=end, job=job, input=ref, input_receipt=pin,
                    state=state, attempt=attempt, receipt=receipt,
                    progress=dict(completed=completed, total=attempts.STEPS, reused=reused))
    return dict(schema="pos.task-brief/1", scope="historical-only", observed=observed,
                submission_sha256=digest(_reply(submission)), current_state=None,
                worker_present=None, origin_authenticated=False, permits_execution=False)


def observe(reg, key=None, *, job=None, ticket=None):
    start = jobs.now_ms()
    result = jobs.outcome(reg, key, job=job, ticket=ticket)
    end = jobs.now_ms()
    task, last = result["task"], result["attempt"]
    require(last is None or not last["legacy"], "cannot export unrecorded progress", 4)
    spec, progress = task["spec"], task["progress"]
    data = _build(start, end, task["id"], spec["input"], spec.get("input_receipt"), task["state"],
                  task["attempt"], last and last["state"], progress["completed"], progress["reused"])
    checked = result["receipt"]
    receipt = checked and {k: checked[k] for k in ("id", "execution", "verification", "scope")}
    require(receipt == data["observed"]["receipt"], "brief receipt mismatch", 4)
    require(data["submission_sha256"] == digest(_reply(result["submission"])),
            "brief submission mismatch", 4)
    return data


def read(stream, sha256, *, expected=None, timeout=None):
    """Check an independently retained byte digest before parsing. Never open POS_HOME."""
    require(re.fullmatch(handoff.HEX, sha256) and (expected is None or re.fullmatch(handoff.HEX, expected)),
            "expected lowercase SHA-256")
    require(not stream.isatty(), "provide a brief as a file or closed-ended pipe")
    raw = handoff.read_input(stream, _LIMIT, timeout)
    require(0 < len(raw) <= _LIMIT and digest(raw) == sha256, "brief size or digest mismatch", 4)
    obs = decode(raw)["data"]["observed"]
    last, progress = obs["attempt"], obs["progress"]
    data = _build(obs["from_ms"], obs["through_ms"], obs["job"], obs["input"], obs["input_receipt"],
                  obs["state"], 0 if last is None else last["number"], None if last is None else last["state"],
                  progress["completed"], progress["reused"])
    require(raw == _reply(data), "not a canonical task brief", 4)
    require(expected is None or expected == data["submission_sha256"], "different submission", 4)
    return dict(data, checked_sha256=sha256, submission_compared=expected is not None)
