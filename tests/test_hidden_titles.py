"""custom: 热播/榜单条目“删除”= 隐藏（DELETE /v/api/v1/item/<guid>），可恢复。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import hiddentitles  # noqa: E402
from charts import chart_cache  # noqa: E402

ROWS = [{"guid": "g1" * 16, "title": "现在就出发 第四季", "year": "2026", "cat": "variety"},
        {"guid": "g2" * 16, "title": "黑球", "year": "2026", "cat": "movie"}]


def req(path):
    return Request({"type": "http", "method": "DELETE", "path": path, "query_string": b"",
                    "headers": [], "app": app.app, "state": {}})


class HiddenTitlesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [patch.object(hiddentitles, "STATE", Path(self.tmp.name, "hidden.json")),
                  patch.dict(chart_cache._charts, {"variety": [ROWS[0]], "movie": [ROWS[1]]}),
                  patch.dict(chart_cache._index, {r["guid"]: r for r in ROWS})]
        for x in self.p:
            x.start()
        hiddentitles.reset_for_tests()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        hiddentitles.reset_for_tests()
        self.tmp.cleanup()

    async def test_delete_chart_item_hides_it_everywhere_and_persists(self):
        resp = await app.item_delete(ROWS[0]["guid"], req("/v/api/v1/item/x"))
        self.assertEqual(json.loads(resp.body)["code"], 0)
        self.assertEqual(chart_cache.items("variety"), [])
        self.assertEqual(len(chart_cache.items("movie")), 1)
        # 持久化：重新加载后仍隐藏；榜单换 guid 但片名年份相同也隐藏
        hiddentitles.reset_for_tests()
        self.assertTrue(hiddentitles.is_hidden({"guid": "new", "title": "现在就出发第四季", "year": "2026"}))
        self.assertTrue(json.loads(Path(self.tmp.name, "hidden.json").read_text())["items"])

    async def test_restore_brings_it_back(self):
        await app.item_delete(ROWS[1]["guid"], req("/v/api/v1/item/x"))
        self.assertEqual(chart_cache.items("movie"), [])
        self.assertTrue(hiddentitles.restore(ROWS[1]["guid"]))
        self.assertEqual(len(chart_cache.items("movie")), 1)
        self.assertEqual(hiddentitles.list_all(), [])

    async def test_plain_online_title_gets_clear_message(self):
        with patch.object(app.store, "get_title_by_guid", return_value={"title": "x"}):
            resp = await app.item_delete("o" * 32, req("/v/api/v1/item/x"))
        body = json.loads(resp.body)
        self.assertNotEqual(body["code"], 0)
        self.assertIn("无需删除", body["msg"])

    async def test_native_item_is_forwarded(self):
        async def fwd(request):
            return "native"

        with patch.object(app.store, "get_title_by_guid", return_value=None), \
                patch.object(app.store, "get_episode", return_value=None), \
                patch.object(app, "forward_upstream", side_effect=fwd):
            self.assertEqual(await app.item_delete("n" * 32, req("/v/api/v1/item/x")), "native")


if __name__ == "__main__":
    unittest.main()
