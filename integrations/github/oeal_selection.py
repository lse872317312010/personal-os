"""Deterministic selection and bounded comparison of OEAL evidence."""
import difflib
import hashlib
import re
from collections import Counter

from ecosystem.core import decode, digest, encode, require, validate
from .owner_store import _check_path


def selectors(args):
    """Validate before opening an index or contacting the private repository."""
    require(0 < args.limit <= 100 and args.offset >= 0, "invalid search page")
    query = args.query
    if query is not None:
        require(query.strip(), "expected nonempty search text")
    if args.path is not None:
        _check_path(args.path)
    if args.source_commit is not None:
        require(re.fullmatch("[0-9a-f]{40}", args.source_commit), "expected full OEAL source commit")
    if args.ref is not None:
        require(re.fullmatch(r"(git\.file|github\.release)@[0-9a-f]{64}", args.ref),
                "expected full OEAL reference")
    for value in (args.sha256, args.expect_set):
        require(value is None or re.fullmatch("[0-9a-f]{64}", value), "expected full SHA-256")
    filters = dict(query=query.casefold() if query else None, path=args.path,
                   source_commit=args.source_commit, sha256=args.sha256, ref=args.ref)
    require(any(filters.values()), "provide search text or an exact selector")
    return filters


def matches(ref, doc, body, filters):
    if filters["ref"] and ref != filters["ref"]:
        return False
    if filters["sha256"] and doc["sha256"] != filters["sha256"]:
        return False
    if filters["path"] or filters["source_commit"]:
        if doc["id"] != "git.file":
            return False
        if filters["path"] and doc["location"] != "git:" + filters["path"]:
            return False
        if filters["source_commit"] and doc["source"] != filters["source_commit"]:
            return False
    return not filters["query"] or filters["query"] in body.decode().casefold()


def search(reg, project, filters, *, limit, offset, expected):
    """Bind pagination to the full result, independent of insertion order and page size."""
    total = 0
    page = []
    versions = Counter()
    contents = set()
    signature = hashlib.sha256(encode(["pos.oeal-search/1", project, filters]))
    # One ordered cursor keeps the entire lookup on one SQLite snapshot. As in
    # Registry.find, check stored bytes before filtering. Validate every match,
    # including off-page records, without a second SQL query per asset.
    rows = reg.db.execute("SELECT ref,body,digest FROM records WHERE kind='asset' ORDER BY ref")
    for row in rows:
        ref, body = row["ref"], row["body"]
        require(digest(body) == row["digest"], "record digest mismatch", 4)
        doc = decode(body)
        if doc["project"] != project:
            continue
        require(doc["id"] + "@" + doc["version"] == ref, "record identity mismatch", 4)
        versions[doc["location"]] += 1
        if not matches(ref, doc, body, filters):
            continue
        validate("asset", doc)
        contents.add(doc["sha256"])
        signature.update(bytes.fromhex(row["digest"]))
        if offset <= total < offset + limit:
            page.append(dict(ref=ref, title=doc["title"], location=doc["location"],
                             source=doc["source"], sha256=doc["sha256"], conditions=doc["conditions"]))
        total += 1

    token = signature.hexdigest()
    require(expected is None or token == expected, "OEAL results changed; restart the search", 4)
    for item in page:
        item["location_total"] = versions[item["location"]]
    # A keyword can narrow several versions to one title. It is never a version pin.
    selected = page[0]["ref"] if not filters["query"] and total == 1 and page else None
    more = offset + len(page) < total
    return dict(scope="local_index", matches=page, match_total=total, content_total=len(contents), selected=selected,
                match_set_sha256=token, offset=offset, more=more,
                next_offset=offset + len(page) if more else None)


def difference(left, right):
    """Preserve line endings and side order. Neither side is considered newer."""
    def identity(item):
        return {k: v for k, v in item.items() if k != "text"}

    result = dict(left=identity(left), right=identity(right), diff=[], truncated=False,
                  identical=left["sha256"] == right["sha256"])
    if result["identical"]:
        return result
    first = left["text"].splitlines(keepends=True)
    second = right["text"].splitlines(keepends=True)
    # Sequence matching can be quadratic. Large files still support individual read.
    require(max(len(first), len(second)) <= 4096, "too many lines to compare; read separately", 4)
    remaining = 24000
    for line in difflib.unified_diff(first, second, fromfile="left", tofile="right", n=2):
        remaining -= len(line.encode())
        if remaining < 0 or len(result["diff"]) >= 120:
            result["truncated"] = True
            break
        result["diff"].append(line)
    return result
