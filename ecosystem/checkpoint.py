"""One owner-authorized continuation on the original local node. No queue release."""
import re
import secrets

from . import attempts, jobs, node, scheduling
from .core import decode, digest, encode, require, validate_key

SCHEMA = "pos.checkpoint-grant/1"


def _request(ticket, expected):
    return ["checkpoint.grant/1", ticket, expected]


def _ticket(data):
    return dict(persisted=True, id=data["job"], input=data["input"], input_receipt=data["input_receipt"])


def _proof(key, data):
    return dict(key=key, version=data["version"], generation=data["generation"],
                sha256=digest(encode([key, data])))


def _version(reg, row, policy):
    # A resume followed by a pause can reuse an attempt number. Bind both
    # actions, so losing the last pause alone cannot undo invalidation.
    toggles = [digest(encode([action, row["id"]])) for action in ("resume", "pause")]
    changes = reg.db.execute("SELECT key,hash FROM requests WHERE hash IN (?,?) ORDER BY key", toggles)
    control = policy.get("last_control_generation", policy["generation"])
    return digest(encode([attempts.key(row), attempts.snapshot(row),
                          reg.get("work.end", attempts.key(row)), control, [tuple(r) for r in changes]]))


def _load(reg, grant_id=None, *, key=None):
    require((grant_id is None) != (key is None), "need a grant ID or an issue key")
    if grant_id is not None:
        require(isinstance(grant_id, str) and re.fullmatch("grant-[0-9a-f]{64}", grant_id),
                "expected a checkpoint grant ID")
        proof = reg.get("work.grant", grant_id)
        key = proof["key"]
    validate_key(key)
    entry = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
    require(entry, "missing checkpoint grant", 3 if grant_id is None else 4)
    data = decode(entry["response"])
    require(isinstance(data, dict) and data.get("schema") == SCHEMA and data.get("persisted") is True
            and type(data.get("attempt")) is int and data["attempt"] > 0
            and type(data.get("generation")) is int and data["generation"] >= 0,
            "wrong checkpoint grant", 4)
    if grant_id is None:
        grant_id = data["id"]
        proof = attempts.optional(reg, "work.grant", grant_id)
    require(data["id"] == grant_id and encode(proof) == encode(_proof(key, data))
            and entry["hash"] == digest(encode(_request(_ticket(data), data["expected"]))),
            "checkpoint grant mismatch", 4)
    return data


def _issued(reg):
    """Check both sides even beyond a page. A lost row can hide a second candidate."""
    count, = reg.db.execute("""
        SELECT count(*) FROM requests WHERE CASE WHEN json_valid(CAST(response AS TEXT))
        THEN json_extract(CAST(response AS TEXT), '$.schema') END = ?""", (SCHEMA,)).fetchone()
    for ref, in reg.db.execute("SELECT ref FROM records WHERE kind='work.grant' ORDER BY rowid"):
        # _load proves each distinct grant ID maps to its own request.
        yield _load(reg, ref)
        count -= 1
    require(count == 0, "missing checkpoint grant proof", 4)


def _inspect(reg, ticket):
    require(isinstance(ticket, dict) and ticket.get("persisted") is True and "input_receipt" in ticket,
            "expected a pinned submission", 4)
    row, _ = jobs.submitted_job(reg, ticket.get("id"), ticket)
    policy = node.policy(reg)
    require(not policy["paused"], "paused node", 4)
    last = jobs.checked_pause(reg, row)
    scheduling.require_checkpoint_input(reg, row)
    version = _version(reg, row, policy)
    revoked = []
    for issued in _issued(reg):
        if issued["version"] == version:
            require(_decision(reg, issued) == "revoked", "checkpoint already granted", 4)
            revoked.append(issued["id"])
    return dict(schema="pos.checkpoint-preview/1", task=row, attempt=last, generation=policy["generation"],
                version=version, expected=digest(encode([version, sorted(revoked)])))


def preview(reg, ticket):
    """Bind owner review to this pause and all prior revocations, with no reservation."""
    with reg.db:
        reg.db.execute("BEGIN")
        return _inspect(reg, ticket)


def grant(reg, ticket, expected, key):
    """Recheck the preview under the issue lock, without releasing the task to the queue."""
    require(isinstance(expected, str) and re.fullmatch("[0-9a-f]{64}", expected),
            "expected the checkpoint preview digest")

    def issue():
        reviewed = _inspect(reg, ticket)
        require(reviewed["expected"] == expected, "stale checkpoint preview", 4)
        row = reviewed["task"]
        ref = "grant-" + secrets.token_hex(32)
        data = dict(schema=SCHEMA, id=ref, persisted=True, job=row["id"], attempt=row["attempt"],
                    input=ticket["input"], input_receipt=ticket["input_receipt"],
                    generation=reviewed["generation"], version=reviewed["version"], expected=expected)
        reg._store("work.grant", ref, _proof(key, data))
        return data

    reply = reg.transaction(key, _request(ticket, expected), issue)
    saved = _load(reg, key=key)
    require(encode(saved) == encode(reply), "checkpoint grant mismatch", 4)
    return saved


def _decision(reg, data):
    """The next attempt may instead have been started manually. Require a two-way link."""
    ref = data["id"]
    number = data["attempt"] + 1
    start = attempts.optional(reg, "work.start", f"{data['job']}.{number}")
    linked = start is not None and start.get("checkpoint_grant") == ref
    use = attempts.optional(reg, "work.grant-use", ref)
    revoked = attempts.optional(reg, "work.grant-revoke", ref)
    if use is None:
        require(not linked and revoked is None, "missing checkpoint decision", 4)
        return None
    state = use["state"]
    require(state in ("revoked", "claimed") and use["grant"] == digest(encode(data))
            and (state == "claimed") == linked and (state == "revoked") == (revoked is not None),
            "checkpoint decision mismatch", 4)
    if revoked is not None:
        require(revoked["sha256"] == digest(encode([ref, use])), "checkpoint revocation mismatch", 4)
    if linked:
        prior = f"{data['job']}.{data['attempt']}"
        restored = attempts.paused_steps(reg, prior, start["snapshot"], reg.get("work.end", prior))
        require(start["id"] == f"{data['job']}.{number}" and start["checkpoint_valid"] is True
                and start.get("pause_on_pressure") is True and 0 < len(restored) < attempts.STEPS
                and encode(restored) == encode(start["restored"]), "checkpoint claim mismatch", 4)
    return state


def _matches(reg, data, row):
    current = node.policy(reg)
    return (not current["paused"] and current["generation"] >= data["generation"]
            and row["state"] == "paused" and row["attempt"] == data["attempt"]
            and _version(reg, row, current) == data["version"])


def _status(reg, data, *, submissions=None):
    job = data["job"]
    if submissions is not None and job in submissions:
        row, saved = submissions[job]
        require(encode(saved) == encode(_ticket(data)), "checkpoint submission mismatch", 4)
    else:
        row, saved = jobs.submitted_job(reg, job, _ticket(data))
        if submissions is not None:
            submissions[job] = row, saved
    state = _decision(reg, data)
    claimed = receipt = None
    if state == "claimed":
        number = data["attempt"] + 1
        if row["attempt"] == number:
            claimed, receipt = jobs.latest_outcome(reg, row)
        else:
            claimed, receipt = jobs.past_outcome(reg, row, number)
    elif state is None:
        state = "granted" if _matches(reg, data, row) else "stale"
        if state == "granted":
            jobs.checked_pause(reg, row)
    return dict(schema="pos.checkpoint-status/1", grant=data, state=state, task=row,
                claimed_attempt=claimed, claimed_receipt=receipt)


def _evidence(reg, detail):
    """Follow the grant, even when a later attempt now owns the task row."""
    task = detail["task"]
    paused_worker = claimed_worker = recorded = None
    if detail["state"] == "granted":
        scheduling.require_checkpoint_input(reg, task)
        paused_worker = node.requested_worker(reg, attempts.key(task))
    elif detail["state"] == "claimed":
        claimed = detail["claimed_attempt"]
        claimed_worker = node.requested_worker(reg, claimed["id"])
        if claimed["state"] == "completed":
            recorded = jobs.recorded_summary(reg, task, claimed)
    return dict(paused_worker=paused_worker, claimed_worker=claimed_worker, recorded=recorded)


def status(reg, grant_id=None, *, key=None, evidence=False):
    with reg.db:
        reg.db.execute("BEGIN")
        detail = _status(reg, _load(reg, grant_id, key=key))
        if evidence:
            detail.update(_evidence(reg, detail))
        return detail


def find(reg, query, limit=50, offset=0):
    """Only local grant references. Never infer the owner's choice or release a task."""
    require(isinstance(query, str) and query.strip() and len(query) <= 256, "expected a reference or topic")
    require(type(limit) is int and 1 <= limit <= 100 and type(offset) is int and 0 <= offset <= 2147483647,
            "invalid page")
    term = query.casefold()
    fields = ("id", "job", "input", "input_receipt")
    items = []
    total = 0
    with reg.db:
        reg.db.execute("BEGIN")
        # Multiple grants can refer to the same task. Reuse its checked
        # submission only within this one page and one read transaction.
        submissions = {}
        for data in _issued(reg):
            if not any(term in data[name].casefold() for name in fields):
                continue
            if offset <= total < offset + limit:
                detail = _status(reg, data, submissions=submissions)
                refs = {name: data[name] for name in fields}
                items.append(dict(**refs, attempt=data["attempt"], state=detail["state"],
                                  task_state=detail["task"]["state"]))
            total += 1
    return dict(schema="pos.checkpoint-list/1", scope="local-index", query=query, items=items,
                total=total, offset=offset, limit=limit, more=total > offset + limit)


def _claim(reg, data):
    row, _ = jobs.submitted_job(reg, data["job"], _ticket(data))
    require(_matches(reg, data, row), "stale checkpoint grant", 4)
    last = jobs.checked_pause(reg, row)
    node.require_prior_exit(reg, row["id"], row["attempt"])
    scheduling.require_checkpoint_input(reg, row)
    require(node.admitted(reg), "node admission refused", 4)
    return jobs.start_checkpoint(reg, row, last, grant_id=data["id"])


def _decide(reg, grant_id, action):
    claimed = None
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        data = _load(reg, grant_id)
        previous = _decision(reg, data)
        require(previous is None or previous == action, "checkpoint already claimed or revoked", 4)
        if previous is None:
            if action == "claimed":
                claimed = _claim(reg, data)
            decision = dict(state=action, grant=digest(encode(data)))
            reg._store("work.grant-use", grant_id, decision)
            if action == "revoked":
                # Like a claim's work.start, an independent receipt makes a
                # missing decision fail closed rather than reopen a grant.
                reg._store("work.grant-revoke", grant_id, dict(sha256=digest(encode([grant_id, decision]))))
    # Once committed, a lost reply or a lost worker can never start a second attempt.
    if claimed is not None:
        jobs._run(reg, claimed, attempts.STEPS, True)
    return dict(status(reg, grant_id), replayed=previous is not None)


def run(reg, grant_id):
    return _decide(reg, grant_id, "claimed")


def revoke(reg, grant_id):
    return _decide(reg, grant_id, "revoked")
