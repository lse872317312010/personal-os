"""Local attempt journal in the existing immutable records table."""
import os

from . import worker_lifetime
from .core import Error, digest, encode, require
from .resources import process_birth

VERSION = "pulse.verify/2"
ACTIVE = ("running", "pause_requested", "cancel_requested")
LEASE_MS = 15_000
GRACE_MS = 5_000
STEPS = 2


def key(row):
    return f"{row['id']}.{row['attempt']}"


def require_unused(reg, ref):
    # If the task counter moved backwards, its next number may already have
    # committed evidence. Neither a new claim nor a current summary is safe.
    found = reg.db.execute("""SELECT 1 FROM records WHERE
        (kind IN ('work.start','work.end','receipt') AND ref=?) OR
        (kind='work.step' AND ref IN (?,?)) LIMIT 1""", (ref, ref + ".0", ref + ".1")).fetchone()
    require(not found, "attempt number already recorded", 4)


def optional(reg, kind, ref):
    try:
        return reg.get(kind, ref)
    except Error as exc:
        if exc.code == 3:
            return None
        raise


def snapshot(row):
    return digest(encode([row["id"], row["spec"], row["checkpoint"], VERSION]))


def steps(reg, start):
    """Bind saved work to a single attempt and the exact verifier and inputs."""
    results = list(start["restored"])
    last = start["started_ms"]
    for index in range(len(results), STEPS):
        item = optional(reg, "work.step", start["id"] + "." + str(index))
        if item is None:
            break
        require(item["attempt"] == start["id"] and item["snapshot"] == start["snapshot"]
                and item["step"] == index and item["at_ms"] >= last, "invalid checkpoint", 4)
        results.append(item["summary"])
        last = item["at_ms"]
    return results, last


def _restore(reg, row, stamp):
    if row["attempt"] == 1:
        return []
    previous_id = f"{row['id']}.{row['attempt'] - 1}"
    end = optional(reg, "work.end", previous_id)
    if not end or end["state"] != "paused":
        return []
    return paused_steps(reg, previous_id, stamp, end)


def paused_steps(reg, previous_id, stamp, end):
    require(end["state"] == "paused" and end["receipt"] is None, "not a paused checkpoint", 4)
    prior = reg.get("work.start", previous_id)
    require(prior["id"] == previous_id and prior["snapshot"] == stamp and
            prior["verifier"] == VERSION, "paused input or verifier changed", 4)
    restored, _ = steps(reg, prior)
    require(len(restored) == end["completed"] and end["id"] == previous_id
            and digest(encode(restored)) == end["results_sha256"],
            "incomplete paused checkpoint", 4)
    return restored


def start_attempt(reg, row, now, *, pause_on_pressure=False, grant_id=None):
    """Only a cleanly paused attempt can donate work. Unknowns require fresh verification."""
    stamp = snapshot(row)
    try:
        restored, valid = _restore(reg, row, stamp), True
    except (Error, ValueError, TypeError, KeyError, IndexError):
        # Fail this attempt explicitly, without blocking the next queued job.
        restored, valid = [], False
    record = dict(schema="pos.attempt/1", id=key(row), snapshot=stamp, verifier=VERSION,
                  pid=os.getpid(), process_birth=process_birth(), started_ms=now,
                  restored=restored, checkpoint_valid=valid,
                  deadline_ms=now + row["spec"]["budget"]["seconds"] * 1000,
                  **worker_lifetime.record(reg.home))
    if pause_on_pressure:
        record["pause_on_pressure"] = True
    if grant_id is not None:
        record["checkpoint_grant"] = grant_id
    reg._store("work.start", key(row), record)


def _expired(lease, now):
    return not lease["heartbeat_ms"] <= now < lease["expires_ms"]


def current(reg, row, now):
    start = optional(reg, "work.start", key(row)) if row["attempt"] else None
    if start is None:
        # Existing v1 tasks have no journal. An old running attempt must be
        # explicitly reconciled, never assigned an invented lease or progress.
        return dict(lease=None, progress=None if row["attempt"] else
                    dict(completed=0, total=STEPS, reused=0))
    require(start["id"] == key(row), "attempt identity mismatch", 4)
    results, last = steps(reg, start)
    lease = None
    if row["state"] in ACTIVE:
        expires = min(last + LEASE_MS, start["deadline_ms"] + GRACE_MS)
        lease = dict(epoch=row["attempt"], pid=start["pid"], started_ms=start["started_ms"],
                     heartbeat_ms=last, expires_ms=expires)
        lease["expired"] = _expired(lease, now)
    return dict(progress=dict(completed=len(results), total=STEPS, reused=len(start["restored"])),
                lease=lease)


def checkpoint(reg, row, index, summary, now):
    # The clock can cross either bound after the worker read the locked row.
    require(not _expired(row["lease"], now), "expired or invalid lease", 4)
    reg._store("work.step", key(row) + "." + str(index),
               dict(attempt=key(row), snapshot=snapshot(row), step=index, at_ms=now,
                    summary=summary))


def close(reg, row, state, receipt, now, expected=None, *, pause_reasons=None):
    if state != "unknown":
        require(not _expired(row["lease"], now), "expired or invalid lease", 4)
    start = optional(reg, "work.start", key(row))
    if start is None:
        require(state == "unknown", "missing attempt", 4)
        return
    results, _ = steps(reg, start)
    require(state != "completed" or (len(results) == STEPS and
            digest(encode(results)) == expected), "incomplete or changed result", 4)
    record = dict(id=key(row), state=state, receipt=receipt, finished_ms=now,
                  completed=len(results), results_sha256=digest(encode(results)))
    if pause_reasons:
        require(state == "paused" and start.get("pause_on_pressure") is True,
                "unexpected pause reason", 4)
        record["pause_reasons"] = pause_reasons
    reg._store("work.end", key(row), record)


def history(reg, row, limit, offset):
    page = []
    for epoch in range(offset + 1, min(row["attempt"], offset + limit) + 1):
        ref = f"{row['id']}.{epoch}"
        start = optional(reg, "work.start", ref)
        if start is None:
            legacy = optional(reg, "receipt", ref)
            page.append(dict(id=ref, state=legacy["execution"] if legacy else "unrecorded",
                             legacy=True, receipt=ref if legacy else None))
            continue
        end = optional(reg, "work.end", ref)
        require(end or row["attempt"] == epoch, "missing attempt outcome", 4)
        results, last = steps(reg, start)
        page.append(dict(id=ref, state=end["state"] if end else row["state"], legacy=False,
                         receipt=end["receipt"] if end else None, started_ms=start["started_ms"],
                         finished_ms=end["finished_ms"] if end else None,
                         verifier=start["verifier"], pid=start["pid"], heartbeat_ms=last,
                         completed=len(results), reused=len(start["restored"])))
        if start.get("pause_on_pressure") is True:
            page[-1]["pause_on_pressure"] = True
        if end and "pause_reasons" in end:
            page[-1]["pause_reasons"] = end["pause_reasons"]
    return page
