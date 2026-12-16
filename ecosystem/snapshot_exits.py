"""Optional evidence from the original Linux worker lock. No authority to run."""
from re import fullmatch

from . import attempts, resources, worker_lifetime
from .core import digest, encode, require

KIND = "snapshot.exits"
SCHEMA = "pos.snapshot-exits/1"


def _identity(ref, start, end):
    require(start.get("schema") == "pos.attempt/1" and start["id"] == end["id"] == ref
            and end["state"] in ("completed", "paused", "failed", "cancelled", "unknown")
            and type(start["pid"]) is int and start["pid"] > 0
            and type(start["process_birth"]) in (int, float) and start["process_birth"] > 0
            and isinstance(start.get("pid_scope"), list) and len(start["pid_scope"]) == 2
            and all(type(v) is int and v > 0 for v in start["pid_scope"])
            and isinstance(start.get("worker_lock"), dict), "incomplete worker identity", 4)
    return digest(encode([ref, start, end]))


def complete_history(reg):
    """A missing start cannot count as an exited process, even off the watch list."""
    limits = dict(reg.db.execute("SELECT id,attempt FROM jobs"))
    if not all(type(n) is int and n >= 0 for n in limits.values()):
        return False
    # Unique, in-range refs and the exact total prove full coverage without
    # iterating an untrusted range. Each start must have its own end.
    seen = 0
    for ref, end in reg.db.execute("""SELECT s.ref,e.ref FROM records s LEFT JOIN records e
            ON e.kind='work.end' AND e.ref=s.ref WHERE s.kind='work.start'"""):
        job, _, number = ref.rpartition(".")
        if not end or not fullmatch("[1-9][0-9]{0,18}", number) or int(number) > limits.get(job, 0):
            return False
        seen += 1
    endings, = reg.db.execute("SELECT count(*) FROM records WHERE kind='work.end'").fetchone()
    return seen == sum(limits.values()) == endings


def capture(copy, original_home, policy, tick):
    """Only write the staged copy. Never take a PID-only exit as a lock release."""
    require(worker_lifetime.scope() and not policy["paused"], "need an observable Linux source node", 4)
    require(complete_history(copy), "incomplete source observations", 4)
    seen = {}
    for ref, start in copy.records("work.start", ""):
        tick()
        end = attempts.optional(copy, "work.end", ref)
        require(end, "worker has not settled", 4)
        seen[ref] = _identity(ref, start, end)
        require(worker_lifetime.occupied(original_home, start) is False and
                resources.process_sample(start, home=original_home)["present"] is False,
                "worker exit not confirmed at source", 4)
    require(seen and set(policy["watched"]) <= seen.keys(), "incomplete source observations", 4)
    copy._store(KIND, str(policy["generation"]),
                dict(schema=SCHEMA, policy=digest(encode(policy)), attempts=seen))


def bind(copy, policy, pin):
    """An earlier restore has advanced the policy; its observations cannot transfer."""
    proof = attempts.optional(copy, KIND, str(policy["generation"]))
    if proof is None:
        return None
    require(not policy["paused"] and proof["schema"] == SCHEMA
            and proof["policy"] == digest(encode(policy)), "wrong exit evidence for this snapshot", 4)
    return digest(encode([pin, proof]))


def annotate(reg, hold, workers):
    """Supplement unavailable live readings only on the unchanged initial hold."""
    if not hold.get("exit_binding") or resources.psutil is None:
        return
    scope = worker_lifetime.scope()
    if not scope:
        return
    try:
        (reg.home / "worker.lock").lstat()
    except FileNotFoundError:
        pass  # A fresh restore contains no lock.
    except OSError:
        return
    else:
        return
    proof = reg.get(KIND, str(hold["held_generation"] - 1))
    require(hold["source_paused"] is False and not hold["reconciled"]
            and hold["exit_binding"] == digest(encode([hold["sha256"], proof])),
            "changed snapshot exit evidence", 4)
    for worker in workers:
        if worker["present"] is not None:
            continue
        ref = worker["attempt"]
        start = reg.get("work.start", ref)
        end = reg.get("work.end", ref)
        require(proof["attempts"].get(ref) == _identity(ref, start, end),
                "snapshot worker differs from exit evidence", 4)
        if start["pid_scope"] != scope:
            worker["exited_before_backup"] = True
