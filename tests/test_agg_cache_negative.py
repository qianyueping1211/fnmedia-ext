"""custom: 聚合搜索空结果不缓存；快源按软超时分桶，2s 预绑定结果不被 6s 绑定复用。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402


class AggCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        app._AGG_CACHE.clear()

    async def test_empty_result_is_not_cached(self):
        calls = []

        async def inner(keyword, maxn, fast_only, soft_timeout, *a, **k):
            calls.append(soft_timeout)
            return [] if len(calls) == 1 else [{"guid": "x", "title": keyword}]

        with patch.object(app, "_" + "_aggregate_briefs_inner", side_effect=inner), \
                patch.object(app.store, "remember_merged"):
            self.assertEqual(await app._aggregate_briefs("交换生活的我们", fast_only=True, soft_timeout=6.0), [])
            got = await app._aggregate_briefs("交换生活的我们", fast_only=True, soft_timeout=6.0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(got[0]["guid"], "x")

    async def test_fast_buckets_by_soft_timeout(self):
        calls = []

        async def inner(keyword, maxn, fast_only, soft_timeout, *a, **k):
            calls.append(soft_timeout)
            return [{"guid": f"g{soft_timeout}", "title": keyword}]

        with patch.object(app, "_" + "_aggregate_briefs_inner", side_effect=inner), \
                patch.object(app.store, "remember_merged"):
            await app._aggregate_briefs("片", fast_only=True, soft_timeout=2.0)
            got = await app._aggregate_briefs("片", fast_only=True, soft_timeout=6.0)
            again = await app._aggregate_briefs("片", fast_only=True, soft_timeout=6.0)
        self.assertEqual(calls, [2.0, 6.0])
        self.assertEqual(got[0]["guid"], "g6.0")
        self.assertEqual(again[0]["guid"], "g6.0")


if __name__ == "__main__":
    unittest.main()


class AutoRebindTests(unittest.IsolatedAsyncioTestCase):
    ITEM = {"guid": "c" * 32, "title": "交换生活的我们", "year": "2026", "cat": "variety"}

    def setUp(self):
        app._AUTO_REBIND_TS.clear()
        app._AUTO_REBIND_FUT.clear()

    async def test_auto_rebind_binds_once_and_rate_limits(self):
        g = self.ITEM["guid"]
        app._CHART_FAILED_TS[g] = 9e18
        calls, published = [], []

        async def agg(title, maxn=None, **kw):
            calls.append(kw)
            return [{"title": "交换生活的我们", "year": "2026", "lines": {"bf::m": [{}]}}]

        from charts import chart_cache
        with patch.dict(chart_cache._index, {g: self.ITEM}), \
                patch.object(app, "_aggregate_briefs", side_effect=agg), \
                patch.object(app.store, "get_title_by_guid", return_value=None), \
                patch.object(app, "_publish_chart_binding", side_effect=lambda *a: published.append(a)), \
                patch.object(app, "schedule_prewarm_title"):
            fut = app._auto_rebind(g)
            self.assertIs(app._auto_rebind(g), fut)  # 在途复用
            await fut
            self.assertIsNone(app._auto_rebind(g))  # 5 分钟内不再重复
        self.assertEqual(calls, [{"refresh": True}])
        self.assertEqual(len(published), 1)
        self.assertNotIn(g, app._CHART_FAILED_TS)
