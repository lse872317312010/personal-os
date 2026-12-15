"""Explicit read-only web recovery. No upload or changes to the POS registry."""
import argparse
import base64
import hashlib
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ecosystem.core import Error, decode, encode, require
from ecosystem.handoff import FOLDER, listing, locate, read_record

PROJECT = "personal-os"
STORE = f"{PROJECT}-assets"


def github(endpoint, fields):
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint, "--jq", fields],
        timeout=30, capture_output=True,
    )
    if result.returncode:
        raise Error("GitHub read unavailable: check connection and private repository access", 5)
    return decode(result.stdout)


def recover(ref, query, commit, *, get=github, list_only=False, receipt_id=None):
    require(not list_only or receipt_id is None, "--list does not read receipts")
    user = get("user", "{login,id}")
    login = user["login"]
    require(type(user["id"]) is int and user["id"] > 0 and
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login), "invalid owner", 4)
    # Only the authenticated user's conventional private store. Never enumerate
    # repositories or look up another user's similarly named project.
    route = f"repos/{login}/{STORE}"
    repo = get(route, "{name,private,visibility,owner:.owner.id,fork,default_branch}")
    require(repo["name"] == STORE and repo["private"] is True and repo["visibility"] == "private"
            and type(repo["owner"]) is int and repo["owner"] == user["id"] and repo["fork"] is False,
            "expected the owner's private non-fork repository", 4)
    if commit is None:
        require(repo["default_branch"] == "main", "unexpected default branch: pin a commit", 4)
        commit = get(route + "/branches/main", "{sha:.commit.sha}")["sha"]
    require(re.fullmatch("[0-9a-f]{40}", commit), "full GitHub commit required")
    require(get(f"{route}/git/commits/{commit}", "{sha}")["sha"] == commit, "commit mismatch", 4)
    files = get(f"{route}/contents/{FOLDER}?ref={commit}", "map({path,type,size,sha})")
    # GitHub caps directory responses at 1,000 entries. Never select one
    # candidate from a possibly incomplete set.
    require(type(files) is list and len(files) < 1000, "incomplete study index", 4)
    entries = {item["path"]: item for item in files if item["type"] == "file"}
    if list_only:
        return listing(entries, commit)
    ref, path = locate(entries, ref, query)
    entry = entries[path]
    sha = entry["sha"]
    require(0 < entry["size"] <= 2_000_000 and re.fullmatch("[0-9a-f]{40}", sha),
            "unexpected study blob", 4)
    blob = get(f"{route}/git/blobs/{sha}", "{content,encoding}")
    require(blob["encoding"] == "base64", "unexpected blob encoding", 4)
    raw = base64.b64decode("".join(blob["content"].splitlines()), validate=True)
    git_id = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
    require(len(raw) == entry["size"] and sha == git_id, "Git blob mismatch", 4)
    return read_record(raw, commit, ref, path, receipt_id=receipt_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--query")
    selector.add_argument("--ref")
    selector.add_argument("--list", action="store_true", help="List references without reading blobs")
    parser.add_argument("--commit")
    parser.add_argument("--receipt", help="Require the exact original simulation receipt")
    args = parser.parse_args()
    try:
        result = recover(args.ref, args.query, args.commit, list_only=args.list,
                         receipt_id=args.receipt)
        sys.stdout.buffer.write(encode(dict(schema="pos.cli/1", ok=True, data=result)) + b"\n")
        return 0
    except Error as exc:
        code, message = exc.code, str(exc)
    except (OSError, subprocess.SubprocessError):
        code, message = 5, "GitHub CLI unavailable or timed out"
    except (AttributeError, KeyError, ValueError, TypeError, OverflowError, RecursionError):
        code, message = 4, "invalid GitHub response or study"
    sys.stdout.buffer.write(encode(dict(schema="pos.cli/1", ok=False, code=code,
                                        error=message)) + b"\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
