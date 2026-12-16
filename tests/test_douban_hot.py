"""custom: 豆瓣热度表——海量库热门优先排序。"""
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import catalog as catmod  # noqa: E402
import doubanhot  # noqa: E402


class DoubanHotTests(unittest.TestCase):
    def test_build_scores_rank_and_weight(self):
        t = doubanhot.build([
            ("movie", "热门", 3.0, [{"title": "甲"}, {"title": "乙"}]),
            ("movie", "华语", 1.0, [{"title": "乙"}]),
        ])
        self.assertGreater(t["甲"]["s"], 0)
        self.assertIn("乙", t)
        self.assertGreater(t["甲"]["s"], doubanhot.build([("movie", "热门", 3.0, [{"title": "x"}, {"title": "甲"}])])["甲"]["s"])

    def test_hot_score_uses_douban_and_chart(self):
        with patch.object(doubanhot, "_table", {"甲": {"s": 5.0}}), \
                patch.object(doubanhot, "_loaded", True), \
                patch.object(app, "_hot_titles", return_value={"乙"}):
            self.assertEqual(app._hot_score({"title": "甲"}), 5.0)
            self.assertGreaterEqual(app._hot_score({"title": "乙"}), 1000.0)
            self.assertEqual(app._hot_score({"title": "丙"}), 0)

    def test_promote_orders_by_score(self):
        c = catmod.Catalog.__new__(catmod.Catalog)
        c._lock = threading.RLock()
        sk = c._scope_key(catmod.AGG_SCOPE, "movie")
        c._dense = {sk: [{"t": "a", "v": 0}, {"t": "b", "v": 2}, {"t": "c", "v": 9}, {"t": "d", "v": 0}]}
        c.promote_first("movie", lambda b: b["v"])
        self.assertEqual([b["t"] for b in c._dense[sk]], ["c", "b", "a", "d"])


if __name__ == "__main__":
    unittest.main()


class TvPinnedTests(unittest.TestCase):
    def test_pinned_order(self):
        names = ["港剧", "日本剧", "欧美剧", "泰剧", "韩国剧", "国产剧"]
        got = sorted(names, key=app._tv_pin_rank)
        self.assertEqual(got[:4], ["国产剧", "韩国剧", "欧美剧", "日本剧"])
        self.assertEqual(app._tv_pin_rank("", "west"), 2)
