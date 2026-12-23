"""custom: 海量/热门虚拟库筛选面板的「发行年份」。"""
import asyncio
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import catalog as catmod  # noqa: E402


class DecadeTests(unittest.TestCase):
    def test_pred_parses_decades_and_recent(self):
        with patch.object(app, "_clock", SimpleNamespace(time=lambda: 1796000000.0)):
            p = app._decade_pred({"tags": {"decades": ["2010s", "Recent"]}})
        self.assertTrue(p("2015")); self.assertTrue(p("2026-10-01"))
        self.assertFalse(p("2021")); self.assertFalse(p(""))
        self.assertIsNone(app._decade_pred({"tags": {"type": ["Movie"]}}))
        self.assertTrue(app._decade_pred({"tags": {"decade": "1990s"}})("1995"))

    def test_tag_list_local_for_catalog(self):
        guid = app.CATALOG_LIB_GUIDS["movie"]
        req = Request({"type": "http", "method": "GET", "path": "/v/api/v1/tag/list",
                       "query_string": f"ancestor_guid={guid}&is_favorite=0".encode(),
                       "headers": [], "app": app.app, "state": {}})

        async def boom(*a, **k):
            raise AssertionError("不应透传")
        with patch.object(app, "forward_upstream", side_effect=boom):
            r = asyncio.run(app.guard_native_tag_list(req))
        d = json.loads(r.body)["data"]
        self.assertTrue(d["decades"])
        self.assertEqual(d["resolutions"], [])


class FilteredWindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_scans_forward_until_page_filled(self):
        c = catmod.Catalog.__new__(catmod.Catalog)
        c._lock = threading.RLock()
        sk = c._scope_key(catmod.AGG_SCOPE, "movie")
        c._dense = {sk: [{"year": "2010"}] * 5}

        async def extend(scope, cat, n):
            d = c._dense[sk]
            if len(d) < 30:
                d.extend([{"year": "2021"}, {"year": "2012"}] * 5)
        c._extend_dense = extend
        got, done = await c.get_filtered_window("movie", 0, 8, lambda b: b["year"].startswith("202"))
        self.assertEqual(len(got), 8)
        got, done = await c.get_filtered_window("movie", 0, 50, lambda b: b["year"].startswith("202"))
        self.assertTrue(done)


if __name__ == "__main__":
    unittest.main()


class CarryDecadeTests(unittest.TestCase):
    def test_guid_roundtrip_and_cards(self):
        g = app.with_decade(app.fine_lib_guid("国产剧"), "2020s")
        self.assertEqual(app.fine_lib_key(g), "国产剧")
        self.assertEqual(app.split_decade(g)[1], "2020s")
        h = app.with_decade(app.hot_cat_guid("tv", "cn"), "Recent")
        self.assertEqual(app.hot_cat_of(h), ("tv", "cn"))
        cards = [{"guid": app.fine_lib_guid("国产剧"), "title": "国产剧", "video_guid": "x"}]
        out = app._carry_decade_cards(cards, {"tags": {"decade": "2020s"}})
        self.assertEqual(out[0]["title"], "国产剧 · 2020年代")
        self.assertTrue(out[0]["guid"].endswith("@y=2020s"))
        self.assertEqual(app._carry_decade_cards(cards, {"tags": {}}), cards)


class CarryIntoListTests(unittest.IsolatedAsyncioTestCase):
    async def test_category_list_uses_decade_from_guid(self):
        from starlette.requests import Request
        import client as clientmod
        seen = {}

        async def fw(cat, off, n, pred, **kw):
            seen["pred"] = pred
            return [], True
        req = Request({"type": "http", "method": "POST", "path": "/v/api/v1/item/list",
                       "query_string": b"", "headers": [], "app": app.app, "state": {}})
        g = app.with_decade(app.fine_lib_guid("国产剧"), "2010s")
        with patch.object(app, "catalog_enabled", return_value=True), \
                patch.object(app, "_viewer_can_open_lib", return_value=True), \
                patch.object(app.catalog, "available", return_value=True), \
                patch.object(app.catalog, "routes_stale", return_value=False), \
                patch.object(app.catalog, "total", return_value=10), \
                patch.object(app.catalog, "get_filtered_window", side_effect=fw):
            await app._item_list_impl(req, {"page_size": 20}, g, clientmod.Client(kind="web"), "")
        self.assertTrue(seen["pred"]({"year": "2015"}))
        self.assertFalse(seen["pred"]({"year": "2021"}))


class GenreFilterTests(unittest.IsolatedAsyncioTestCase):
    def test_tag_list_exposes_fine_categories_as_genres(self):
        guid = app.CATALOG_LIB_GUIDS["tv"]
        req = Request({"type": "http", "method": "GET", "path": "/v/api/v1/tag/list",
                       "query_string": f"ancestor_guid={guid}&is_favorite=0".encode(),
                       "headers": [], "app": app.app, "state": {}})
        fcs = [
            {"key": "韩剧", "title": "韩剧", "cat": "tv"},
            {"key": "国产剧", "title": "国产剧", "cat": "tv"},
            {"key": "动作片", "title": "动作片", "cat": "movie"},
        ]
        with patch.object(app.catalog, "fine_categories", return_value=fcs), \
                patch.object(app.catalog, "is_ethics", return_value=False), \
                patch.object(app.catalog, "hot_count", return_value=0):
            r = asyncio.run(app.guard_native_tag_list(req))
        d = json.loads(r.body)["data"]
        self.assertEqual(d["genres"], [app._custom_genre_id("国产剧"), app._custom_genre_id("韩剧")])

    async def test_tag_genres_appends_custom_fine_categories(self):
        from starlette.responses import JSONResponse as _JR
        req = Request({"type": "http", "method": "GET", "path": "/v/api/v1/tag/genres",
                       "query_string": b"lan=zh-CN", "headers": [], "app": app.app, "state": {}})
        fcs = [{"key": "大陆综艺", "title": "大陆综艺", "cat": "variety"}]
        base = _JR({"code": 0, "msg": "", "data": [{"id": 28, "value": "动作"}]})

        async def fwd(_r):
            return base

        with patch.object(app, "forward_upstream", side_effect=fwd), \
                patch.object(app.catalog, "fine_categories", return_value=fcs), \
                patch.object(app.catalog, "is_ethics", return_value=False):
            r = await app.custom_tag_genres(req)
        items = json.loads(r.body)["data"]
        self.assertIn({"id": 28, "value": "动作"}, items)
        self.assertIn({"id": app._custom_genre_id("大陆综艺"), "value": "大陆综艺"}, items)

    async def test_item_list_routes_selected_genre_to_fine_category(self):
        import client as clientmod
        seen = {}
        fcs = [{"key": "国产剧", "title": "国产剧", "cat": "tv"}]

        async def gw(cat, off, n):
            seen["cat"] = cat
            return [{"guid": "a" * 32, "title": "测试剧", "year": "2026"}]

        req = Request({"type": "http", "method": "POST", "path": "/v/api/v1/item/list",
                       "query_string": b"", "headers": [], "app": app.app, "state": {}})
        with patch.object(app, "catalog_enabled", return_value=True), \
                patch.object(app, "_viewer_can_open_lib", return_value=True), \
                patch.object(app.catalog, "fine_categories", return_value=fcs), \
                patch.object(app.catalog, "is_ethics", return_value=False), \
                patch.object(app.catalog, "available", return_value=True), \
                patch.object(app.catalog, "routes_stale", return_value=False), \
                patch.object(app.catalog, "total", return_value=10), \
                patch.object(app.catalog, "promote_first", return_value=0), \
                patch.object(app.catalog, "get_window", side_effect=gw), \
                patch.object(app, "_catalog_card", side_effect=lambda b, c: {"guid": b["guid"], "type": "TV", "title": b["title"]}), \
                patch.object(app, "warm_catalog_briefs"):
            r = await app._item_list_impl(
                req, {"page_size": 20, "tags": {"genres": app._custom_genre_id("国产剧")}},
                app.CATALOG_LIB_GUIDS["tv"], clientmod.Client(kind="web"), "")
        self.assertEqual(seen.get("cat"), "国产剧")
        self.assertEqual([x["title"] for x in json.loads(r.body)["data"]["list"]], ["测试剧"])

    def test_fine_categories_derives_from_classes_when_fine_meta_empty(self):
        c = catmod.Catalog.__new__(catmod.Catalog)
        c._lock = threading.RLock()
        c._fine_meta = {}
        c._fine_dead = set()
        c._classes = {"wujin": [
            {"type_id": "6", "type_name": "动作片", "cat": "movie"},
            {"type_id": "13", "type_name": "国产剧", "cat": "tv"},
        ]}
        c._routes = {
            c._scope_key(catmod.AGG_SCOPE, "动作片"): [
                {"source_id": "wujin", "type_id": "6", "type_name": "动作片", "pagecount": 10}
            ],
            c._scope_key(catmod.AGG_SCOPE, "国产剧"): [
                {"source_id": "wujin", "type_id": "13", "type_name": "国产剧", "pagecount": 10}
            ],
        }
        fcs = c.fine_categories()
        self.assertEqual([x["title"] for x in fcs], ["动作片", "国产剧"])
