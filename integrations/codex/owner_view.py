"""Project an active owner's Git catalog into typed, read-only Site navigation.

No Sites credentials, app operations, arbitrary URLs or file bodies here.
The native host is responsible for getting current access facts, binding the
one reviewed viewer and applying this plan, subject to the owner's grant.
"""
import base64
import re
import struct

from ecosystem.core import digest, encode, require
from integrations.github.vault import SITE, _navigation, serialize

# Header, digest, count, and at most four parent positions per directory row.
# This is a replaceable projection of the catalog, never a copy of the records.
MAX_NAV_BYTES = 44 + 200_000 * 50
INLINE_BYTES = 3500
FORMAT = "pos.owner-view/1"
TARGET = {"project", "origin", "version", "source", "archive"}
FACTS = TARGET | {"pin", "role", "access", "users", "others", "active", "latest", "number", "revision"}


def _matches(pattern, v):
    return type(v) is str and re.fullmatch(pattern, v) is not None


def fingerprint(target):
    """Not a credential. A different saved viewer must be reviewed before use."""
    require(type(target) is dict and set(target) == TARGET and
            _matches(SITE, target["origin"]) and _matches(r"appgprj_[a-zA-Z0-9_-]{8,96}", target["project"]) and
            _matches(re.escape(target["project"]) + r"~appgver_[a-zA-Z0-9_-]{8,96}", target["version"]) and
            _matches("[0-9a-f]{40}", target["source"]) and _matches("sha256:[0-9a-f]{64}", target["archive"]),
            "unrecognized viewer version", 4)
    return digest(encode(dict(schema=FORMAT, **target)))


def check(facts):
    """Only accept the non-personal subset assembled by the native host."""
    require(type(facts) is dict and set(facts) == FACTS and
            facts["role"] == "owner" and facts["active"] is True and facts["access"] == "custom" and
            all(type(facts[k]) is int for k in ("users", "others", "number", "latest", "revision")) and
            facts["users"] == 1 and facts["others"] == 0 and facts["revision"] >= 1 and
            facts["number"] == facts["latest"] > 0, "expected the active, owner-only viewer", 4)
    require(facts["pin"] == fingerprint({k: facts[k] for k in TARGET}),
            "viewer selection changed; do not deploy", 4)


def snapshot(nav):
    """Network byte order. No string or arbitrary payload slot is available."""
    _, catalog, rows = nav
    require(len(rows) <= 200_000, "owner viewer row budget exceeded", 4)
    data = bytearray(b"POSNAV2\n" + bytes.fromhex(catalog) + struct.pack(">I", len(rows)))
    for code, stem, parents in rows:
        data.append(code)
        data.extend(bytes.fromhex(stem))
        data.append(len(parents))
        for index in parents:
            data.extend(struct.pack(">I", index))
    require(len(data) <= MAX_NAV_BYTES, "owner viewer byte budget exceeded", 4)
    return bytes(data)


def prepare(vault, expect, facts, *, with_snapshot=False):
    check(facts)
    require(not vault.pinned and _matches("[0-9a-f]{40}", expect) and vault.base == expect and
            vault.grant["site"] == facts["origin"], "selected owner catalog or Site changed", 4)
    require(not vault.pending, "unpublished directory changes", 4)
    doc, changed = vault._projection()
    require(not changed and serialize(doc) == vault.previous, "unpublished directory changes", 4)
    nav = _navigation(doc, vault.rows.values())
    data = snapshot(nav)
    report = dict(schema=FORMAT, commit=expect, catalog_sha256=nav[1], total=len(nav[2]),
                  project=facts["project"], version=facts["version"], revision=facts["revision"],
                  snapshot_bytes=len(data), snapshot_sha256=digest(data), deployed=False,
                  permits_execution=False)
    if with_snapshot:
        report["snapshot"] = base64.b64encode(data).decode("ascii")
    elif nav[0] == 1 and len(encode(nav)) <= INLINE_BYTES:
        # Retain compatibility with already deployed small-directory viewers.
        report["navigation"] = encode(nav).decode("ascii")
    require(vault.store.head() == expect, "catalog advanced during projection", 4)
    return report
