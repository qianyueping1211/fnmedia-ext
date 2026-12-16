"""custom: 分类卡无海报时后台补取首页（重启后不必手动点进分类才出海报）。"""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402


class FinePosterKickTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_poster_kicks_first_page_once(self):
        app._FINE_POSTER_KICK_TS.clear()
        cats = [{"key": "动作片", "cat": "movie", "title": "动作片"},
                {"key": "爱情片", "cat": "movie", "title": "爱情片"}]
        get_page = AsyncMock(return_value=[])
        posters = {"动作片": ["http://p/1.jpg"], "爱情片": []}
        with patch.object(app.catalogmod.catalog, "fine_categories", return_value=cats), \
                patch.object(app.catalog, "cached_page_posters",
                             side_effect=lambda k, n=8, *a: posters[k]), \
                patch.object(app.catalog, "cached_page_briefs",   # 上游 1.4.23 起封面墙用 briefs
                             side_effect=lambda k, n=8, *a: [{"poster": u} for u in posters[k]]), \
                patch.object(app.catalog, "get_page", new=get_page):
            client = app._client_of(app.Request({"type": "http", "method": "GET", "path": "/",
                                                 "query_string": b"", "headers": []}))
            app._fine_category_cards("movie", client)
            app._fine_category_cards("movie", client)
            await asyncio.sleep(0.05)
        get_page.assert_awaited_once_with("爱情片", 1)
