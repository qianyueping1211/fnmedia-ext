"""custom: iOS relay 自动起播故障切换——默认线失效时换线并重定向，不再 410 死循环。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402

MG = "d" * 32
DEAD = {"online_guid": "og", "line": "lzi::liangzi", "index": 0, "url": "https://dead/1.m3u8"}
GOOD = {"online_guid": "og", "line": "ffzy::feifan", "index": 0, "url": "https://good/1.m3u8"}


def req(query):
    return Request({"type": "http", "method": "GET", "path": f"/v/media/online/{MG}/relay",
                    "query_string": query.encode(), "headers": [(b"user-agent", b"fnmedia iOS")],
                    "app": app.app, "state": {}})


def job(target, rc=None, generation="newgen"):
    return {"proc": SimpleNamespace(returncode=rc), "path": "/tmp/none.mkv",
            "key": app._relay_key(dict(target, _relay_start=0)), "generation": generation,
            "start": 0, "has_media": False, "index_task": None}


class RelayFailoverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.jobs = {}
        self.bad = {}
        self.patches = [patch.object(app, "_RELAY_JOBS", self.jobs),
                        patch.object(app, "_LINE_BAD", self.bad),
                        patch.object(app, "_autofail_on", return_value=True),
                        patch.object(app, "_ios_resume_seconds", return_value=0),
                        patch.object(app, "_bind_ios_relay_play_context")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    async def test_failed_default_line_switches_and_redirects(self):
        failed = job(DEAD, rc=1)
        self.jobs[failed["key"]] = failed
        with patch.object(app, "_pick_episode", return_value=dict(DEAD)), \
                patch.object(app, "_find_playable", new=AsyncMock(return_value=dict(GOOD))) as find, \
                patch.object(app, "_ensure_relay_job", new=AsyncMock(side_effect=lambda t, r: job(t))):
            resp = await app.ios_relay(MG, req("line=lzi%3A%3Aliangzi&index=0&auto=1&start=0&g=oldgen"))
        self.assertEqual(resp.status_code, 302)
        location = resp.headers["location"]
        self.assertIn("line=ffzy%3A%3Afeifan", location)
        self.assertIn("g=newgen", location)
        find.assert_awaited_once()
        self.assertTrue(app._line_is_bad(DEAD))
        self.assertNotIn(failed["key"], self.jobs)

    async def test_known_bad_line_switches_without_waiting_for_ffmpeg(self):
        app._mark_line_bad(DEAD)
        with patch.object(app, "_pick_episode", return_value=dict(DEAD)), \
                patch.object(app, "_find_playable", new=AsyncMock(return_value=dict(GOOD))), \
                patch.object(app, "_ensure_relay_job", new=AsyncMock(side_effect=lambda t, r: job(t))) as ensure:
            resp = await app.ios_relay(MG, req("line=lzi%3A%3Aliangzi&index=0&auto=1&start=0&g=oldgen"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(ensure.await_args.args[0]["line"], "ffzy::feifan")

    async def test_manual_line_without_auto_is_not_switched(self):
        failed = job(DEAD, rc=1)
        self.jobs[failed["key"]] = failed
        with patch.object(app, "_pick_episode", return_value=dict(DEAD)), \
                patch.object(app, "_find_playable", new=AsyncMock(return_value=dict(GOOD))) as find, \
                patch.object(app, "_ensure_relay_job", new=AsyncMock(side_effect=lambda t, r: job(t))):
            resp = await app.ios_relay(MG, req("line=lzi%3A%3Aliangzi&index=0&start=0&g=oldgen"))
        find.assert_not_awaited()
        self.assertEqual(resp.status_code, 410)

    async def test_healthy_running_line_is_untouched(self):
        running = job(DEAD, rc=None, generation="samegen")
        self.jobs[running["key"]] = running
        with patch.object(app, "_find_playable", new=AsyncMock()) as find:
            self.assertIsNone(await app._relay_failover_target(dict(DEAD), req("auto=1")))
        find.assert_not_awaited()

    async def test_no_alternative_keeps_original_line(self):
        app._mark_line_bad(DEAD)
        with patch.object(app, "_find_playable", new=AsyncMock(return_value=None)):
            self.assertIsNone(await app._relay_failover_target(dict(DEAD), req("auto=1")))


if __name__ == "__main__":
    unittest.main()
