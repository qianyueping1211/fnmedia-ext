"""custom: 综艺按日期命名的期数跨资源站合并（「20261010第1期上」≡「第20261010期上」）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import store as sm  # noqa: E402
import t4  # noqa: E402


def ep(t, i):
    return {"title": t, "url": f"https://x/{i}.m3u8", "direct": True}


class DatedEpisodeTests(unittest.TestCase):
    def test_two_naming_styles_merge_into_one_episode_list(self):
        a = ["20261010第1期上", "20261011第1期下", "20261017第2期上", "20261018第2期下", "20261031第4期上"]
        b = ["第20261010期上", "第20261011期下", "第20261017期上", "第20261018期下",
             "第20261031期上", "第20261101期下"]
        brief = {"guid": "v" * 32, "title": "现在就出发 第四季", "year": "2026", "chart": {"cat": "variety"},
                 "lines": {"a::m3u8": [ep(t, i) for i, t in enumerate(a)],
                           "b::m3u8": [ep(t, 100 + i) for i, t in enumerate(b)],
                           "b::share": [ep(t, 200 + i) for i, t in enumerate(b)]}}
        st = sm.Store()
        rows = st._regular_rows(brief)
        self.assertEqual(len(rows), 6)  # 5 期对齐 + b 独有的 1101 下
        firsts = [sorted(r)[0] for r in rows]
        self.assertEqual(len(rows[0]), 3)  # 同一期三条线路
        titles = [next(iter(r.values()))["title"] for r in rows]
        self.assertIn("1010", titles[0])
        self.assertIn("1101", titles[-1])  # 按日期排序
        self.assertTrue(all(firsts))

    def test_drama_titles_unchanged(self):
        self.assertEqual(t4.episode_key("第01集_20261010"), "episode:1")
        self.assertEqual(t4.episode_key("第12集"), "episode:12")
        self.assertEqual(t4.episode_key("第3期"), "episode:3")


if __name__ == "__main__":
    unittest.main()


class SameDayTests(unittest.TestCase):
    def test_two_episodes_same_day_align_across_naming_styles(self):
        a = ["20261021第0期", "20261022-01", "20261022-02"]
        b = ["20261022第2期", "20261022第1期"]  # 顺序打乱也按当日序号对齐
        brief = {"guid": "w" * 32, "title": "某综艺", "year": "2026", "chart": {"cat": "variety"},
                 "lines": {"a::m": [ep(t, i) for i, t in enumerate(a)],
                           "b::m": [ep(t, 10 + i) for i, t in enumerate(b)]}}
        rows = sm.Store()._regular_rows(brief)
        got = [{ln: e["title"] for ln, e in r.items()} for r in rows]
        self.assertEqual(got, [
            {"a::m": "20261021第0期"},
            {"a::m": "20261022-01", "b::m": "20261022第1期"},
            {"a::m": "20261022-02", "b::m": "20261022第2期"},
        ])

    def test_single_episode_day_unchanged(self):
        rows = list(t4.playlist_entries([ep("20261010第1期上", 1), ep("20261011第1期下", 2)], "x"))
        self.assertEqual([k for k, _ in rows], ["date:20261010:1", "date:20261011:3"])


class PartlessMergeTests(unittest.TestCase):
    def test_partless_day_merges_into_only_named_part(self):
        a = ["20260829上", "20260830下", "20260627总宣"]
        b = ["第20260829期", "第20260830期", "第20260827期"]
        brief = {"guid": "z" * 32, "title": "地球超新鲜 第二季", "year": "2026", "chart": {"cat": "variety"},
                 "lines": {"a::m": [ep(t, i) for i, t in enumerate(a)],
                           "b::m": [ep(t, 10 + i) for i, t in enumerate(b)]}}
        rows = sm.Store()._regular_rows(brief)
        got = [sorted(e["title"] for e in r.values()) for r in rows]
        self.assertIn(["20260829上", "第20260829期"], got)
        self.assertIn(["20260830下", "第20260830期"], got)
        self.assertIn(["第20260827期"], got)  # 那天没有带上下的正片，保留
        self.assertEqual(len(rows), 4)

    def test_day_with_both_parts_not_guessed(self):
        brief = {"guid": "y" * 32, "title": "x", "chart": {"cat": "variety"},
                 "lines": {"a::m": [ep("20261010第1期上", 1), ep("20261010第1期下", 2)],
                           "b::m": [ep("第20261010期", 3)]}}
        self.assertEqual(len(sm.Store()._regular_rows(brief)), 3)
