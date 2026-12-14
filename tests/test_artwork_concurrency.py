"""custom: TMDb 图片与 API 分开限流（图片 6 并发、API 2 并发），并支持头像预取。"""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import episodeart  # noqa: E402


class FakeClient:
    def __init__(self):
        self.active = 0
        self.peak = {"image.tmdb.org": 0, "api.themoviedb.org": 0}
        self.cur = {"image.tmdb.org": 0, "api.themoviedb.org": 0}

    async def get(self, url, headers=None, **kw):
        host = httpx.URL(url).host
        self.cur[host] += 1
        self.peak[host] = max(self.peak[host], self.cur[host])
        await asyncio.sleep(0.05)
        self.cur[host] -= 1
        return httpx.Response(200, content=b"\xff\xd8\xff", request=httpx.Request("GET", url))

    async def aclose(self):
        pass


class ConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_images_run_in_parallel_but_api_stays_limited(self):
        http = episodeart._ArtworkHTTP(api_key="k")
        fake = FakeClient()
        http._clients = [("direct", fake)]
        imgs = [http.get(f"https://image.tmdb.org/t/p/w185/{i}.jpg") for i in range(12)]
        apis = [http.get(f"https://api.themoviedb.org/3/tv/{i}") for i in range(6)]
        loop = asyncio.get_event_loop()
        t0 = loop.time()
        await asyncio.gather(*imgs, *apis)
        self.assertEqual(fake.peak["image.tmdb.org"], 6)
        self.assertEqual(fake.peak["api.themoviedb.org"], 2)
        # 12 张图 6 并发约 2 轮（~0.1s）；原先与 API 共用 2 个位置要 ~9 轮
        self.assertLess(loop.time() - t0, 0.3)
        await http.aclose()

    async def test_prefetch_only_small_tmdb_images_and_skips_cached(self):
        fetched = []

        async def fake_fetch(url):
            fetched.append(url)

        urls = ["https://image.tmdb.org/t/p/w185/a.jpg", "https://image.tmdb.org/t/p/w185/b.jpg",
                "https://image.tmdb.org/t/p/original/c.jpg", "https://img.doubanio.com/x.jpg", ""]
        with patch.object(episodeart, "_CLIENT", object()), \
                patch.object(episodeart, "fetch_image", side_effect=fake_fetch), \
                patch.object(episodeart.artcache, "get",
                             new=AsyncMock(side_effect=lambda k: b"x" if k[1].endswith("b.jpg") else None)):
            episodeart.prefetch_images(urls)
            await asyncio.sleep(0.05)
        self.assertEqual(fetched, ["https://image.tmdb.org/t/p/w185/a.jpg"])
        self.assertFalse(episodeart._PREFETCHING)


if __name__ == "__main__":
    unittest.main()
