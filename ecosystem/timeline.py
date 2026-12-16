"""One task's checked attempt history, without process identities or control keys."""
from . import attempts, brief, jobs
from .core import digest, encode, require


def _time(heartbeat, deadline, stamp, event):
    # Older writers could read a valid lease and commit at its expiry. Only
    # the persisted clock is available here, not the worker's elapsed timer.
    require(brief._number(stamp) and heartbeat <= stamp, "invalid journal time", 4)
    if event != "unknown":
        require(stamp < min(heartbeat + attempts.LEASE_MS, deadline + attempts.GRACE_MS),
                "journal entry outside lease", 4)
        if event in ("step", "completed"):
            require(stamp <= deadline, "journal entry over budget", 4)
    return stamp


def _attempts(reg, task, latest, receipt):
    count = task["attempt"]
    require(count <= 100, "timeline supports up to 100 attempts", 4)
    rows, expected = [], set()
    restored, last_ms = [], 0
    for number in range(1, count + 1):
        item, checked = ((latest, receipt) if number == count else jobs.past_outcome(reg, task, number))
        require(not item["legacy"], "cannot export unrecorded history", 4)
        rid, state = item["id"], item["state"]
        start = reg.get("work.start", rid)
        expected.add(("work.start", rid))
        require(start["schema"] == "pos.attempt/1" and start["checkpoint_valid"] is True
                and encode(start["restored"]) == encode(restored), "inconsistent checkpoint reuse", 4)
        began, ended, deadline = item["started_ms"], item["finished_ms"], start["deadline_ms"]
        require(brief._number(began) and began >= last_ms and brief._number(deadline)
                and deadline == began + task["spec"]["budget"]["seconds"] * 1000,
                "invalid attempt start", 4)
        last_ms = began
        for index in range(item["reused"], item["completed"]):
            ref = f"{rid}.{index}"
            expected.add(("work.step", ref))
            step = reg.get("work.step", ref)
            require(type(step["step"]) is int, "invalid step index", 4)
            last_ms = _time(last_ms, deadline, step["at_ms"], "step")
        if state in attempts.ACTIVE:
            require(ended is None, "active attempt already closed", 4)
        else:
            expected.add(("work.end", rid))
            require(type(reg.get("work.end", rid)["completed"]) is int, "invalid attempt finish", 4)
            last_ms = _time(last_ms, deadline, ended, state)
        # latest_outcome has checked each receipt against this exact attempt.
        # Retain no diagnosis, grant, process, lease or free-form result.
        if checked is not None:
            expected.add(("receipt", rid))
        rows.append(dict(id=rid, number=number, state=state, started_ms=began, finished_ms=ended,
                         completed=item["completed"], reused=item["reused"],
                         receipt=checked and {k: checked[k] for k in ("id", "execution", "verification", "scope")}))
        restored = attempts.steps(reg, start)[0] if state == "paused" else []
    # A normal prefix read can miss a later checkpoint after a gap, a receipt
    # on a paused attempt, or records past a rolled-back counter. Check just
    # this job's reserved journal namespace, including the no-attempt case.
    records = reg.db.execute("""SELECT kind,ref FROM records
        WHERE kind IN ('work.start','work.step','work.end','receipt') AND ref GLOB ? LIMIT ?""",
                             (task["id"] + ".*", len(expected) + 1))
    require(set(map(tuple, records)) == expected, "inconsistent task journal", 4)
    return rows, last_ms


def project(reg, answer, observed_from):
    """Run before jobs.outcome releases its read transaction."""
    task, latest = answer["task"], answer["attempt"]
    rows, last_ms = _attempts(reg, task, latest, answer["receipt"])
    through = jobs.now_ms()
    require(last_ms <= through, "journal extends beyond observation", 4)
    spec, progress = task["spec"], task["progress"]
    data = brief._build(observed_from, through, task["id"], spec["input"], spec.get("input_receipt"),
                        task["state"], task["attempt"], latest and latest["state"],
                        progress["completed"], progress["reused"])
    require(data["submission_sha256"] == digest(brief._reply(answer["submission"])),
            "timeline submission mismatch", 4)
    observed = data["observed"]
    require(observed["receipt"] == (rows[-1]["receipt"] if rows else None), "timeline receipt mismatch", 4)
    return dict(data, schema="pos.task-timeline/1", observed=dict(observed, attempts=rows))
