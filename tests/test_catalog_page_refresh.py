"""custom: 上游 1.4.6 缺 _refresh_page_bg 实现，首屏缓存过期即 AttributeError、海量库变空。"""
import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import catalog as cm  # noqa: E402


class StaleFirstPageTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_first_page_returns_old_and_refreshes(self):
        c = cm.Catalog()
        key = (cm.AGG_SCOPE, "tv", 1)
        old = [{"guid": "g1", "title": "旧"}]
        new = [{"guid": "g2", "title": "新"}]
        c._page_cache[key] = (time.time() - 99999, old, 600)
        with patch.object(c, "_load_page", new=AsyncMock(return_value=new)), \
                patch.object(c, "_save_pages_state"):
            got = await c.get_page("tv", 1)
            self.assertEqual(got, old)
            await asyncio.sleep(0.05)
        self.assertEqual(c._page_cache[key][1], new)

    def test_stream_lock_initialized(self):
        self.assertTrue(cm.Catalog()._stream_save_lock.acquire(blocking=False))
