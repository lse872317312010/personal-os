"""Owner-controlled local admission, scoped to one POS_HOME and its workers."""
import platform
import sys
import time

from . import attempts, resources
from .core import require

DEFAULTS = dict(max_workers=1, reserve_memory_mib=0, reserve_disk_mib=0, require_ac=False)
SCHEMA = "pos.node-policy/1"


def _validate(limits):
    require(type(limits) is dict and limits.keys() == DEFAULTS.keys() and
            type(limits["require_ac"]) is bool and type(limits["max_workers"]) is int and
            1 <= limits["max_workers"] <= 8 and
            all(type(limits[k]) is int and 0 <= limits[k] <= 2**31 - 1
                for k in ("reserve_memory_mib", "reserve_disk_mib")), "invalid node limits")


def policy(reg):
    row = reg.db.execute("SELECT ref FROM records WHERE kind='node.policy' ORDER BY ref DESC LIMIT 1").fetchone()
    if row is None:
        return dict(schema=SCHEMA, generation=0, paused=False, limits=dict(DEFAULTS), watched=[])
    record = reg.get("node.policy", row["ref"])
    require(record["schema"] == SCHEMA and type(record["generation"]) is int and
            f"{record['generation']:020d}" == row["ref"] and type(record["paused"]) is bool
            and type(record["watched"]) is list, "invalid node policy", 4)
    _validate(record["limits"])
    return record


def queued_state(reg):
    return "node_held" if policy(reg)["paused"] else "queued"


def _active(reg):
    rows = reg.db.execute("SELECT id,attempt FROM jobs WHERE state IN (?,?,?) ORDER BY id",
                          attempts.ACTIVE)
    return [attempts.key(row) for row in rows]


def _limits(limits, sample):
    blocked = []
    for name, k in (("disk", "disk_free_bytes"), ("memory", "memory_available_bytes")):
        minimum = limits["reserve_" + name + "_mib"] * resources.MIB
        if minimum and sample[k] is None:
            blocked.append(name + "_unknown")
        elif minimum and sample[k] < minimum:
            blocked.append(name + "_below_reserve")
    if limits["require_ac"] and sample["ac_power"] is not True:
        blocked.append("power_unknown" if sample["ac_power"] is None else "not_on_ac")
    return blocked


def blocked(reg, current, active, sample=None):
    reasons = ["owner_paused"] if current["paused"] else []
    limits = current["limits"]
    if len(active) >= limits["max_workers"]:
        reasons.append("worker_limit")
    if limits["reserve_disk_mib"] or limits["reserve_memory_mib"] or limits["require_ac"]:
        reasons.extend(_limits(limits, sample if sample is not None else resources.observe(reg.home)))
    return reasons


def admitted(reg):
    """Called inside the very same write transaction as a claim."""
    return not blocked(reg, policy(reg), _active(reg))


def _observe_workers(reg, ids):
    return [dict(attempt=ref, **resources.process_sample(attempts.optional(reg, "work.start", ref)))
            for ref in ids]


def uninitialized(home):
    """A fresh web checkout may not have an index or optional system libraries."""
    return dict(schema="pos.node/1", scope="local-index", os=platform.system(),
                python=sys.version.split()[0], observed_ms=time.time_ns() // 1_000_000,
                capability="pulse.verify", policy=None, resources=resources.observe(home),
                tasks=None, active=None, workers=None, watched_processes_exited=None,
                accepting=False, blocked_by=["index_missing"])


def status(reg):
    """Combine an atomic queue snapshot with a best-effort resource observation."""
    sample = resources.observe(reg.home)
    with reg.db:
        reg.db.execute("BEGIN")
        current = policy(reg)
        active = _active(reg)
        counts = dict(reg.db.execute("SELECT state,count(*) FROM jobs GROUP BY state"))
        watched = current["watched"]
        workers = _observe_workers(reg, sorted(set(watched) | set(active)))
    reasons = blocked(reg, current, active, sample)
    released = None
    if watched:
        if active or any(w["present"] is True for w in workers):
            released = False
        elif all(w["present"] is False for w in workers):
            released = True
    return dict(schema="pos.node/1", scope="local-index", os=platform.system(),
                python=sys.version.split()[0], observed_ms=time.time_ns() // 1_000_000,
                capability="pulse.verify", policy=current, resources=sample, tasks=counts,
                active=active, workers=workers, watched_processes_exited=released,
                accepting=not reasons, blocked_by=reasons)


def control(reg, action, key, changes=None):
    changes = {} if changes is None else changes
    require(action in ("pause", "resume", "configure"), "unknown node action")
    require(bool(changes) == (action == "configure"), "supply limits for configure only")

    def apply():
        current = policy(reg)
        limits = {**current["limits"], **changes}
        _validate(limits)
        paused, watched = current["paused"], current["watched"]
        if action == "pause":
            # Block admission and mark active attempts in the same transaction.
            # Existing manual pauses are never converted to node holds.
            watched = sorted(set(watched) | set(_active(reg)))
            paused = True
            reg.db.execute("UPDATE jobs SET state='node_held',updated=CURRENT_TIMESTAMP WHERE state='queued'")
            reg.db.execute("""UPDATE jobs SET state='pause_requested',updated=CURRENT_TIMESTAMP
                              WHERE state='running'""")
        elif action == "resume":
            require(paused, "node is not paused", 4)
            require(not _active(reg), "wait for workers or reconcile lost attempts", 4)
            require(not any(w["present"] is True for w in _observe_workers(reg, watched)),
                    "a watched process is still running", 4)
            paused, watched = False, []
            reg.db.execute("UPDATE jobs SET state='queued',updated=CURRENT_TIMESTAMP WHERE state='node_held'")
        generation = current["generation"] + 1
        record = dict(schema=SCHEMA, generation=generation, paused=paused,
                      limits=limits, watched=watched)
        reg._store("node.policy", f"{generation:020d}", record)
        return dict(persisted=True, policy=record,
                    tasks=dict(reg.db.execute("SELECT state,count(*) FROM jobs GROUP BY state")))

    return reg.transaction(key, ["node/1", action, changes], apply)
