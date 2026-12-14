"""custom: 管理页资源探测——热播条目 + 各资源站（含停用）只试第 1 集。"""
import sys
import urllib.parse
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import providers  # noqa: E402
from charts import chart_cache  # noqa: E402

ITEM = {"guid": "a" * 32, "title": "交换生活的我们", "year": "2026", "cat": "tv",
        "cover": "https://img.example/x.jpg"}


def ot(provider, title, year, lines):
    return providers.OnlineTitle(provider=provider, vod_id="1", title=title, type_name="国产剧",
                                 year=year, area="", updated="", remarks="更新至10集", score="",
                                 poster="", overview="", actor="", director="", sources=lines)


def ep(url):
    return providers.Episode(title="第01集", url=url, direct=True)


def json_body(obj):
    import json
    data = json.dumps(obj).encode()

    async def receive():
        return {"type": "http.request", "body": data, "more_body": False}
    return Request({"type": "http", "method": "POST", "path": "/v/api/ext/probe/rebind",
                    "query_string": b"", "headers": [], "app": app.app}, receive)


def req():
    return Request({"type": "http", "method": "GET", "path": "/v/api/ext/probe",
                    "query_string": urllib.parse.urlencode({"q": "交换生活的我们"}).encode(), "headers": [], "app": app.app, "state": {}})


class AdminProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_reports_chart_and_every_source_first_episode_only(self):
        srcs = [{"id": "lz", "name": "量子", "api": "https://lz/api", "enabled": False},
                {"id": "bf", "name": "暴风", "api": "https://bf/api", "enabled": True}]

        async def search(cli, src, q):
            if src["id"] == "lz":
                return [ot("lz", "交换生活的我们", "2026",
                           {"lzm3u8": [ep("https://a/1.m3u8"), ep("https://a/2.m3u8")]})]
            return [ot("bf", "别的片", "2026", {"x": [ep("https://b/1.m3u8")]})]

        probed = []

        async def agg(title, maxn=None, **kw):
            return [{"title": "交换生活的我们", "year": "2025", "lines": {"bf::m": [{"title": f"第{i}期", "url": "u"} for i in (1, 2, 3)]}},
                    {"title": "交换生活的我们", "year": "2026", "lines": {"bf::m": [{"title": f"第{i}期", "url": "u"} for i in (1, 2, 3)]}}]

        async def lat(cand, request, **kw):
            probed.append(cand["url"])
            return 0.3

        with patch.dict(chart_cache._charts, {"tv": [ITEM]}), \
                patch.dict(chart_cache._index, {ITEM["guid"]: ITEM}), \
                patch.object(app.config, "all_sources", return_value=srcs), \
                patch.object(app.providers, "search_source", side_effect=search), \
                patch.object(app, "_probe_latency", side_effect=lat), \
                patch.object(app.store, "get_title_by_guid", return_value=None), \
                patch.object(app, "_aggregate_briefs", side_effect=agg):
            r = await app.ext_probe(req())
        d = r["data"]
        self.assertEqual(d["charts"][0]["title"], "交换生活的我们")
        self.assertIsNone(d["charts"][0]["bound"])
        self.assertTrue(d["charts"][0]["cover"].startswith("/v/api/v1/sys/img/online/"))
        lz = d["sources"][0]
        self.assertEqual(lz["id"], "lz")
        self.assertFalse(lz["enabled"])
        self.assertTrue(lz["hits"][0]["exact"])
        line = lz["hits"][0]["lines"][0]
        self.assertTrue(line["ok"])
        self.assertEqual(line["episodes"], 2)
        self.assertEqual(probed, ["https://a/1.m3u8"])  # 只试第 1 集
        self.assertEqual(d["sources"][1]["hits"], [])
        diag = d["charts"][0]["diag"]
        self.assertEqual([st["label"] for st in diag["stages"]], ["快源", "全源"])
        rows = diag["stages"][0]["rows"]
        self.assertEqual(rows[0]["why"], "年份不符")
        self.assertTrue(rows[1]["ok"] and rows[1]["chosen"])
        self.assertTrue(diag["stages"][0]["would_bind"])

    async def test_rebind_clears_cooldown_and_forces_resolve(self):
        g = ITEM["guid"]
        app._CHART_FAILED_TS[g] = 9e18
        app._CHART_FAIL_LEVEL[g] = "dead"
        called = {}

        async def resolve(guid, force=False):
            called["force"] = force
            self.assertNotIn(guid, app._CHART_FAILED_TS)

        body = json_body({"guid": g})
        with patch.dict(chart_cache._index, {g: ITEM}), \
                patch.object(app, "resolve_chart", side_effect=resolve), \
                patch.object(app, "_chart_resource_status", return_value={"state": "ready"}), \
                patch.object(app.store, "get_title_by_guid", return_value={"lines": {"bf::m": [1, 2, 3]}}):
            r = await app.ext_probe_rebind(body)
        self.assertTrue(called["force"])
        self.assertEqual(r["data"], {"state": "ready", "lines": {"bf::m": 3}})
        self.assertNotIn(g, app._CHART_FAIL_LEVEL)

    async def test_empty_query(self):
        r = await app.ext_probe(Request({"type": "http", "method": "GET", "path": "/",
                                         "query_string": b"", "headers": [], "app": app.app}))
        self.assertEqual(r["code"], 400)


if __name__ == "__main__":
    unittest.main()
