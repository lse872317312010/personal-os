"""Versioned machine interface. No prompts or automatic provider selection."""
import argparse
import os
import stat
import subprocess
import sys
from itertools import islice
from pathlib import Path

from . import brief, checkpoint, handoff, jobs, node, scheduling
from .core import (DATABASE_ERRORS, Catalog, Error, Registry, decode, directory, encode,
                   require, require_sqlite, validate_key)
from .reuse import reuse
from .study import study
from .verification import replay


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Error(message)


class _SingleSelector(argparse.Action):
    """A repeated selector must not silently discard the first identifier."""

    message = "duplicate selector {option}"

    def __call__(self, parser, namespace, values, option_string=None):
        require(getattr(namespace, self.dest, None) is None, self.message.format(option=option_string))
        setattr(namespace, self.dest, values)


class _OwnerSelector(_SingleSelector):
    message = "choose one owner lookup"


def vault_commands(parser):
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init", help="Owner: enroll an existing private personal-os-assets repository")
    init.add_argument("--site", help="owner-private chatgpt.site origin, no path")
    sub.add_parser("status", help="Show local opt-in only; no network or credentials")
    sub.add_parser("stop", help="Disable local automatic capture until explicit resume")
    resume = sub.add_parser("resume", help="Recheck the local account binding and lift its pause")
    resume.add_argument("--local-only", action="store_true",
                        help="Only clear an unbound workspace's pause, without online access or activation")
    for name in ("list", "audit", "recall", "start", "export"):
        cmd = sub.add_parser(name)
        if name != "start":
            cmd.add_argument("--commit", action=_OwnerSelector, help="full Git commit for a historical read")
        if name in ("list", "audit", "recall"):
            cmd.add_argument("--limit", type=int, default=32, help="directory items per reply (1-128)")
            seek = cmd.add_mutually_exclusive_group()
            seek.add_argument("--offset", type=int, default=argparse.SUPPRESS,
                              help="continue at this offset with --commit")
            seek.add_argument("--last", action="store_true", help="return the final page of this snapshot")
        if name == "list":
            cmd.add_argument("--evidence", action=_OwnerSelector, help="list only cards citing this original SHA-256")
        if name in ("start", "recall"):
            by = cmd.add_mutually_exclusive_group(required=True)
            by.add_argument("--query", action=_OwnerSelector, help="topic searched locally in the pinned catalog")
            by.add_argument("--id", action=_OwnerSelector, help="exact file SHA-256 from the owner catalog")
            by.add_argument("--ref", action=_OwnerSelector,
                            help="exact pwm.pulse@version original from the Site, excluding separate receipts")
            cmd.add_argument("--check-matches", action="store_true",
                             help="Also check up to four matching originals without picking a winner")
    view = sub.add_parser("view", help="Prepare typed navigation for a pinned owner-only Site, no deployment")
    view.add_argument("--expect", required=True, help="exact private main commit from the confirmed archive")
    view.add_argument("--snapshot", action="store_true", help="Include binary navigation for the trusted host")
    save = sub.add_parser("save", help="Publish only the selected, rechecked projection")
    kind = save.add_mutually_exclusive_group(required=True)
    kind.add_argument("--pulse", metavar="REF")
    kind.add_argument("--call", help="QuantOs call ID from the same POS_HOME")
    kind.add_argument("--demo", action="store_true", help="Original public Pipeline registration")
    kind.add_argument("--comparison", type=Path, help="Pinned public Pipeline comparison reply")
    kind.add_argument("--finding", action="store_true", help="Curated candidate, single JSON on stdin")
    save.add_argument("--receipt", help="required for --pulse, selects a specific --demo registration")
    save.add_argument("--quantos", type=Path)
    save.add_argument("--report", type=Path)
    save.add_argument("--dry-run", action="store_true", help="Validate a proposal, never publish or enable")


def portable_commands(group):
    actions = group.add_subparsers(dest="action", required=True)
    actions.add_parser("check", help="Check the public fixture and supported formats without a task directory")
    actions.add_parser("plan", help="Choose a fresh ID for the fixed public sample, without submitting")
    saved = actions.add_parser("inspect", help="Check a saved POS portable status on stdin, historical only")
    saved.add_argument("sha256", help="independently saved SHA-256 of the complete CLI reply")
    saved.add_argument("--expect-submit", help="SHA-256 of the complete original submission reply")
    saved.add_argument("--contains", help="require a prior head in the saved history")
    listing = actions.add_parser("list", help="List IDs in this authority only")
    listing.add_argument("--limit", type=int, default=50)
    listing.add_argument("--offset", type=int, default=0)
    for action, description in (
        ("submit", "Create a new public-sample job for the planned ID"),
        ("status", "Inspect committed progress without claiming"),
        ("step", "Claim and verify exactly one group in the foreground"),
        ("reconcile", "Owner: close a stopped attempt as unknown without rechecking"),
        ("recheck", "Separately authorized check of one group after reconciliation"),
        ("cancel", "Cancel a queued, paused or reconciled job"),
    ):
        command = actions.add_parser(action, help=description)
        command.add_argument("job", metavar="ID")
        if action == "submit":
            command.add_argument("--expect-plan", help="SHA-256 of the reviewed complete plan reply")
        if action in ("step", "recheck"):
            command.add_argument("--group", type=int, choices=(1, 2), help="restrict this call to the approved group")
        if action == "status":
            command.add_argument("--contains", help="require a prior submission or checkpoint head in this history")
        if action in ("step", "cancel", "reconcile", "recheck"):
            command.add_argument("--expect", required=True, help="full head from reviewed status")
        if action == "reconcile":
            command.add_argument("--confirm-stopped", action="store_true", required=True,
                                 help="owner independently confirmed this executor has stopped")


def portable_command(a, open_store):
    from . import portable
    if a.action == "check":
        require(a.store is None, "portable check does not inspect a store")
        return portable.check()
    if a.action == "inspect":
        require(a.store is None, "portable inspect does not inspect a store")
        from . import portable_reply
        return portable_reply.read(sys.stdin.buffer, a.sha256, expected=a.expect_submit,
                                   contains=a.contains, timeout=a.timeout)
    if a.action == "plan":
        return portable.plan()
    require(not a.read_only or a.action in ("list", "status"), "read-only portable command", 4)
    if a.action == "list":
        validate_page(a)
        jobs = open_store().ids()
        end = a.offset + a.limit
        return dict(schema="pos.portable-list/1", ids=jobs[a.offset:end], total=len(jobs),
                    offset=a.offset, limit=a.limit, more=end < len(jobs))
    if a.action == "status":
        return portable.status(open_store(), a.job, contains=a.contains)
    if a.action == "submit":
        if a.expect_plan is not None:
            from . import portable_reply
            portable_reply.check_plan(a.job, a.expect_plan)
        return portable.submit(open_store(), a.job)
    if a.action == "step":
        return portable.step(open_store(), a.job, a.expect, group=a.group)
    if a.action == "reconcile":
        return portable.reconcile(open_store(), a.job, a.expect, confirm_stopped=a.confirm_stopped)
    if a.action == "recheck":
        return portable.recheck(open_store(), a.job, a.expect, group=a.group)
    if a.action == "cancel":
        return portable.cancel(open_store(), a.job, a.expect)
    raise Error("unsupported portable operation")


def parser():
    p = Parser(prog="pos")
    p.add_argument("--timeout", type=int, default=10,
                   help="seconds per DB lock, subprocess, input pipe or task operation reply pipe")
    p.add_argument("--read-only", action="store_true")
    p.add_argument("--version", action="version", version="pos/1")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("intent", "status"):
        sub.add_parser(name)
    vault_commands(sub.add_parser("vault", help="Owner asset retrieval and opt-in publication"))
    oeal = sub.add_parser("oeal", help="Restore, query or refresh the private OEAL locator index")
    actions = oeal.add_subparsers(dest="action", required=True)
    actions.add_parser("restore", help="Merge missing or changed index pages into POS_HOME")
    cache = actions.add_parser("cache", help="Stage checked index pages for a separate offline client")
    cache.add_argument("path", type=Path)
    search = actions.add_parser("search", help="Restore automatically, then search pinned references")
    search.add_argument("query", nargs="?", help="Optional literal text in the asset manifest")
    audit = actions.add_parser("audit", help="Check indexed Git files offline, including large and binary files")
    audit.add_argument("--repo", type=Path, action=_SingleSelector, help="Local OEAL repository or POS_OEAL_REPO")
    audit.add_argument("--release-file", type=Path, action="append", default=[],
                       help="Also check this existing release file by name and digest (repeatable)")
    audit.add_argument("--all", action="store_true", help="Check the entire local OEAL inventory")
    audit.add_argument("--report", action="store_true",
                       help="Emit a private, comparable report of exact references and statuses, without paths")
    check = actions.add_parser("audit-check", help="Validate one saved OEAL audit report offline, returning totals only")
    check.add_argument("report", type=Path, help="Full audit --report reply")
    check.add_argument("--expect-report", action=_SingleSelector, help="Independently retained report_sha256")
    changes = actions.add_parser("audit-diff", help="Compare two saved OEAL audit reports offline, in supplied order")
    changes.add_argument("before", type=Path, help="Earlier full audit --report reply")
    changes.add_argument("after", type=Path, help="Later full audit --report reply")
    changes.add_argument("--expect-before", action=_SingleSelector, help="Independently retained earlier report_sha256")
    changes.add_argument("--expect-after", action=_SingleSelector, help="Independently retained later report_sha256")
    changes.add_argument("--show", choices=("changes", "unmatched", "all"), action=_SingleSelector,
                         help="Rows to list (default: changes). Unmatched refers to the later report")
    changes.add_argument("--limit", type=int, default=12)
    changes.add_argument("--offset", type=int, default=0)
    for lookup in (search, audit):
        lookup.add_argument("--path", action=_SingleSelector, help="Exact case-sensitive Git path")
        lookup.add_argument("--source-commit", action=_SingleSelector, help="Recorded OEAL commit, not the catalog commit")
        lookup.add_argument("--sha256", action=_SingleSelector, help="Exact file SHA-256, not the asset version")
        lookup.add_argument("--ref", action=_SingleSelector, help="Exact git.file@version or github.release@version")
        lookup.add_argument("--expect-set", action=_SingleSelector, help="Reject a changed result set")
    search.add_argument("--limit", type=int, default=12)
    search.add_argument("--offset", type=int, default=0)
    read = actions.add_parser("read", help="Retrieve and verify one pinned OEAL text file")
    read.add_argument("ref")
    read.add_argument("--repo", type=Path, action=_SingleSelector, help="Read only from this local Git repository")
    read.add_argument("--expect-sha256", action=_SingleSelector, help="Require the original file digest from a prior handoff")
    compare = actions.add_parser("compare", help="Verify and compare two pinned text versions at the same path")
    compare.add_argument("left", help="First complete git.file reference")
    compare.add_argument("right", help="Second complete git.file reference")
    compare.add_argument("--repo", type=Path, action=_SingleSelector, help="Use only this local Git repository")
    compare.add_argument("--expect-left-sha256", action=_SingleSelector)
    compare.add_argument("--expect-right-sha256", action=_SingleSelector)
    refresh = actions.add_parser("sync", help="Append newly published OEAL references")
    refresh.add_argument("--repo", type=Path, required=True)
    refresh.add_argument("--publish", action="store_true", help="Write only to indexes/oeal")
    portable = sub.add_parser("portable", help="Independent public PWM trial, separate from pinned jobs")
    portable.add_argument("--store", type=Path, help="dedicated local authority for task operations")
    portable_commands(portable)
    run_worker = sub.add_parser("worker")
    run_worker.add_argument("--max-steps", type=int, choices=(1, 2), default=2)
    target = run_worker.add_mutually_exclusive_group()
    target.add_argument("--expect", help="claim only if this ID is still next on this node")
    target.add_argument("--from-submit", action="store_true",
                        help="first attempt only, if next and matching the full submit reply on stdin")
    run_worker.add_argument("--pause-on-pressure", action="store_true",
                            help="pause this attempt if configured resource reserves no longer hold")
    recover = sub.add_parser("recover", help="Mark expired local attempts unknown without retrying")
    recover.add_argument("--status", action="store_true", help="only inspect an earlier recovery by key")
    snapshots = sub.add_parser("snapshot", help="Owner-only local index backups and held restores")
    options = snapshots.add_subparsers(dest="action", required=True)
    for action in ("save", "check", "restore"):
        operation = options.add_parser(action)
        operation.add_argument("folder", type=Path)
        if action == "save":
            operation.add_argument("--record-exits", action="store_true",
                                   help="verify prior Linux workers for a single held recovery across PID namespaces")
        if action != "save":
            operation.add_argument("--sha256", required=True, help="Digest returned by snapshot save")
        if action == "restore":
            operation.add_argument("--to", required=True, type=Path, help="A new local POS_HOME")
    attempts = sub.add_parser("attempts")
    attempts.add_argument("ref")
    outcome = sub.add_parser("outcome", help="Check a submitted task and its result without execution")
    lookup = outcome.add_mutually_exclusive_group(required=True)
    lookup.add_argument("--key", help="original submit key")
    lookup.add_argument("--job", help="task ID in this index")
    lookup.add_argument("--from-submit", action="store_true", help="check the full submit reply on stdin")
    lookup.add_argument("--from-brief", metavar="SHA256",
                        help="check a historical brief on stdin against a retained digest, without an index")
    outcome.add_argument("--expect-submit", metavar="SHA256",
                         help="also match the original canonical submit reply digest with --from-brief")
    summary = outcome.add_mutually_exclusive_group()
    summary.add_argument("--brief", action="store_true",
                         help="emit a private historical summary of one local task without any execution grant")
    summary.add_argument("--timeline", action="store_true",
                         help="include all attempts of one local task in a private historical view (at most 100)")
    admission = outcome.add_mutually_exclusive_group()
    admission.add_argument("--admission-key", help="also check a past resume-one grant without claiming")
    admission.add_argument("--admission-snapshot", metavar="SHA256",
                           help="check that job's resume-one grant by the original snapshot digest")
    outcome.add_argument("--recorded-cases", action="store_true",
                         help="include both saved cases (frame_s is video time, period_ms is one simulated cycle)")
    continuation = sub.add_parser("checkpoint", help="One local continuation of a pinned paused check")
    commands = continuation.add_subparsers(dest="action", required=True)
    find = commands.add_parser("find", help="Look up local grants by topic or reference, without execution")
    find.add_argument("--query", required=True, help="literal part of the input, receipt, job or grant ID")
    find.add_argument("--limit", type=int, default=50)
    find.add_argument("--offset", type=int, default=0)
    commands.add_parser("preview", help="Owner: review a paused checkpoint using submit JSON on stdin")
    grant = commands.add_parser("grant", help="Owner: authorize one continuation using submit JSON on stdin")
    grant.add_argument("--expect", required=True, help="expected digest from checkpoint preview")
    grant.add_argument("--key", required=True)
    status = commands.add_parser("status", help="Read the grant and its attempt without running it")
    by = status.add_mutually_exclusive_group(required=True)
    by.add_argument("--grant", help="grant ID")
    by.add_argument("--key", help="original grant key")
    status.add_argument("--evidence", action="store_true",
                        help="observe the paused or claimed worker and include only this grant's completed cases")
    for action in ("run", "revoke"):
        operation = commands.add_parser(action)
        operation.add_argument("grant", metavar="GRANT")
    attempts.add_argument("--limit", type=int, default=50)
    attempts.add_argument("--offset", type=int, default=0)
    local = sub.add_parser("node", help="Manage workers sharing this local index")
    actions = local.add_subparsers(dest="action", required=True)
    status = actions.add_parser("status")
    status.add_argument("--key", help="Check a previous node pause, resume or configure without replay")
    status.add_argument("--attempt", help="Observe the worker recorded for this specific attempt ID")
    once = actions.add_parser("resume-one", help="Owner: permit one pinned check from a fresh restore")
    pick = once.add_mutually_exclusive_group(required=True)
    pick.add_argument("ref", metavar="JOB", nargs="?", help="continue one partial checkpoint")
    pick.add_argument("--from-submit", action="store_true",
                      help="first claim of the original queued head using the complete submit JSON on stdin")
    once.add_argument("--from-snapshot", required=True, metavar="SHA256")
    once.add_argument("--key", required=True)
    plan = actions.add_parser("plan", help="Preview eligible queued work without claiming it")
    plan.add_argument("--limit", type=int, default=50)
    plan.add_argument("--offset", type=int, default=0)
    for name in ("pause", "resume", "configure"):
        control = actions.add_parser(name)
        control.add_argument("--key", required=True)
        if name == "resume":
            control.add_argument("--ack-unobserved", action="store_true",
                                 help="owner independently confirmed exit of unobservable workers")
        if name == "configure":
            control.add_argument("--max-workers", type=int)
            control.add_argument("--reserve-disk-mib", type=int)
            control.add_argument("--reserve-memory-mib", type=int)
            control.add_argument("--require-ac", action=argparse.BooleanOptionalAction)
    for name in ("discover", "projects", "capabilities", "assets", "receipts", "tasks"):
        q = sub.add_parser(name)
        if name == "tasks":
            q.add_argument("--open", action="store_true",
                           help="find unfinished or unconfirmed tasks by --query on input, receipt or job ID")
        if name == "discover":
            term = q.add_mutually_exclusive_group(required=True)
            term.add_argument("--query", help="literal text in each manifest")
            term.add_argument("--project", help="match project id, category or role and follow its links")
        else:
            q.add_argument("--query", default="")
        q.add_argument("--limit", type=int, default=50)
        q.add_argument("--offset", type=int, default=0)
    for name in ("show", "trace", "payload", "receipt", "verify"):
        sub.add_parser(name).add_argument("ref")
    task = sub.add_parser("task")
    task.add_argument("ref")
    task.add_argument("--control-key", help="Check a previous control for this task without replay")
    pick = sub.add_parser("reuse", help="Recheck a stored pulse experiment and return its sources")
    select = pick.add_mutually_exclusive_group(required=True)
    select.add_argument("--ref")
    select.add_argument("--query")
    select.add_argument("--list", action="store_true", help="List references in --from-git")
    source = pick.add_mutually_exclusive_group()
    source.add_argument("--from-git", type=Path, help="Read an authorized local Git checkout")
    source.add_argument("--from-stdin", metavar="SHA256", help="Check one private projection with --ref")
    pick.add_argument("--commit", help="Full private store commit, defaults to local HEAD")
    pick.add_argument("--receipt", help="Require the exact original simulation receipt")
    pack = sub.add_parser("handoff", help="Print one approved experiment for private owner review")
    pack.add_argument("ref")
    pack.add_argument("--receipt", help="Use a particular original simulation receipt")
    pack.add_argument("--owner-private", required=True, action="store_true",
                      help="Only for a separately authorized private destination")
    link = sub.add_parser("link", help="Index a committed file without storing its contents")
    link.add_argument("--repo", required=True, type=Path)
    link.add_argument("--project", required=True)
    link.add_argument("--commit", required=True)
    link.add_argument("--path", required=True)
    link.add_argument("--title", required=True)
    link.add_argument("--conditions", required=True)
    link.add_argument("--depends-on", action="append", default=[])
    check_link = sub.add_parser("check-link", help="Check pinned Git bytes against an indexed link")
    check_link.add_argument("ref")
    check_link.add_argument("--repo", required=True, type=Path)
    reg = sub.add_parser("register")
    reg.add_argument("kind", choices=("asset", "receipt"))
    reg.add_argument("file", type=Path)
    run = sub.add_parser("study")
    run.add_argument("--source", type=Path, required=True)
    run.add_argument("--project", required=True)
    run.add_argument("--sample", required=True)
    run.add_argument("--oeal", type=Path, required=True)
    submit = sub.add_parser("submit")
    submit.add_argument("ref")
    submit.add_argument("--receipt", help="Require this original simulation receipt throughout the task")
    submit.add_argument("--priority", type=int, default=0)
    submit.add_argument("--seconds", type=int, default=10)
    ctl = sub.add_parser("control")
    ctl.add_argument("action", choices=jobs.TRANSITIONS)
    ctl.add_argument("ref")
    for q in (reg, run, submit, ctl, recover, link):
        q.add_argument("--key", required=True)
    return p


def page(reg, kind, query, limit, offset):
    if kind in ("assets", "receipts"):
        return reg.find(kind[:-1], query, limit, offset)
    if kind == "tasks":
        rows = (jobs.get(reg, r[0]) for r in reg.db.execute("SELECT id FROM jobs ORDER BY id"))
    else:
        rows = (reg.projects if kind == "projects" else reg.caps).values()
    term = query.casefold()
    hits = (row for row in rows if term in encode(row).decode().casefold())
    return list(islice(hits, offset, offset + limit))


def discover(reg, query, limit, offset, *, by_project=False):
    """One topic, one catalog load. A missing local index is not a negative search."""
    require(query.strip() and len(query) <= 256, "expected a nonempty topic up to 256 characters")
    installed = isinstance(reg, Registry)
    result = dict(schema="pos.discovery/1", intent=reg.intent, query=query, offset=offset,
                  limit=limit, index="available" if installed else "missing", assets=None, more=[])
    if by_project:
        term = query.strip().casefold()
        # Resolve every match first. A link may belong to a project on a different page.
        matched = {name: row for name, row in reg.projects.items()
                   if any(term in row[k].casefold() for k in ("id", "role", "category"))}
        result["match"] = "project"
    for kind in ("projects", "capabilities", "assets"):
        if kind == "assets" and not installed:
            continue
        if not by_project:
            rows = page(reg, kind, query, limit + 1, offset)
        elif kind == "projects":
            rows = list(matched.values())[offset:offset + limit + 1]
        elif kind == "capabilities":
            linked = (c for c in reg.caps.values() if c["project"] in matched)
            rows = list(islice(linked, offset, offset + limit + 1))
        else:
            rows = reg.find("asset", "", limit + 1, offset, projects=matched)
        result[kind] = rows[:limit]
        if len(rows) > limit:
            result["more"].append(kind)
    return result


def validate_page(a):
    require(1 <= a.limit <= 100 and 0 <= a.offset <= 2147483647, "invalid page")


def read_submission(stream, timeout):
    require(not stream.isatty(), "provide the submit reply as a file or closed-ended pipe")
    raw = handoff.read_input(stream, 8192, timeout)
    require(0 < len(raw) <= 8192, "invalid submit reply size")
    reply = decode(raw)
    require(isinstance(reply, dict) and set(reply) == {"schema", "ok", "data"}
            and reply["schema"] == "pos.cli/1" and reply["ok"] is True
            and isinstance(reply["data"], dict) and reply["data"].get("persisted") is True,
            "expected the complete successful submit reply")
    return reply["data"]


def dispatch(reg, a):
    cmd = a.cmd
    if cmd in ("link", "check-link"):
        from .git_link import register, check
        if cmd == "check-link":
            return check(reg, a)
        require(not a.read_only, "link requires a writable index", 4)
        return register(reg, a)
    if cmd == "recover" and a.status:
        return jobs.recovery_status(reg, a.key)
    paged = hasattr(a, "limit")
    if paged:
        validate_page(a)
    if cmd == "task" and a.control_key is not None:
        return jobs.control_status(reg, a.ref, a.control_key)
    if cmd == "tasks" and a.open:
        return jobs.open_tasks(reg, a.query, a.limit, a.offset)
    if cmd in ("task", "tasks", "attempts"):
        # Task rows and their progress journals must describe the same snapshot.
        with reg.db:
            reg.db.execute("BEGIN")
            if cmd == "task":
                return jobs.get(reg, a.ref)
            if cmd == "attempts":
                return jobs.history(reg, a.ref, a.limit, a.offset)
            return page(reg, cmd, a.query, a.limit, a.offset)
    if paged:
        if cmd == "checkpoint" and a.action == "find":
            return checkpoint.find(reg, a.query, a.limit, a.offset)
        if cmd == "node" and a.action == "plan":
            return scheduling.plan(reg, a.limit, a.offset)
        if cmd == "discover":
            if a.project is not None:
                return discover(reg, a.project, a.limit, a.offset, by_project=True)
            return discover(reg, a.query, a.limit, a.offset)
        return page(reg, cmd, a.query, a.limit, a.offset)
    if cmd == "intent":
        return reg.intent
    if cmd == "status":
        return reg.status()
    if cmd in ("show", "receipt"):
        return reg.get("asset" if cmd == "show" else cmd, a.ref)
    if cmd in ("trace", "payload"):
        return getattr(reg, cmd)(a.ref)
    if cmd == "verify":
        return replay(reg, a.ref)
    if cmd == "reuse":
        require(a.commit is None and not a.list, "--commit and --list require --from-git")
        return reuse(reg, ref=a.ref, query=a.query, receipt_id=a.receipt)
    if cmd == "handoff":
        return handoff.prepare(reg, a.ref, receipt_id=a.receipt)
    if cmd == "outcome":
        ticket = read_submission(sys.stdin.buffer, a.timeout) if a.from_submit else None
        if a.brief:
            return brief.observe(reg, a.key, job=a.job, ticket=ticket)
        return jobs.outcome(reg, a.key, job=a.job, ticket=ticket, recorded_cases=a.recorded_cases, timeline=a.timeline,
                            admission_key=a.admission_key, admission_snapshot=a.admission_snapshot)
    if cmd == "node" and a.action == "status":
        return node.status(reg, key=a.key, attempt=a.attempt)
    if cmd == "checkpoint" and a.action == "status":
        return checkpoint.status(reg, a.grant, key=a.key, evidence=a.evidence)
    if cmd == "checkpoint" and a.action == "preview":
        return checkpoint.preview(reg, read_submission(sys.stdin.buffer, a.timeout))
    require(not a.read_only, "read-only request", 4)
    if cmd == "checkpoint":
        if a.action == "grant":
            return checkpoint.grant(reg, read_submission(sys.stdin.buffer, a.timeout), a.expect, a.key)
        if a.action == "run":
            return checkpoint.run(reg, a.grant)
        if a.action == "revoke":
            return checkpoint.revoke(reg, a.grant)
        raise Error("unsupported checkpoint operation")
    if cmd == "node" and a.action == "resume-one":
        ticket = read_submission(sys.stdin.buffer, a.timeout) if a.from_submit else None
        return jobs.resume_one(reg, a.ref, a.from_snapshot, a.key, ticket=ticket)
    if cmd == "node":
        changes = {k: v for k, v in vars(a).items() if k in node.DEFAULTS and v is not None}
        return node.control(reg, a.action, a.key, changes,
                            ack_unobserved=getattr(a, "ack_unobserved", False))
    if cmd == "register":
        require(a.file.is_file() and a.file.stat().st_size <= 65536, "expected a small manifest")
        doc = decode(a.file.read_bytes())
        return reg.transaction(a.key, [a.kind, doc], lambda: {"ref": getattr(reg, a.kind)(doc)})
    if cmd == "study":
        return study(reg, a)
    if cmd == "submit":
        return jobs.submit(reg, a.ref, a.key, a.priority, a.seconds, receipt_id=a.receipt)
    if cmd == "control":
        return jobs.control(reg, a.ref, a.action, a.key)
    if cmd == "worker":
        ticket = read_submission(sys.stdin.buffer, a.timeout) if a.from_submit else None
        return jobs.work(reg, a.max_steps, expect=a.expect, ticket=ticket, one_shot=True,
                         pause_on_pressure=a.pause_on_pressure)
    if cmd == "recover":
        return jobs.recover(reg, a.key)
    raise Error("unsupported operation")


def _open_registry(a):
    require_sqlite()
    if a.read_only or a.cmd in ("discover", "reuse", "handoff", "outcome") or (
            a.cmd == "recover" and a.status) or (
            a.cmd == "tasks" and a.open) or (
            a.cmd == "checkpoint" and a.action in ("status", "preview", "find")) or (
            a.cmd == "node" and a.action in ("status", "plan")):
        return Registry(directory(True), a.timeout, readonly=True)

    # Only commands targeting an existing record opt out of normal initialization.
    lookup = a.cmd in ("show", "trace", "payload", "receipt", "verify", "task", "attempts", "check-link")
    once = a.cmd == "node" and a.action == "resume-one"
    targeted = a.cmd == "checkpoint" or (a.cmd == "worker" and (a.expect is not None or a.from_submit))
    if not lookup and a.cmd not in ("submit", "control", "recover") and not once and not targeted:
        return Registry(directory(), a.timeout)
    home = directory(True, catalog_only=True)
    try:
        return Registry(home, a.timeout, readonly=lookup, existing_only=True)
    except Error as exc:
        if exc.code != 3:
            raise
        # Preserve argument errors after catalog validation, before a missing target.
        if a.cmd == "attempts":
            validate_page(a)
        if a.cmd == "submit":
            jobs.task_spec(a.ref, a.key, a.priority, a.seconds, receipt_id=a.receipt)
        if not lookup and not targeted:
            validate_key(a.key)
        raise


def execute(options=None):
    a = parser().parse_args(namespace=options)
    require(1 <= a.timeout <= 300, "timeout must be 1..300 seconds")
    if a.cmd == "vault":
        from integrations.github import owner_session
        return owner_session.execute(a)
    if a.cmd == "oeal":
        if a.action in ("audit-check", "audit-diff"):
            from integrations.github import oeal_reports
            return oeal_reports.check(a) if a.action == "audit-check" else oeal_reports.compare(a)
        from integrations.github import oeal_index
        return oeal_index.execute(a)
    if a.cmd == "outcome":
        if a.brief or a.timeline or a.from_brief is not None:
            require(not a.recorded_cases and a.admission_key is None and a.admission_snapshot is None,
                    "historical views exclude cases and admission details")
        if a.from_brief is not None:
            require(not a.brief and not a.timeline, "cannot export from a brief")
            return brief.read(sys.stdin.buffer, a.from_brief, expected=a.expect_submit, timeout=a.timeout)
        require(a.expect_submit is None, "--expect-submit requires --from-brief")
    if a.cmd == "portable":
        from .portable_store import Directory
        require(a.action in ("plan", "check", "inspect") or a.store is not None,
                "provide --store before the portable action")
        return portable_command(a, lambda: Directory(a.store))
    if a.cmd == "snapshot":
        require_sqlite()
        from . import snapshot
        return snapshot.execute(a)
    if a.cmd == "reuse" and a.from_stdin is not None:
        require(a.ref is not None and a.commit is None, "--from-stdin needs --ref and excludes --commit")
        return handoff.from_stream(sys.stdin.buffer, a.ref, a.from_stdin,
                                   receipt_id=a.receipt, timeout=a.timeout)
    if a.cmd == "reuse" and a.from_git is not None:
        return handoff.from_git(a.from_git, a.commit, a.ref, a.query, a.timeout, list_only=a.list,
                                receipt_id=a.receipt)
    if a.cmd in ("intent", "projects", "capabilities"):
        return dispatch(Catalog(directory(True, catalog_only=True), lookup_only=True), a)
    if a.cmd == "discover" or (a.cmd == "node" and a.action == "status"):
        home = directory(True, catalog_only=True)
        index = home / "registry.db"
        try:
            index.lstat()
        except FileNotFoundError:
            if a.cmd == "discover":
                return dispatch(Catalog(home, lookup_only=True), a)
            if a.key is not None:
                validate_key(a.key)
                raise Error("no index", 3) from None
            if a.attempt is not None:
                raise Error("no index", 3) from None
            return node.uninitialized(home)
    reg = _open_registry(a)
    try:
        result = dispatch(reg, a)
    finally:
        reg.db.close()
    if a.cmd == "study" and not a.read_only:
        from integrations.github.owner_session import after
        return after(reg.home, "pwm.pulse", result)
    return result


def _bounded_reply(options):
    cmd, action = getattr(options, "cmd", None), getattr(options, "action", None)
    if cmd == "portable":
        return action in ("submit", "step", "recheck", "cancel", "reconcile")
    if cmd == "checkpoint":
        return action in ("grant", "revoke", "run")
    if cmd == "node":
        return action in ("pause", "configure", "resume", "resume-one")
    return cmd in ("worker", "submit", "control", "recover")


def respond(operation, *, options=None):
    """Use the same envelope and exit codes in explicit local integrations."""
    os.umask(0o077)
    try:
        result = operation()
        raw = encode(dict(schema="pos.cli/1", ok=True, data=result))
        code = 0
    except Error as exc:
        code, message = exc.code, str(exc)
    except subprocess.TimeoutExpired:
        code, message = 5, "tool timed out"
    except (subprocess.CalledProcessError, OSError, *DATABASE_ERRORS):
        code, message = 5, "local tool, file or database unavailable"
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
        code, message = 2, "invalid input data"
    if code:
        raw = encode(dict(schema="pos.cli/1", ok=False, code=code, error=message))
    raw += b"\n"
    try:
        if _bounded_reply(options) and stat.S_ISFIFO(os.fstat(1).st_mode):
            if not _worker_reply(raw, max(1, min(options.timeout, 300))):
                return 5
        else:
            sys.stdout.buffer.write(raw)
    except OSError:
        return 5
    return code


def _worker_reply(raw, timeout):
    """The DB has closed. Bound only the final pipe write in this one-shot CLI."""
    import threading

    sent = False

    def write():
        nonlocal sent
        remaining = raw
        try:
            while remaining:
                n = os.write(1, remaining)
                if not n:
                    return
                remaining = remaining[n:]
        except OSError:
            return
        sent = True

    # A blocked buffered writer can deadlock interpreter shutdown. Use the raw
    # descriptor and leave the receiver's file status flags unchanged.
    thread = threading.Thread(target=write, daemon=True)
    thread.start()
    thread.join(timeout)
    return sent


def main():
    options = argparse.Namespace()
    return respond(lambda: execute(options), options=options)
