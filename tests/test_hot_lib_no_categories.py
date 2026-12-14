"""custom: 热门库视频分类——默认直接陈列榜单；开关打开时按榜单条目自身（地区/类型）分类，
与海量片库无关。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import charts  # noqa: E402
import client as clientmod  # noqa: E402

TV = [
    {"guid": "a" * 32, "title": "国产甲", "year": "2026", "cat": "tv", "cover": "https://i/1.jpg",
     "subtitle": "2026 / 中国大陆 / 剧情 爱情 / 导演 / 主演", "tags": ["国产剧"]},
    {"guid": "b" * 32, "title": "美剧乙", "year": "2026", "cat": "tv", "cover": "https://i/2.jpg",
     "subtitle": "2026 / 美国 / 剧情 悬疑", "tags": []},
    {"guid": "c" * 32, "title": "韩剧丙", "year": "2026", "cat": "tv", "cover": "https://i/3.jpg",
     "subtitle": "", "tags": ["韩剧"]},
]
LIB = app.CHART_LIB_GUIDS["tv"]


def req(path="/v/api/v1/item/list"):
    return Request({"type": "http", "method": "POST", "path": path,
                    "query_string": b"", "headers": [], "app": app.app, "state": {}})


class HotCategoryTests(unittest.IsolatedAsyncioTestCase):
    async def list_(self, cfg_extra, aguid=LIB, parent="", catalog_on=False):
        cfg = dict(app.config.get(), **cfg_extra)
        with patch.object(app.config, "get", return_value=cfg), \
                patch.object(app, "charts_enabled", return_value=True), \
                patch.object(app, "catalog_enabled", return_value=catalog_on), \
                patch.object(app, "_viewer_can_open_lib", return_value=True), \
                patch.object(app.chart_cache, "stale", return_value=False), \
                patch.object(app.chart_cache, "items", side_effect=lambda cat: list(TV) if cat == "tv" else []), \
                patch.object(app, "chart_card", side_effect=lambda it: {"guid": it["guid"], "type": "TV", "title": it["title"]}):
            r = await app._item_list_impl(req(), {"parent_guid": parent} if parent else {},
                                          aguid, clientmod.Client(kind="web"), parent)
        return json.loads(r.body)["data"]

    async def test_default_lists_chart_posters(self):
        d = await self.list_({})
        self.assertEqual([r["title"] for r in d["list"]], ["国产甲", "美剧乙", "韩剧丙"])

    async def test_switch_shows_chart_based_categories_without_catalog(self):
        d = await self.list_({"hot_fine_categories": True}, catalog_on=False)
        self.assertEqual([r["title"] for r in d["list"]], ["全部", "国产剧", "韩剧", "欧美剧"])
        self.assertTrue(all(r["type"] == "Directory" for r in d["list"]))
        guid = d["list"][3]["guid"]
        self.assertEqual(app.hot_cat_of(guid), ("tv", "west"))
        # 点进分类（parent_guid=分类）与（ancestor=分类）两种客户端形态都能列出内容
        inside = await self.list_({"hot_fine_categories": True}, aguid=LIB, parent=guid)
        self.assertEqual([r["title"] for r in inside["list"]], ["美剧乙"])
        inside2 = await self.list_({"hot_fine_categories": True}, aguid=guid)
        self.assertEqual([r["title"] for r in inside2["list"]], ["美剧乙"])
        alls = await self.list_({"hot_fine_categories": True}, parent=app.hot_cat_guid("tv", "all"))
        self.assertEqual(alls["total"], 3)

    async def test_per_library_switch(self):
        on_tv = await self.list_({"hot_fine_categories": {"tv": True, "movie": False}})
        self.assertEqual(on_tv["list"][0]["title"], "全部")
        off_tv = await self.list_({"hot_fine_categories": {"tv": False, "movie": True}})
        self.assertEqual(off_tv["list"][0]["title"], "国产甲")
        legacy = await self.list_({"hot_fine_categories": True})
        self.assertEqual(legacy["list"][0]["title"], "全部")

    async def test_all_entry_switch(self):
        d = await self.list_({"hot_fine_categories": {"tv": True}, "hot_fine_show_all": {"tv": False}})
        self.assertEqual([r["title"] for r in d["list"]], ["国产剧", "韩剧", "欧美剧"])
        d2 = await self.list_({"hot_fine_categories": {"tv": True}, "hot_fine_show_all": {"movie": False}})
        self.assertEqual(d2["list"][0]["title"], "全部")

    async def test_category_detail_node_is_directory(self):
        g = app.hot_cat_guid("tv", "kr")
        with patch.object(app.chart_cache, "items", side_effect=lambda cat: list(TV)):
            r = await app.item_detail(g, Request({"type": "http", "method": "GET", "path": f"/v/api/v1/item/{g}",
                                                  "query_string": b"", "headers": [], "app": app.app}))
        data = json.loads(r.body)["data"]
        self.assertEqual((data["type"], data["title"], data["number_of_episodes"]), ("Directory", "韩剧", 1))

    def test_facets_parse_douban_subtitle(self):
        r, g, t = charts.chart_facets(TV[1])
        self.assertEqual((r, g), ({"美国"}, {"剧情", "悬疑"}))


class HotLibSwitchUiTests(unittest.IsolatedAsyncioTestCase):
    def test_admin_page_has_switch(self):
        import admin_ui
        html = admin_ui.ADMIN_HTML
        for c in ("movie", "tv", "anime", "variety"):
            self.assertIn(f'id="hotFineCat-{c}"', html)
            self.assertIn(f'id="hotFineAll-{c}"', html)
        self.assertIn("hot_fine_categories:", html)
        self.assertIn("与海量片库无关", html)
        self.assertIn('id="hotFineBox"', html)
        self.assertIn("function syncHotFineBox(", html)

    async def test_config_api_accepts_switch_as_bool(self):
        body = json.dumps({"hot_fine_categories": {"tv": 1, "movie": 0, "bogus": 1}}).encode()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}
        rq = Request({"type": "http", "method": "POST", "path": "/v/api/ext/config",
                      "query_string": b"", "headers": [], "app": app.app}, receive)
        saved = {}
        with patch.object(app.config, "save", side_effect=lambda p: saved.update(p)):
            await app.ext_set_config(rq)
        self.assertEqual(saved.get("hot_fine_categories"),
                         {"movie": False, "tv": True, "anime": False, "variety": False})


if __name__ == "__main__":
    unittest.main()


class CmsFacetTests(unittest.TestCase):
    def test_bound_cms_type_fills_missing_douban_subtitle(self):
        item = {"guid": "d" * 32, "title": "动作丁", "subtitle": "", "tags": ["热门"]}
        cats = charts.hot_categories("movie", [item], lambda it: charts.cms_facets("动作片", "美国"))
        self.assertEqual([c["title"] for c in cats], ["动作片", "欧美电影"])
        self.assertEqual(charts.cms_facets("国产剧", "大陆"), ({"中国大陆"}, set()))


class CustomConfigKeysTests(unittest.TestCase):
    def test_custom_keys_are_registered_so_save_keeps_them(self):
        # config.save 只写入已登记的键；漏登记会“保存成功却没存进去”（custom.39 的 bug）
        import config as cfgmod
        for k in ("hot_fine_categories", "hot_fine_show_all", "admin_lan_bypass",
                  "variety_main_only", "variety_extra_keywords"):
            self.assertIn(k, cfgmod.DEFAULTS, k)
