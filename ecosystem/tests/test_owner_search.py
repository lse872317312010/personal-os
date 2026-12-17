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
    def test_full_question_ignores_generic_research_words_without_losing_versions(self):
        for q in ("以前研究的电流末值怎么样了？", "怎么核对首周期和稳态均值？", "脉宽 反例",
                  "ＰＷＭ研究方法", "is the duty cycle constant?", "OEAL 结论", "波形"):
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

    def test_no_substitution_when_an_explicit_title_is_missing(self):
        small = {k: ROWS[k] for k in ("p2", "d")}
        for title in ("第一组可能的误差这张卡片", "第一组可能的误差这两张卡片", "《缺失的标题》的研究卡",
                      "之前丢失的那张结论卡"):
            with self.subTest(title=title):
                self.assertEqual(match(small, "找" + title), [])
                self.assertEqual(match(small, "研究卡片，不看" + title), ["d"])
        self.assertEqual(match(small, "哪些研究卡片"), ["d"])

    def test_unrelated_work_does_not_expand_to_all_notes(self):
        for q in ("之前拍摄的镜头有什么研究结论？", "研究一下周末安排", "会议结论", "清理空仓库",
                  "CI pipeline", "smart home", "获客成本", "音频波形降噪", "不查回测", "结"):
            with self.subTest(q=q):
                self.assertEqual(match(ROWS, q), [])
        for q in (None, "  ", 1, "a"*513):
            with self.assertRaises(Error):
                match(ROWS, q)
