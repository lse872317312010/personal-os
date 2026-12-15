"""Local single-purpose workers. Never infer completion or automatically retry."""
import sqlite3
import time

from . import attempts, node, verification
from .core import Error, decode, digest, encode, require, validate
from .reuse import origin


def now_ms():
    return time.time_ns() // 1_000_000


def submit(reg, ref, key, priority, seconds):
    spec = dict(schema="pos.task/1", id="job-" + digest(encode(key)), input=ref,
                goal="复核已有仿真及来源", capability="pulse.verify",
                acceptance="逐点解析校验及摘要一致", budget=dict(seconds=seconds, paid=0),
                priority=priority, environment="local", permissions="local-read",
                migration="Pinned", preemption="between-attempts")
    validate("task", spec)

    def insert():
        asset = reg.get("asset", ref)
        require(asset["id"] == "pwm.pulse" and asset["verification"] == "verified",
                "ineligible input", 4)
        reg.db.execute("INSERT INTO jobs(id,spec,state,checkpoint) VALUES(?,?,?,?)",
                       (spec["id"], encode(spec), node.queued_state(reg), asset["sha256"]))
        return {"persisted": True, "id": spec["id"], "input": ref}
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


def control(reg, job, action, key):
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
        return get(reg, job)
    return reg.transaction(key, [action, job], change)


def recover(reg, key):
    """Explicitly retire expired leases. Do not reissue work, including pure reads."""
    def expire():
        unknown = []
        ids = reg.db.execute("SELECT id FROM jobs WHERE state IN (?,?,?) ORDER BY id",
                             attempts.ACTIVE).fetchall()
        for item in ids:
            row = get(reg, item["id"])
            if row["lease"] and row["lease"]["expired"]:
                finish(reg, row, "unknown", "lease expired without recorded outcome")
                unknown.append(row["id"])
        return dict(unknown=unknown)

    return reg.transaction(key, ["recover/1"], expire)


def claim(reg):
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        if not node.admitted(reg):
            return None
        row = reg.db.execute("""SELECT id FROM jobs WHERE state='queued'
            ORDER BY json_extract(CAST(spec AS TEXT),'$.priority') DESC,rowid LIMIT 1""").fetchone()
        if not row:
            return None
        job = row["id"]
        reg.db.execute("""UPDATE jobs SET state='running', attempt=attempt+1, receipt=NULL,
                        updated=CURRENT_TIMESTAMP WHERE id=?""", (job,))
        claimed = _row(reg, job)
        validate("task", claimed["spec"])
        require(claimed["spec"]["id"] == job, "task identity mismatch", 4)
        attempts.start_attempt(reg, claimed, now_ms())
        return get(reg, job)


def _live(reg, claimed, *, reconcile=False):
    row = get(reg, claimed["id"])
    require(row["attempt"] == claimed["attempt"] and row["state"] in attempts.ACTIVE and
            attempts.snapshot(row) == attempts.snapshot(claimed), "stale attempt", 4)
    if not reconcile:
        start = reg.get("work.start", attempts.key(row))
        require(start["snapshot"] == attempts.snapshot(row) and
                row["lease"] and not row["lease"]["expired"], "expired or invalid lease", 4)
    return row


def _stop(reg, row, state):
    attempts.close(reg, row, state, None, now_ms())
    reg.db.execute("UPDATE jobs SET state=?,updated=CURRENT_TIMESTAMP WHERE id=?",
                   (state, row["id"]))


def finish(reg, row, state, failure, expected=None):
    """Called inside one write transaction, including the attempt and receipt."""
    current = _live(reg, row, reconcile=state == "unknown")
    if state == "completed" and current["state"] != "running":
        _stop(reg, row, "paused" if current["state"] == "pause_requested" else "cancelled")
        return
    now = now_ms()
    if state == "completed" and now > current["lease"]["started_ms"] + row["spec"]["budget"]["seconds"] * 1000:
        state, failure = "failed", "verification over budget"
    rid = attempts.key(row)
    attempts.close(reg, row, state, rid, now, expected)
    if state == "unknown":
        node.watch_lost(reg, rid)
    changed = reg.db.execute("""UPDATE jobs SET state=?,receipt=?,updated=CURRENT_TIMESTAMP
        WHERE id=? AND attempt=? AND state=?""",
        (state, rid, row["id"], row["attempt"], current["state"]))
    require(changed.rowcount == 1, "stale attempt", 4)
    reg._receipt(dict(schema="pos.receipt/1", id=rid, node="local", version=attempts.VERSION,
                      capability="pulse.verify", attempt=row["attempt"], execution=state,
                      verification="passed" if state == "completed" else state,
                      scope="simulation", result="trajectory replay " + state,
                      artifacts=[row["spec"]["input"]] if state == "completed" else [],
                      failure=failure, unknowns=["lost outcome"] if state == "unknown" else []),
                 internal=True)


def _requested_stop(reg, row):
    if _live(reg, row)["state"] == "running":
        return False
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        current = _live(reg, row)
        if current["state"] == "running":
            return False
        _stop(reg, row, "paused" if current["state"] == "pause_requested" else "cancelled")
        return True


def _save(reg, row, index, result, yield_after):
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        current = _live(reg, row)
        require(current["progress"]["completed"] == index, "out of order checkpoint", 4)
        now = now_ms()
        require(now <= current["lease"]["started_ms"] + row["spec"]["budget"]["seconds"] * 1000,
                "verification over budget", 4)
        attempts.checkpoint(reg, row, index, result, now)
        reg.db.execute("UPDATE jobs SET updated=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
        if current["state"] == "cancel_requested":
            _stop(reg, row, "cancelled")
            return True
        if current["state"] == "pause_requested" or yield_after:
            _stop(reg, row, "paused")
            return True
    return False


def work(reg, max_steps=attempts.STEPS):
    require(1 <= max_steps <= attempts.STEPS, "invalid step limit")
    row = claim(reg)
    if row is None:
        return {"state": "idle"}
    spec = row["spec"]
    start = time.monotonic()
    expected = None
    try:
        record = reg.get("work.start", attempts.key(row))
        require(record["checkpoint_valid"], "invalid recovery checkpoint", 4)
        asset, source, evidence, result = verification.load_pulse(reg, spec["input"])
        project = reg.projects.get(source["project"])
        require(project and project["level"] in ("L2", "L3"), "source unavailable", 4)
        origin(reg, spec["input"], asset["dependencies"][0])
        require(asset["sha256"] == row["checkpoint"], "input changed", 4)
        output = result["output"]
        checked = record["restored"]
        done = len(checked)
        for index in range(done, attempts.STEPS):
            if _requested_stop(reg, row):
                return get(reg, row["id"])
            summary = verification.verify_case(evidence["frames"][index], output["cases"][index], output)
            require(time.monotonic() - start <= spec["budget"]["seconds"], "verification over budget")
            yield_after = index + 1 < attempts.STEPS and index + 1 - done >= max_steps
            if _save(reg, row, index, summary, yield_after):
                return get(reg, row["id"])
            checked.append(summary)
        verification.match_report(result["check"], dict(cases=checked,
                                  tolerance_a=verification.TOLERANCE_A, scope="simulation"))
        require(time.monotonic() - start <= spec["budget"]["seconds"], "verification over budget")
        expected = digest(encode(checked))
        state, reason = "completed", None
    except Error as exc:
        state, reason = "failed", str(exc)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, sqlite3.Error):
        state, reason = "failed", "input, verification or time budget failed"
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        finish(reg, row, state, reason, expected)
    return get(reg, row["id"])
