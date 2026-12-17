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
_SPECIFIC = re.compile(r"[这那](?:[一二两三四五六七八九十百\d]+)?张(?:研究|结论|反例|方法|问题)?卡|《[^》]+》")
_OMIT = re.compile(r"^(?:先)?(?:别看|不看|不用看|不要看|不要查|不查|不考虑|排除|略过)|(?:先)?(?:放一边|不看|不查|不考虑)$")


def _normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _contains(text, word):
    # Chinese words need no spaces; ASCII names such as SMA must not match "smart".
    if word.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None
    return word in text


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


def validate(query):
    require(type(query) is str and 1 <= len(query.strip()) <= 512, "invalid research question")


def select(rows, query):
    """Match topics locally. Explicitly omitted sources also exclude their dependent cards."""
    validate(query)
    q = _normalize(query)
    if q in rows:
        return [q], set()
    # Recognize simple separate clauses. The host still chooses a permitted
    # search topic. Natural language matching is not a permission check.
    positive, excluded = [], set()
    for clause in re.split("[,。;!?]", q):
        clause = clause.strip()
        if _OMIT.search(clause):
            excluded.update(_matches(rows, _OMIT.sub("", clause).strip()))
        elif clause:
            positive.append(clause)
    excluded.update(key for key, row in rows.items() if excluded.intersection(row["evidence"]))
    return [h for h in _matches(rows, ",".join(positive)) if h not in excluded], excluded


def _matches(rows, q):
    if not q:
        return []
    if q in rows:
        return [q]
    topics = _topics(q)
    profiles = {p for p, words in _PROFILES.items() if any(_contains(q, w) for w in words)}
    # "判断标准" is a criterion, not the standard fee profile. A bare label
    # counts alongside a named profile only when explicitly joined to it.
    if profiles and _PAIRED.search(q):
        profiles.add("standard")
    cards = (any(word in q for word in _CARD_WORDS) or q in ("finding", "研究", "摘要", "发现")
             or q.removeprefix("研究") in _NOTES
             or (not topics and not profiles and re.search("(?:找|查|整理|列出).{0,6}反例", q)))
    hits = []
    for key, row in rows.items():
        kind = row["kind"]
        if kind == "quantos.costs" and profiles:
            if row["variant"] in profiles:
                hits.append(key)
        else:
            title = _normalize(row["title"])
            if (kind in topics or q == title or (len(title) >= 2 and _contains(q, title))
                    or (len(q) > 1 and not (topics or profiles or cards) and _contains(title, q))):
                hits.append(key)
    # Preserve ambiguity between originals. Their linked notes are read separately.
    originals = {h for h in hits if rows[h]["kind"] != "finding"}
    if cards:
        # Card titles already matched above narrow a card request, including
        # when it is an exclusion. Words in a title need not be its type.
        named = set(hits) - originals
        if not named and _SPECIFIC.search(q):
            # An absent named item must not select or exclude the whole category.
            return []
        hints = q
        for h in sorted(named):
            hints = hints.replace(_normalize(rows[h]["title"]), " ")
        kinds = {v for word, v in _NOTES.items() if word in hints}
        return [key for key, row in rows.items() if row["kind"] == "finding"
                and (not named or key in named)
                and (not kinds or row["variant"] in kinds)
                and (not (topics or profiles) or originals.intersection(row["evidence"]))]
    return [h for h in hits if h in originals or not originals.issuperset(rows[h]["evidence"])]
