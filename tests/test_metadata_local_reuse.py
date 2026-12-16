"""custom: 演职人员/简介取到一次后长期用本地数据——读到即顺延有效期；「TMDb 查不到」落盘 7 天。"""
import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import artcache  # noqa: E402
import episodeart  # noqa: E402
import titlemeta  # noqa: E402


class ArtcacheSlidingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(artcache, "_PATH", Path(self.tmp.name) / "art.db")
        self.p.start()

    async def asyncTearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    async def test_read_extends_expiry_and_custom_ttl(self):
        await artcache.get(("x",))  # 建库、取当前 generation
        g = artcache._generation
        await artcache.put(("k",), b"v", g)
        await artcache.put(("neg",), b"1", g, ttl=5)
        real = time.time
        # 29 天后读一次 → 顺延；再过 29 天仍在（否则 30 天就过期了）
        from types import SimpleNamespace
        with patch.object(artcache, "time", SimpleNamespace(time=lambda: real() + 29 * 86400)):
            self.assertEqual(await artcache.get(("k",)), b"v")
            self.assertIsNone(await artcache.get(("neg",)))  # 短 TTL 的条目照常过期
        with patch.object(artcache, "time", SimpleNamespace(time=lambda: real() + 58 * 86400)):
            self.assertEqual(await artcache.get(("k",)), b"v")


class NegativeTitleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(artcache, "_PATH", Path(self.tmp.name) / "art.db"),
                  patch.object(episodeart, "enabled", return_value=True),
                  patch.object(episodeart, "_CLIENT", object())]
        for x in self.p:
            x.start()
        titlemeta._MEMORY.clear()
        await artcache.get(("init",))

    async def asyncTearDown(self):
        for x in reversed(self.p):
            x.stop()
        titlemeta._MEMORY.clear()
        self.tmp.cleanup()

    async def test_miss_is_persisted_and_not_searched_again_after_restart(self):
        load = AsyncMock(return_value={})
        with patch.object(titlemeta, "_load", load):
            t = titlemeta.schedule("tv", "查无此剧", "2026")
            await t
            titlemeta._MEMORY.clear()  # 模拟重启：内存清空
            t2 = titlemeta.schedule("tv", "查无此剧", "2026")
            await t2
        self.assertEqual(load.await_count, 1)

    async def test_network_error_is_not_persisted(self):
        import httpx
        load = AsyncMock(side_effect=httpx.ConnectError("x"))
        with patch.object(titlemeta, "_load", load):
            await titlemeta.schedule("tv", "网络抖动剧", "2026")
            titlemeta._MEMORY.clear()
            await titlemeta.schedule("tv", "网络抖动剧", "2026")
        self.assertEqual(load.await_count, 2)


if __name__ == "__main__":
    unittest.main()
