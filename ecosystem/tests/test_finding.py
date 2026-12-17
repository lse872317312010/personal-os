"""Offline checks with synthetic summaries and digest-shaped placeholders only."""
import unittest

from ecosystem.core import Error, decode, encode
from integrations.github import finding


class Finding(unittest.TestCase):
    def setUp(self):
        self.data = dict(kind="counterexample", title="初态会影响排序",
                         statement="改变初态后，两个合成样例的排序发生逆转。",
                         conditions="其余参数相同，比较首周期。",
                         limits="仅覆盖两个初态，未做实测。",
                         next="增加中间采样点，定位排序变化的区间。",
                         evidence=["b" * 64, "a" * 64])
        self.asset = finding.capture(self.data)

    def test_kinds_are_owner_only_candidates_and_never_executable(self):
        for kind in ("conclusion", "counterexample", "method", "question"):
            data = dict(self.data, kind=kind)
            expected = dict(data, schema="pos.finding/1", audience="owner-private",
                            verification="candidate", executable=False)
            asset = finding.capture(data)
            self.assertEqual(asset, expected)
            self.assertEqual(finding.inspect_asset(decode(encode(asset))), expected)
        checked = finding.inspect_asset(self.asset)
        self.data["evidence"].clear()
        checked["evidence"].reverse()
        self.assertEqual(self.asset["evidence"], ["b" * 64, "a" * 64])

    def test_normalization_on_input_only(self):
        text = "  Cafe\u0301　  x²  "
        conditions = "0 < x < 0.123456789"
        asset = finding.capture(dict(self.data, title=text, conditions=conditions))
        self.assertEqual(asset["title"], "Café x²")
        self.assertEqual(asset["conditions"], conditions)
        self.assertEqual(finding.inspect_asset(asset), asset)
        with self.assertRaises(Error):
            finding.inspect_asset(dict(asset, title=text))

    def test_exact_fields_and_fixed_metadata(self):
        for validate, doc in ((finding.capture, self.data), (finding.inspect_asset, self.asset)):
            for key in doc:
                with self.assertRaises(Error):
                    validate({k: v for k, v in doc.items() if k != key})
            for bad in (None, [], encode(doc), "summary", dict(doc, extra="more")):
                with self.assertRaises(Error):
                    validate(bad)
        for key, value in dict(schema="pos.finding/2", audience="public",
                               verification="verified", executable=True).items():
            with self.assertRaises(Error):
                finding.capture(dict(self.data, **{key: self.asset[key]}))
            with self.assertRaises(Error):
                finding.inspect_asset(dict(self.asset, **{key: value}))
        with self.assertRaises(Error):
            finding.inspect_asset(dict(self.asset, executable=0))
        for kind in ("fact", "Question", "", [], None):
            self.reject(kind=kind)

    def reject(self, **changes):
        with self.assertRaises(Error):
            finding.capture(dict(self.data, **changes))
        with self.assertRaises(Error):
            finding.inspect_asset(dict(self.asset, **changes))

    def test_distinct_complete_file_digests(self):
        for n in (1, 4):
            evidence = [c * 64 for c in "01af"[:n]]
            asset = finding.capture(dict(self.data, evidence=evidence))
            self.assertEqual(finding.inspect_asset(asset)["evidence"], evidence)
        sha = "a" * 64
        for bad in ([], sha, (sha,), None, [sha, sha], [c * 64 for c in "abcde"],
                    [sha[:-1]], [sha + "0"], [sha + "\n"], ["g" * 64], [sha.upper()],
                    [sha, 1], [True], [None], [[]], [{"sha256": sha}]):
            self.reject(evidence=bad)

    def test_all_fields_are_bounded_single_line_prose(self):
        for key, limit in dict(title=100, statement=480, conditions=240, limits=240, next=240).items():
            text = "文" * limit
            self.assertEqual(finding.capture(dict(self.data, **{key: text}))[key], text)
            for bad in ("", "　 ", "!!!", False, 1, None, ["text"], {}, text + "文",
                        "a\nb", "a\rb", "a\tb", "a\x00b", "a\u2028b", "a\u2029b",
                        "a\u200bb", "a\u202eb", "a\ud800b", "a\ue000b", "a@b"):
                self.reject(**{key: bad})

    def test_obvious_pastes_are_rejected_without_echo(self):
        for text in ("user@example.test", "user＠example.test", "example.test", "https://example.test",
                     "192.0.2.1", "/tmp/note", "目录／材料", "../input", r"C:\folder\item",
                     "123 4567 8901", "密钥", "ＡＰＩ＿ＫＥＹ", "Bearer", "Access Token",
                     "安卓", "Android", "企业", "客户", "私信", "原始日志", "原始媒体", "完整日志",
                     "原始会话", "example。test", "<img src=x>", "AK" + "IA" + "A" * 16,
                     '{"raw":true}', "b3" * 36):
            marked = "synthetic-marker " + text
            self.reject(statement=marked)
            with self.assertRaises(Error) as error:
                finding.capture(dict(self.data, statement=marked))
            self.assertNotIn("synthetic-marker", str(error.exception))
