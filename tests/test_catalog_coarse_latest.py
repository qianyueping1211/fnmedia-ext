"""custom: 大类列表取「全站最新」按全部子分类过滤，不再只取单个子分类。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import catalog as cm  # noqa: E402


def vod(i, tid, year="2026"):
    return {"vod_id": str(i), "vod_name": f"片{i}", "type_id": tid, "vod_year": year,
            "vod_play_from": "m3u8", "vod_play_url": f"正片$http://x/{i}.m3u8"}


class CoarseLatestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.c = cm.Catalog()
        self.src = {"id": "s1", "name": "s", "api": "http://cms.test/api.php/provide/vod/"}
        self.c._classes["s1"] = [
            {"type_id": 6, "type_name": "动作片", "type_pid": "1", "cat": "movie"},
            {"type_id": 9, "type_name": "犯罪片", "type_pid": "1", "cat": "movie"},
            {"type_id": 13, "type_name": "国产剧", "type_pid": "2", "cat": "tv"},
            {"type_id": 30, "type_name": "伦理片", "type_pid": "1", "cat": "ethics"}]
        self.c._routes[self.c._scope_key(cm.AGG_SCOPE, "movie")] = [
            {"source_id": "s1", "type_id": 6, "type_name": "动作片", "pagecount": 3}]

    async def test_all_movie_leaves_included(self):
        pages = {1: [vod(1, 6), vod(2, 13)], 2: [vod(3, 9)], 3: [vod(4, 30)]}

        async def cl(client, base, params, timeout=0):
            self.assertNotIn("t", params)
            return {"code": 1, "list": pages.get(params["pg"], [])}
        with patch.object(self.c, "_source_by_id", return_value=self.src), \
                patch.object(cm.providers, "cms_list", side_effect=cl), \
                patch.object(cm, "_coarse_latest_on", return_value=True):
            rows = await self.c._load_page(cm.AGG_SCOPE, "movie", 1)
        self.assertEqual(sorted(b["title"] for b in rows), ["片1", "片3"])   # 动作+犯罪，剔除剧集与伦理

    async def test_falls_back_when_no_type_id(self):
        async def cl(client, base, params, timeout=0):
            if "t" in params:
                return {"code": 1, "list": [vod(7, 6)]}
            return {"code": 1, "list": [{k: v for k, v in vod(8, 6).items() if k != "type_id"}]}
        with patch.object(self.c, "_source_by_id", return_value=self.src), \
                patch.object(cm.providers, "cms_list", side_effect=cl), \
                patch.object(cm, "_coarse_latest_on", return_value=True):
            rows = await self.c._load_page(cm.AGG_SCOPE, "movie", 1)
        self.assertEqual([b["title"] for b in rows], ["片7"])

    async def test_fine_category_unchanged(self):
        self.c._routes[self.c._scope_key(cm.AGG_SCOPE, "动作片")] = [
            {"source_id": "s1", "type_id": 6, "type_name": "动作片", "pagecount": 3}]

        async def cl(client, base, params, timeout=0):
            self.assertEqual(params.get("t"), 6)
            return {"code": 1, "list": [vod(9, 6)]}
        with patch.object(self.c, "_source_by_id", return_value=self.src), \
                patch.object(cm.providers, "cms_list", side_effect=cl):
            rows = await self.c._load_page(cm.AGG_SCOPE, "动作片", 1)
        self.assertEqual([b["title"] for b in rows], ["片9"])
