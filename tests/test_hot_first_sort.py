"""custom: 海量库分库分类开关 + 「全部资源」入口；分类与片子按热门资源优先排序。"""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import catalog as catmod  # noqa: E402
import client as clientmod  # noqa: E402

LIB = app.CATALOG_LIB_GUIDS["movie"]


def req():
    return Request({"type": "http", "method": "POST", "path": "/v/api/v1/item/list",
                    "query_string": b"", "headers": [], "app": app.app, "state": {}})


class PromoteTests(unittest.TestCase):
    def test_promote_first_is_stable_and_counts(self):
        c = catmod.Catalog.__new__(catmod.Catalog)
        import threading
        c._lock = threading.RLock()
        sk = c._scope_key(catmod.AGG_SCOPE, "tv")
        c._dense = {sk: [{"title": t} for t in ("A", "热1", "B", "热2", "C")]}
        hot = lambda b: b["title"].startswith("热")
        self.assertEqual(c.hot_count("tv", hot), 2)
        self.assertEqual(c.promote_first("tv", hot), 2)
        self.assertEqual([b["title"] for b in c._dense[sk]], ["热1", "热2", "A", "B", "C"])


class CatalogRootTests(unittest.IsolatedAsyncioTestCase):
    async def root(self, cfg):
        cards = [{"guid": app.fine_lib_guid(k), "type": "Directory", "title": t, "poster": ""}
                 for k, t in (("动作片", "动作片"), ("喜剧片", "喜剧片"))]
        hotn = {"动作片": 1, "喜剧片": 5}
        briefs = [{"guid": "x" * 32, "title": "资源甲"}]

        async def window(cat, off, n):
            return briefs
        c = dict(app.config.get(), **cfg)
        with patch.object(app.config, "get", return_value=c), \
                patch.object(app, "catalog_enabled", return_value=True), \
                patch.object(app, "_viewer_can_open_lib", return_value=True), \
                patch.object(app.catalog, "available", return_value=True), \
                patch.object(app.catalog, "routes_stale", return_value=False), \
                patch.object(app.catalog, "total", return_value=1), \
                patch.object(app.catalog, "get_window", side_effect=window), \
                patch.object(app.catalog, "promote_first", return_value=0), \
                patch.object(app.catalog, "hot_count", side_effect=lambda k, f: hotn.get(k, 0)), \
                patch.object(app.catalog, "cached_page_posters", return_value=[]), \
                patch.object(app, "_fine_category_cards", return_value=cards), \
                patch.object(app, "_catalog_card", side_effect=lambda b, cat: {"guid": b["guid"], "type": "TV", "title": b["title"]}), \
                patch.object(app, "warm_catalog_briefs"):
            r = await app._item_list_impl(req(), {}, LIB, clientmod.Client(kind="web"), "")
        return [x["title"] for x in json.loads(r.body)["data"]["list"]]

    async def test_default_categories_by_hotness_without_all_card(self):
        self.assertEqual(await self.root({}), ["喜剧片", "动作片"])
        self.assertEqual(await self.root({"catalog_fine_show_all": {"movie": True}}), ["全部资源", "喜剧片", "动作片"])

    async def test_switches(self):
        self.assertEqual(await self.root({"catalog_fine_categories": {"movie": False}}), ["资源甲"])
        self.assertEqual(await self.root({"hot_first_sort": False}), ["动作片", "喜剧片"])


class ProgressiveTotalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        app._CATALOG_TOTAL_SEEN.clear()

    async def page(self, offset, n_back, cfg=None, loaded=0):
        async def window(cat, off, n):
            return [{"guid": f"{off + i:032d}", "title": f"片{off + i}"} for i in range(n_back)]
        c = dict(app.config.get(), **(cfg or {}))
        body = {"offset": offset, "page_size": 22}
        with patch.object(app.config, "get", return_value=c), \
                patch.object(app, "catalog_enabled", return_value=True), \
                patch.object(app, "_viewer_can_open_lib", return_value=True), \
                patch.object(app.catalog, "available", return_value=True), \
                patch.object(app.catalog, "routes_stale", return_value=False), \
                patch.object(app.catalog, "total", return_value=5000), \
                patch.object(app.catalog, "get_window", side_effect=window), \
                patch.object(app.catalog, "promote_first", return_value=0), \
                patch.object(app.catalog, "loaded_count", return_value=loaded), \
                patch.object(app, "_catalog_card", side_effect=lambda b, cat: {"guid": b["guid"], "type": "TV", "title": b["title"]}), \
                patch.object(app, "warm_catalog_briefs"):
            r = await app._item_list_impl(req(), body, app.fine_lib_guid("纪录片"), clientmod.Client(kind="web"), "")
        return json.loads(r.body)["data"]["total"]

    async def test_total_grows_one_item_ahead(self):
        self.assertEqual(await self.page(0, 22), 23)
        self.assertEqual(await self.page(44, 22), 67)
        self.assertEqual(await self.page(88, 10), 99)
        self.assertEqual(await self.page(98, 0), 98)

    async def test_late_first_page_does_not_shrink_total(self):
        app._CATALOG_TOTAL_SEEN.clear()
        # 第 2 页先到报 45，第 1 页晚到不能再报 23
        self.assertEqual(await self.page(22, 22), 45)
        self.assertEqual(await self.page(0, 22), 45)

    async def test_never_leads_by_prefetched_amount(self):
        # 后台已预取很多也只报本次请求位置 + 1，避免前端连锁翻页
        app._CATALOG_TOTAL_SEEN.clear()
        self.assertEqual(await self.page(0, 22, loaded=1000), 23)

    async def test_switch_off_reports_estimate(self):
        self.assertEqual(await self.page(0, 22, {"catalog_progressive_total": False}), 5000)


class HotCategoryOrderTests(unittest.TestCase):
    def test_hot_categories_sorted_by_rank_weight(self):
        items = [{"guid": str(i), "title": t, "subtitle": s, "tags": [], "cover": ""}
                 for i, (t, s) in enumerate([("泰1", "2026 / 泰国 / 剧情"), ("港1", "2026 / 中国香港 / 剧情"),
                                             ("港2", "2026 / 中国香港 / 剧情")])]
        cfg = dict(app.config.get(), hot_fine_show_all=False)
        with patch.object(app.config, "get", return_value=cfg), \
                patch.object(app.chart_cache, "items", return_value=items), \
                patch.object(app, "_hot_cms_facets", return_value=((), ())):
            titles = [c["title"] for c in app._hot_category_cards("tv", clientmod.Client(kind="web"), "lib", "热门剧集")]
        # 其他地区：1/1=1.0；港台剧：1/2+1/3≈0.83 → 其他地区在前（均非置顶分类）
        self.assertEqual(titles, ["其他地区", "港台剧"])


if __name__ == "__main__":
    unittest.main()


class HotStaleSeriesTests(unittest.TestCase):
    def test_old_series_not_promoted_movies_unaffected(self):
        import time as _t
        y = _t.localtime().tm_year
        with patch.object(app.doubanhot, "score", return_value=50.0), \
                patch.object(app, "_hot_titles", return_value=set()), \
                patch.object(app.inj, "is_tv", side_effect=lambda b: b.get("tv", False)):
            self.assertEqual(app._hot_score({"title": "百家讲坛", "year": "2001", "tv": True}), 0.0)
            self.assertEqual(app._hot_score({"title": "你好星期六", "year": str(y - 4), "tv": True}), 0.0)
            self.assertEqual(app._hot_score({"title": "现在就出发", "year": str(y), "tv": True}), 50.0)
            self.assertEqual(app._hot_score({"title": "老电影", "year": "1994", "tv": False}), 50.0)
            self.assertEqual(app._hot_score({"title": "无年份", "year": "", "tv": True}), 50.0)


class YearThenHotTests(unittest.TestCase):
    def test_year_desc_then_hot_then_source_order(self):
        import threading
        c = catmod.Catalog.__new__(catmod.Catalog)
        c._lock = threading.RLock()
        sk = c._scope_key(catmod.AGG_SCOPE, "variety")
        c._dense = {sk: [
            {"t": "百家讲坛", "year": "2001", "v": 50},
            {"t": "老A", "year": "2025", "v": 0},
            {"t": "新冷", "year": "2026", "v": 0},
            {"t": "新热", "year": "2026", "v": 9},
            {"t": "无年份", "year": "", "v": 0},
            {"t": "老热", "year": "2025", "v": 3},
        ]}
        n = c.promote_first("variety", lambda b: b["v"])
        self.assertEqual(n, 3)
        self.assertEqual([b["t"] for b in c._dense[sk]],
                         ["新热", "新冷", "老热", "老A", "百家讲坛", "无年份"])

    def test_same_year_sorted_by_score_desc(self):
        import threading
        c = catmod.Catalog.__new__(catmod.Catalog)
        c._lock = threading.RLock()
        sk = c._scope_key(catmod.AGG_SCOPE, "movie")
        c._dense = {sk: [
            {"t": "2025高分", "year": "2025", "score": "8.9"},
            {"t": "2026低分", "year": "2026", "score": "4.2"},
            {"t": "2026高分", "year": "2026", "score": "8.5"},
            {"t": "2026无分", "year": "2026", "score": "0"},
            {"t": "2025低分", "year": "2025", "score": "5.1"},
            {"t": "2026中分", "year": "2026", "score": "6.8"},
        ]}
        c.promote_first("movie", lambda b: 0)
        self.assertEqual([b["t"] for b in c._dense[sk]],
                         ["2026高分", "2026中分", "2026低分", "2026无分", "2025高分", "2025低分"])

    def test_filtered_window_respects_max_wait(self):
        import threading
        c = catmod.Catalog.__new__(catmod.Catalog)
        c._lock = threading.RLock()
        sk = c._scope_key(catmod.AGG_SCOPE, "movie")
        c._dense = {sk: [
            {"t": "2026甲", "year": "2026", "score": "7.5"},
            {"t": "2022旧", "year": "2022", "score": "5.0"},
        ]}

        async def slow_extend(scope, cat, target):
            await asyncio.sleep(5)
            return len(c._dense[sk])

        c._extend_dense = slow_extend

        async def run():
            t0 = asyncio.get_running_loop().time()
            got, exhausted = await c.get_filtered_window(
                "movie", 0, 22, lambda b: b.get("year") == "2026", max_wait=0.5)
            return got, exhausted, asyncio.get_running_loop().time() - t0

        got, exhausted, dt = asyncio.run(run())
        self.assertEqual([b["t"] for b in got], ["2026甲"])
        self.assertTrue(exhausted)
        self.assertLess(dt, 1.5)


class CatalogAheadTests(unittest.IsolatedAsyncioTestCase):
    async def test_prefetch_next_window_single_flight(self):
        calls = []

        async def gw(cat, off, n):
            calls.append((cat, off, n))
            return []
        app._CATALOG_AHEAD.clear()
        with patch.object(app.catalog, "loaded_count", return_value=50), \
                patch.object(app.catalog, "get_window", side_effect=gw):
            app._kick_catalog_ahead("tv", 50, 50)
            app._kick_catalog_ahead("tv", 50, 50)      # 在途：不重复
            await asyncio.sleep(0.5)
        self.assertEqual(calls, [("tv", 50, 50)])
        with patch.object(app.catalog, "loaded_count", return_value=100), \
                patch.object(app.catalog, "get_window", side_effect=gw):
            app._kick_catalog_ahead("tv", 50, 50)      # 已备好：不再取
            await asyncio.sleep(0.4)
        self.assertEqual(len(calls), 1)
