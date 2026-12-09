"""custom: 上游 1.4.6 _load_page 以 fill= 调用 _fetch_category_page，函数需接受该参数，
否则每次取页 TypeError、海量库全空；首屏快照节流字段需在构造时初始化。"""
import inspect
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import catalog as cm  # noqa: E402


class FetchFillTests(unittest.IsolatedAsyncioTestCase):
    def test_signature_accepts_fill(self):
        self.assertIn("fill", inspect.signature(cm._fetch_category_page).parameters)

    def test_pages_saved_initialized(self):
        self.assertEqual(cm.Catalog()._pages_saved, 0.0)

    async def test_load_page_agg_returns_briefs(self):
        c = cm.Catalog()
        src = {"id": "s1", "name": "s", "api": "http://cms.test/api.php/provide/vod/"}
        c._routes[c._scope_key(cm.AGG_SCOPE, "movie")] = [
            {"source_id": "s1", "type_id": 6, "type_name": "动作片", "pagecount": 3}]
        vods = [{"vod_id": str(i), "vod_name": f"片{i}", "vod_year": "2026",
                 "vod_play_from": "m3u8", "vod_play_url": f"第1集$http://x/{i}.m3u8"}
                for i in range(5)]
        with patch.object(c, "_source_by_id", return_value=src), \
                patch.object(cm.providers, "cms_list",
                             new=AsyncMock(return_value={"code": 1, "pagecount": 3, "list": vods})):
            rows = await c._load_page(cm.AGG_SCOPE, "movie", 1)
        self.assertEqual(len(rows), 5)
