"""custom: 热播库根直接陈列榜单海报，不插入取自海量库的视频分类目录。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import client as clientmod  # noqa: E402

CARD = {"guid": "c" * 32, "type": "TV", "title": "热播剧"}
FC = [{"guid": "fine", "type": "Directory", "title": "欧美剧"}]


def req():
    return Request({"type": "http", "method": "POST", "path": "/v/api/v1/item/list",
                    "query_string": b"", "headers": [], "app": app.app, "state": {}})


class HotLibTests(unittest.IsolatedAsyncioTestCase):
    async def run_list(self, cfg_extra, catalog_on=True):
        cfg = dict(app.config.get(), **cfg_extra)
        guid = app.HOT_LIB_GUIDS.get("tv") or next(iter(app.CHART_GUID_CAT))
        with patch.object(app.config, "get", return_value=cfg), \
                patch.object(app, "charts_enabled", return_value=True), \
                patch.object(app, "catalog_enabled", return_value=catalog_on), \
                patch.object(app, "_viewer_can_open_lib", return_value=True), \
                patch.object(app.chart_cache, "stale", return_value=False), \
                patch.object(app, "_chart_rows_all", return_value=[dict(CARD)]), \
                patch.object(app, "_fine_category_cards", return_value=list(FC)):
            r = await app._item_list_impl(req(), {}, guid, clientmod.Client(kind="web"), "")
        return json.loads(r.body)["data"]["list"]

    async def test_hot_root_lists_chart_posters_by_default(self):
        rows = await self.run_list({})
        self.assertEqual([r["title"] for r in rows], ["热播剧"])

    async def test_switch_restores_upstream_categories_only_when_catalog_on(self):
        self.assertEqual([r["title"] for r in await self.run_list({"hot_fine_categories": True})], ["欧美剧"])
        self.assertEqual([r["title"] for r in await self.run_list({"hot_fine_categories": True}, catalog_on=False)],
                         ["热播剧"])


if __name__ == "__main__":
    unittest.main()


class HotLibSwitchUiTests(unittest.IsolatedAsyncioTestCase):
    def test_admin_page_has_switch_and_hint(self):
        import admin_ui
        html = admin_ui.ADMIN_HTML
        self.assertIn('id="hotFineCats"', html)
        self.assertIn('id="hotFineHint"', html)
        self.assertIn("hot_fine_categories:", html)

    async def test_config_api_accepts_switch_as_bool(self):
        import json as _json
        body = _json.dumps({"hot_fine_categories": 1}).encode()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}
        rq = Request({"type": "http", "method": "POST", "path": "/v/api/ext/config",
                      "query_string": b"", "headers": [], "app": app.app}, receive)
        saved = {}
        with patch.object(app.config, "save", side_effect=lambda p: saved.update(p)):
            await app.ext_set_config(rq)
        self.assertIs(saved.get("hot_fine_categories"), True)
