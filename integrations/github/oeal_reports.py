"""Metadata-only OEAL availability reports. Comparing files never consults a registry or Git."""
import re
from collections import Counter
from stat import S_ISREG

from ecosystem.core import Error, decode, digest, encode, require

SCHEMA = "pos.oeal-audit/1"
MAX_BYTES = 64 * 1024 * 1024
SHA = re.compile("[0-9a-f]{64}")
REFERENCE = re.compile(r"([A-Za-z0-9][A-Za-z0-9_.-]{0,95})@([A-Za-z0-9][A-Za-z0-9_.-]{0,95})")
STATUSES = {
    "git.file": {"matched", "unavailable_commit", "unavailable_tree", "missing_or_nonregular_file",
                 "unavailable_blob", "lfs_pointer", "sha256_mismatch"},
    "github.release": {"matched", "release_unchecked", "release_sha256_mismatch"},
}
CHANGES = ("added", "removed", "gained_match", "lost_match", "newly_checked",
           "now_unchecked", "issue_changed", "unchanged")


def _summary(scope, selected, outcomes):
    """Recompute all counts, including zero matches, from the exact typed references."""
    require(isinstance(scope, str) and SHA.fullmatch(scope)
            and isinstance(selected, str) and SHA.fullmatch(selected)
            and type(outcomes) is dict, "invalid OEAL audit scope or results", 4)
    matched = Counter()
    issues = Counter()
    for ref, status in outcomes.items():
        parts = REFERENCE.fullmatch(ref)
        require(parts and isinstance(status, str), "invalid OEAL audit entry", 4)
        kind, version = parts.groups()
        if kind in STATUSES:
            require(SHA.fullmatch(version) and status in STATUSES[kind], "invalid OEAL audit status", 4)
        else:
            require(status == "unsupported_reference", "unknown OEAL reference type", 4)
        if status == "matched":
            matched[kind] += 1
        else:
            issues[status] += 1
    body = dict(schema=SCHEMA, scope_sha256=scope, match_set_sha256=selected, outcomes=outcomes)
    raw = encode(body)
    # Leave room for the bounded summary and CLI envelope, including the newline.
    require(len(raw) <= MAX_BYTES - 4096, "OEAL report too large; choose a narrower selector", 4)
    return dict(schema=SCHEMA, scope_sha256=scope, match_set_sha256=selected, report_sha256=digest(raw),
                match_total=len(outcomes), matched=sum(matched.values()), git_matched=matched["git.file"],
                release_matched=matched["github.release"], issue_counts=dict(issues),
                all_matched=bool(outcomes and not issues))


def make_report(project, filters, selected, outcomes):
    # The scope excludes local paths, Git availability, and which attachments were supplied.
    # It must be identical even when a new index page adds versions to that scope.
    scope = digest(encode(["pos.oeal-audit-scope/1", project, filters]))
    return dict(_summary(scope, selected, outcomes), outcomes=outcomes)


def _read(path, expected):
    require(S_ISREG(path.lstat().st_mode), "regular OEAL report file required", 3)
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    require(0 < len(raw) <= MAX_BYTES, "empty or oversized OEAL report", 4)
    reply = decode(raw)
    require(type(reply) is dict and reply.keys() == {"schema", "ok", "data"}
            and reply["schema"] == "pos.cli/1" and reply["ok"] is True
            and type(reply["data"]) is dict and reply["data"].get("schema") == SCHEMA,
            "expected a full successful OEAL audit --report reply", 4)
    data = reply["data"]
    outcomes = data.pop("outcomes", None)
    summary = _summary(data.get("scope_sha256"), data.get("match_set_sha256"), outcomes)
    # Canonical bytes also reject bool/int substitution, unexpected fields and stale totals.
    require(data.get("report_sha256") == summary["report_sha256"], "OEAL report checksum mismatch", 4)
    require(encode(data) == encode(summary), "OEAL report totals or metadata mismatch", 4)
    require(expected is None or summary["report_sha256"] == expected, "unexpected OEAL report digest", 4)
    return summary, outcomes


def _validate_pin(pin, label):
    require(pin is None or SHA.fullmatch(pin), f"expected full {label} OEAL report SHA-256")


def _checked(path, expected, label):
    # Neither failed path nor unverified report data belong in a diagnostic.
    try:
        return _read(path, expected)
    except Error as exc:
        raise Error(f"{label} report failed validation ({exc})", exc.code) from None
    except OSError:
        raise Error(f"{label} report file unavailable", 5) from None
    except (ValueError, OverflowError, RecursionError):
        raise Error(f"{label} report has invalid JSON", 2) from None


def check(args):
    _validate_pin(args.expect_report, "input")
    summary, _ = _checked(args.report, args.expect_report, "input")
    return dict(schema="pos.oeal-audit-check/1", summary=summary,
                expected_digest_checked=args.expect_report is not None)


def _change(before, after):
    if before == after:
        return "unchanged"
    if before is None:
        return "added"
    if after is None:
        return "removed"
    # Not supplying a release file is neither evidence of loss nor a failed check.
    if before == "release_unchecked":
        return "newly_checked"
    if after == "release_unchecked":
        return "now_unchecked"
    if before == "matched":
        return "lost_match"
    if after == "matched":
        return "gained_match"
    return "issue_changed"


def compare(args):
    require(1 <= args.limit <= 100 and args.offset >= 0, "invalid audit comparison page")
    _validate_pin(args.expect_before, "before")
    _validate_pin(args.expect_after, "after")
    before, old = _checked(args.before, args.expect_before, "before")
    after, new = _checked(args.after, args.expect_after, "after")
    require(before["scope_sha256"] == after["scope_sha256"], "different OEAL audit selectors", 4)
    same = before["match_set_sha256"] == after["match_set_sha256"]
    require(same == (old.keys() == new.keys()), "inconsistent OEAL audit membership", 4)

    show = args.show or "changes"
    counts = dict.fromkeys(CHANGES, 0)
    rows = []
    total = 0
    for ref in sorted(old.keys() | new.keys()):
        left, right = old.get(ref), new.get(ref)
        change = _change(left, right)
        counts[change] += 1
        if show == "changes" and change == "unchanged":
            continue
        if show == "unmatched" and right in (None, "matched"):
            continue
        if args.offset <= total < args.offset + args.limit:
            rows.append(dict(ref=ref, before=left, after=right, change=change))
        total += 1
    end = args.offset + len(rows)
    return dict(schema="pos.oeal-audit-diff/1", before=before, after=after, same_set=same,
                counts=counts, change_total=sum(counts.values()) - counts["unchanged"],
                show=show, row_total=total, rows=rows, offset=args.offset, more=end < total,
                next_offset=end if end < total else None)
