"""custom: 榜单无源时自动强制重绑一次（保底）。

合并上游 1.4.1 后搜索流水线由上游负责（不完整结果只缓存 0.25s），原缓存分桶用例移除。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402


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
