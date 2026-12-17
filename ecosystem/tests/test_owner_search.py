"""Public, in-memory questions. No catalog, account or model required."""
import unittest

from ecosystem.core import Error
from integrations.github.owner_search import select


def match(rows, query):
    return select(rows, query)[0]


def record(kind, title, variant, *evidence):
    return {"kind": kind, "title": title, "variant": variant, "evidence": list(evidence)}


ROWS = {
    "p1": record("pwm.pulse", "单周期电流仿真", "simulation"),
    "p2": record("pwm.pulse", "单周期电流仿真", "simulation"),
    "s": record("quantos.costs", "标准成本", "standard"),
    "f": record("quantos.costs", "费用上限", "fee-limit"),
    "order": record("pipeline.demo", "接单审核示例", "demo"),
    "bench": record("pipeline.pulse", "仿真与台架验收差异", "comparison"),
    "a": record("finding", "第一组可能的误差", "counterexample", "p1"),
    "b": record("finding", "成本归因", "method", "s", "f"),
    "c": record("finding", "评估交期", "method", "order"),
    "d": record("finding", "过渡过程", "conclusion", "p2"),
}


class Match(unittest.TestCase):
    def test_a_bare_digest_cannot_fall_back_to_a_similar_title(self):
        sha = "a" * 64
        only = {"p1": ROWS["p1"], "a": record("finding", sha, "method", "p1")}
        self.assertEqual(select(only, sha), ([], set()))
        self.assertEqual(select({**only, sha: ROWS["p2"]}, sha.upper()), ([sha], set()))
        with self.assertRaisesRegex(Error, "--ref or --id"):
            select(only, "核对 PWM，文件 SHA-256 为 " + sha)

    def test_full_question_ignores_generic_research_words_without_losing_versions(self):
        for q in ("以前研究的电流末值怎么样了？", "怎么核对首周期和稳态均值？", "脉宽 反例",
                  "ＰＷＭ研究方法", "is the duty cycle constant?", "OEAL 结论", "波形",
                  "之前 PWM 的实验版本是什么？", "电流实验版本是哪个？"):
            with self.subTest(q=q):
                self.assertCountEqual(match(ROWS, q), ["p1", "p2"])
        self.assertCountEqual(match(ROWS, "只核对回测研究的手续费和滑点"), ["s", "f"])
        self.assertCountEqual(match(ROWS, "跟买入持有比较，佣金怎么算？"), ["s", "f"])

    def test_explicit_profiles_and_cross_project_queries(self):
        self.assertCountEqual(match(ROWS, "标准费率与费用上限"), ["s", "f"])
        self.assertCountEqual(match(ROWS, "标准成本、台架验收"), ["s", "bench"])
        self.assertCountEqual(match(ROWS, "pipeline"), ["order", "bench"])
        self.assertCountEqual(match(ROWS, "接单示例，先别看实物验收"), ["order"])
        self.assertCountEqual(match(ROWS, "不看报价，检查主机 host_plan"), ["bench"])
        self.assertCountEqual(match(ROWS, "回测本金不足"), [])
        self.assertCountEqual(match(ROWS, "fee-limit 与占空比"), ["p1", "p2", "f"])
        self.assertCountEqual(match(ROWS, "报价和验收缺口"), ["order", "bench"])

    def test_cards_only_by_type_title_or_relevant_source(self):
        self.assertCountEqual(match(ROWS, "研究结论？"), ["d"])
        self.assertCountEqual(match(ROWS, "方法卡和反例卡"), ["a", "b", "c"])
        self.assertCountEqual(match(ROWS, "第一组可能的误差"), ["a"])
        self.assertCountEqual(match(ROWS, "找回测的方法卡"), ["b"])
        self.assertCountEqual(match(ROWS, "回测和报价研究的卡片"), ["b", "c"])
        self.assertCountEqual(match(ROWS, "回测现金不足的结论卡"), [])
        self.assertCountEqual(match(ROWS, "找出之前的研究摘要"), ["a", "b", "c", "d"])

    def test_omitted_sources_cannot_return_through_a_broader_topic_or_card(self):
        self.assertEqual(match(ROWS, "不看费用上限，只看回测"), ["s"])
        self.assertEqual(match(ROWS, "不看费用上限，只看回测的方法卡"), [])
        self.assertEqual(match(ROWS, "接单，台架先放一边"), ["order"])
        self.assertEqual(match(ROWS, "查PWM，排除电流"), [])
        self.assertEqual(match(ROWS, "只看标准回测"), ["s"])
        self.assertCountEqual(match(ROWS, "标准和费用上限的回测怎么比"), ["s", "f"])
        self.assertCountEqual(match(ROWS, "费用上限与标准怎么比"), ["s", "f"])
        self.assertCountEqual(match(ROWS, "回测的评估标准"), ["s", "f"])
        with_cash = {**ROWS, "i": record("quantos.costs", "资金不足", "insufficient-cash")}
        for q in ("资金不足的判断标准", "资金不足的判断标准和原因", "资金不足的判断标准，怎么核对？"):
            self.assertEqual(match(ROWS, q), [])
            self.assertEqual(match(with_cash, q), ["i"])
        self.assertCountEqual(match(with_cash, "比较资金不足和标准"), ["i", "s"])
        self.assertEqual(match(ROWS, "PWM问题卡"), [])
        self.assertEqual(match(ROWS, "研究问题卡"), [])
        self.assertEqual(match({"f": ROWS["f"]}, "不看费用上限，看回测"), [])

    def test_card_titles_narrow_both_positive_and_negative_requests(self):
        self.assertEqual(match(ROWS, "找第一组可能的误差这张卡片"), ["a"])
        self.assertCountEqual(match(ROWS, "研究卡片，不看第一组可能的误差这张卡片"), ["b", "c", "d"])
        self.assertCountEqual(match(ROWS, "找第一组可能的误差和成本归因这两张卡片"), ["a", "b"])
        self.assertEqual(match(ROWS, "找回测中第一组可能的误差这张卡片"), [])
        self.assertEqual(match(ROWS, "找成本归因这张反例卡"), [])
        extra = {**ROWS, "x": record("finding", "新方法适用吗", "question", "p2")}
        self.assertEqual(match(extra, "给我新方法适用吗这张卡片"), ["x"])
        extra["y"] = record("finding", "新方法适用吗", "question", "p1")
        self.assertCountEqual(match(extra, "找新方法适用吗这张卡片"), ["x", "y"])

    def test_parallel_omissions_are_independent_but_a_qualified_title_is_one_item(self):
        for omitted in ("费用上限和《第一组可能的误差》", "《第一组可能的误差》与费用上限",
                        "费用上限、第一组可能的误差这张卡片", "费用上限和第一组可能的误差"):
            with self.subTest(omitted=omitted):
                self.assertEqual(select(ROWS, "查回测，排除" + omitted), (["s"], {"f", "b", "a"}))
        self.assertEqual(select(ROWS, "查回测，排除费用上限和《不存在的电流与回测》"), (["s"], {"f", "b"}))
        self.assertEqual(select(ROWS, "查回测，排除回测中的《第一组可能的误差》"), (["s", "f"], set()))
        self.assertEqual(select(ROWS, "查回测，排除标准和费用上限及《过渡过程》"), ([], {"s", "f", "b", "d"}))
        rows = {**ROWS, "x": record("finding", "电流和报价、回测与台架", "method", "order")}
        self.assertEqual(select(rows, "查回测，排除费用上限和《电流和报价、回测与台架》"),
                         (["s"], {"f", "b", "x"}))
        self.assertEqual(select(rows, "查回测，排除电流和报价、回测与台架这张卡片"), (["s", "f"], {"x"}))
        self.assertEqual(select(rows, "查 PWM，排除仿真与台架验收差异和《评估交期》"),
                         (["p1", "p2"], {"bench", "c"}))
        self.assertEqual(select(rows, "查回测，排除费用上限和方法卡"), (["s"], {"f", "b", "c", "x"}))

    def test_an_unquoted_source_omission_cannot_be_shadowed_by_an_unrelated_card(self):
        rows = {**ROWS, "x": record("finding", "费用上限回测", "method", "order")}
        q = "不看费用上限回测，查标准成本与费用上限"
        self.assertEqual(select(rows, q), (["s"], {"f", "b"}))
        self.assertEqual(select(rows, q), select(ROWS, q))
        for label in ("《费用上限回测》", "费用上限回测这张卡片"):
            self.assertEqual(select(rows, "不看" + label + "，查回测"), (["s", "f"], {"x"}))

    def test_canonical_original_title_keeps_all_versions_despite_a_same_name_card(self):
        title = "PWM 单周期电流仿真"
        rows = {**ROWS, "p1": dict(ROWS["p1"], title=title), "p2": dict(ROWS["p2"], title=title),
                "x": record("finding", "ＰＷＭ  单周期电流仿真", "method", "p1")}
        for q in (title, "查" + title, f"找《{title}》"):
            self.assertEqual(select(rows, q), (["p1", "p2"], set()))
        for q in (title, f"《{title}》"):
            self.assertEqual(select(rows, f"不看{q}，查 PWM"), ([], {"p1", "p2", "a", "d", "x"}))
            self.assertEqual(select(rows, f"找{q}这张卡片"), (["x"], set()))
            self.assertEqual(select(rows, f"不看{q}这张卡片，查 PWM"), (["p1", "p2"], {"x"}))

    def test_no_substitution_when_an_explicit_title_is_missing(self):
        small = {k: ROWS[k] for k in ("p2", "d")}
        for title in ("第一组可能的误差这张卡片", "第一组可能的误差这两张卡片", "《缺失的标题》的研究卡",
                      "之前丢失的那张结论卡"):
            with self.subTest(title=title):
                self.assertEqual(match(small, "找" + title), [])
                self.assertEqual(match(small, "研究卡片，不看" + title), ["d"])
        self.assertEqual(match(small, "哪些研究卡片"), ["d"])

    def test_numbered_titles_do_not_match_prefixes_suffixes_or_nearby_numbers(self):
        rows = dict(ROWS)
        for i in range(1, 10001):
            rows[f"m{i}"] = record("finding", f"方法 #{i}", "method", "p1")
        rows["also"] = record("finding", "方法 #10000 复核", "method", "p2")
        for q, expected in (("方法 #1", ["m1"]), ("方法 #10000", ["m10000"]),
                            ("找方法 ＃１００００这张卡片", ["m10000"]),
                            ("找《方法 #10000》", ["m10000"]), ("方法 #10001", [])):
            with self.subTest(q=q):
                self.assertEqual(match(rows, q), expected)
        hits, excluded = select(rows, "方法卡，不看方法 #10000这张卡片")
        self.assertEqual(excluded, {"m10000"})
        self.assertEqual(set(hits), set(rows).difference(ROWS, excluded) | {"b", "c"})

    def test_partial_keyword_keeps_complete_numbers_and_all_versions(self):
        rows = {**ROWS, "x": record("finding", "比较样本 1000 的结果", "method", "p1"),
                "y": record("finding", "比较样本 1000 的结果", "method", "p2")}
        self.assertEqual(match(rows, "样本 100"), [])
        self.assertCountEqual(match(rows, "样本 1000"), ["x", "y"])
        self.assertCountEqual(match(rows, "找一下比较样本 1000 的结果这张卡片"), ["x", "y"])

    def test_long_title_is_not_an_implicit_project_or_card_type_filter(self):
        rows = dict(ROWS)
        for i in range(1, 3001):
            rows[f"n{i}"] = record("finding", f"第{i}组电流实验", "conclusion", "p1")
        for title in ("第1234组", "电流实验", "实验", "回测", "方法", "研究", "电流"):
            rows[title + "-short"] = record("finding", title, "method", "p2")
        for q in ("第1234组电流实验", "找第1234组电流实验这张卡片", "找《第1234组电流实验》"):
            self.assertEqual(match(rows, q), ["n1234"])
        self.assertEqual(match(rows, "找第4000组电流实验这张卡片"), [])
        self.assertEqual(match(rows, "找《第4000组电流实验》"), [])
        self.assertEqual(match(rows, "找回测的方法卡"), ["b"])
        self.assertCountEqual(match(rows, "电流"), ["p1", "p2"])
        self.assertEqual(match(rows, "找《电流》"), ["电流-short"])
        self.assertEqual(match(rows, "找电流这张卡片"), ["电流-short"])
        self.assertEqual(select(rows, "电流，不看《第1234组电流实验》"), (["p1", "p2"], {"n1234"}))

    def test_quoted_title_keeps_its_punctuation_and_only_external_filters_apply(self):
        title = "电流方法，还是回测反例？"
        rows = {**ROWS, "x": record("finding", title, "question", "order"),
                "y": record("finding", title, "question", "p1")}
        self.assertCountEqual(match(rows, f"找《{title}》"), ["x", "y"])
        self.assertEqual(match(rows, f"找报价里的《{title}》这张问题卡"), ["x"])
        self.assertEqual(match(rows, f"找《{title}》这张方法卡"), [])
        self.assertEqual(match(rows, f"不看报价，找《{title}》"), ["y"])
        self.assertEqual(match(rows, "找《单周期电流仿真》"), ["p1", "p2"])
        self.assertEqual(select(rows, "研究卡片，不看《单周期电流仿真》"),
                         (["b", "c", "x"], {"p1", "p2", "a", "d", "y"}))
        self.assertCountEqual(match(rows, "找《成本归因》和《过渡过程》"), ["b", "d"])
        self.assertEqual(select(rows, "回测，排除《不存在的费用上限》"), (["s", "f"], set()))

    def test_unrelated_work_does_not_expand_to_all_notes(self):
        for q in ("之前拍摄的镜头有什么研究结论？", "研究一下周末安排", "会议结论", "清理空仓库",
                  "CI pipeline", "smart home", "获客成本", "音频波形降噪", "不查回测", "结"):
            with self.subTest(q=q):
                self.assertEqual(match(ROWS, q), [])
        for q in (None, "  ", 1, "a"*513):
            with self.assertRaises(Error):
                match(ROWS, q)
