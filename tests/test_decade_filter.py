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
