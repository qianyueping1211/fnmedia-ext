"""custom: 豆瓣榜单“电影”合并多源后有多个版本条目，仍按电影处理（《一切如你所见》）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import inject as inj  # noqa: E402

VERSIONS = {"bfzy::bfzym3u8": [{"title": "HD中字", "url": "a"}, {"title": "TC抢先", "url": "b"}],
            "ffzy::ffm3u8": [{"title": "正片", "url": "c"}]}


class ChartMovieKindTests(unittest.TestCase):
    def test_merged_versions_without_chart_look_like_tv(self):
        # 分类名不在电影名单里、条目数 >1：原有启发式判为剧集（说明为何需要榜单兜底）
        b = {"title": "一切如你所见", "type_name": "悬疑", "lines": VERSIONS}
        self.assertTrue(inj.is_tv(b))

    def test_movie_chart_binding_stays_movie(self):
        b = {"title": "一切如你所见", "type_name": "悬疑", "lines": VERSIONS,
             "chart": {"cat": "movie", "title": "一切如你所见"}}
        self.assertFalse(inj.is_tv(b))
        self.assertEqual(inj.fnos_type(b), "Movie")

    def test_tv_chart_binding_keeps_heuristic(self):
        b = {"title": "某剧", "type_name": "国产剧", "lines": VERSIONS, "chart": {"cat": "tv"}}
        self.assertTrue(inj.is_tv(b))


if __name__ == "__main__":
    unittest.main()
