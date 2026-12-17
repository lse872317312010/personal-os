"""Append-ordered catalog pages in the owner's existing Git tree.

One current manifest, no second ledger or index service. Only the final page
can grow. Its size and content hash are committed with the new records.
"""
import re

from ecosystem.core import decode, digest, encode, require

SCHEMA = "pos.asset-catalog/2"
PAGE = "pos.asset-page/1"
ROWS = 1024
MAX_PAGE_BYTES = 2_000_000
MAX_DIRECTORY_BYTES = 128_000_000
HEX = re.compile(r"[a-f0-9]{64}")


def wire(value):
    return encode(value) + b"\n"


def path(index):
    return f"catalog/pages/{index:08x}.json"


def page(index, entries):
    return {"schema": PAGE, "index": index, "entries": entries}


def manifest(pages, total, policy):
    return {"schema": SCHEMA, "audience": "owner-private", "total": total,
            "policy_sha256": policy, "pages": pages}


def descriptor(index, count, raw):
    require(0 < len(raw) <= MAX_PAGE_BYTES, "oversized owner catalog page", 4)
    return {"path": path(index), "count": count, "sha256": digest(raw), "size": len(raw)}


def build(entries, policy, *, files=None, previous=None):
    """Reconstruct the manifest. Reuse identical pages, never silently drop one."""
    descriptors, changed = [], {}
    existing = previous["pages"] if previous and previous["schema"] == SCHEMA else []
    total_bytes = 0
    for offset in range(0, len(entries), ROWS):
        i = offset // ROWS
        part = entries[offset:offset + ROWS]
        raw = wire(page(i, part))
        total_bytes += len(raw)
        require(total_bytes <= MAX_DIRECTORY_BYTES, "owner catalog byte budget exceeded", 4)
        item = descriptor(i, len(part), raw)
        descriptors.append(item)
        if i < len(existing):
            if item == existing[i]:
                continue
            count = existing[i]["count"]
            require(i == len(existing) - 1 and count < len(part)
                    and descriptor(i, count, wire(page(i, part[:count]))) == existing[i],
                    "cannot replace sealed catalog page", 4)
        elif files is not None:
            require(path(i) not in files, "unexpected catalog page", 4)
        changed[path(i)] = raw
    require(len(descriptors) >= len(existing) and entries, "missing catalog pages", 4)
    return manifest(descriptors, len(entries), policy), changed


def read(doc, policy, files, read_file, read_batch=None):
    """Validate all page descriptors before any page I/O, then bind each body."""
    pages = doc.get("pages")
    total = doc.get("total")
    require(type(pages) is list and type(total) is int and 0 < total <= len(files)
            and len(pages) == (total + ROWS - 1) // ROWS and doc == manifest(pages, total, policy),
            "invalid owner manifest or policy", 4)
    require({key for key in files if key.startswith("catalog/")} == {path(i) for i in range(len(pages))},
            "missing or unexpected owner catalog page", 4)
    budget = 0
    for i, item in enumerate(pages):
        require(type(item) is dict and set(item) == {"count", "path", "sha256", "size"}
                and item["path"] == path(i) and type(item["count"]) is int
                and item["count"] == min(ROWS, total - i * ROWS) and type(item["size"]) is int
                and 0 < item["size"] <= MAX_PAGE_BYTES and files[path(i)]["size"] == item["size"]
                and type(item["sha256"]) is str and HEX.fullmatch(item["sha256"]),
                "invalid catalog page descriptor", 4)
        budget += item["size"]
    require(budget <= MAX_DIRECTORY_BYTES, "owner catalog byte budget exceeded", 4)
    entries = []
    width = 4 if read_batch is not None else 1
    for start in range(0, len(pages), width):
        paths = [item["path"] for item in pages[start:start+width]]
        bodies = read_batch(paths) if len(paths) > 1 else [read_file(paths[0])]
        require(type(bodies) is list and len(bodies) == len(paths), "incomplete owner page batch", 4)
        for i, raw in enumerate(bodies, start):
            item = pages[i]
            require(type(raw) is bytes and len(raw) == item["size"] and digest(raw) == item["sha256"],
                    "catalog page mismatch", 4)
            value = decode(raw)
            require(type(value) is dict and type(value.get("entries")) is list
                    and len(value["entries"]) == item["count"] and wire(page(i, value["entries"])) == raw,
                    "invalid owner catalog page", 4)
            entries.extend(value["entries"])
    return entries


def window(total, offset, limit, *, last=False):
    require(type(offset) is int and type(limit) is int and 0 <= offset <= max(0, total - 1)
            and 1 <= limit <= 128 and type(last) is bool and not (last and offset),
            "invalid catalog page range")
    tail = max(0, total - 1) // limit * limit
    if last:
        offset = tail
    end = min(total, offset + limit)
    return {"offset": offset, "limit": limit, "last_offset": tail, "more": end < total,
            "next_offset": end if end < total else None}
