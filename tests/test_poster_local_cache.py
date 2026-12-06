"""custom（用户授权）：海报本地磁盘缓存——首次回源并落盘，再次命中不回源；关闭开关即透传。"""
import asyncio
import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app as appmod  # noqa: E402
import postercache  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 100
URL = "https://img.example.com/a.jpg"


def _req():
    return Request({"type": "http", "method": "GET", "path": "/online/x.jpg",
                    "query_string": b"", "headers": []})


def _tok(u):
    return base64.urlsafe_b64encode(u.encode()).decode().rstrip("=")


class PosterLocalCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"FNM_STATE_DIR": self.td.name})
        self.env.start()
        appmod._POSTER_BAD.clear()
        appmod._POSTER_INFLIGHT.clear()

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    async def _serve(self, fetch):
        with patch.object(appmod, "_poster_fetch", fetch):
            return await appmod._serve_online_poster(_tok(URL) + ".jpg", _req())

    async def test_second_request_served_from_disk(self):
        resp = SimpleNamespace(status_code=200, content=JPEG,
                               headers={"content-type": "image/jpeg"})
        fetch = AsyncMock(return_value=resp)
        with patch.object(postercache, "_settings", return_value=(True, 500)):
            r1 = await self._serve(fetch)
            for _ in range(50):
                if postercache._get_sync(URL):
                    break
                await asyncio.sleep(0.02)
            r2 = await self._serve(fetch)
        self.assertEqual(fetch.await_count, 1)
        self.assertEqual(r1.body, JPEG)
        self.assertEqual(r2.body, JPEG)
        self.assertIn("max-age=2592000", r2.headers["cache-control"])

    async def test_disabled_always_fetches(self):
        resp = SimpleNamespace(status_code=200, content=JPEG,
                               headers={"content-type": "image/jpeg"})
        fetch = AsyncMock(return_value=resp)
        with patch.object(postercache, "_settings", return_value=(False, 500)):
            await self._serve(fetch)
            await asyncio.sleep(0.1)
            await self._serve(fetch)
        self.assertEqual(fetch.await_count, 2)
        self.assertEqual(postercache.usage_sync()["files"], 0)

    def test_trim_removes_oldest(self):
        for i in range(10):
            postercache._put_sync(f"https://x/{i}.jpg", b"\xff\xd8\xff" + b"a" * 997, "image/jpeg")
            p = [q for q in postercache._paths(f"https://x/{i}.jpg") if q.exists()][0]
            t = __import__("time").time() - 100 + i
            os.utime(p, (t, t))
        removed = postercache._trim_sync(5000)
        self.assertGreaterEqual(removed, 5)
        self.assertIsNone(postercache._get_sync("https://x/0.jpg"))
        self.assertIsNotNone(postercache._get_sync("https://x/9.jpg"))


class DisplayRemarksTests(unittest.TestCase):
    def test_quality_and_movie_suffix_dropped(self):
        self.assertEqual(appmod._titled("野兽之心", "更新至HD"), "野兽之心")
        self.assertEqual(appmod._titled("逃出绝命街", "HD"), "逃出绝命街")
        self.assertEqual(appmod._titled("某电影", "更新至12集", True), "某电影")
        self.assertEqual(appmod._titled("嫁金钗", "已完结"), "嫁金钗")
        self.assertEqual(appmod._titled("谷雨", "更新至20集"), "谷雨")


class PosterBadAndSingleFlightTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        appmod._POSTER_BAD.clear()
        appmod._POSTER_INFLIGHT.clear()

    async def asyncTearDown(self):
        appmod._POSTER_BAD.clear()

    async def test_dead_link_remembered(self):
        resp = SimpleNamespace(status_code=404, content=b"", headers={})
        fetch = AsyncMock(return_value=resp)
        with patch.object(postercache, "_settings", return_value=(False, 500)), \
                patch.object(appmod, "_poster_fetch", fetch):
            await appmod._serve_online_poster(_tok(URL) + ".jpg", _req())
            await appmod._serve_online_poster(_tok(URL) + ".jpg", _req())
        self.assertEqual(fetch.await_count, 1)

    async def test_concurrent_same_url_fetched_once(self):
        async def slow(*a, **k):
            await asyncio.sleep(0.1)
            return SimpleNamespace(status_code=200, content=JPEG,
                                   headers={"content-type": "image/jpeg"})
        fetch = AsyncMock(side_effect=slow)
        with patch.object(postercache, "_settings", return_value=(False, 500)), \
                patch.object(appmod, "_poster_fetch", fetch):
            rs = await asyncio.gather(*[appmod._serve_online_poster(_tok(URL) + ".jpg", _req())
                                        for _ in range(5)])
        self.assertEqual(fetch.await_count, 1)
        self.assertTrue(all(r.body == JPEG for r in rs))


class PosterWarmTests(unittest.IsolatedAsyncioTestCase):
    async def test_warm_fetches_uncached_once_and_stores(self):
        appmod._POSTER_BAD.clear()
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        resp = SimpleNamespace(status_code=200, content=JPEG, headers={"content-type": "image/jpeg"})
        fetch = AsyncMock(return_value=resp)
        briefs = [{"guid": "a" * 32, "title": "甲", "poster": URL},
                  {"guid": "b" * 32, "title": "乙", "poster": URL},          # 同图只取一次
                  {"guid": "c" * 32, "title": "丙", "poster": ""}]
        with patch.dict(os.environ, {"FNM_STATE_DIR": td.name}), \
                patch.object(postercache, "_settings", return_value=(True, 500)), \
                patch.object(appmod, "_poster_fetch", fetch):
            n = await appmod._warm_posters(briefs)
            for _ in range(50):
                if postercache._get_sync(URL):
                    break
                await asyncio.sleep(0.02)
            n2 = await appmod._warm_posters(briefs)
        self.assertEqual((n, n2), (1, 0))
        self.assertEqual(fetch.await_count, 1)
