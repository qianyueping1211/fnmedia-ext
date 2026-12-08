"""custom: 海量库冷片不进详情页直接起播时，补一次详情页同款后台绑定。"""
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import catalog as catmod  # noqa: E402

G = "c" * 32


class KickTests(unittest.TestCase):
    def setUp(self):
        app._CAT_MG_CACHE.clear()
        app._CAT_KICK_AT.clear()

    def run_kick(self, *, chart=False, lines=None):
        mg = app.media_guid(G)
        sk = app.catalog._scope_key(catmod.AGG_SCOPE, "movie")
        dense = {sk: [{"guid": G, "title": "冷片"}]}
        with patch.object(app.catalog, "_dense", dense), \
                patch.object(app.store, "online_guid_by_media", return_value=None), \
                patch.object(app.store, "get_title_by_guid", return_value=({"lines": lines} if lines else None)), \
                patch.object(app.chart_cache, "is_chart_guid", return_value=chart), \
                patch.object(app, "_start_folder_bind") as sb:
            r = app._kick_catalog_bind(mg)
            r2 = app._kick_catalog_bind(mg)  # 3 秒内去抖
        return r, r2, sb

    def test_cold_catalog_title_starts_folder_bind(self):
        r, r2, sb = self.run_kick()
        self.assertTrue(r); self.assertFalse(r2)
        sb.assert_called_once_with(G)

    def test_chart_or_already_lined_not_kicked(self):
        self.assertFalse(self.run_kick(chart=True)[0])
        app._CAT_KICK_AT.clear()
        self.assertFalse(self.run_kick(lines={"a::b": [1]})[0])

    def test_unknown_mg_noop(self):
        with patch.object(app.store, "online_guid_by_media", return_value=None), \
                patch.object(app.catalog, "_dense", {}), \
                patch.object(app, "_start_folder_bind") as sb:
            self.assertFalse(app._kick_catalog_bind("f" * 32))
            sb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
