"""Project an active owner's Git catalog into typed, read-only Site navigation.

No Sites credentials, app operations, arbitrary URLs or file bodies here.
The native host is responsible for getting current access facts, binding the
one reviewed viewer and applying this plan, subject to the owner's grant.
"""
import re

from ecosystem.core import digest, encode, require
from integrations.github.vault import SITE, _directory, _navigation, serialize

# The native environment value is a single field, not a database. Never trim
# an oversized view, or send a partial or older catalog in its place.
MAX_NAV_BYTES = 3500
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


def prepare(vault, expect, facts):
    check(facts)
    require(not vault.pinned and _matches("[0-9a-f]{40}", expect) and vault.base == expect and
            vault.grant["site"] == facts["origin"], "selected owner catalog or Site changed", 4)
    doc = _directory(vault.rows, vault.grant)
    require(not vault.pending and serialize(doc) == vault.previous, "unpublished directory changes", 4)
    nav = _navigation(doc)
    wire = encode(nav)
    require(len(wire) <= MAX_NAV_BYTES, "catalog too large for a Site setting; use the repository", 4)
    require(vault.store.head() == expect, "catalog advanced during projection", 4)
    return dict(schema=FORMAT, commit=expect, catalog_sha256=nav[1], total=len(nav[2]),
                project=facts["project"], version=facts["version"], revision=facts["revision"],
                navigation=wire.decode("ascii"), deployed=False, permits_execution=False)
