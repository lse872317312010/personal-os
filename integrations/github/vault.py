"""One private Git ledger for approved projections. No execution on the read path."""
import base64
import hashlib
import re
from contextlib import closing

from ecosystem import handoff
from ecosystem.core import Registry, decode, digest, encode, require

from . import catalog_pages as pages

SHA = r"[a-f0-9]{64}"
SITE = r"https://[a-z0-9][a-z0-9-]{0,62}\.[a-z0-9][a-z0-9-]{0,62}\.chatgpt\.site"
# Keep legacy links and catalogs byte-identical. Switch to the paged format
# before a new link could exceed a browser fragment's supported size.
INLINE_ROWS = 48
CATALOG = "catalog.json"
POLICY = "policy.json"
TYPES = {"pwm.pulse": "PWM 单周期电流仿真", "quantos.costs": "QuantOs 成本对账",
         "pipeline.demo": "接单审核示例", "pipeline.pulse": "仿真与台架验收差异", "finding": "研究摘要"}
# These codes are also used by the private, read-only directory viewer.
VARIANTS = {"pwm.pulse": ("simulation",), "quantos.costs": ("standard", "insufficient-cash", "fee-limit"),
            "pipeline.demo": ("demo",), "pipeline.pulse": ("comparison",),
            "finding": ("conclusion", "counterexample", "method", "question")}
CODES = {v: k for k, v in enumerate(v for variants in VARIANTS.values() for v in variants)}
TITLES = {"conclusion": "结论", "counterexample": "反例", "method": "方法", "question": "待研究问题",
          "standard": "标准成本", "insufficient-cash": "资金不足", "fee-limit": "费用上限"}


def policy(store, site, approved):
    """A grant cannot be ported by copying files into a different owner's account."""
    require(site is None or (type(site) is str and re.fullmatch(SITE, site)), "invalid owner Site")
    require(type(approved) is list and all(type(r) is str and re.fullmatch("pwm.frames@" + SHA, r)
                                          for r in approved) and approved == sorted(set(approved)),
            "unexpected source scope", 4)
    return dict(schema="pos.owner-policy/1", owner_id=store.owner_id, repository_id=store.repo_id,
                audience="owner-private", destination="personal-os-assets", branch="main",
                allow=sorted(TYPES), pwm_sources=approved, site=site, enabled=True)


def _hex(value):
    return type(value) is str and re.fullmatch(SHA, value)


def validate_lookup(query, sha, ref, check_matches):
    require(sum(v is not None for v in (query, sha, ref)) == 1, "choose one owner lookup")
    require(not check_matches or query is not None, "--check-matches requires --query")
    if query is not None:
        from .owner_search import validate
        validate(query)
    elif sha is not None:
        require(_hex(sha), "expected a full file SHA-256")
    else:
        require(type(ref) is str and re.fullmatch(r"pwm\.pulse@" + SHA, ref), "expected a full PWM reference")


def serialize(doc):
    return encode(doc) + b"\n"


def _blob(raw):
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()


def _inspect(kind, raw, ref=None):
    """Independently reconstruct the result and generated catalog fields."""
    require(kind in TYPES and 0 < len(raw) <= handoff.MAX_HANDOFF_BYTES, "unexpected owner asset", 4)
    payload = decode(raw)
    require(type(payload) is dict and raw == serialize(payload), "noncanonical owner asset", 4)
    parents = []
    status = "candidate"
    title = TYPES[kind]
    if kind == "pwm.pulse":
        ref = ref or payload["data"]["receipt"]["artifacts"][1]
        value = handoff.read_record(raw, None, ref, None)
        variant = "simulation"
        status = "verified"
    elif kind == "quantos.costs":
        from .quant_asset import inspect_asset
        value = inspect_asset(payload)
        variant = value["profile"]
        title += " · " + TITLES[variant]
    elif kind.startswith("pipeline."):
        from .engineering_asset import inspect_asset
        value = inspect_asset(payload)
        require(value["id"] == kind, "different Pipeline operation", 4)
        variant = VARIANTS[kind][0]
    else:
        from .finding import inspect_asset
        value = inspect_asset(payload)
        variant, parents, title = value["kind"], value["evidence"], value["title"]
    require(variant in VARIANTS[kind], "unexpected variant", 4)
    sha = digest(raw)
    row = dict(kind=kind, variant=variant, title=title, state=status, evidence=parents, sha256=sha,
               blob=_blob(raw), size=len(raw), path=f"records/{kind}/{sha}.json")
    if kind == "pwm.pulse":
        row["path"] = f"{handoff.FOLDER}/{ref.split('@')[1]}.json"
    return row, value


def pulse(home, ref, receipt):
    reg = Registry(home, readonly=True)
    with closing(reg.db) as db:
        # Read the projection in a single SQLite snapshot.
        db.execute("BEGIN")
        doc = handoff.prepare(reg, ref, receipt_id=receipt)
    return dict(schema="pos.cli/1", ok=True, data=doc)


def _directory(rows, grant):
    return dict(schema="pos.asset-catalog/1", audience="owner-private", policy_sha256=digest(serialize(grant)),
                entries=sorted(rows.values(), key=lambda r: (r["kind"], r["variant"], r["sha256"])))


def _record_paths(kind, sha):
    return f"records/{kind}/{sha}.json", f"records/{kind}/{sha[0]}/{sha[:2]}/{sha}.json"


def _parse_index(doc, grant, files, read_file=None, read_batch=None):
    from .finding import checked_title
    require(type(doc) is dict, "invalid asset list", 4)
    paged = doc.get("schema") == pages.SCHEMA
    if paged:
        require(read_file is not None, "missing catalog reader", 4)
        entries = pages.read(doc, digest(serialize(grant)), files, read_file, read_batch)
    else:
        entries = doc.get("entries")
        require(type(entries) is list and not any(p.startswith("catalog/") for p in files),
                "invalid asset list or unexpected pages", 4)
    rows = {}
    for r in entries:
        require(type(r) is dict and set(r) == {"kind", "variant", "title", "state", "evidence", "sha256",
                                               "blob", "size", "path"}, "invalid directory fields", 4)
        k, sha = r["kind"], r["sha256"]
        require(type(k) is str and k in TYPES and r["variant"] in VARIANTS[k] and _hex(sha) and sha not in rows
                and type(r["title"]) is str and 0 < len(r["title"]) <= 160
                and r["state"] == ("verified" if k == "pwm.pulse" else "candidate"), "invalid entry", 4)
        title = checked_title(r["title"]) if k == "finding" else TYPES[k]
        if k == "quantos.costs":
            title += " · " + TITLES[r["variant"]]
        require(title == r["title"], "unexpected catalog title", 4)
        path = r["path"]
        require(type(path) is str and
                (path == _record_paths(k, sha)[0] or (paged and path == _record_paths(k, sha)[1]) or
                 (k == "pwm.pulse" and re.fullmatch(handoff.FOLDER + "/" + SHA + r"\.json", path))),
                "unsafe asset locator", 4)
        require(path in files and type(r["size"]) is int and 0 < r["size"] <= handoff.MAX_HANDOFF_BYTES
                and files[path] == dict(sha=r["blob"], size=r["size"]), "asset file mismatch", 4)
        parents = r["evidence"]
        require(type(parents) is list and (1 <= len(parents) <= 4 if k == "finding" else not parents)
                and all(_hex(p) for p in parents) and len(set(parents)) == len(parents),
                "invalid evidence list", 4)
        rows[sha] = r
    require(len({r["path"] for r in rows.values()}) == len(rows), "duplicate asset locator", 4)
    require({r["path"] for r in rows.values()} ==
            {p for p in files if p.startswith(("records/", handoff.FOLDER + "/"))},
            "asset directory is incomplete", 4)
    require(all(p in rows and rows[p]["kind"] != "finding" for r in rows.values() for p in r["evidence"]),
            "research needs primary evidence", 4)
    if not paged:
        require(encode(doc) == encode(_directory(rows, grant)), "catalog not bound to owner policy", 4)
    return rows


def _navigation(doc, entries=None):
    """Non-prose viewer input. No actual results, receipts, paths, personal labels or commands."""
    paged = doc["schema"] == pages.SCHEMA
    entries = list(entries) if paged else doc["entries"]
    positions = {r["sha256"]: i for i, r in enumerate(entries)}
    rows = []
    for r in entries:
        code = 10 if r["path"].startswith("records/pwm.pulse/") else CODES[r["variant"]]
        if r["path"].count("/") == 4:
            code += 16
        rows.append([code, r["path"].split("/")[-1][:-5], [positions[p] for p in r["evidence"]]])
    return [2 if paged else 1, digest(serialize(doc)), rows]


def _view(grant, doc):
    if not grant["site"]:
        return None
    if doc["schema"] == pages.SCHEMA:
        return grant["site"] + "/#assets/v2-" + digest(serialize(doc))
    body = base64.urlsafe_b64encode(encode(_navigation(doc))).decode().rstrip("=")
    return grant["site"] + "/#assets/" + body if len(body) <= 7000 else grant["site"] + "/#assets"


def _readme(grant, doc):
    lines = ["# Personal OS · 私有资产目录", "",
             "此目录由 POS 在归档时更新。原件按内容版本保存，候选只用于复查。", ""]
    if doc["schema"] == pages.SCHEMA:
        lines.extend([f"共 {doc['total']} 项 · {len(doc['pages'])} 页", ""])
        if grant["site"]:
            lines.extend([f"[在私有 Site 核对本版目录]({_view(grant, doc)})", "",
                          "页面显示的目录摘要必须与此版本一致。若尚未同步，可在浏览器本地打开导出的目录。", ""])
        lines.extend(["[目录清单](catalog.json) · [目录分片](catalog/pages) · [归档范围](policy.json)", "",
                      "在 personal-os 工作区按问题找证据或分页列出记录。", "",
                      "    python3 -B -S pos --read-only vault recall --check-matches --query '研究主题'",
                      "    python3 -B -S pos --read-only vault list", "",
                      "需要离线核对时，用只读命令 vault export 将完整目录保存到工作区外的新私有文件。"
                      "导出含私人标题，勿贴入日志或提交到代码仓库。任务状态和执行许可不随目录转移。", ""])
        return "\n".join(lines).encode()
    if grant["site"]:
        lines.extend([f"[在私有 Site 打开资产目录]({_view(grant, doc)})", "",
                      "链接仅携带类别、文件标识和依赖关系。大型目录可在 Site 中直接打开 catalog.json。", ""])
    lines.extend(["[下载或核对目录文件](catalog.json) · [核对归档范围](policy.json)", "",
                  "| 类别 | 用途 | 验收范围 | 文件校验值前 12 位 |", "|---|---|---|---|"])
    for row in doc["entries"]:
        name = TYPES[row["kind"]]
        status = "仅仿真通过" if row["state"] == "verified" else "候选"
        desc = TITLES.get(row["variant"], name)
        lines.append(f"| [{name}]({row['path']}) | {desc} | {status} | " + chr(96) +
                     row["sha256"][:12] + chr(96) + " |")
    lines.extend(["", "在 personal-os 工作区用以下命令按主题复核。程序会核实当前账号、私库、固定提交和原始证据。", "",
                  "    python3 -B -S pos --read-only vault recall --query '研究主题'", "",
                  "缺少原件、校验失败或多个不一致版本时保留未知。目录不包含任务队列或执行许可。", ""])
    return "\n".join(lines).encode()


def _lesson(kind, sha, result):
    """Only derive hypotheses from independently rechecked measurements."""
    from .finding import capture
    if kind == "quantos.costs" and result["profile"] == "standard":
        calc = result["explanation"]
        case = calc["cases"][1]
        if calc["zero_cost_gap"] > 0 and case["gap"] > 0:
            return capture(dict(kind="counterexample", title="交易成本能解释全部落后吗",
                                statement=f"配置成本下策略落后 {case['gap']:.2f}，其中费用与滑点解释 "
                                          f"{case['extra_cost']:.2f}。零成本下仍落后 {calc['zero_cost_gap']:.2f}。",
                                conditions="QuantOs 固定合成行情，双均线策略与等量买入持有基准。",
                                limits="仅适用于本次回放，不能据此判断实盘收益或执行交易。",
                                next="逐段检查空仓时的价格变化及离场信号。", evidence=[sha]))
    if kind == "pipeline.pulse":
        return capture(dict(kind="method", title="评估仿真与台架验收的证据缺口",
                            statement="主机仿真可以进入内部评审。要求实物结果时，应先确认台架和交期。",
                            conditions="同一组公开仿真输入，固定时间和预算，只改变验收要求。",
                            limits="仅为演示，未实测硬件，也未核实真实工时和价格。",
                            next="需要硬件结论时，分别核对两组原始台架记录。", evidence=[sha]))
    return None


class Vault:
    """A pinned read snapshot plus a staging area. Only publish() mutates the remote."""

    def __init__(self, store, *, commit=None, initialize=False, site=None):
        self.store = store
        main = store.head()
        self.pinned = commit is not None
        self.base = commit if self.pinned else main
        if self.pinned:
            store.require_history(commit, main)
        live = store.files(main)
        self.files = live if self.base == main else store.files(self.base)
        if self.pinned:
            require(POLICY in live and live[POLICY] == self.files.get(POLICY),
                    "historical access outside the current policy", 4)
        self.pending = {}
        self.cache = {}
        self.previous = None
        self.manifest = None
        if initialize and POLICY not in self.files:
            require(not self.pinned and not {CATALOG, "README.md"}.intersection(self.files)
                    and all(re.fullmatch(handoff.FOLDER + "/" + SHA + r"\.json", p) for p in self.files),
                    "inspect existing private files before enrollment", 4)
            self.rows = {}
            sources = set()
            for path in self.files:
                raw = self._read(path)
                row, info = _inspect("pwm.pulse", raw)
                require(row["path"] == path, "historical asset path mismatch", 4)
                self.rows[row["sha256"]] = row
                sources.add(info["source"])
            self.grant = policy(store, site, sorted(sources))
            self.pending[POLICY] = serialize(self.grant)
            require(len(self.pending[POLICY]) <= 65536, "owner policy exceeds its byte budget", 4)
        else:
            require(POLICY in self.files and CATALOG in self.files and "README.md" in self.files,
                    "owner vault has not been configured or is incomplete", 3)
            raw = self._read(POLICY, 65536)
            doc = decode(raw)
            require(type(doc) is dict, "invalid owner policy", 4)
            self.grant = policy(store, doc.get("site"), doc.get("pwm_sources"))
            require(serialize(self.grant) == raw, "owner policy is inactive or incompatible", 4)
            require(not initialize or site == self.grant["site"], "different owner Site", 4)
            self.previous = self._read(CATALOG)
            catalog = decode(self.previous)
            require(self.previous == serialize(catalog), "noncanonical asset catalog", 4)
            read_pages = getattr(store, "read_pages", None)
            batch = (lambda paths: read_pages(self.base, paths)) if read_pages is not None else None
            self.rows = _parse_index(catalog, self.grant, self.files, self._read, batch)
            self._check_readme(catalog)
            if catalog["schema"] == pages.SCHEMA:
                # A large read can span many network calls. Check the owner,
                # private repository and *current* branch even for history.
                require(store.head() == main, "asset main changed during catalog read", 4)
            self.manifest = catalog

    def _read(self, path, limit=handoff.MAX_HANDOFF_BYTES):
        require(path in self.files and 0 < self.files[path]["size"] <= limit, "missing or oversized asset", 4)
        return self.store.read(self.base, path)

    def _check_readme(self, catalog):
        require(self.files["README.md"]["sha"] == _blob(_readme(self.grant, catalog)),
                "owner directory has been edited outside POS", 4)

    def _projection(self):
        paged = self.manifest is not None and self.manifest["schema"] == pages.SCHEMA
        if self.previous is not None:
            require(serialize(self.manifest) == self.previous, "unpublished directory changes", 4)
            if not paged:
                require(all(self.rows.get(r["sha256"]) == r for r in self.manifest["entries"]),
                        "cannot replace historical directory rows", 4)
        if paged or (self.pending and len(self.rows) > INLINE_ROWS):
            return pages.build(list(self.rows.values()), digest(serialize(self.grant)),
                               files=self.files, previous=self.manifest)
        return _directory(self.rows, self.grant), {}

    def info(self, *, entries=False, offset=0, limit=32, evidence=None, last=False):
        doc = self.manifest if self.manifest and not self.pending else self._projection()[0]
        report = dict(schema="pos.owner-vault/1", repository=f"{self.store.login}/personal-os-assets",
                      commit=self.base, catalog_sha256=digest(serialize(doc)), total=len(self.rows),
                      site=_view(self.grant, doc), permits_execution=False)
        if entries:
            if evidence is not None:
                require(_hex(evidence) and evidence in self.rows and self.rows[evidence]["kind"] != "finding",
                        "unknown primary evidence", 3)
            source = [r for r in self.rows.values() if evidence is None or evidence in r["evidence"]]
            window = pages.window(len(source), offset, limit, last=last)
            start = window["offset"]
            report.update(window, entry_total=len(source), entries=source[start:start+limit])
        return report

    def export(self):
        """Explicit local export for the read-only viewer. Contains no asset bodies."""
        require(self.manifest is not None and not self.pending, "unpublished directory changes", 4)
        parts = []
        if self.manifest["schema"] == pages.SCHEMA:
            rows = list(self.rows.values())
            parts = [pages.page(i // pages.ROWS, rows[i:i+pages.ROWS]) for i in range(0, len(rows), pages.ROWS)]
        return {"schema": "pos.owner-export/1", "commit": self.base, "catalog_sha256": digest(self.previous),
                "manifest": self.manifest, "pages": parts}

    def _admit(self, row, info):
        if row["kind"] == "pwm.pulse":
            require(info["source"] in self.grant["pwm_sources"], "new PWM source requires owner review", 4)
        for parent in row["evidence"]:
            require(parent in self.rows and self.rows[parent]["kind"] != "finding",
                    "finding requires registered primary evidence", 4)
            self.inspect(parent)

    def inspect(self, sha):
        require(_hex(sha) and sha in self.rows, "no matching owner asset", 3)
        if sha not in self.cache:
            saved = self.rows[sha]
            path = saved["path"]
            raw = self._read(path)
            row, info = _inspect(saved["kind"], raw)
            if path in _record_paths(saved["kind"], sha):
                row["path"] = path
            require(encode(saved) == encode(row), "owner asset differs from catalog", 4)
            self._admit(row, info)
            self.cache[sha] = info
        row = self.rows[sha]
        if row["kind"] == "pwm.pulse" and row["path"] in self.files:
            return dict(self.cache[sha], commit=self.base, file=row["path"])
        return self.cache[sha]

    def stage(self, kind, payload):
        require(not self.pinned, "historical snapshots are read-only", 4)
        raw = serialize(payload)
        row, result = _inspect(kind, raw)
        sha = row["sha256"]
        self._admit(row, result)
        if sha in self.rows:
            self.inspect(sha)
        else:
            path = row["path"]
            if kind == "pwm.pulse" and (path in self.files or path in self.pending):
                # Other receipts of one experiment are separate immutable observations.
                row["path"] = path = f"records/{kind}/{sha}.json"
            if path.startswith("records/") and len(self.rows) >= INLINE_ROWS:
                row["path"] = path = _record_paths(kind, sha)[1]
            require(path not in self.files and path not in self.pending, "immutable record exists", 4)
            self.rows[sha] = row
            self.pending[path] = raw
            self.cache[sha] = result
        lesson = _lesson(kind, sha, result)
        if lesson is not None:
            self.stage("finding", lesson)
        return sha

    def changes(self):
        """Plan the complete, non-destructive Git transaction, including any changed pages."""
        require(not self.pinned, "historical snapshots are read-only", 4)
        doc, changed = self._projection()
        root = serialize(doc)
        if self.pending or root != self.previous:
            require(len(root) <= handoff.MAX_HANDOFF_BYTES, "oversized catalog root", 4)
            changed.update(self.pending)
            changed[CATALOG] = root
            changed["README.md"] = _readme(self.grant, doc)
        return doc, changed

    def publish(self):
        doc, writes = self.changes()
        before = self.base
        staged = [r["sha256"] for r in self.rows.values() if r["path"] in self.pending]
        if writes:
            self.base = self.store.publish(before, writes)
            self.files = self.store.files(self.base)
            self.previous = writes[CATALOG]
            self.manifest = doc
            if "entries" in doc:
                self.rows = {r["sha256"]: r for r in doc["entries"]}
            self.pending.clear()
        else:
            require(self.store.head() == before, "owner catalog advanced during check", 4)
        status = dict(self.info(), added=staged, changed=self.base != before)
        if status["changed"] and self.grant["site"]:
            status["view_update"] = dict(state="needs_host", expect=self.base, origin=self.grant["site"],
                                         catalog_sha256=status["catalog_sha256"], deployed=False)
        return status

    def recall(self, *, query=None, sha=None, ref=None, check_matches=False, offset=0, limit=32, last=False):
        """Search locally at the pinned revision. A query never goes to GitHub."""
        validate_lookup(query, sha, ref, check_matches)
        result = dict(self.info(), reexecuted=False, origin_authenticated=False)
        excluded = set()
        if ref is not None:
            # The Site labels the original by experiment version. Another
            # receipt of that experiment has its own file digest and path.
            _, path = handoff.locate(self.files, ref, None)
            hits = [h for h, row in self.rows.items() if row["path"] == path]
            require(len(hits) == 1, "original missing from catalog", 4)
        elif sha is not None:
            require(sha in self.rows, "unknown asset digest", 3)
            hits = [sha]
        else:
            from .owner_search import select
            hits, excluded = select(self.rows, query)
        result.update(pages.window(len(hits), offset, limit, last=last), match_total=len(hits))
        if not hits:
            return dict(result, state="no_match", matches=[])
        hits.sort()
        start = result["offset"]
        choices = [self.rows[h] for h in hits[start:start+limit]]
        if len(hits) > 1:
            if check_matches:
                result["checked"] = []
                if len(choices) == len(hits) <= 4 and all(r["kind"] != "finding" for r in choices):
                    result.update(checked=self._results(hits), **self._linked(hits, excluded))
            return dict(result, state="multiple", matches=choices, selected=None)
        key = hits[0]
        value = self.inspect(key)
        if ref is not None:
            require(value["asset"] == ref and value["file"] == path, "different PWM original", 4)
        return dict(result, state="rechecked", matches=choices, selected=key, result=value,
                    supporting=self._results(self.rows[key]["evidence"]),
                    **self._linked(hits, excluded))

    def _linked(self, hits, excluded):
        # Never widen an original lookup through a card that also cites other sources.
        matched = set(hits)
        linked = [r for h, r in self.rows.items() if h not in excluded and matched.intersection(r["evidence"])]
        notes = [r for r in linked if matched.issuperset(r["evidence"])][:8]
        return {"findings": self._results(r["sha256"] for r in notes), "finding_total": len(linked),
                "more_findings": len(linked) > len(notes)}

    def _results(self, keys):
        return [{"sha256": h, "result": self.inspect(h)} for h in keys]
