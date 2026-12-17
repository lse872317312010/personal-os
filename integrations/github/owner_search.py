"""Match a local, validated directory only. No network, model or write access."""
import re
import unicodedata

from ecosystem.core import require

_TOPICS = {
    "pwm.pulse": ("pwm", "占空比", "脉宽", "电流", "单周期", "首周期", "第一周期", "稳态均值",
                  "脉冲", "oeal", "duty cycle", "duty ratio"),
    "quantos.costs": ("quantos", "回测", "交易成本", "策略", "基准", "均线", "滑点", "手续费", "回撤",
                      "交易费", "费率", "量化", "持仓", "佣金", "本金", "买入持有", "sma", "跑输",
                      "合成行情", "backtest", "slippage", "drawdown", "commission", "buy and hold"),
    "pipeline.demo": ("接单演示", "接单示例", "示例订单", "审核", "报价", "quote_review"),
    "pipeline.pulse": ("验收", "台架", "实物", "实测", "工程对照", "bench_plan", "host_plan", "bench_review",
                       "重谈", "renegotiate"),
}
# Often used as short search labels but too broad inside a full question.
_LABELS = {"pwm.pulse": ("波形",), "quantos.costs": ("成本", "交易"),
           "pipeline.demo": ("订单",), "pipeline.pulse": ("硬件",)}
_PROFILES = {
    "standard": ("标准成本", "标准回放", "标准回测", "标准费率", "标准档", "standard"),
    "fee-limit": ("费用上限", "费率上限", "手续费上限", "fee-limit"),
    "insufficient-cash": ("资金不足", "本金不足", "现金不足", "insufficient-cash"),
}
_OTHER = "(?:" + "|".join(re.escape(w) for k, terms in _PROFILES.items() if k != "standard" for w in terms) + ")"
_JOIN = r"\s*(?:和|与|及|或|对比|、|,)\s*"
_PAIRED = re.compile(rf"标准{_JOIN}{_OTHER}|{_OTHER}{_JOIN}标准")
_NOTES = {"结论": "conclusion", "反例": "counterexample", "方法": "method", "待研究问题": "question",
          "问题卡": "question",
          "待研究": "question"}
_CARD_WORDS = ("卡片", "研究摘要", "研究笔记", "研究卡", "方法卡", "反例卡", "结论卡", "问题卡")
_CARD_LABELS = {"finding", "研究", "摘要", "发现", "研究卡片", *_NOTES, *("研究" + w for w in _NOTES)}
_COUNT = r"[这那][一二两三四五六七八九十百\d]*张"
_SPECIFIC = re.compile(rf"{_COUNT}(?:研究|结论|反例|方法|问题)?卡|#\s*\d+")
_QUOTED = re.compile(r"《([^》]*)》")
_DIGEST = re.compile("[0-9a-f]{64}")
_LOCATOR = re.compile(r"pwm\.(?:pulse|frames)\s*@|文件\s*sha[- ]?256|[0-9a-f]{64}"
                      r"|实验版本\s*(?:为|是|:)(?!\s*(?:什么|哪|多少|否))")
_CLAUSE = re.compile(r"(?:《[^》]*》|[^,。;!?])+")
_OMIT = re.compile(r"^(?:先)?(?:别看|不看|不用看|不要看|不要查|不查|不考虑|排除|略过)|(?:先)?(?:放一边|不看|不查|不考虑)$")
_OMIT_TOKEN = re.compile(rf"{_PAIRED.pattern}|(?P<join>和|与|以及|及|或|、)")
# A short topic or type label by itself is a query, even if a card has
# that exact title. Quote the label to request that card.
_LABEL_QUERY = {*_TOPICS, *_CARD_WORDS, *_CARD_LABELS, "接单", "交付", "pipeline", "空仓",
                *(word for group in (_TOPICS, _LABELS, _PROFILES) for words in group.values() for word in words)}
_BEFORE = re.compile(rf"(?:找|查|看|找出|找回|一下|列出|给我|中|里|的|{_JOIN})$")
_AFTER = re.compile(rf"(?:{_COUNT}|的?(?:研究)?卡片|{_JOIN})")


def _normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _contains(text, word):
    # Chinese words need no spaces; ASCII names such as SMA must not match "smart".
    if word not in text:
        return False
    if word.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None
    if word[0].isdecimal() or word[-1].isdecimal():
        return re.search(r"(?<!\d)" + re.escape(word) + r"(?!\d)", text) is not None
    return True


def _topics(q):
    topics = {k for k, words in _TOPICS.items() if _contains(q, k) or any(_contains(q, w) for w in words)}
    topics.update(k for k, labels in _LABELS.items() if q in labels)
    if re.search("空仓(?!库)", q):
        topics.add("quantos.costs")
    # A general project query has two possible sources. Keep both unless a
    # specific stage is named. A CI pipeline need not concern an order at all.
    project = "接单" in q or "交付" in q or q == "pipeline" or _contains(q, "embedded-project-pipeline")
    if project and (not topics.intersection(("pipeline.demo", "pipeline.pulse"))
                    or re.search(r"(?:两份|全部|所有)(?:的)?(?:接单|交付)", q)):
        topics.update(("pipeline.demo", "pipeline.pulse"))
    return topics


def _profiles(q):
    profiles = {p for p, words in _PROFILES.items() if any(_contains(q, w) for w in words)}
    # "判断标准" is a criterion. A bare label counts only in a named pair.
    if profiles and _PAIRED.search(q):
        profiles.add("standard")
    return profiles


def _omissions(rows, q):
    # A source alongside a named item is an independent omission, not a
    # qualifier on that title. Preserve literal titles and paired profiles.
    outside = _QUOTED.sub(lambda m: " " * len(m[0]), q)
    cuts = {m.start(): m.end() for m in _OMIT_TOKEN.finditer(outside) if m["join"]}
    if cuts:
        # An unquoted original (or explicitly requested card) can itself
        # contain a conjunction, e.g. 仿真与台架验收差异.
        specific = _SPECIFIC.search(outside)
        for row in rows.values():
            card = row["kind"] == "finding"
            if card and not specific:
                continue
            title = _normalize(row["title"])
            pos = outside.find(title)
            end = pos + len(title)
            if pos >= 0 and (not card or _SPECIFIC.match(outside[end:].lstrip())):
                for i in range(pos, end):
                    cuts.pop(i, None)
                if not cuts:
                    break
    start = 0
    for pos, end in cuts.items():
        yield q[start:pos].strip()
        start = end
    yield q[start:].strip()


def validate(query):
    require(type(query) is str and 1 <= len(query.strip()) <= 512, "invalid research question")
    q = _normalize(query)
    # A pasted Site question can name a specific record and still contain
    # broad topics. Do not let a wrong or truncated locator become a topic.
    require(_DIGEST.fullmatch(q) or not _LOCATOR.search(q),
            "pass the Site identifier separately with --ref or --id")


def select(rows, query):
    """Match topics locally. Explicitly omitted sources also exclude their dependent cards."""
    validate(query)
    q = _normalize(query)
    if q in rows:
        return [q], set()
    if _DIGEST.fullmatch(q):
        return [], set()
    # Recognize simple separate clauses. The host still chooses a permitted
    # search topic. Natural language matching is not a permission check.
    positive, excluded = [], set()
    for clause in _CLAUSE.findall(q):
        clause = clause.strip()
        if _OMIT.search(clause):
            for item in _omissions(rows, _OMIT.sub("", clause)):
                excluded.update(_matches(rows, item, omitted=True))
        elif clause:
            positive.append(clause)
    if excluded:
        excluded.update(key for key, row in rows.items() if excluded.intersection(row["evidence"]))
    return [h for h in _matches(rows, ",".join(positive)) if h not in excluded], excluded


def _named(rows, q, omitted):
    """Return named keys and the remaining filters. None means a general search."""
    quoted = {title.strip() for title in _QUOTED.findall(q)}
    if q in _LABEL_QUERY:
        return None, q
    hints = _QUOTED.sub(" ", q)
    specific = _SPECIFIC.search(hints)
    cards = specific or any(w in hints for w in _CARD_WORDS)
    if omitted and not (quoted or cards) and (_topics(q) or _profiles(q)):
        # Adding an unrelated card cannot cancel a source exclusion.
        return None, q

    # Only collect complete names in the short query. Never compile one
    # expression per catalog title or sort a potentially huge list of keys.
    candidates, originals = {}, {}
    for key, row in rows.items():
        title = _normalize(row["title"])
        if quoted:
            if title not in quoted:
                continue
        elif title not in q or len(title) <= 1 or (not specific and title in _LABEL_QUERY):
            continue
        if row["kind"] == "finding":
            candidates.setdefault(title, []).append(key)
        elif not cards:
            originals.setdefault(title, []).append(key)
    # All versions sharing an original title take priority over a namesake
    # card unless the request explicitly asks for a card.
    if quoted:
        return {k for keys in (candidates | originals).values() for k in keys}, hints
    if q in originals:
        return set(originals[q]), ""
    if originals:
        return None, q
    named = set()
    for title in sorted(candidates, key=len, reverse=True):
        before, found, after = q.partition(title)
        if found and (not before.strip() or _BEFORE.search(before.rstrip())) and (
                not after.strip() or _AFTER.match(after.lstrip())):
            named.update(candidates[title])
            q = before + " " + after
    if not named and not specific:
        return None, q
    return named, q


def _matches(rows, q, *, omitted=False):
    if not q:
        return []
    if q in rows:
        return [q]
    named, q = _named(rows, q, omitted)
    if named is not None and not named:
        # An absent title must not select or exclude a whole category.
        return []
    topics = _topics(q)
    profiles = _profiles(q)
    cards = (q in _CARD_LABELS or any(word in q for word in _CARD_WORDS)
             or (not topics and not profiles and re.search("(?:找|查|整理|列出).{0,6}反例", q)))
    kinds = {v for word, v in _NOTES.items() if word in q} if cards else set()

    def source(row):
        if profiles and row["kind"] == "quantos.costs":
            return row["variant"] in profiles
        return row["kind"] in topics

    if named is not None or cards:
        # A word inside a title is neither a project nor a card-type filter.
        hits = []
        for key, row in rows.items():
            if named is not None and key not in named:
                continue
            if row["kind"] == "finding":
                if (not kinds or row["variant"] in kinds) and (
                        not (topics or profiles) or any(source(rows[p]) for p in row["evidence"])):
                    hits.append(key)
            elif not cards and (not (topics or profiles) or source(row)):
                hits.append(key)
        return hits
    if topics or profiles:
        return [key for key, row in rows.items() if source(row)]
    # A partial title is only a fallback for an otherwise unqualified keyword.
    hits = [k for k, row in rows.items() if len(q) > 1 and _contains(_normalize(row["title"]), q)]
    originals = {h for h in hits if rows[h]["kind"] != "finding"}
    return [h for h in hits if h in originals or not originals.issuperset(rows[h]["evidence"])]
