"""custom: 海量聚合跨源同名同年只保留一张卡。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import catalog  # noqa: E402


class TitleDedupeTests(unittest.IsolatedAsyncioTestCase):
    async def test_cross_source_same_title_year_collapsed(self):
        c = catalog.Catalog()
        pages = {
            1: [{"guid": "a1", "title": "嫁金钗", "year": "2026", "remarks": "已完结"},
                {"guid": "a2", "title": "谷雨", "year": "2026"}],
            2: [{"guid": "b1", "title": "嫁金钗", "year": "2026", "remarks": "完结"},
                {"guid": "b2", "title": "谷雨 ", "year": "2026"},
                {"guid": "b3", "title": "谷雨", "year": "2019"}],
        }

        async def gp(cat, p, scope=catalog.AGG_SCOPE):
            return pages.get(p, [])
        with patch.object(c, "get_page", side_effect=gp), \
                patch.object(c, "pagecount", return_value=2):
            await c._extend_dense(catalog.AGG_SCOPE, "x", 10)
        got = [b["guid"] for b in c._dense[c._scope_key(catalog.AGG_SCOPE, "x")]]
        self.assertEqual(got, ["a1", "a2", "b3"])

    def test_dup_key_empty_title(self):
        self.assertEqual(catalog._dup_key({"title": ""}), "")
