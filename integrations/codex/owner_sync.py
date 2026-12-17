"""Single-use host adapter for a reviewed owner-private viewer. See OWNER_SITE.md.

Not a POS command, Git hook or a background task. The native host verifies the
actual Site twice. It supplies service access through a private input stream
only after the catalog, deployment pin and existing workspace grant agree.
"""
import argparse
import base64
from contextlib import contextmanager
from pathlib import Path
import re
import sys
import urllib.request

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parents[2]))

from ecosystem.core import decode, digest, directory, encode, require
from integrations.codex import owner_view
from integrations.github import owner_session
from integrations.github.vault import Vault


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _service(origin, pin, access, *, body=None, previous=None):
    """No redirects, cookie store, custom URLs, response logging or retries."""
    headers = {"OAI-Sites-Authorization": "Bearer " + access, "X-Pos-View": pin,
               "Accept": "application/json", "Cache-Control": "no-store", "Accept-Encoding": "identity"}
    if body is not None:
        headers.update({"Content-Type": "application/octet-stream", "X-Pos-SHA256": digest(body),
                        "X-Pos-Previous": previous if previous is not None else "-"})
    url = origin + "/_pos/navigation"
    request = urllib.request.Request(url, headers=headers, data=body)
    with urllib.request.build_opener(_NoRedirect()).open(request, timeout=30) as response:
        require(response.status == 200 and response.geturl() == url and
                response.headers.get_content_type() == "application/json", "unverified Site response", 4)
        raw = response.read(1025)
        require(len(raw) <= 1024, "invalid Site response", 4)
        return decode(raw)


def _hex(value, n):
    return type(value) is str and len(value) == n and re.fullmatch("[0-9a-f]+", value)


def _state(data):
    require(type(data) is dict and set(data) == {"schema", "bytes", "total", "etag",
                                                 "catalog_sha256", "snapshot_sha256"}
            and data["schema"] == "pos.navigation-state/2"
            and type(data["total"]) is int and type(data["bytes"]) is int, "invalid navigation state", 4)
    if data["etag"] is None:
        require(data["total"] == data["bytes"] == 0 and data["catalog_sha256"] is None
                and data["snapshot_sha256"] is None, "invalid missing navigation", 4)
    else:
        count = data["total"]
        require(_hex(data["etag"], 32) and _hex(data["snapshot_sha256"], 64) and _hex(data["catalog_sha256"], 64)
                and 0 <= count <= 200_000 and 44 + count*34 <= data["bytes"] <= 44 + count*50
                and (data["bytes"] - 44 - count*34) % 4 == 0,
                "invalid navigation metadata", 4)
    return data


class Refresh:
    prepared = False

    def prepare(self, facts, update, *, initialize=False):
        # Invalidate any earlier plan, including on a failed second preflight.
        self.prepared = False
        owner_view.check(facts)
        self.initialize = initialize
        fields = {"expect", "origin", "catalog_sha256"}
        if not initialize:
            fields.update(("state", "deployed"))
        require(type(update) is dict and set(update) == fields and _hex(update["expect"], 40)
                and _hex(update["catalog_sha256"], 64) and facts["origin"] == update["origin"]
                and (initialize or (update["state"] == "needs_host" and update["deployed"] is False)),
                "expected a confirmed catalog version", 4)
        self.facts = facts.copy()
        self.home = directory(True, catalog_only=True)
        self.binding = owner_session._marker(self.home)
        self._active()
        self.store = owner_session._store(self.binding)
        vault = Vault(self.store)
        owner_session._check_binding(vault, self.binding)
        plan = owner_view.prepare(vault, update["expect"], facts, with_snapshot=True)
        self._active()
        require(plan["catalog_sha256"] == update["catalog_sha256"], "catalog mismatch", 4)
        self.commit = plan["commit"]
        self.body = base64.b64decode(plan["snapshot"], validate=True)
        self.expected = {k: plan[k] for k in ("total", "catalog_sha256", "snapshot_sha256")}
        self.expected["bytes"] = plan["snapshot_bytes"]
        self.attempted = False
        self.prepared = True

    def _active(self):
        require(self.binding is not None and owner_session._marker(self.home) == self.binding
                and not owner_session._paused(self.home), "inactive owner workspace", 4)

    def _current(self):
        self._active()
        require(self.store.head() == self.commit, "owner repository advanced", 4)
        self._active()

    def _matches(self, state):
        return all(state[k] == v for k, v in self.expected.items())

    def finish(self, fresh, access, *, apply=False):
        require(self.prepared, "missing verified navigation", 4)
        owner_view.check(fresh)
        require(fresh == self.facts and type(access) is str and 0 < len(access) <= 16384
                and access.isascii() and access.isprintable() and " " not in access
                and self.attempted is False, "expected fresh native access", 4)
        target = (fresh["origin"], fresh["pin"], access)
        self._active()
        previous = _state(_service(*target))
        # Observe the current cache before checking Git again. A concurrent
        # refresh after this read must fail the conditional replacement.
        self._current()
        if self._matches(previous):
            return "current"
        require(all(previous[k] != self.expected[k] for k in ("catalog_sha256", "snapshot_sha256")),
                "inconsistent navigation metadata", 4)
        require(previous["etag"] is None or (not self.initialize and previous["total"] < self.expected["total"]),
                "conflicting or newer owner navigation", 4)
        if not apply:
            return "pending"
        self.attempted = True
        saved = _state(_service(*target, body=self.body, previous=previous["etag"]))
        require(self._matches(saved) and saved == _state(_service(*target)), "unconfirmed delivery", 5)
        self._current()
        return "updated"


@contextmanager
def _private_input():
    if not sys.stdin.isatty():
        yield
        return
    # A pipe is also supported. Fail closed where terminal echo cannot be hidden.
    import termios
    fd = sys.stdin.fileno()
    old, quiet = termios.tcgetattr(fd), termios.tcgetattr(fd)
    quiet[3] &= ~(termios.ECHO | termios.ECHONL)
    termios.tcsetattr(fd, termios.TCSANOW, quiet)
    try:
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, old)


def _receive(stage, fields):
    print(stage, flush=True)
    raw = sys.stdin.buffer.readline(24577)
    require(len(raw) <= 24576 and raw.endswith(b"\n"), "invalid input", 4)
    doc = decode(raw)
    require(type(doc) is dict and set(doc) == fields, "unexpected host fields", 4)
    return doc


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--apply", action="store_true", help="conditionally refresh the approved Site once")
    parser.add_argument("--initialize", action="store_true", help="viewer maintainer only, seed an empty cache")
    args = parser.parse_args()
    refresh = Refresh()
    try:
        with _private_input():
            start = _receive("awaiting_site_facts", {"facts", "update"})
            refresh.prepare(start["facts"], start["update"], initialize=args.initialize)
            auth = _receive("awaiting_fresh_site_access", {"facts", "access"})
        state = refresh.finish(auth["facts"], auth["access"], apply=args.apply)
    except (Exception, KeyboardInterrupt):
        # Remote errors and even local exceptions can carry request details.
        state = "unconfirmed" if getattr(refresh, "attempted", False) else "not_sent"
    print(encode({"schema": "pos.navigation-sync/1", "state": state}).decode())
    return 0 if state in ("updated", "current", "pending") else 5


if __name__ == "__main__":
    raise SystemExit(main())
