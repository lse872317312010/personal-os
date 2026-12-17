"""One private Git ledger for approved projections. No execution on the read path."""
import base64
import hashlib
import re
from contextlib import closing

from ecosystem import handoff
from ecosystem.core import Registry, decode, digest, encode, require

SHA = r"[a-f0-9]{64}"
SITE = r"https://[a-z0-9][a-z0-9-]{0,62}\.[a-z0-9][a-z0-9-]{0,62}\.chatgpt\.site"
LIMIT = 512
CATALOG = "catalog.json"
POLICY = "policy.json"
TYPES = {
    "pwm.pulse": ("PWM 单周期电流仿真", ("pwm", "占空比", "脉宽", "电流仿真", "单周期", "波形", "脉冲", "oeal")),
    "quantos.costs": ("QuantOs 成本对账", ("quantos", "回测", "成本", "策略", "基准", "空仓", "均线", "滑点",
                                         "手续费", "回撤", "交易费", "量化", "持仓", "交易", "sma")),
    "pipeline.demo": ("接单审核示例", ("pipeline", "接单", "订单", "交付", "审核", "报价")),
    "pipeline.pulse": ("仿真与台架验收差异", ("pipeline", "接单", "交付", "验收", "台架", "实物", "实测", "硬件")),
    "finding": ("研究摘要", ("结论", "研究", "反例", "方法", "待研究", "发现")),
}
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
    title = TYPES[kind][0]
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


def _parse_index(doc, grant, files):
    from .finding import checked_title
    require(type(doc) is dict and type(doc.get("entries")) is list and len(doc["entries"]) <= LIMIT,
            "invalid asset list", 4)
    rows = {}
    for r in doc["entries"]:
        require(type(r) is dict and set(r) == {"kind", "variant", "title", "state", "evidence", "sha256",
                                               "blob", "size", "path"}, "invalid directory fields", 4)
        k, sha = r["kind"], r["sha256"]
        require(type(k) is str and k in TYPES and r["variant"] in VARIANTS[k] and _hex(sha) and sha not in rows
                and type(r["title"]) is str and 0 < len(r["title"]) <= 160
                and r["state"] == ("verified" if k == "pwm.pulse" else "candidate"), "invalid entry", 4)
        title = checked_title(r["title"]) if k == "finding" else TYPES[k][0]
        if k == "quantos.costs":
            title += " · " + TITLES[r["variant"]]
        require(title == r["title"], "unexpected catalog title", 4)
        path = r["path"]
        require(type(path) is str and
                (path == f"records/{k}/{sha}.json" or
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
    require(encode(doc) == encode(_directory(rows, grant)), "catalog not bound to owner policy", 4)
    return rows


def _navigation(doc):
    """Non-prose viewer input. No actual results, receipts, paths, personal labels or commands."""
    entries = doc["entries"]
    positions = {r["sha256"]: i for i, r in enumerate(entries)}
    return [1, digest(serialize(doc)), [
        [10 if r["path"].startswith("records/pwm.pulse/") else CODES[r["variant"]], r["path"].split("/")[-1][:-5],
         [positions[p] for p in r["evidence"]]] for r in entries
    ]]


def _view(grant, doc):
    if not grant["site"]:
        return None
    body = base64.urlsafe_b64encode(encode(_navigation(doc))).decode().rstrip("=")
    return grant["site"] + "/#assets/" + body if len(body) <= 7000 else grant["site"] + "/#assets"


def _readme(grant, doc):
    lines = ["# Personal OS · 私有资产目录", "",
             "此目录由 POS 在归档时更新。原件按内容版本保存，候选只用于复查。", ""]
    if grant["site"]:
        lines.extend([f"[在私有 Site 打开资产目录]({_view(grant, doc)})", "",
                      "链接仅携带类别、文件标识和依赖关系。大型目录可在 Site 中直接打开 catalog.json。", ""])
    lines.extend(["[下载或核对目录文件](catalog.json) · [核对归档范围](policy.json)", "",
                  "| 类别 | 用途 | 验收范围 | 文件校验值前 12 位 |", "|---|---|---|---|"])
    for row in doc["entries"]:
        name = TYPES[row["kind"]][0]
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
        if initialize and POLICY not in self.files:
            require(not self.pinned and not {CATALOG, "README.md"}.intersection(self.files)
                    and all(re.fullmatch(handoff.FOLDER + "/" + SHA + r"\.json", p) for p in self.files)
                    and len(self.files) <= LIMIT, "inspect existing private files before enrollment", 4)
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
            self.rows = _parse_index(catalog, self.grant, self.files)
            self._check_readme(catalog)

    def _read(self, path, limit=handoff.MAX_HANDOFF_BYTES):
        require(path in self.files and 0 < self.files[path]["size"] <= limit, "missing or oversized asset", 4)
        return self.store.read(self.base, path)

    def _check_readme(self, catalog):
        require(self.files["README.md"]["sha"] == _blob(_readme(self.grant, catalog)),
                "owner directory has been edited outside POS", 4)

    def info(self, *, entries=False):
        doc = _directory(self.rows, self.grant)
        report = dict(schema="pos.owner-vault/1", repository=f"{self.store.login}/personal-os-assets",
                      commit=self.base, catalog_sha256=digest(serialize(doc)), total=len(self.rows),
                      site=_view(self.grant, doc), permits_execution=False)
        if entries:
            report["entries"] = doc["entries"]
        return report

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
            if saved["kind"] == "pwm.pulse" and path == f"records/pwm.pulse/{sha}.json":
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
            require(len(self.rows) < LIMIT and path not in self.files and path not in self.pending,
                    "owner directory full or immutable record exists", 4)
            self.rows[sha] = row
            self.pending[path] = raw
            self.cache[sha] = result
        lesson = _lesson(kind, sha, result)
        if lesson is not None:
            self.stage("finding", lesson)
        return sha

    def publish(self):
        require(not self.pinned, "historical snapshots are read-only", 4)
        doc = _directory(self.rows, self.grant)
        data = serialize(doc)
        before = self.base
        staged = [r["sha256"] for r in doc["entries"] if r["path"] in self.pending]
        if self.pending or data != self.previous:
            self.pending[CATALOG] = data
            self.pending["README.md"] = _readme(self.grant, doc)
            self.base = self.store.publish(before, dict(self.pending))
            self.files = self.store.files(self.base)
            self.previous = data
            self.pending.clear()
        else:
            require(self.store.head() == before, "owner catalog advanced during check", 4)
        status = dict(self.info(), added=staged, changed=self.base != before)
        if status["changed"] and self.grant["site"]:
            status["view_update"] = dict(state="needs_host", expect=self.base, origin=self.grant["site"],
                                         catalog_sha256=status["catalog_sha256"], deployed=False)
        return status

    def recall(self, *, query=None, sha=None):
        """Search locally at the pinned revision. A query never goes to GitHub."""
        require((query is None) != (sha is None), "choose a question or a file digest")
        result = dict(self.info(), reexecuted=False, origin_authenticated=False)
        if sha is not None:
            require(_hex(sha) and sha in self.rows, "unknown asset digest", 3)
            hits = [sha]
        else:
            require(type(query) is str and 1 <= len(query.strip()) <= 512, "invalid research question")
            q = query.strip().casefold()
            variants = {v for v, terms in (
                ("standard", ("标准成本", "标准回放", "standard")),
                ("fee-limit", ("费用上限", "费率上限", "fee-limit")),
                ("insufficient-cash", ("资金不足", "本金不足", "insufficient-cash")),
            ) if any(term in q for term in terms)}
            hits = []
            for key, row in self.rows.items():
                k = row["kind"]
                if k == "quantos.costs" and variants:
                    if row["variant"] in variants:
                        hits.append(key)
                elif (q == key or q in row["title"].casefold() or k in q
                      or any(word in q for word in TYPES[k][1]) or row["title"].casefold() in q):
                    hits.append(key)
            # A derived note is attached to its primary evidence below.
            originals = {h for h in hits if self.rows[h]["kind"] != "finding"}
            if originals:
                hits = [h for h in hits if h in originals or not originals.issuperset(self.rows[h]["evidence"])]
        if not hits:
            return dict(result, state="no_match", matches=[])
        hits.sort()
        choices = [self.rows[h] for h in hits]
        if len(hits) > 1:
            return dict(result, state="multiple", matches=choices, selected=None)
        key = hits[0]
        value = self.inspect(key)
        notes = [r for r in self.rows.values() if key in r["evidence"]]
        return dict(result, state="rechecked", matches=choices, selected=key, result=value,
                    supporting=[dict(sha256=h, result=self.inspect(h)) for h in self.rows[key]["evidence"]],
                    findings=[dict(sha256=r["sha256"], result=self.inspect(r["sha256"])) for r in notes[:8]],
                    more_findings=len(notes) > 8)
