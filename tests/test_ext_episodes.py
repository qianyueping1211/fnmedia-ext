"""custom: /v/api/ext/episodes —— 命令行脚本 fnm-eps 查看播放器选集与正片过滤（只读、不联网）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import store as sm  # noqa: E402


def ep(t, i):
    return {"title": t, "url": f"https://x/{i}.m3u8", "direct": True}


def req(q):
    import urllib.parse
    return Request({"type": "http", "method": "GET", "path": "/v/api/ext/episodes",
                    "query_string": urllib.parse.urlencode({"q": q}).encode(), "headers": [], "app": app.app})


class EpisodesApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_chart_and_cached_titles_with_filtered_extras(self):
        chart_g, cached_g = "a" * 32, "b" * 32
        b_chart = {"guid": chart_g, "title": "以后会有期", "year": "2026", "chart": {"cat": "variety"},
                   "lines": {"x::m": [ep("第1期", 1), ep("第1期加更", 2), ep("第2期", 3), ep("花絮", 4)]}}
        b_cached = {"guid": cached_g, "title": "以后会有期 第二季", "year": "2027", "type_name": "大陆综艺",
                    "lines": {"y::m": [ep("第1期", 5), ep("先导片", 6)]}}
        st = sm.Store()
        st._titles = {chart_g: b_chart, cached_g: b_cached}
        st._rebuild_index()
        item = {"guid": chart_g, "title": "以后会有期", "year": "2026", "cat": "variety"}
        sm.invalidate_variety_cfg()
        with patch.object(app, "store", st), patch.object(sm, "store", st), \
                patch.object(app.chart_cache, "items", side_effect=lambda c: [item] if c == "variety" else []), \
                patch.object(app, "_chart_binding_matches", return_value=True):
            r = await app.ext_episodes(req("以后会有期"))
        items = r["data"]["items"]
        self.assertEqual([i["from"][:3] for i in items], ["热播榜", "已缓存"])
        e = items[0]["episodes"]
        self.assertTrue(e["variety"])
        self.assertEqual([x["title"] for x in e["rows"]], ["第1期", "第2期"])
        self.assertEqual({x["title"] for x in e["dropped"]}, {"第1期加更", "花絮"})
        self.assertEqual([x["title"] for x in items[1]["episodes"]["rows"]], ["第1期"])

    async def test_requires_query(self):
        self.assertEqual((await app.ext_episodes(req("")))["code"], 400)


if __name__ == "__main__":
    unittest.main()


class EpisodesUiTests(unittest.TestCase):
    def test_admin_card_present(self):
        import admin_ui
        self.assertIn('id="epsQ"', admin_ui.ADMIN_HTML)
        self.assertIn("async function runEps(", admin_ui.ADMIN_HTML)
        self.assertIn("/v/api/ext/episodes?q=", admin_ui.ADMIN_HTML)
