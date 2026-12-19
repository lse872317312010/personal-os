"""Append only published OEAL file references. Never send working-tree data."""
from concurrent.futures import ThreadPoolExecutor

from ecosystem.archive import git
from ecosystem.core import decode, digest, encode, require
from ecosystem.git_link import manifest, measure
from .oeal_index import BRANCH, PROJECT, SOURCE, page, retry_read, snapshot, unpack
from .owner_store import Store, _api, _request, _sha


def published():
    refs = {}
    for prefix in ("heads", "tags"):
        batch = decode(retry_read(_request, f"repos/{SOURCE}/git/matching-refs/{prefix}/", "GET"))
        for entry in batch:
            name = entry["ref"].removeprefix("refs/")
            obj = entry["object"]
            if obj["type"] == "tag":
                obj = _api(f"repos/{SOURCE}/git/tags/{_sha(obj['sha'])}")["object"]
            require(name.startswith(prefix+"/") and obj["type"] == "commit", "unsupported OEAL ref", 4)
            refs[name] = _sha(obj["sha"])
    require("heads/main" in refs, "missing OEAL main", 4)
    return refs


def category(path):
    if path.endswith((".gitkeep", "/.gitignore")):
        return None
    if path == "README.md":
        return "knowledge"
    if path.startswith((".github/actions/", ".github/workflows/")) and not any(
            x in path for x in ("maintenance", "cleanup", "ci-workflow-policy", "code-metrics", "/ci.yml", "dependabot")):
        return "workflow"
    if path.startswith("benchmarks/assets/"):
        return "dataset"
    if path.startswith("research/licenses/"):
        return "source"
    return {"evidence": "evidence", "examples": "experiment", "docs": "knowledge", "models": "design",
            "reports": "evidence", "benchmarks": "method", "src": "tool", "research": "knowledge",
            "firmware": "design", "tests": "method", "tools": "tool", "experiments": "experiment",
            "outputs": "evidence", "plugins": "skill", ".agents": "skill", "formal": "method"}.get(path.split("/")[0])


def releases():
    items = []
    for number in range(1, 101):
        batch = decode(retry_read(_request, f"repos/{SOURCE}/releases?per_page=100&page={number}", "GET"))
        require(type(batch) is list, "invalid OEAL releases", 4)
        for release in batch:
            for asset in release["assets"]:
                if asset["state"] != "uploaded":
                    continue
                sha = asset.get("digest") or ""
                require(sha.startswith("sha256:"), "release digest unavailable", 4)
                doc = dict(schema="pos.asset/1", id="github.release", project=PROJECT, kind="evidence",
                           title="OEAL "+asset["name"], source="GitHub release asset "+str(asset["id"]),
                           location=asset["browser_download_url"], sha256=sha[7:],
                           conditions="GitHub supplied digest only, attachment not downloaded or validated.",
                           dependencies=[], sharing="local-only", verification="candidate")
                doc["version"] = digest(encode(doc))
                items.append(locator(doc, asset["size"], release["tag_name"]))
        if len(batch) < 100:
            return items
    raise ValueError("release listing incomplete")


def locator(doc, size, name, **fields):
    row = {k: doc[k] for k in ("location", "source", "sha256", "title", "conditions", "kind")}
    row.update(ref=doc["id"]+"@"+doc["version"], bytes=size, origin=name, **fields)
    require(unpack(row) == doc, "invalid OEAL projection", 4)
    return row


def additions(root, old, refs, rows, assets, timeout):
    known = {(r["location"], r.get("blob")) for r in rows}
    versions = {r["ref"] for r in rows}
    result = [r for r in assets if r["ref"] not in versions]
    seen = set(old.values())
    for name in sorted(refs, key=lambda k: (k != "heads/main", not k.startswith("tags/"), k)):
        commit = refs[name]
        if commit in seen:
            continue
        seen.add(commit)
        require(git(root, timeout, "cat-file", "-t", _sha(commit)).strip() == b"commit",
                "fetch missing OEAL commits first", 3)
        for entry in git(root, timeout, "ls-tree", "-rz", commit).split(b"\0"):
            if not entry.startswith((b"100644 blob ", b"100755 blob ")):
                continue
            meta, path = entry.decode().split("\t", 1)
            blob = _sha(meta.split()[-1])
            key = ("git:"+path, blob)
            kind = category(path)
            if not kind or key in known:
                continue
            sha, size = measure(root, commit, path, timeout)
            doc = manifest(PROJECT, commit, path, sha, f"OEAL {kind} {path}",
                           f"Git snapshot {name}; byte integrity only; no independent engineering acceptance.", [])
            result.append(locator(doc, size, name, blob=blob, category=kind))
            known.add(key)
    return result


def publish(repo, head, files):
    store = Store()
    require(repo == store.login + "/personal-os-assets" and store._repository(True) == store.repo_id,
            "repository changed", 4)
    route = "repos/" + repo + "/git/"
    require(_api(route+"ref/heads/"+BRANCH)["object"]["sha"] == head, "OEAL index moved; retry", 4)
    base = _sha(_api(route+"commits/"+head)["tree"]["sha"])
    entries = [dict(path=p, mode="100644", type="blob", content=b.decode()) for p, b in files.items()]
    require(len(encode(entries)) < 6000000 and all(len(b) <= 950000 for b in files.values()),
            "index update exceeds size budget", 4)
    tree = _api(route+"trees", "POST", dict(base_tree=base, tree=entries))
    commit = _api(route+"commits", "POST", dict(tree=_sha(tree["sha"]), parents=[head],
                                               message="Append published OEAL locators"))
    oid = _sha(commit["sha"])
    _api(route+"refs/heads/"+BRANCH, "PATCH", dict(sha=oid, force=False))
    require(_api(route+"ref/heads/"+BRANCH)["object"]["sha"] == oid, "verify OEAL update", 5)
    return oid


def update(root, write, timeout):
    repo, head, catalog = snapshot()
    refs = published()
    assets = releases()
    release_ids = sorted(r["ref"] for r in assets)
    if refs == catalog["refs"] and release_ids == catalog.get("release_refs"):
        return dict(commit=head, new=0, published=False)

    def load(path):
        return page(repo, head, path, catalog["pages"][path])

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = [r for group in pool.map(load, catalog["pages"]) for r in group]
    require(len({r["ref"] for r in rows}) == len(rows) == catalog["count"], "bad OEAL index", 4)
    new = additions(root, catalog["refs"], refs, rows, assets, timeout)
    changed = bool(new or refs != catalog["refs"] or catalog.get("release_refs") != release_ids)
    if not write or not changed:
        return dict(commit=head, new=len(new), published=False, catalog_changed=changed)
    files = {}
    for i in range(0, len(new), 600):
        path = f"index/part-{len(catalog['pages']):04d}.json"
        require(path not in catalog["pages"] and len(catalog["pages"]) < 1000, "index page collision", 4)
        files[path] = encode(new[i:i+600])+b"\n"
        catalog["pages"][path] = digest(files[path])
    catalog.update(refs=refs, count=len(rows)+len(new), release_refs=release_ids)
    files["catalog.json"] = encode(catalog)+b"\n"
    return dict(commit=publish(repo, head, files), new=len(new), published=True)
