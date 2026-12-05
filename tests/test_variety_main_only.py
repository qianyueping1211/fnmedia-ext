"""custom: 综艺只显示正片（仅综艺；整部无正片时保留；可关闭）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import store as storemod  # noqa: E402
from store import store  # noqa: E402


def ep(t, i):
    return {"title": t, "url": f"https://x/{i}.m3u8", "direct": True}


def brief(cat="variety", type_name="", title="以后会有期"):
    return {"guid": "v" * 32, "title": title, "type_name": type_name, "chart": {"cat": cat},
            "lines": {"a::m": [ep("第1期", 1), ep("第1期加更", 2), ep("先导片", 3), ep("第2期", 4),
                               ep("第2期会员版", 5), ep("超前点映 第3期", 6), ep("第3期", 7)],
                      "b::m": [ep("花絮1", 8), ep("花絮2", 9)]}}


class VarietyMainOnlyTests(unittest.TestCase):
    def setUp(self):
        storemod.invalidate_variety_cfg()

    def tearDown(self):
        storemod.invalidate_variety_cfg()

    def test_variety_keeps_only_main_episodes(self):
        b = brief()
        self.assertEqual([e["title"] for e in store._direct_eps(b, "a::m")], ["第1期", "第2期", "第3期"])
        self.assertEqual(store._direct_eps(b, "b::m"), [])  # 只有花絮的线路被丢弃
        self.assertEqual(len(store._regular_rows(b)), 3)

    def test_variety_by_type_name(self):
        self.assertEqual(len(store._regular_rows(brief(cat="", type_name="大陆综艺"))), 3)

    def test_non_variety_untouched(self):
        self.assertEqual(len(store._direct_eps(brief(cat="tv"), "a::m")), 7)

    def test_all_extras_kept_when_no_main(self):
        b = brief()
        b["lines"] = {"b::m": [ep("花絮1", 1), ep("花絮2", 2)]}
        self.assertEqual(len(store._direct_eps(b, "b::m")), 2)

    def test_keyword_in_show_name_is_ignored(self):
        b = brief(title="乘风纯享版")
        b["lines"] = {"a::m": [ep("纯享版第1期", 1), ep("纯享版第2期", 2), ep("花絮", 3)]}
        self.assertEqual([e["title"] for e in store._direct_eps(b, "a::m")], ["纯享版第1期", "纯享版第2期"])

    def test_switch_off(self):
        with patch.object(storemod, "_variety_cfg", return_value=(False, ("花絮",))):
            self.assertEqual(len(store._direct_eps(brief(), "a::m")), 7)


if __name__ == "__main__":
    unittest.main()
