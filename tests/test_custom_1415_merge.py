"""custom：合并上游 1.4.15 时保留的自定义约束。

- 「翻页即预热」线路墙预绑定（搜索预热）默认关闭；
- 列表深翻预取只领先一窗；
- 新 JSONL dense 快照：恢复时跨源同名去重、记录 coarse_mode，旧口径大类作废。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import catalog


def _briefs(n, start=0):
    return [{"guid": f"g{i}", "title": f"片{i}", "year": 2024}
            for i in range(start, start + n)]


class LookaheadOneWindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_window_prefetches_one_window_ahead(self):
        lib = catalog.Catalog()
        cat = catalog.CATS[0]
        lib._dense[lib._scope_key(catalog.AGG_SCOPE, cat)] = _briefs(60)
        with mock.patch.object(lib, "pagecount", return_value=100), \
                mock.patch.object(lib, "prefetch_to") as pf:
            await lib.get_window(cat, 40, 20)
        self.assertEqual(pf.call_args[0][1], 40 + 20 * 2)


class DenseSnapshotTests(unittest.TestCase):
    def test_register_dense_dedupes_cross_source_titles(self):
        lib = catalog.Catalog()
        rows = [{"guid": "a", "title": "空枪", "year": 2026},
                {"guid": "b", "title": "空枪", "year": 2026},
                {"guid": "c", "title": "别的", "year": 2026}]
        lib._register_dense("agg:x", rows, {})
        self.assertEqual([b["guid"] for b in lib._dense["agg:x"]], ["a", "c"])
        self.assertEqual(len(lib._seen_titles["agg:x"]), 2)

    def test_jsonl_header_carries_coarse_mode_and_stale_coarse_dropped(self):
        lib = catalog.Catalog()
        coarse = sorted(catalog._coarse_agg_keys(lib))[0]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "dense.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps({"updated": 0, "scanned": {}}) + "\n")
                f.write(json.dumps([coarse, _briefs(3)]) + "\n")
                f.write(json.dumps(["agg:leaf", _briefs(2)]) + "\n")
            with mock.patch.object(lib, "_dense_path", return_value=path):
                lib._load_dense()
            self.assertNotIn(coarse, lib._dense)
            self.assertIn("agg:leaf", lib._dense)

            lib2 = catalog.Catalog()
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps({"updated": 0, "scanned": {},
                                    "coarse_mode": catalog.COARSE_MODE}) + "\n")
                f.write(json.dumps([coarse, _briefs(3)]) + "\n")
            with mock.patch.object(lib2, "_dense_path", return_value=path):
                lib2._load_dense()
            self.assertIn(coarse, lib2._dense)


class WallWarmGateTests(unittest.TestCase):
    def test_wall_warm_off_by_default(self):
        import app as appmod
        with mock.patch.object(appmod.config, "get", return_value={}):
            self.assertFalse(appmod._wall_warm_on())
        with mock.patch.object(appmod.config, "get",
                               return_value={"wall_warm_enabled": True}):
            self.assertTrue(appmod._wall_warm_on())

    def test_callsites_are_gated(self):
        src = (Path(__file__).resolve().parents[1] / "proxy" / "app.py").read_text(
            encoding="utf-8")
        import re
        calls = [m.start() for m in re.finditer(r"\n\s+_wall_warm_enqueue\(briefs", src)]
        self.assertTrue(calls)
        for pos in calls:
            prev = src[:pos].rstrip().splitlines()[-1]
            self.assertIn("_wall_warm_on()", prev)


if __name__ == "__main__":
    unittest.main()
