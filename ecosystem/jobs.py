"""Local single-purpose workers. Never infer completion or automatically retry."""
import time
from collections import Counter
from functools import lru_cache
from re import fullmatch
from types import SimpleNamespace

from . import attempts, node, scheduling, verification
from .core import DATABASE_ERRORS, Error, decode, digest, encode, require, validate, validate_key
from .reuse import origin


def now_ms():
    return time.time_ns() // 1_000_000


def task_spec(ref, key, priority, seconds, *, receipt_id=None):
    spec = dict(schema="pos.task/1", id="job-" + digest(encode(key)), input=ref,
                goal="复核已有仿真及来源", capability="pulse.verify",
                acceptance="逐点解析校验及摘要一致", budget=dict(seconds=seconds, paid=0),
                priority=priority, environment="local", permissions="local-read",
                migration="Pinned", preemption="between-attempts")
    if receipt_id is not None:
        spec["input_receipt"] = receipt_id
    validate("task", spec)
    return spec


def submit(reg, ref, key, priority, seconds, *, receipt_id=None):
    spec = task_spec(ref, key, priority, seconds, receipt_id=receipt_id)

    def insert():
        asset = reg.get("asset", ref)
        require(asset["id"] == "pwm.pulse" and asset["verification"] == "verified",
                "ineligible input", 4)
        scheduling.require_pin(reg, spec)
        reg.db.execute("INSERT INTO jobs(id,spec,state,checkpoint) VALUES(?,?,?,?)",
                       (spec["id"], encode(spec), node.queued_state(reg), asset["sha256"]))
        return scheduling.submission_receipt(spec)
    return reg.transaction(key, spec, insert)


def _row(reg, job):
    row = reg.db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
    require(row, "unknown job", 3)
    return {**dict(row), "spec": decode(row["spec"])}


def get(reg, job):
    row = _row(reg, job)
    return {**row, **attempts.current(reg, row, now_ms())}


def history(reg, job, limit, offset):
    return attempts.history(reg, _row(reg, job), limit, offset)


def _check_submission(row, key, fingerprint, reply):
    validate_key(key)
    spec = row["spec"]
    validate("task", spec)
    require(spec["id"] == row["id"] == "job-" + digest(encode(key)) and
            fingerprint == digest(encode(spec)) and
            encode(reply) == encode(scheduling.submission_receipt(spec)),
            "invalid work submission receipt", 4)


def submission(reg, key, fingerprint, reply):
    """Validate a persisted submission, never a control or registration response."""
    row = get(reg, "job-" + digest(encode(key)))
    _check_submission(row, key, fingerprint, reply)
    return row


def submitted_job(reg, job, ticket=None):
    """Check the exact local submission without disclosing its request key."""
    require(isinstance(job, str) and fullmatch("job-[0-9a-f]{64}", job), "expected a task ID")
    row = get(reg, job)
    entries = reg.db.execute("SELECT key,hash,response FROM requests WHERE hash=? LIMIT 2",
                             (digest(encode(row["spec"])),)).fetchall()
    require(len(entries) == 1, "missing or ambiguous work submission", 4)
    key, fingerprint, raw = entries[0]
    saved = decode(raw)
    _check_submission(row, key, fingerprint, saved)
    if ticket is not None:
        require(encode(ticket) == encode(saved), "submission differs from this index", 4)
    return row, saved


def latest_outcome(reg, row, *, historical=False):
    """Keep the latest attempt distinct from a subsequent cancel, hold or requeue."""
    state, epoch = row["state"], row["attempt"]
    waiting = ("queued", "node_held", "paused", "cancelled")
    require(type(epoch) is int and epoch >= 0, "invalid attempt number", 4)
    if not historical:
        attempts.require_unused(reg, f"{row['id']}.{epoch + 1}")
    if not epoch:
        require(state in waiting and row["receipt"] is None, "invalid unstarted task", 4)
        return None, None
    rid = attempts.key(row)
    latest, = attempts.history(reg, row, 1, epoch - 1)
    start = attempts.optional(reg, "work.start", rid)
    end = attempts.optional(reg, "work.end", rid)
    if start is not None:
        require(start["id"] == rid and start["snapshot"] == attempts.snapshot(row)
                and start["verifier"] == attempts.VERSION,
                "attempt input or verifier changed", 4)
    if state in attempts.ACTIVE:
        require(end is None and row["receipt"] is None and latest["receipt"] is None,
                "active attempt closed", 4)
        return latest, None
    if start is not None:
        checked, _ = attempts.steps(reg, start)
        require(end and end["id"] == rid and end["completed"] == len(checked)
                and end["results_sha256"] == digest(encode(checked))
                and (end["state"] != "completed" or len(checked) == attempts.STEPS),
                "invalid attempt outcome", 4)
    else:
        require(end is None and latest["receipt"] == rid, "incomplete legacy attempt", 4)
    last = latest["state"]
    require(state == last or (state in waiting and last in ("unknown", "failed", "paused")),
            "task and attempt disagree", 4)
    if last in ("paused", "cancelled"):
        require(row["receipt"] is None and latest["receipt"] is None, "unexpected stop receipt", 4)
        return latest, None
    require(last in ("completed", "failed", "unknown") and row["receipt"] == latest["receipt"] == rid,
            "wrong outcome receipt", 4)
    receipt = attempts.optional(reg, "receipt", rid)
    require(receipt is not None, "outcome receipt missing: reconcile before any retry", 4)
    version = receipt["version"]
    # Older tasks have no journal. A subsequent manual reconciliation can
    # still produce a new unknown receipt, but cannot certify completion.
    require(version == (attempts.VERSION if start else "pulse.verify/1") or
            (not start and last == "unknown" and version == attempts.VERSION),
            "receipt and journal disagree", 4)
    require((last == "completed") == (receipt["failure"] is None) and
            encode(receipt) == encode(_receipt(row, last, receipt["failure"], version)),
            "outcome receipt mismatch", 4)
    if last == "completed":
        scheduling.require_pin(reg, row["spec"])
        asset = reg.get("asset", row["spec"]["input"])
        require(asset["id"] == "pwm.pulse" and asset["verification"] == "verified"
                and asset["sha256"] == row["checkpoint"], "completed input mismatch", 4)
    return latest, receipt


def _open_item(reg, row, requests, matched):
    # A completed flag alone cannot hide a missing receipt or a broken journal.
    item = dict(id=row["id"], state=row["state"])
    spec = row["spec"]
    try:
        entry = reg.db.execute("SELECT key,hash,response FROM requests WHERE rowid=?",
                               (requests.get(digest(encode(spec))),)).fetchone()
        require(entry, "missing or ambiguous work submission", 4)
        _check_submission(row, entry["key"], entry["hash"], decode(entry["response"]))
        if not matched:
            return None
        progress = attempts.current(reg, row, now_ms())["progress"]
        latest, receipt = latest_outcome(reg, row)
        require(latest is None or not latest["legacy"], "missing attempt journal", 4)
        if row["state"] in ("completed", "cancelled"):
            return None
        return dict(item, evidence="checked", input=spec["input"], input_receipt=spec.get("input_receipt"),
                    progress=progress, attempt=latest and dict(id=latest["id"], state=latest["state"]),
                    receipt=receipt and {k: receipt[k] for k in ("id", "execution", "verification")})
    except (Error, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError) as exc:
        # A changed input may itself be the reason this job no longer matches.
        if not matched:
            raise Error("cannot reliably exclude a task with inconsistent references", 4) from exc
        return dict(item, evidence="unconfirmed")


def open_tasks(reg, query, limit=50, offset=0):
    """Reference-only lookup. Do not expose request keys, infer grants or run work."""
    require(isinstance(query, str) and query.strip() and len(query) <= 256, "expected a reference or topic")
    require(type(limit) is int and 1 <= limit <= 100 and type(offset) is int and 0 <= offset <= 2147483647,
            "invalid page")
    term = query.strip().casefold()
    items, states = [], Counter()
    total = 0
    with reg.db:
        reg.db.execute("BEGIN")
        # No persistent index changes. Avoid scanning all requests per job.
        # Duplicate fingerprints do not identify a unique submission.
        requests = {}
        for number, fingerprint in reg.db.execute("SELECT rowid,hash FROM requests"):
            requests[fingerprint] = None if fingerprint in requests else number
        # Many jobs can share a verified input. Reuse only checked records
        # within this one transaction, never across a subsequent page.
        reader = SimpleNamespace(db=reg.db, get=lru_cache(maxsize=128)(reg.get))
        for raw in reg.db.execute("SELECT * FROM jobs ORDER BY id"):
            spec = decode(raw["spec"])
            require(isinstance(spec, dict) and isinstance(spec.get("input"), str)
                    and isinstance(spec.get("input_receipt", ""), str)
                    and isinstance(raw["id"], str) and fullmatch("job-[0-9a-f]{64}", raw["id"])
                    and raw["state"] in (*attempts.ACTIVE, "queued", "paused", "node_held", "unknown",
                                         "failed", "completed", "cancelled"), "invalid task reference", 4)
            refs = (raw["id"], spec["input"], spec.get("input_receipt", ""))
            matched = any(term in ref.casefold() for ref in refs)
            item = _open_item(reader, dict(raw, spec=spec), requests, matched)
            if matched:
                states[raw["state"]] += 1
            if item is None:
                continue
            if offset <= total < offset + limit:
                items.append(item)
            total += 1
    return dict(schema="pos.open-tasks/1", scope="local-index", query=query, matched=sum(states.values()),
                states=dict(states), items=items, total=total, offset=offset, limit=limit, more=total > offset + limit)


def _admission_request(job, pin, first):
    # An older client must not replay a first claim as a checkpoint grant.
    return ["resume-first/1" if first else "resume-one/1", job, pin]


def check_admission(key, fingerprint, reply, proof):
    """Match the saved resume-one request, its response and the journal binding."""
    require(isinstance(reply, dict) and reply.get("schema") == "pos.resume-admission/1" and
            set(reply) == {"schema", "persisted", "job", "snapshot", "attempt", "generation"} and
            type(reply["attempt"]) is int and reply["attempt"] > 0 and type(reply["generation"]) is int and
            reply.get("persisted") is True and proof == digest(encode([key, reply])) and
            fingerprint == digest(encode(_admission_request(reply["job"], reply["snapshot"],
                                                           reply["attempt"] == 1))),
            "resume admission mismatch", 4)


def _admission_key(reg, job, pin):
    """Find a single local request. Never infer admission from task progress."""
    require(isinstance(pin, str) and fullmatch("[0-9a-f]{64}", pin),
            "expected the snapshot manifest SHA-256")
    expected = [digest(encode(_admission_request(job, pin, first))) for first in (False, True)]
    found = None
    # A hold is usable once across ALL jobs. Also inspect replies mentioning
    # the pin, so another job or a damaged request hash cannot hide a conflict.
    for key, fingerprint, raw in reg.db.execute(
            "SELECT key,hash,response FROM requests WHERE hash IN (?,?) OR instr(response,?)>0",
            (*expected, pin)):
        try:
            reply = decode(raw)
        except (Error, ValueError, TypeError, RecursionError) as exc:
            raise Error("invalid stored admission", 4) from exc
        matches = (isinstance(reply, dict) and reply.get("schema") == "pos.resume-admission/1"
                   and reply.get("snapshot") == pin)
        if fingerprint in expected or matches:
            require(found is None and matches and fingerprint in expected and reply.get("job") == job
                    and isinstance(key, str) and key.strip() and len(key) <= 128,
                    "missing or ambiguous resume admission", 4)
            found = key
    if found is None:
        require(attempts.optional(reg, "work.resume", pin) is None, "missing resume request", 4)
        raise Error("unknown resume admission", 3)
    return found


def _recorded_admission(reg, task, latest, key):
    validate_key(key)
    entry = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
    require(entry, "unknown resume admission", 3)
    reply = decode(entry["response"])
    require(isinstance(reply, dict) and reply.get("job") == task["id"] and
            isinstance(reply.get("snapshot"), str), "resume admission mismatch", 4)
    pin = reply["snapshot"]
    original = attempts.optional(reg, "work.resume", pin)
    check_admission(key, entry["hash"], reply, original and original["sha256"])
    # The grant may have outlived the original node hold and attempt.
    restored = attempts.optional(reg, "snapshot.restore", pin)
    number = reply["attempt"]
    first = number == 1
    require(restored and restored["sha256"] == pin and restored["source_paused"] is False and
            restored["held_generation"] == reply["generation"] and number <= task["attempt"],
            "resume admission mismatch", 4)
    if first:
        version = restored.get("first_version")
        require(restored.get("first_job") == task["id"] and not restored["reconciled"] and
                "input_receipt" in task["spec"] and isinstance(version, str) and
                fullmatch("[0-9a-f]{64}", version) and original.get("first_version") == version,
                "first claim does not match the restored queue", 4)
    else:
        require(task["id"] in restored["paused_versions"], "resume admission mismatch", 4)
    rid = f"{task['id']}.{number}"
    start = attempts.optional(reg, "work.start", rid)
    require(start and start["id"] == rid and start["snapshot"] == attempts.snapshot(task)
            and start["checkpoint_valid"] is True and
            (start["restored"] == [] if first else 0 < len(start["restored"]) < attempts.STEPS),
            "resume attempt mismatch", 4)
    if number == task["attempt"]:
        return reply, latest
    admitted, _ = past_outcome(reg, task, number)
    return reply, admitted


def past_outcome(reg, task, number):
    # A later retry or resume cannot supply the outcome of this grant.
    require(type(number) is int and 1 <= number < task["attempt"], "invalid attempt number", 4)
    rid = f"{task['id']}.{number}"
    end = attempts.optional(reg, "work.end", rid)
    require(end and end["state"] in ("paused", "unknown", "failed"), "resume attempt mismatch", 4)
    earlier = dict(task, attempt=number, state=end["state"], receipt=end["receipt"])
    return latest_outcome(reg, earlier, historical=True)


def outcome(reg, key=None, *, job=None, ticket=None, recorded_cases=False,
            admission_key=None, admission_snapshot=None, timeline=False):
    """One read transaction. Never repeat a submission or grant a new lease."""
    require(sum(x is not None for x in (key, job, ticket)) == 1, "need one submission selector")
    require(admission_key is None or admission_snapshot is None, "use only one admission selector")
    if timeline:
        require(not recorded_cases and admission_key is None and admission_snapshot is None,
                "timeline excludes cases and admission details")
        observed_from = now_ms()
    with reg.db:
        reg.db.execute("BEGIN")
        if key is not None:
            validate_key(key)
            entry = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
            require(entry, "unknown task submission", 3)
            saved = decode(entry["response"])
            task = submission(reg, key, entry["hash"], saved)
        else:
            if ticket is not None:
                require(isinstance(ticket, dict) and ticket.get("persisted") is True,
                        "expected a persisted submission")
                job = ticket.get("id")
            task, saved = submitted_job(reg, job, ticket)
        latest, receipt = latest_outcome(reg, task)
        answer = dict(schema="pos.outcome/1", submission=saved, task=task, attempt=latest,
                      receipt=receipt)
        if timeline:
            from .timeline import project
            return project(reg, answer, observed_from)
        if admission_snapshot is not None:
            admission_key = _admission_key(reg, task["id"], admission_snapshot)
        if admission_key is not None:
            answer["admission"], answer["admitted_attempt"] = _recorded_admission(
                reg, task, latest, admission_key)
        if recorded_cases:
            answer["recorded"] = recorded_summary(reg, task, latest)
        return answer


def recorded_summary(reg, task, latest):
    """Use only the attempt checked by latest_outcome in this read transaction."""
    require(task["state"] == "completed" and latest and not latest["legacy"]
            and latest["state"] == "completed" and latest["id"] == attempts.key(task),
            "no completed case journal: use outcome without --recorded-cases", 4)
    asset, source = verification.manifests(reg, task["spec"]["input"])
    verification.require_source(reg, source)
    start = reg.get("work.start", latest["id"])
    cases, _ = attempts.steps(reg, start)
    return dict(scope="simulation", conditions=asset["conditions"],
                tolerance_a=verification.TOLERANCE_A, cases=cases, recomputed=False)


TRANSITIONS = {
    "pause": {"queued": "paused", "running": "pause_requested", "node_held": "paused"},
    "resume": {"paused": "queued"},
    "cancel": {"queued": "cancelled", "paused": "cancelled", "failed": "cancelled",
               "unknown": "cancelled", "running": "cancel_requested",
               "pause_requested": "cancel_requested", "node_held": "cancelled"},
    "retry": {"failed": "queued"},
    "reconcile": {state: "unknown" for state in attempts.ACTIVE},
    "recheck": {"unknown": "queued"},
}


def _binding(key, fingerprint, reply):
    return digest(encode(["task.control/1", key, fingerprint, reply]))


def check_control_reply(key, fingerprint, stored):
    """A task control must match both the original action and the immutable job ID."""
    require(isinstance(stored, dict) and isinstance(stored.get("id"), str),
            "expected a task control", 4)
    bound = "task_control_sha256" in stored
    reply = {k: v for k, v in stored.items() if k != "task_control_sha256"}
    if bound:
        require(stored["task_control_sha256"] == _binding(key, fingerprint, reply),
                "task control binding mismatch", 4)
    action = next((name for name in TRANSITIONS
                   if digest(encode([name, reply["id"]])) == fingerprint), None)
    require(action, "task control request mismatch", 4)
    targets = TRANSITIONS[action].values()
    state = reply.get("state")
    require((state in targets or (state == "node_held" and "queued" in targets))
            and type(reply.get("attempt")) is int and reply["attempt"] >= 0,
            "invalid task control result", 4)
    return reply, action, bound


def control_status(reg, job, key):
    """Read the saved decision and current task from the same database snapshot."""
    validate_key(key)
    with reg.db:
        reg.db.execute("BEGIN")
        task = get(reg, job)
        entry = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
        require(entry, "unknown task control", 3)
        reply, action, bound = check_control_reply(key, entry["hash"], decode(entry["response"]))
        require(reply["id"] == job and encode(reply.get("spec")) == encode(task["spec"])
                and reply.get("checkpoint") == task["checkpoint"] and reply["attempt"] <= task["attempt"],
                "task control does not match current task", 4)
        # Old requests identify the action, but two identical requests under
        # different keys could have returned different states or attempt numbers.
        task["recorded_control"] = dict(action=action, key_bound=bound,
                                        state=reply["state"] if bound else None,
                                        attempt=reply["attempt"] if bound else None)
        return task


def control(reg, job, action, key):
    request = [action, job]
    fingerprint = digest(encode(request))

    def change():
        row = _row(reg, job)
        target = TRANSITIONS[action].get(row["state"])
        require(target, "invalid transition", 4)
        if target == "queued":
            target = node.queued_state(reg)
        if target == "unknown":
            finish(reg, row, "unknown", "owner requested reconciliation")
        else:
            reg.db.execute("UPDATE jobs SET state=?,updated=CURRENT_TIMESTAMP WHERE id=?", (target, job))
        reply = get(reg, job)
        return dict(reply, task_control_sha256=_binding(key, fingerprint, reply))

    stored = reg.transaction(key, request, change)
    reply, _, _ = check_control_reply(key, fingerprint, stored)
    return reply


RECOVER_FINGERPRINT = digest(encode(["recover/1"]))
_EXPIRED = "lease expired without recorded outcome"


def recovery_ref(key):
    return digest(encode(["recover/1", key]))


def _recovery_proof(key, reply, numbers):
    return dict(numbers=numbers, sha256=digest(encode([key, RECOVER_FINGERPRINT, reply, numbers])))


def _recovery_record(reg, key):
    try:
        record = reg.get("work.recovery", recovery_ref(key))
    except Error as exc:
        if exc.code == 3:
            return None
        raise
    require(type(record) is dict, "invalid lease recovery record", 4)
    return record


def check_recovery(reg, key, fingerprint, reply, *, audit_inputs=None):
    """Validate the original batch against its attempts, even after a later recheck."""
    require(fingerprint == RECOVER_FINGERPRINT and type(reply) is dict and set(reply) == {"unknown"},
            "expected a lease recovery request", 4)
    ids = reply["unknown"]
    require(type(ids) is list and all(type(job) is str and fullmatch("job-[0-9a-f]{64}", job) for job in ids)
            and ids == sorted(set(ids)), "invalid recovery list", 4)
    proof = _recovery_record(reg, key)
    if proof is None:
        # Legacy replies share the same fingerprint and contain no attempt numbers.
        return None
    numbers = proof.get("numbers")
    require(type(numbers) is list and len(numbers) == len(ids) and
            all(type(n) is int and n > 0 for n in numbers) and proof == _recovery_proof(key, reply, numbers),
            "lease recovery binding mismatch", 4)
    items = []
    for job, number in zip(ids, numbers, strict=True):
        if audit_inputs is None:
            row, _ = submitted_job(reg, job)
        else:
            # The snapshot checks every submission and verifies these hashes in one pass.
            row = _row(reg, job)
            audit_inputs.add(digest(encode(row["spec"])))
        require(number <= row["attempt"], "lease recovery ahead of task", 4)
        rid = f"{job}.{number}"
        past = dict(row, state="unknown", attempt=number, receipt=rid)
        last, receipt = latest_outcome(reg, past, historical=True)
        require(not last["legacy"] and receipt["failure"] == _EXPIRED,
                "different recovery evidence", 4)
        items.append(dict(job=job, attempt=number, receipt=rid, completed=last["completed"],
                          execution=receipt["execution"], verification=receipt["verification"]))
    return items


def recovery_status(reg, key):
    """Never call recover to find out whether it committed."""
    validate_key(key)
    with reg.db:
        reg.db.execute("BEGIN")
        entry = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
        if entry is None:
            require(_recovery_record(reg, key) is None, "missing lease recovery request", 4)
            raise Error("unknown lease recovery key", 3)
        reply = decode(entry["response"])
        items = check_recovery(reg, key, entry["hash"], reply)
        return dict(schema="pos.recovery-status/1", scope="historical-only", key_bound=items is not None,
                    unknown=reply["unknown"] if items is not None else None, attempts=items,
                    current_state=None, worker_present=None, permits_execution=False)


def recover(reg, key):
    """Explicitly retire expired leases. Do not reissue work, including pure reads."""
    created = False

    def expire():
        nonlocal created
        require(_recovery_record(reg, key) is None, "missing lease recovery request", 4)
        unknown, numbers = [], []
        ids = reg.db.execute("SELECT id FROM jobs WHERE state IN (?,?,?) ORDER BY id",
                             attempts.ACTIVE).fetchall()
        for item in ids:
            row = get(reg, item["id"])
            if row["lease"] and row["lease"]["expired"]:
                finish(reg, row, "unknown", _EXPIRED)
                unknown.append(row["id"])
                numbers.append(row["attempt"])
        reply = dict(unknown=unknown)
        reg._store("work.recovery", recovery_ref(key), _recovery_proof(key, reply, numbers))
        require(check_recovery(reg, key, RECOVER_FINGERPRINT, reply) is not None,
                "missing lease recovery proof", 4)
        created = True
        return reply

    reply = reg.transaction(key, ["recover/1"], expire)
    if not created:
        with reg.db:
            reg.db.execute("BEGIN")
            check_recovery(reg, key, RECOVER_FINGERPRINT, reply)
    return reply


def claim(reg, *, expect=None, ticket=None, one_shot=False, pause_on_pressure=False):
    require(expect is None or ticket is None, "use only one worker selector")
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        job = scheduling.next_job(reg) if node.admitted(reg) else None
        if job is None or not node.admitted(reg):
            require(expect is None and ticket is None, "expected work is not available on this node", 4)
            return None
        require(expect is None or job == expect, "another job is next: preview again", 4)
        if ticket is not None:
            # Only a new submission, never a later requeue after work started.
            # Check the input and optional execution even when the ID matches.
            row, _ = submitted_job(reg, job, ticket)
            require(row["attempt"] == 0 and row["receipt"] is None,
                    "already attempted: check the recorded outcome", 4)
        return _start(reg, job, one_shot, pause_on_pressure)


def _start(reg, job, one_shot, pause_on_pressure, *, grant_id=None):
    """The caller checked this job and admission in the same write transaction."""
    reg.db.execute("""UPDATE jobs SET state='running', attempt=attempt+1, receipt=NULL,
                    updated=CURRENT_TIMESTAMP WHERE id=?""", (job,))
    claimed = _row(reg, job)
    validate("task", claimed["spec"])
    require(claimed["spec"]["id"] == job, "task identity mismatch", 4)
    attempts.require_unused(reg, attempts.key(claimed))
    attempts.start_attempt(reg, claimed, now_ms(), pause_on_pressure=pause_on_pressure, grant_id=grant_id)
    if one_shot:
        # A dedicated worker can still hold memory while delivering a committed reply.
        node.watch_exit(reg, attempts.key(claimed))
    return get(reg, job)


def _paused_version(reg, row, pauses):
    # A later resume -> pause can keep both the attempt and node generation.
    # Include the count of committed manual pauses, not a wall clock timestamp.
    end = attempts.optional(reg, "work.end", attempts.key(row))
    return digest(encode([attempts.key(row), attempts.snapshot(row), end, pauses]))


def paused_version(reg, row):
    pauses, = reg.db.execute("SELECT count(*) FROM requests WHERE hash=?",
                             (digest(encode(["pause", row["id"]])),)).fetchone()
    return _paused_version(reg, row, pauses)


def checked_pause(reg, row):
    require(row["state"] == "paused" and "input_receipt" in row["spec"],
            "need a pinned pause", 4)
    last, _ = latest_outcome(reg, row)
    require(last and not last["legacy"] and last["state"] == "paused" and
            0 < last["completed"] < attempts.STEPS, "need a partial checkpoint", 4)
    return last


def start_checkpoint(reg, row, last, *, grant_id=None):
    claimed = _start(reg, row["id"], one_shot=True, pause_on_pressure=True, grant_id=grant_id)
    start = reg.get("work.start", attempts.key(claimed))
    require(start["checkpoint_valid"] and len(start["restored"]) == last["completed"],
            "cannot reuse this checkpoint", 4)
    return claimed


def paused_versions(reg):
    """Capture pinned, paused work before installing a fresh snapshot hold."""
    if node.policy(reg)["paused"]:
        return {}
    rows = reg.db.execute("SELECT id FROM jobs WHERE state='paused' AND attempt>0")
    versions = {}
    counts = None
    for job, in rows:
        row = _row(reg, job)
        if "input_receipt" not in row["spec"]:
            continue
        if counts is None:
            counts = Counter(h for h, in reg.db.execute("SELECT hash FROM requests"))
        versions[job] = _paused_version(reg, row, counts[digest(encode(["pause", job]))])
    return versions


def pause_history(reg, job):
    # A pause and a resume can restore the same visible state and attempt.
    toggles = [digest(encode([action, job])) for action in ("resume", "pause")]
    changes = reg.db.execute("SELECT key,hash FROM requests WHERE hash IN (?,?) ORDER BY key", toggles)
    return [tuple(r) for r in changes]


def _first_version(reg, row):
    return digest(encode([attempts.snapshot(row), pause_history(reg, row["id"])]))


def first_queued(reg):
    """Capture only the original eligible head, before queued rows become node holds."""
    job = scheduling.next_job(reg)
    if job is None:
        return {}
    row = _row(reg, job)
    if row["attempt"] or row["receipt"] is not None or "input_receipt" not in row["spec"]:
        return {}
    return dict(first_job=job, first_version=_first_version(reg, row))


def resume_one(reg, job, pin, key, *, ticket=None):
    """Owner grants a single foreground attempt, never general admission."""
    require(fullmatch("[0-9a-f]{64}", pin), "expected the snapshot manifest SHA-256")
    first = ticket is not None
    require(first == (job is None), "choose a checkpoint or a first submission")
    if first:
        require(isinstance(ticket, dict) and ticket.get("persisted") is True and
                isinstance(ticket.get("id"), str) and "input_receipt" in ticket,
                "expected a pinned submission")
        job = ticket["id"]
    claimed = None

    def admit():
        nonlocal claimed
        restored = attempts.optional(reg, "snapshot.restore", pin)
        current = node.policy(reg)
        require(restored and restored["sha256"] == pin and
                restored.get("held_generation") == current["generation"],
                "need the unchanged hold of this restored snapshot", 4)
        node.require_resume(reg, current, recovery=restored)
        require(not reg.db.execute("SELECT 1 FROM jobs WHERE state='queued'").fetchone(),
                "unexpected open queue", 4)
        if first:
            row, _ = submitted_job(reg, job, ticket)
            require(restored["source_paused"] is False and not restored["reconciled"] and
                    restored.get("first_job") == job and row["state"] == "node_held" and
                    row["attempt"] == 0 and row["receipt"] is None and
                    restored["first_version"] == _first_version(reg, row),
                    "expected the unchanged pinned queue head from this snapshot", 4)
            # All held rows compete in their original order without releasing any.
            require(scheduling.next_job(reg, include_held=True) == job and not node.resource_reasons(reg),
                    "cannot claim the original queue head here", 4)
            claimed = _start(reg, job, one_shot=True, pause_on_pressure=True)
        else:
            row = get(reg, job)
            require(restored["paused_versions"].get(job) == paused_version(reg, row),
                    "expected an unchanged pinned pause from this snapshot", 4)
            last = checked_pause(reg, row)
            # A checkpoint is explicitly selected outside the waiting queue.
            reg.db.execute("UPDATE jobs SET state='queued' WHERE id=?", (job,))
            require(scheduling.next_job(reg) == job and not node.resource_reasons(reg),
                    "cannot run this checkpoint here", 4)
            claimed = start_checkpoint(reg, row, last)
        admission = dict(schema="pos.resume-admission/1", persisted=True, job=job, snapshot=pin,
                         attempt=claimed["attempt"], generation=current["generation"])
        # Exactly one use of this restore hold. The request table only hashes
        # inputs, so bind its reply to the key in the immutable journal too.
        proof = dict(sha256=digest(encode([key, admission])))
        if first:
            proof["first_version"] = restored["first_version"]
        reg._store("work.resume", pin, proof)
        return admission

    request = _admission_request(job, pin, first)
    admission = reg.transaction(key, request, admit)
    if claimed is not None:
        _run(reg, claimed, attempts.STEPS, True)
    else:
        original = attempts.optional(reg, "work.resume", pin)
        check_admission(key, digest(encode(request)), admission, original and original["sha256"])
        require(first == (admission["attempt"] == 1), "wrong admission mode", 4)
        if first:
            submitted_job(reg, job, ticket)
    return dict(admission=admission, replayed=claimed is None, task=get(reg, job))


def _live(reg, claimed, *, reconcile=False):
    row = get(reg, claimed["id"])
    require(row["attempt"] == claimed["attempt"] and row["state"] in attempts.ACTIVE and
            attempts.snapshot(row) == attempts.snapshot(claimed), "stale attempt", 4)
    if not reconcile:
        start = reg.get("work.start", attempts.key(row))
        require(start["snapshot"] == attempts.snapshot(row) and
                row["lease"] and not row["lease"]["expired"], "expired or invalid lease", 4)
    return row


def _stop(reg, current, state, *, now=None, pause_reasons=None):
    attempts.close(reg, current, state, None, now_ms() if now is None else now,
                   pause_reasons=pause_reasons)
    reg.db.execute("UPDATE jobs SET state=?,updated=CURRENT_TIMESTAMP WHERE id=?",
                   (state, current["id"]))


def _completion_error(reg, row, seen):
    """Check the original evidence under the write lock, without re-running the solver."""
    spec = row["spec"]
    ref = spec["input"]
    try:
        asset, source = verification.manifests(reg, ref)
        verification.require_source(reg, source)
        require(asset["sha256"] == row["checkpoint"], "input changed", 4)
        parent = asset["dependencies"][0]
        reg.payload(parent, recheck=True)
        reg.payload(ref, recheck=True)
    except (Error, OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        return "source or simulation input no longer available"
    try:
        # The lookup before computation can scan a long history. Revalidate that
        # receipt by ID here. Only content-only requests may use another if lost.
        receipt_id = spec.get("input_receipt")
        if receipt_id is None and seen and reg.db.execute(
                "SELECT 1 FROM records WHERE kind='receipt' AND ref=?", (seen,)).fetchone():
            receipt_id = seen
        origin(reg, ref, parent, receipt_id=receipt_id)
    except (Error, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        return "original simulation receipt no longer available"
    return None


def _within_budget(row, now, started):
    # The persistent clock can lag while the worker waits for the write lock
    # or checks inputs. The monotonic timer belongs only to this process.
    require(started is not None, "missing worker timer", 4)
    seconds = row["spec"]["budget"]["seconds"]
    return (now <= row["lease"]["started_ms"] + seconds * 1000 and
            time.monotonic() - started <= seconds)


def finish(reg, row, state, failure, expected=None, *, seen=None, started=None):
    """Called inside one write transaction, including the attempt and receipt."""
    current = _live(reg, row, reconcile=state == "unknown")
    if state == "completed" and current["state"] != "running":
        _stop(reg, current, "paused" if current["state"] == "pause_requested" else "cancelled")
        return
    if state == "completed":
        failure = _completion_error(reg, current, seen)
        if failure:
            state = "failed"
        # Checking a large input also consumes lease and attempt time.
        current = _live(reg, row)
    now = now_ms()
    if state == "completed" and not _within_budget(current, now, started):
        state, failure = "failed", "verification over budget"
    rid = attempts.key(row)
    attempts.close(reg, current, state, rid, now, expected)
    if state == "unknown":
        node.watch_exit(reg, rid)
    changed = reg.db.execute("""UPDATE jobs SET state=?,receipt=?,updated=CURRENT_TIMESTAMP
        WHERE id=? AND attempt=? AND state=?""",
        (state, rid, row["id"], row["attempt"], current["state"]))
    require(changed.rowcount == 1, "stale attempt", 4)
    reg._receipt(_receipt(row, state, failure, attempts.VERSION), internal=True)


def _receipt(row, state, failure, version):
    pin = row["spec"].get("input_receipt")
    return dict(schema="pos.receipt/1", id=attempts.key(row), node="local", version=version,
                capability="pulse.verify", attempt=row["attempt"], execution=state,
                verification="passed" if state == "completed" else state,
                scope="simulation", result="trajectory replay " + state + (" for " + pin if pin else ""),
                artifacts=[row["spec"]["input"]] if state == "completed" else [],
                failure=failure, unknowns=["lost outcome"] if state == "unknown" else [])


def _requested_stop(reg, row, pause_on_pressure):
    sample = None
    if _live(reg, row)["state"] == "running":
        if pause_on_pressure:
            sample = node.pressure_sample(reg)
        if sample is None:
            return False
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        current = _live(reg, row)
        if current["state"] == "running":
            # Confirm under the same lock that settles the attempt. An intervening
            # owner request takes precedence over the earlier resource sample.
            reasons = node.resource_reasons(reg, sample=sample) if sample is not None else []
            if not reasons:
                return False
            _stop(reg, current, "paused", pause_reasons=reasons)
        else:
            _stop(reg, current, "paused" if current["state"] == "pause_requested" else "cancelled")
        return True


def _save(reg, row, index, result, yield_after, started):
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        current = _live(reg, row)
        require(current["progress"]["completed"] == index, "out of order checkpoint", 4)
        now = now_ms()
        require(_within_budget(current, now, started), "verification over budget", 4)
        attempts.checkpoint(reg, current, index, result, now)
        reg.db.execute("UPDATE jobs SET updated=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
        if current["state"] == "cancel_requested":
            _stop(reg, current, "cancelled", now=now)
            return True
        if current["state"] == "pause_requested" or yield_after:
            _stop(reg, current, "paused", now=now)
            return True
    return False


def work(reg, max_steps=attempts.STEPS, *, expect=None, ticket=None, one_shot=False, pause_on_pressure=False):
    require(1 <= max_steps <= attempts.STEPS, "invalid step limit")
    row = claim(reg, expect=expect, ticket=ticket, one_shot=one_shot, pause_on_pressure=pause_on_pressure)
    if row is None:
        return {"state": "idle"}
    return _run(reg, row, max_steps, pause_on_pressure)


def _run(reg, row, max_steps, pause_on_pressure):
    spec = row["spec"]
    start = time.monotonic()
    expected = None
    seen = None
    try:
        record = reg.get("work.start", attempts.key(row))
        require(record["checkpoint_valid"], "invalid recovery checkpoint", 4)
        if pause_on_pressure and _requested_stop(reg, row, True):
            return get(reg, row["id"])
        scheduling.require_pin(reg, spec)
        asset, source, evidence, result = verification.load_pulse(reg, spec["input"])
        if "input_receipt" not in spec:
            seen = origin(reg, spec["input"], asset["dependencies"][0])["id"]
        require(asset["sha256"] == row["checkpoint"], "input changed", 4)
        output = result["output"]
        checked = record["restored"]
        done = len(checked)
        for index in range(done, attempts.STEPS):
            if _requested_stop(reg, row, pause_on_pressure):
                return get(reg, row["id"])
            if index > done:
                verification.require_source(reg, source)
            summary = verification.verify_case(evidence["frames"][index], output["cases"][index], output)
            require(time.monotonic() - start <= spec["budget"]["seconds"], "verification over budget")
            yield_after = index + 1 < attempts.STEPS and index + 1 - done >= max_steps
            if _save(reg, row, index, summary, yield_after, start):
                return get(reg, row["id"])
            checked.append(summary)
        verification.match_report(result["check"], dict(cases=checked,
                                  tolerance_a=verification.TOLERANCE_A, scope="simulation"))
        require(time.monotonic() - start <= spec["budget"]["seconds"], "verification over budget")
        expected = digest(encode(checked))
        state, reason = "completed", None
    except Error as exc:
        state, reason = "failed", str(exc)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, OSError, *DATABASE_ERRORS):
        state, reason = "failed", "input, verification or time budget failed"
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        finish(reg, row, state, reason, expected, seen=seen, started=start)
    return get(reg, row["id"])
