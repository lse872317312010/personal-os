"""Owner-controlled local admission, scoped to one POS_HOME and its workers."""
import platform
import sys
import time
from itertools import combinations
from re import fullmatch

from . import attempts, resources, snapshot_exits
from .core import decode, digest, encode, require, validate_key

DEFAULTS = dict(max_workers=1, reserve_memory_mib=0, reserve_disk_mib=0, require_ac=False)
SCHEMA = "pos.node-policy/1"


def _validate(limits):
    require(type(limits) is dict and limits.keys() == DEFAULTS.keys() and
            type(limits["require_ac"]) is bool and type(limits["max_workers"]) is int and
            1 <= limits["max_workers"] <= 8 and
            all(type(limits[k]) is int and 0 <= limits[k] <= 2**31 - 1
                for k in ("reserve_memory_mib", "reserve_disk_mib")), "invalid node limits")


def _policy_at(reg, ref):
    if ref is None:
        return dict(schema=SCHEMA, generation=0, paused=False, limits=dict(DEFAULTS), watched=[])
    record = attempts.optional(reg, "node.policy", ref)
    require(isinstance(record, dict), "missing node policy", 4)
    require(record["schema"] == SCHEMA and type(record["generation"]) is int and
            f"{record['generation']:020d}" == ref and type(record["paused"]) is bool
            and type(record["watched"]) is list, "invalid node policy", 4)
    if "last_control_generation" in record:
        last = record["last_control_generation"]
        require(type(last) is int and 0 <= last < record["generation"],
                "invalid node control generation", 4)
    _validate(record["limits"])
    return record


def policy(reg):
    ref, control = reg.db.execute("""SELECT
        (SELECT max(ref) FROM records WHERE kind='node.policy'),
        (SELECT max(ref) FROM records WHERE kind='node.control')""").fetchone()
    # Dropping the latest pause record must not reveal an older open policy.
    require(control is None or (ref is not None and ref >= control), "missing node control policy", 4)
    return _policy_at(reg, ref)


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
                            **resources.process_sample(start, home=reg.home)))
    return workers


def _store_policy(reg, current, limits, paused, watched, *, watch_only=False):
    generation = current["generation"] + 1
    record = dict(schema=SCHEMA, generation=generation, paused=paused,
                  limits=limits, watched=watched)
    if watch_only:
        # Keep the strict generation for snapshot holds. Tracking process
        # exit alone must not revoke an unrelated job's permission.
        record["last_control_generation"] = current.get("last_control_generation", current["generation"])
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
    _store_policy(reg, current, current["limits"], current["paused"], sorted([*watched, ref]),
                  watch_only=True)


def require_prior_exit(reg, job, number):
    # Embedded workers and older releases may not appear in the watch list.
    # Check only this task's journal, including earlier abandoned attempts.
    for epoch in range(number, 0, -1):
        ref = f"{job}.{epoch}"
        start = attempts.optional(reg, "work.start", ref)
        require(start and start["id"] == ref
                and resources.process_sample(start, home=reg.home)["present"] is False,
                "previous worker exit unconfirmed", 4)


def uninitialized(home):
    """A fresh web checkout may not have an index or optional system libraries."""
    return dict(schema="pos.node/1", scope="local-index", os=platform.system(),
                python=sys.version.split()[0], observed_ms=time.time_ns() // 1_000_000,
                capability="pulse.verify", policy=None, resources=resources.observe(home),
                tasks=None, active=None, workers=None, watched_processes_exited=None,
                accepting=False, blocked_by=["index_missing"])


def _control_request(action, changes, ack):
    request = ["node/1", action, changes]
    if ack:
        request.append("ack-unobserved")
    return request


def _binding(key, fingerprint, reply):
    return digest(encode(["node.control/1", key, fingerprint, reply]))


def check_control_reply(key, fingerprint, stored):
    """Detect swapped replies, even for two keys with the same request digest."""
    require(isinstance(stored, dict), "expected a node control", 4)
    reply = {k: v for k, v in stored.items() if k != "node_control_sha256"}
    require(reply.keys() == {"persisted", "policy", "tasks"} and reply["persisted"] is True
            and isinstance(reply["policy"], dict) and isinstance(reply["tasks"], dict),
            "expected a node control", 4)
    bound = "node_control_sha256" in stored
    if bound:
        require(stored["node_control_sha256"] == _binding(key, fingerprint, reply),
                "node control binding mismatch", 4)
    return reply, bound


def _control_forms(limits):
    yield "pause", {}, False
    yield "resume", {}, False
    yield "resume", {}, True
    # The original ledger stores a request digest and the resulting limits.
    # Check the 15 possible field sets, including explicitly unchanged values.
    for size in range(1, len(DEFAULTS) + 1):
        for names in combinations(DEFAULTS, size):
            yield "configure", {k: limits[k] for k in names}, False


def _recorded_control(reg, key, current):
    validate_key(key)
    row = reg.db.execute("SELECT hash,response FROM requests WHERE key=?", (key,)).fetchone()
    require(row, "unknown node control", 3)
    reply, bound = check_control_reply(key, row["hash"], decode(row["response"]))
    number = reply["policy"].get("generation")
    require(type(number) is int and 1 <= number <= current["generation"], "wrong policy generation", 4)
    saved = _policy_at(reg, f"{number:020d}")
    require(encode(saved) == encode(reply["policy"]), "node control policy mismatch", 4)
    previous = _policy_at(reg, f"{number - 1:020d}" if number > 1 else None)
    form = next(((action, fields, ack) for action, fields, ack in _control_forms(saved["limits"])
                 if digest(encode(_control_request(action, fields, ack))) == row["hash"]), None)
    require(form, "node control request mismatch", 4)
    action, changes, ack = form
    require(saved["limits"] == {**previous["limits"], **changes}, "unexpected resource limits", 4)
    if action == "configure":
        valid = saved["paused"] == previous["paused"] and saved["watched"] == previous["watched"]
        matches = all(current["limits"][k] == value for k, value in changes.items())
    else:
        if action == "pause":
            valid = saved["paused"] and set(previous["watched"]).issubset(saved["watched"])
        else:
            valid = previous["paused"] and not saved["paused"] and not saved["watched"]
        matches = saved["paused"] == current["paused"]
    require(valid, "unexpected node policy change", 4)
    return dict(action=action, changes=changes, ack_unobserved=ack, policy=saved, key_bound=bound,
                same_generation=number == current["generation"], settings_match=matches)


def requested_worker(reg, ref, workers=()):
    """A completed process can leave the watch list before its owner checks it."""
    require(isinstance(ref, str) and fullmatch(r"job-[0-9a-f]{64}\.[1-9][0-9]{0,18}", ref),
            "expected a job attempt ID")
    job, number = ref.split(".")
    start = reg.get("work.start", ref)
    row = reg.db.execute("SELECT attempt FROM jobs WHERE id=?", (job,)).fetchone()
    require(row and int(number) <= row[0] and start["id"] == ref and
            start["schema"] == "pos.attempt/1" and type(start["pid"]) is int and start["pid"] > 0,
            "worker identity mismatch", 4)
    for worker in workers:
        if worker["attempt"] == ref:
            return worker
    return dict(attempt=ref, recorded_pid=start["pid"], **resources.process_sample(start, home=reg.home))


def status(reg, *, key=None, attempt=None):
    """Combine an atomic queue snapshot with a best-effort resource observation."""
    sample = resources.observe(reg.home)
    with reg.db:
        reg.db.execute("BEGIN")
        current = policy(reg)
        control_record = _recorded_control(reg, key, current) if key is not None else None
        active = _active(reg)
        counts = dict(reg.db.execute("SELECT state,count(*) FROM jobs GROUP BY state"))
        watched = current["watched"]
        workers = _observe_workers(reg, sorted(set(watched) | set(active)))
        requested = requested_worker(reg, attempt, workers) if attempt is not None else None
        initial = None
        recovery = []
        if current["paused"]:
            latest = reg.db.execute("""SELECT ref FROM records WHERE kind='snapshot.restore'
                                       ORDER BY rowid DESC LIMIT 1""").fetchone()
            if latest:
                hold = reg.get("snapshot.restore", latest["ref"])
                if hold.get("held_generation") == current["generation"]:
                    require(hold.get("sha256") == latest["ref"], "snapshot hold identity mismatch", 4)
                    initial = dict(snapshot=latest["ref"], source_paused=hold.get("source_paused"))
                    if "first_job" in hold:
                        initial["first_job"] = hold["first_job"]
                    recovery = _observe_workers(reg, hold["unconfirmed"])
                    snapshot_exits.annotate(reg, hold, [*workers, *recovery])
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
    if control_record:
        result["recorded_control"] = control_record
    if requested:
        result["requested_worker"] = requested
    if recovery:
        result["recovery_workers"] = recovery
    return result


def require_resume(reg, current, *, ack_unobserved=False, recovery=None):
    """Common owner gate. Call only within the write transaction granting admission."""
    require(current["paused"], "node is not paused", 4)
    require(not _active(reg), "wait for workers or reconcile lost attempts", 4)
    require(not ack_unobserved or recovery is None, "cannot acknowledge a single recovery", 4)
    additional = recovery["unconfirmed"] if recovery else ()
    checked = _observe_workers(reg, [*current["watched"], *additional])
    require(not any(w["present"] is True for w in checked),
            "a watched process is still running", 4)
    if recovery:
        require(snapshot_exits.complete_history(reg), "incomplete worker history for single recovery", 4)
        snapshot_exits.annotate(reg, recovery, checked)
    require(ack_unobserved or all(w["present"] is False or
                                  (recovery is not None and w.get("exited_before_backup") is True)
                                  for w in checked),
            "worker exit unobserved: independent confirmation required for general resume", 4)


def control(reg, action, key, changes=None, *, ack_unobserved=False):
    changes = {} if changes is None else changes
    require(action in ("pause", "resume", "configure"), "unknown node action")
    require(bool(changes) == (action == "configure"), "supply limits for configure only")
    require(type(ack_unobserved) is bool and (not ack_unobserved or action == "resume"),
            "process acknowledgement is only valid on resume")
    request = _control_request(action, changes, ack_unobserved)
    fingerprint = digest(encode(request))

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
        reg._store("node.control", f"{record['generation']:020d}", dict(sha256=digest(encode(record))))
        reply = dict(persisted=True, policy=record,
                     tasks=dict(reg.db.execute("SELECT state,count(*) FROM jobs GROUP BY state")))
        return dict(reply, node_control_sha256=_binding(key, fingerprint, reply))

    stored = reg.transaction(key, request, apply)
    reply, _ = check_control_reply(key, fingerprint, stored)
    return reply
