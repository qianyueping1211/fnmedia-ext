"""custom: 继续观看/单集卡片没有剧照时的取图顺序（《交换生活的我们》显示占位图）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from starlette.requests import Request
from starlette.responses import Response

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import inject as inj  # noqa: E402

EG = "a" * 32
BRIEF = {"guid": "show", "title": "交换生活的我们", "year": "2026",
         "poster": "https://cms.example/dead.jpg",
         "chart": {"cat": "variety", "cover": "https://img.doubanio.com/ok.jpg"}}
EP = {"online_guid": "show", "season": 1, "episode_number": 1, "ep_title": "第1期"}


def req():
    return Request({"type": "http", "method": "GET", "path": "/x", "query_string": b"",
                    "headers": [], "app": app.app, "state": {}})


class StillFallbackTests(unittest.IsolatedAsyncioTestCase):
    def run_with(self, ok_urls, ep=EP, brief=BRIEF, rec=None):
        served = []

        async def fake_serve(tok, request, landscape=False):
            served.append((tok, landscape))
            if tok in ok_urls:
                return Response(b"\xff\xd8\xffjpg", media_type="image/jpeg")
            return app._poster_fallback()

        ps = [patch.object(app.store, "get_episode", return_value=ep),
              patch.object(app.store, "get_title_by_guid", return_value=brief),
              patch.object(app.episodeart, "resolve", new=AsyncMock(return_value="")),
              patch.object(app.episodeart, "coordinates", return_value=(1, 1)),
              patch.object(inj, "_poster", side_effect=lambda u: "/online/" + u if u else ""),
              patch.object(app, "_serve_online_poster", side_effect=fake_serve),
              patch.object(app.history, "find_any", return_value=rec)]
        return ps, served

    async def call(self, ps):
        for p in ps:
            p.start()
        try:
            return await app.episode_still_image(EG, req(), thumbnail=True)
        finally:
            for p in reversed(ps):
                p.stop()

    async def test_dead_cms_poster_falls_back_to_chart_cover_cropped(self):
        ps, served = self.run_with({"https://img.doubanio.com/ok.jpg"})
        resp = await self.call(ps)
        self.assertEqual(resp.media_type, "image/jpeg")
        self.assertEqual(served[0], ("https://img.doubanio.com/ok.jpg", True))

    async def test_chart_cover_dead_then_cms_poster(self):
        ps, served = self.run_with({"https://cms.example/dead.jpg"})
        resp = await self.call(ps)
        self.assertEqual(resp.media_type, "image/jpeg")
        self.assertEqual([u for u, _ in served],
                         ["https://img.doubanio.com/ok.jpg", "https://cms.example/dead.jpg"])

    async def test_episode_missing_from_index_uses_history_snapshot(self):
        rec = {"item_guid": EG, "snapshot": {"guid": "show", "title": "交换生活的我们",
                                             "year": "2026", "poster": "https://snap/p.jpg",
                                             "_ep_index": 0}}
        ps, served = self.run_with({"https://snap/p.jpg"}, ep=None, brief=None, rec=rec)
        resp = await self.call(ps)
        self.assertEqual(resp.media_type, "image/jpeg")
        self.assertIn(("https://snap/p.jpg", True), served)

    async def test_everything_dead_gives_landscape_placeholder(self):
        ps, _ = self.run_with(set())
        resp = await self.call(ps)
        self.assertIn(b'width="640" height="360"', resp.body)


class HistoryCardTests(unittest.TestCase):
    def test_landscape_urls_prefer_chart_cover(self):
        self.assertEqual(inj.landscape_fallback_urls(BRIEF),
                         ["https://img.doubanio.com/ok.jpg", "https://cms.example/dead.jpg"])


class MovieCardAndCropTests(unittest.IsolatedAsyncioTestCase):
    async def test_movie_title_guid_uses_title_brief(self):
        served = []

        async def fake_serve(tok, request, landscape=False):
            served.append(tok)
            return Response(b"\xff\xd8\xffjpg", media_type="image/jpeg")

        movie = {"guid": "m" * 32, "title": "多萝西", "poster": "https://cms/p.jpg",
                 "chart": {"cat": "movie", "cover": "https://douban/c.jpg"}}
        with patch.object(app.store, "get_episode", return_value=None), \
                patch.object(app.store, "get_title_by_guid", return_value=movie), \
                patch.object(inj, "_poster", side_effect=lambda u: "/online/" + u if u else ""), \
                patch.object(app, "_serve_online_poster", side_effect=fake_serve), \
                patch.object(app.history, "find_any", return_value=None):
            resp = await app.episode_still_image("m" * 32, req(), thumbnail=True)
        self.assertEqual(resp.media_type, "image/jpeg")
        self.assertEqual(served[0], "https://douban/c.jpg")

    async def test_failed_crop_request_gives_short_cached_landscape(self):
        r = Request({"type": "http", "method": "GET", "path": "/x", "query_string": b"crop=16x9",
                     "headers": [], "app": app.app, "state": {}})
        resp = await app._serve_online_poster("not-a-token.jpg", r)
        self.assertIn(b'width="640" height="360"', resp.body)
        self.assertEqual(resp.headers["cache-control"], "max-age=300")

    async def test_failed_plain_poster_keeps_original_placeholder(self):
        resp = await app._serve_online_poster("not-a-token.jpg", req())
        self.assertIn(b'width="300" height="450"', resp.body)


if __name__ == "__main__":
    unittest.main()
