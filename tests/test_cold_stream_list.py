"""custom: 冷资源 stream/list 有界短等、明确 pending/unavailable 状态；菜单只预热默认线。"""
import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import store as sm  # noqa: E402

GUID = "c" * 32


def brief(lines=None, tv=False):
    lines = lines or {"lzi::a": [{"title": "正片", "url": "https://a/1.m3u8", "direct": True}],
                      "ffzy::b": [{"title": "正片", "url": "https://b/1.m3u8", "direct": True}]}
    return {"guid": GUID, "title": "冷片", "year": "2026",
            "type_name": "电视剧" if tv else "电影", "lines": lines}


def request(path=f"/v/api/v1/stream/list/{GUID}"):
    return Request({"type": "http", "method": "GET", "path": path, "query_string": b"",
                    "headers": [], "app": app.app, "state": {}})


class ColdStreamListTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = sm.Store()
        self.store._titles = {}
        self.store._rebuild_index()
        self.resolving = {}
        self.patches = [
            patch.object(app, "store", self.store), patch.object(sm, "store", self.store),
            patch.object(app, "_chart_resolving", self.resolving),
            patch.object(app.chart_cache, "is_chart_guid", return_value=True),
            patch.object(app, "_chart_binding_matches", return_value=True),
            patch.object(app, "_try_local_playback", return_value=None),
            patch.object(app, "_load_t4_detail", return_value=None),
            patch.object(app, "_warm_playlist", new=Mock()),
            patch.object(app, "_CHART_FAIL_LEVEL", {}),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for fut in list(self.resolving.values()):
            if not fut.done():
                fut.cancel()
        for p in reversed(self.patches):
            p.stop()

    def resolver(self, delay, bind=True):
        def start(guid, **kwargs):
            if guid in self.resolving:
                return self.resolving[guid]
            fut = asyncio.get_running_loop().create_future()
            self.resolving[guid] = fut

            async def work():
                await asyncio.sleep(delay)
                if bind:
                    self.store._titles[GUID] = brief()
                    self.store._rebuild_index()
                self.resolving.pop(guid, None)
                fut.set_result(None)
            asyncio.get_running_loop().create_task(work())
            return fut
        return patch.object(app, "start_resolve_chart", side_effect=start)

    async def test_fast_first_match_returns_real_stream_without_pending(self):
        with self.resolver(0.05):
            data = json.loads((await app._stream_list_impl(GUID, request())).body)["data"]
        self.assertNotIn("fnmedia_resource", data)
        self.assertNotEqual(data["files"][0]["file_name"], "加载中.m3u8")

    async def test_slow_source_returns_bounded_pending_placeholder(self):
        with self.resolver(5), patch.object(app, "_COLD_STREAM_WAIT", 0.2):
            started = time.monotonic()
            data = json.loads((await app._stream_list_impl(GUID, request())).body)["data"]
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)
        self.assertEqual(data["fnmedia_resource"]["state"], "pending")
        self.assertEqual(data["fnmedia_resource"]["retry_after_ms"], 800)
        self.assertEqual(data["files"][0]["can_play"], 1)

    async def test_finished_without_source_is_unavailable_and_not_playable(self):
        with self.resolver(0.01, bind=False):
            data = json.loads((await app._stream_list_impl(GUID, request())).body)["data"]
        self.assertEqual(data["fnmedia_resource"]["state"], "unavailable")
        self.assertEqual(data["files"][0]["can_play"], 0)
        self.assertTrue(data["files"][0]["play_error"])

    async def test_resource_state_revision_changes_when_sources_merge(self):
        self.store._titles[GUID] = brief(lines={"lzi::a": [{"title": "1", "url": "https://a/1.m3u8", "direct": True}]})
        self.store._rebuild_index()
        first = app._chart_resource_status(GUID)
        self.store._titles[GUID] = brief()
        self.store._rebuild_index()
        second = app._chart_resource_status(GUID)
        self.assertEqual(first["state"], "ready")
        self.assertNotEqual(first["revision"], second["revision"])


class ResourceRevisionTests(unittest.TestCase):
    def setUp(self):
        self.store = sm.Store()
        self.store._titles = {GUID: brief()}
        self.store._rebuild_index()
        self.patches = [patch.object(app, "store", self.store),
                        patch.object(app, "_chart_resolving", {}),
                        patch.object(app, "_chart_binding_matches", return_value=True),
                        patch.object(app, "_RESOURCE_STATE_TS", {})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_revision_changes_when_url_changes_with_same_names_and_counts(self):
        first = app._chart_resource_status(GUID)["revision"]
        changed = brief()
        changed["lines"]["lzi::a"] = [{"title": "正片", "url": "https://a/NEW.m3u8", "direct": True}]
        self.store._titles = {GUID: changed}
        self.assertNotEqual(app._chart_resource_status(GUID)["revision"], first)

    def test_revision_changes_when_enabled_source_signature_changes(self):
        with patch.object(app, "_visit_source_signature", return_value="sig-a"):
            first = app._chart_resource_status(GUID)["revision"]
        with patch.object(app, "_visit_source_signature", return_value="sig-b"):
            second = app._chart_resource_status(GUID)["revision"]
        self.assertNotEqual(first, second)

    def test_updated_at_only_moves_when_state_or_revision_changes(self):
        from types import SimpleNamespace
        with patch.object(app, "_clock", SimpleNamespace(monotonic=app._clock.monotonic, time=lambda: 1000)):
            first = app._chart_resource_status(GUID)["updated_at"]
        with patch.object(app, "_clock", SimpleNamespace(monotonic=app._clock.monotonic, time=lambda: 2000)):
            self.assertEqual(app._chart_resource_status(GUID)["updated_at"], first)
            self.store._titles = {}
            self.assertEqual(app._chart_resource_status(GUID)["updated_at"], 2000)


class MenuWarmupTests(unittest.IsolatedAsyncioTestCase):
    """评审 §5：打开菜单最多预热默认线路一次，不解析其它线路，手动虚拟线不预热。"""

    async def asyncSetUp(self):
        self.store = sm.Store()
        self.store._titles = {GUID: brief()}
        self.store._rebuild_index()
        self.warm = Mock()
        self.patches = [
            patch.object(app, "store", self.store), patch.object(sm, "store", self.store),
            patch.object(app, "_try_local_playback", return_value=None),
            patch.object(app, "_load_t4_detail", return_value=None),
            patch.object(app, "_warm_playlist", new=self.warm),
            patch.object(app, "_warm_preset_lines", side_effect=AssertionError("菜单不得预热全部线路")),
            patch.object(app, "_race_fastest", side_effect=AssertionError("菜单不得竞速")),
            patch.object(app, "_probe_target", side_effect=AssertionError("菜单不得探测首分片")),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()

    async def test_menu_warms_only_default_line_once(self):
        resp = await app._stream_list_impl(GUID, request())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.warm.call_count, 1)
        warmed_target = self.warm.call_args.args[1]
        self.assertEqual(warmed_target["line"], self.store.best_line(GUID))

    async def test_pansou_fixed_line_is_never_warmed(self):
        guid = app._line_item_guid(GUID, app.PANSOU_LINE, 0)
        with patch.object(app, "_pansou_available", return_value=True):
            await app._stream_list_impl(guid, request(f"/v/api/v1/stream/list/{guid}"))
        self.warm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
