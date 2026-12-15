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


def resource_reasons(reg, limits=None, sample=None):
    """Physical reserves only. A running worker must not count against itself."""
    if limits is None:
        limits = policy(reg)["limits"]
    if limits["reserve_disk_mib"] or limits["reserve_memory_mib"] or limits["require_ac"]:
        return _limits(limits, sample if sample is not None else resources.observe(reg.home))
    return []


def pressure_sample(reg):
    """Confirm a low reading outside the write transaction, before checking current policy."""
    return resources.observe(reg.home) if resource_reasons(reg) else None


def blocked(reg, current, active, sample=None, workers=None):
    reasons = ["owner_paused"] if current["paused"] else []
    limits = current["limits"]
    # Fencing a stale writer does not release the process or its memory.
    if workers is None:
        workers = _observe_workers(reg, current["watched"])
    occupied = set(active) | {w["attempt"] for w in workers if w["present"] is not False}
    if len(occupied) >= limits["max_workers"]:
        reasons.append("worker_limit")
    reasons.extend(resource_reasons(reg, limits, sample))
    return reasons


def admission_reasons(reg):
    return blocked(reg, policy(reg), _active(reg))


def admitted(reg):
    """Called inside the very same write transaction as a claim."""
    return not admission_reasons(reg)


def _observe_workers(reg, ids):
    workers = []
    for ref in ids:
        start = attempts.optional(reg, "work.start", ref)
        workers.append(dict(attempt=ref, recorded_pid=start["pid"] if start else None,
                            **resources.process_sample(start)))
    return workers


def _store_policy(reg, current, limits, paused, watched):
    generation = current["generation"] + 1
    record = dict(schema=SCHEMA, generation=generation, paused=paused,
                  limits=limits, watched=watched)
    reg._store("node.policy", f"{generation:020d}", record)
    return record


def watch_exit(reg, ref):
    """Track a lost attempt or one-shot CLI until the process actually exits."""
    current = policy(reg)
    watched = current["watched"]
    if ref in watched:
        return
    if not current["paused"]:
        # Retain only unresolved workers across successive claims.
        watched = [w["attempt"] for w in _observe_workers(reg, watched) if w["present"] is not False]
    _store_policy(reg, current, current["limits"], current["paused"], sorted([*watched, ref]))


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
        initial = None
        recovery = []
        if current["paused"]:
            latest = reg.db.execute("""SELECT ref FROM records WHERE kind='snapshot.restore'
                                       ORDER BY rowid DESC LIMIT 1""").fetchone()
            if latest:
                hold = reg.get("snapshot.restore", latest["ref"])
                if hold.get("held_generation") == current["generation"]:
                    initial = dict(snapshot=latest["ref"], source_paused=hold.get("source_paused"))
                    recovery = _observe_workers(reg, hold["unconfirmed"])
    reasons = blocked(reg, current, active, sample, workers)
    released = None
    if watched:
        seen = [w["present"] for w in workers if w["attempt"] in watched]
        if set(active).intersection(watched) or any(p is True for p in seen):
            released = False
        elif all(p is False for p in seen):
            released = True
    result = dict(schema="pos.node/1", scope="local-index", os=platform.system(),
                  python=sys.version.split()[0], observed_ms=time.time_ns() // 1_000_000,
                  capability="pulse.verify", policy=current, resources=sample, tasks=counts,
                  active=active, workers=workers, watched_processes_exited=released,
                  accepting=not reasons, blocked_by=reasons)
    if initial:
        result["initial_hold"] = initial
    if recovery:
        result["recovery_workers"] = recovery
    return result


def require_resume(reg, current, *, ack_unobserved=False, additional=()):
    """Common owner gate. Call only within the write transaction granting admission."""
    require(current["paused"], "node is not paused", 4)
    require(not _active(reg), "wait for workers or reconcile lost attempts", 4)
    checked = _observe_workers(reg, [*current["watched"], *additional])
    require(not any(w["present"] is True for w in checked),
            "a watched process is still running", 4)
    require(ack_unobserved or all(w["present"] is False for w in checked),
            "worker exit unobserved: independent confirmation required for general resume", 4)


def control(reg, action, key, changes=None, *, ack_unobserved=False):
    changes = {} if changes is None else changes
    require(action in ("pause", "resume", "configure"), "unknown node action")
    require(bool(changes) == (action == "configure"), "supply limits for configure only")
    require(type(ack_unobserved) is bool and (not ack_unobserved or action == "resume"),
            "process acknowledgement is only valid on resume")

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
            require_resume(reg, current, ack_unobserved=ack_unobserved)
            paused, watched = False, []
            reg.db.execute("UPDATE jobs SET state='queued',updated=CURRENT_TIMESTAMP WHERE state='node_held'")
        record = _store_policy(reg, current, limits, paused, watched)
        return dict(persisted=True, policy=record,
                    tasks=dict(reg.db.execute("SELECT state,count(*) FROM jobs GROUP BY state")))

    request = ["node/1", action, changes]
    if ack_unobserved:
        request.append("ack-unobserved")
    return reg.transaction(key, request, apply)
