"""Local one-shot verification queue. No external side effects or implicit retries."""
import sqlite3
import time

from .core import Error, decode, digest, encode, require, validate
from .verification import replay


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
        reg.db.execute("INSERT INTO jobs(id,spec,state,checkpoint) VALUES(?,?,'queued',?)",
                       (spec["id"], encode(spec), asset["sha256"]))
        return {"persisted": True, "id": spec["id"], "input": ref}
    return reg.transaction(key, spec, insert)


def get(reg, job):
    row = reg.db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
    require(row, "unknown job", 3)
    return {**dict(row), "spec": decode(row["spec"])}


TRANSITIONS = {
    "pause": ({"queued"}, "paused"),
    "resume": ({"paused"}, "queued"),
    "cancel": ({"queued", "paused", "failed", "unknown"}, "cancelled"),
    "retry": ({"failed"}, "queued"),
    "reconcile": ({"running"}, "unknown"),
    "recheck": ({"unknown"}, "queued"),
}


def control(reg, job, action, key):
    allowed, target = TRANSITIONS[action]

    def change():
        row = get(reg, job)
        require(row["state"] in allowed, "invalid transition", 4)
        reg.db.execute("UPDATE jobs SET state=?,updated=CURRENT_TIMESTAMP WHERE id=?", (target, job))
        if target == "unknown":
            finish(reg, row, "unknown", "owner requested reconciliation", expected="unknown")
        return get(reg, job)
    return reg.transaction(key, [action, job], change)


def claim(reg):
    with reg.db:
        reg.db.execute("BEGIN IMMEDIATE")
        row = reg.db.execute("""SELECT id FROM jobs WHERE state='queued'
            ORDER BY json_extract(CAST(spec AS TEXT),'$.priority') DESC,rowid LIMIT 1""").fetchone()
        if not row:
            return None
        reg.db.execute("""UPDATE jobs SET state='running', attempt=attempt+1, receipt=NULL,
                        updated=CURRENT_TIMESTAMP WHERE id=?""", (row["id"],))
        return get(reg, row["id"])


def finish(reg, row, state, failure, expected="running"):
    spec = row["spec"]
    rid = f"{row['id']}.{row['attempt']}"
    changed = reg.db.execute("""UPDATE jobs SET state=?,receipt=?,updated=CURRENT_TIMESTAMP
        WHERE id=? AND attempt=? AND state=?""", (state, rid, row["id"], row["attempt"], expected))
    require(changed.rowcount == 1, "stale attempt", 4)
    reg._receipt(dict(schema="pos.receipt/1", id=rid, node="local", version="pulse.verify/1",
                     capability="pulse.verify", attempt=row["attempt"], execution=state,
                     verification="passed" if state == "completed" else state,
                     scope="simulation", result="trajectory replay " + state, artifacts=[spec["input"]] if state == "completed" else [],
                     failure=failure, unknowns=["lost outcome"] if state == "unknown" else []),
                internal=True)


def work(reg):
    row = claim(reg)
    if row is None:
        return {"state": "idle"}
    spec = row["spec"]
    start = time.monotonic()
    try:
        validate("task", spec)
        require(reg.get("asset", spec["input"])["sha256"] == row["checkpoint"], "input changed")
        replay(reg, spec["input"])
        require(time.monotonic() - start <= spec["budget"]["seconds"], "verification over budget")
        state, reason = "completed", None
    except (Error, ValueError, KeyError, TypeError, sqlite3.Error):
        state, reason = "failed", "input, verification or time budget failed"
    with reg.db:
        finish(reg, row, state, reason)
    return get(reg, row["id"])
