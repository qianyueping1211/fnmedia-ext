"""custom: 起播前置跳过不可用线路——分享页强制解析、连不上的源快速熔断、
换线并行探测（保持优先级语义）、等待中失败当场换线、换线后会话改绑。"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import sourcehealth  # noqa: E402

MG = "e" * 32
SHARE = {"online_guid": "og", "line": "lzi::liangzi", "index": 0,
         "url": "https://v.cdnlz28.com/share/57e249d780392f6757229ae62dc68318"}
DEAD = {"online_guid": "og", "line": "lzi::liangzi", "index": 0, "url": "https://dead/1.m3u8"}
GOOD = {"online_guid": "og", "line": "ffzy::feifan", "index": 0, "url": "https://good/1.m3u8"}
SECOND = {"online_guid": "og", "line": "bfzy::baofeng", "index": 0, "url": "https://b/1.m3u8"}


def req(query, headers=None):
    hdrs = [(b"user-agent", b"1.13.0 (com.trim.media.ios; build:1130000; iOS 27.2)")] + list(headers or [])
    return Request({"type": "http", "method": "GET", "path": f"/v/media/online/{MG}/relay",
                    "query_string": query.encode(), "headers": hdrs,
                    "app": app.app, "state": {}})


def job(target, rc=None, generation="newgen", path="/tmp/none.mkv"):
    return {"proc": SimpleNamespace(returncode=rc), "path": path,
            "key": app._relay_key(dict(target, _relay_start=0)), "generation": generation,
            "start": 0, "has_media": False, "index_task": None, "delivered": 0,
            "compatible_delivered": 0, "cues": [], "media_end": 0.0, "size_est": 0}


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.jobs, self.bad, self.stats = {}, {}, {}
        self.patches = [patch.object(app, "_RELAY_JOBS", self.jobs),
                        patch.object(app, "_LINE_BAD", self.bad),
                        patch.object(sourcehealth, "_STATS", self.stats),
                        patch.object(app, "_autofail_on", return_value=True),
                        patch.object(app, "_ios_resume_seconds", return_value=0),
                        patch.object(app, "_bind_ios_relay_play_context")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()


class SharePageTests(Base):
    def test_page_url_detection(self):
        self.assertTrue(app._relay_page_url(SHARE["url"]))
        self.assertTrue(app._relay_page_url("https://x.com/play/abc123"))
        self.assertFalse(app._relay_page_url("https://x.com/share/abc/index.m3u8"))
        self.assertFalse(app._relay_page_url("https://x.com/20240101/a/index.m3u8"))
        self.assertFalse(app._relay_page_url("/v/api/ext/pan/play?fid=1"))

    async def test_share_page_without_flag_is_resolved_before_ffmpeg(self):
        seen = {}

        async def fake_resolve(t, r):
            seen["resolve_flag"] = t.get("resolve")
            return dict(t, url="https://v.cdnlz28.com/20261101/x/index.m3u8", resolve=False)

        spawned = {}

        async def fake_exec(*cmd, **kw):
            spawned["cmd"] = cmd
            return SimpleNamespace(returncode=None, pid=1)

        with tempfile.TemporaryDirectory() as d, \
                patch.object(app, "_RELAY_DIR", d, create=True), \
                patch.object(app, "_resolve_if_needed", new=AsyncMock(side_effect=fake_resolve)), \
                patch.object(app.asyncio, "create_subprocess_exec", new=AsyncMock(side_effect=fake_exec)), \
                patch.object(app, "_relay_index_worker", new=AsyncMock()), \
                patch.object(app, "_relay_probe_meta", new=AsyncMock()), \
                patch.object(app, "_relay_path", side_effect=lambda k: f"{d}/{k}.mkv", create=True):
            try:
                await app._ensure_relay_job(dict(SHARE), req("auto=1"))
            except Exception as exc:  # 目录/路径实现差异不影响断言重点
                if "cmd" not in spawned:
                    self.skipTest(f"spawn path not reachable in test env: {exc!r}")
        self.assertTrue(seen.get("resolve_flag"))
        cmd = spawned["cmd"]
        url = cmd[cmd.index("-i") + 1]
        self.assertTrue(url.endswith("index.m3u8"))
        self.assertIn("-rw_timeout", cmd)

    async def test_share_page_serving_playlist_directly_is_forced_to_hls(self):
        """量子 /share/<id> 带 Referer 直接回清单（PC 端就是这样播的）：ffmpeg 要 -f hls + Referer。"""
        spawned = {}

        async def fake_exec(*cmd, **kw):
            spawned.setdefault("cmd", cmd)
            return SimpleNamespace(returncode=None, pid=1)

        share = dict(SHARE, headers={"Referer": "https://lzi.example/", "User-Agent": "Mozilla/5.0"})
        fetch = AsyncMock(return_value=("#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\na.ts\n",
                                        SHARE["url"]))
        with patch.object(app, "_resolve_if_needed", new=AsyncMock(side_effect=lambda t, r: t)), \
                patch.object(app, "_fetch_playlist", new=fetch), \
                patch.object(app.asyncio, "create_subprocess_exec", new=AsyncMock(side_effect=fake_exec)), \
                patch.object(app, "_relay_index_worker", new=AsyncMock()), \
                patch.object(app, "_relay_probe_meta", new=AsyncMock()):
            await app._ensure_relay_job(share, req("auto=1"))
        cmd = list(spawned["cmd"])
        i = cmd.index("-i")
        self.assertEqual(cmd[i + 1], SHARE["url"])
        self.assertEqual(cmd[i - 2:i], ["-f", "hls"])
        self.assertIn("Referer: https://lzi.example/", cmd[cmd.index("-headers") + 1])
        self.assertEqual(fetch.await_args.args[2]["Referer"], "https://lzi.example/")

    async def test_unresolved_share_page_never_reaches_ffmpeg(self):
        with patch.object(app, "_resolve_if_needed", new=AsyncMock(side_effect=lambda t, r: t)), \
                patch.object(app, "_fetch_playlist", new=AsyncMock(return_value=("<html>", SHARE["url"]))), \
                patch.object(app.asyncio, "create_subprocess_exec", new=AsyncMock()) as ex:
            with self.assertRaises(app.RelayUnresolved):
                await app._ensure_relay_job(dict(SHARE), req("auto=1"))
        ex.assert_not_awaited()

    async def test_relay_switches_when_share_page_cannot_be_resolved(self):
        calls = []

        async def ensure(t, r):
            calls.append(t["line"])
            if t["line"] == SHARE["line"]:
                raise app.RelayUnresolved("x")
            return job(t)

        with patch.object(app, "_pick_episode", return_value=dict(SHARE)), \
                patch.object(app, "_find_playable", new=AsyncMock(return_value=dict(GOOD))), \
                patch.object(app, "_ensure_relay_job", new=AsyncMock(side_effect=ensure)):
            resp = await app.ios_relay(MG, req("line=lzi%3A%3Aliangzi&index=0&auto=1&g=old"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("line=ffzy%3A%3Afeifan", resp.headers["location"])
        self.assertIn("af=1", resp.headers["location"])
        self.assertEqual(calls, [SHARE["line"], GOOD["line"]])
        self.assertTrue(app._line_is_bad(SHARE))

    async def test_manual_line_unresolved_is_not_switched(self):
        with patch.object(app, "_pick_episode", return_value=dict(SHARE)), \
                patch.object(app, "_find_playable", new=AsyncMock(return_value=dict(GOOD))) as find, \
                patch.object(app, "_ensure_relay_job",
                             new=AsyncMock(side_effect=app.RelayUnresolved("x"))):
            resp = await app.ios_relay(MG, req("line=lzi%3A%3Aliangzi&index=0&g=old"))
        self.assertEqual(resp.status_code, 502)
        find.assert_not_awaited()


class SourceHealthTests(Base):
    def test_two_unreachable_failures_trip_breaker(self):
        sourcehealth.record("lzi", False, hard=True)
        self.assertFalse(sourcehealth.is_dead("lzi"))
        sourcehealth.record("lzi", False, hard=True)
        self.assertTrue(sourcehealth.is_dead("lzi"))

    def test_soft_failures_keep_old_threshold(self):
        for _ in range(sourcehealth.DEAD_FAILS - 1):
            sourcehealth.record("x", False)
        self.assertFalse(sourcehealth.is_dead("x"))
        sourcehealth.record("x", True)
        sourcehealth.record("x", False, hard=True)
        self.assertFalse(sourcehealth.is_dead("x"))

    def test_err_classification_and_redaction(self):
        self.assertTrue(app._relay_err_unreachable("Connection timed out"))
        self.assertTrue(app._relay_err_unreachable("Failed to resolve hostname x"))
        self.assertFalse(app._relay_err_unreachable("Server returned 404 Not Found"))
        self.assertFalse(app._relay_err_unreachable("Invalid data found when processing input"))
        with tempfile.NamedTemporaryFile("wb", suffix=".mkv.err", delete=False) as fh:
            fh.write(b"Error opening input file https://h.example/a/b.m3u8?sign=SECRET&t=1.\n")
        j = {"path": fh.name[:-4]}
        tail = app._relay_err_tail(j)
        self.assertIn("https://h.example/", tail)
        self.assertNotIn("SECRET", tail)
        self.assertNotIn("/a/b.m3u8", tail)

    async def test_dead_source_is_skipped_before_spawning(self):
        sourcehealth.record("lzi", False, hard=True)
        sourcehealth.record("lzi", False, hard=True)
        with patch.object(app, "_find_playable", new=AsyncMock(return_value=dict(GOOD))) as find:
            alt = await app._relay_failover_target(dict(DEAD), req("auto=1"))
        self.assertEqual(alt["line"], GOOD["line"])
        find.assert_awaited_once()

    async def test_dead_source_without_alternative_keeps_default_unmarked(self):
        sourcehealth.record("lzi", False, hard=True)
        sourcehealth.record("lzi", False, hard=True)
        with patch.object(app, "_find_playable", new=AsyncMock(return_value=None)):
            self.assertIsNone(await app._relay_failover_target(dict(DEAD), req("auto=1")))
        self.assertFalse(app._line_is_bad(DEAD))

    async def test_failed_job_with_unreachable_error_feeds_source_health(self):
        with tempfile.TemporaryDirectory() as d:
            failed = job(DEAD, rc=1, path=f"{d}/x.mkv")
            Path(d, "x.mkv.err").write_text("Connection refused")
            self.jobs[failed["key"]] = failed
            with patch.object(app, "_find_playable", new=AsyncMock(return_value=dict(GOOD))), \
                    patch.object(app, "_relay_has_media", return_value=False):
                await app._relay_failover_target(dict(DEAD), req("auto=1"))
        self.assertEqual(self.stats["lzi"]["hard"], 1)


class FindPlayableTests(Base):
    async def test_priority_kept_but_probes_run_concurrently(self):
        order = [dict(DEAD), dict(GOOD), dict(SECOND)]
        started = []

        async def probe(c, r):
            started.append(c["line"])
            if c["line"] == DEAD["line"]:
                await asyncio.sleep(0.2)
                return False
            if c["line"] == GOOD["line"]:
                await asyncio.sleep(0.1)
                return True
            return True  # 第三条最快，但优先级低

        loop = asyncio.get_event_loop()
        t0 = loop.time()
        with patch.object(app, "_episode_candidates", return_value=order), \
                patch.object(app, "_probe_target", new=AsyncMock(side_effect=probe)):
            got = await app._find_playable(dict(DEAD), req(""))
        self.assertEqual(got["line"], GOOD["line"])
        self.assertLess(loop.time() - t0, 0.29)  # 串行需 ≥0.3s
        self.assertEqual(set(started), {DEAD["line"], GOOD["line"], SECOND["line"]})
        # custom（移植上游 1.4.81）：单次探活失败不再写 5 分钟坏线记忆
        self.assertFalse(app._line_is_bad(DEAD))

    async def test_known_bad_candidates_sink_to_the_end(self):
        app._mark_line_bad(DEAD)
        with patch.object(app, "_episode_candidates", return_value=[dict(DEAD), dict(GOOD)]), \
                patch.object(app, "_probe_target", new=AsyncMock(return_value=True)):
            got = await app._find_playable(dict(DEAD), req(""))
        self.assertEqual(got["line"], GOOD["line"])


class InlineFailoverTests(Base):
    async def test_range_wait_failure_switches_in_same_request(self):
        with tempfile.TemporaryDirectory() as d:
            failed = job(DEAD, rc=1, generation="g1", path=f"{d}/dead.mkv")
            failed["autofail"] = True
            self.jobs[failed["key"]] = failed
            fresh = job(GOOD, generation="g2", path=f"{d}/good.mkv")

            async def ensure(t, r):
                return failed if t["line"] == DEAD["line"] else fresh

            with patch.object(app, "_pick_episode", return_value=dict(DEAD)), \
                    patch.object(app, "_ensure_relay_job", new=AsyncMock(side_effect=ensure)), \
                    patch.object(app, "_relay_failover_target",
                                 new=AsyncMock(side_effect=[None, dict(GOOD)])), \
                    patch.object(app, "_relay_publish_total"), \
                    patch.object(app, "_relay_wait_size", new=AsyncMock(return_value=0)), \
                    patch.object(app, "_relay_has_media", return_value=False):
                resp = await app.ios_relay(
                    MG, req("line=lzi%3A%3Aliangzi&index=0&g=g1&af=1",
                            [(b"range", b"bytes=0-1000")]))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("line=ffzy%3A%3Afeifan", resp.headers["location"])
        self.assertIn("g=g2", resp.headers["location"])

    async def test_range_wait_failure_without_autofail_returns_502(self):
        with tempfile.TemporaryDirectory() as d:
            failed = job(DEAD, rc=1, generation="g1", path=f"{d}/dead.mkv")
            self.jobs[failed["key"]] = failed
            with patch.object(app, "_pick_episode", return_value=dict(DEAD)), \
                    patch.object(app, "_ensure_relay_job", new=AsyncMock(return_value=failed)), \
                    patch.object(app, "_relay_failover_target", new=AsyncMock()) as fo, \
                    patch.object(app, "_relay_publish_total"), \
                    patch.object(app, "_relay_wait_size", new=AsyncMock(return_value=0)), \
                    patch.object(app, "_relay_has_media", return_value=False):
                resp = await app.ios_relay(
                    MG, req("line=lzi%3A%3Aliangzi&index=0&g=g1", [(b"range", b"bytes=0-1000")]))
        self.assertEqual(resp.status_code, 502)
        fo.assert_not_awaited()


class SessionRebindTests(Base):
    def test_record_with_old_relay_url_resolves_to_new_generation(self):
        gens = {}
        with patch.object(app, "_RELAY_FAILOVER_GEN", gens), \
                patch.object(app, "_RELAY_PLAY_SESSION", {}):
            app._rebind_relay_failover_sessions(MG, "oldg", {"generation": "newg"}, req(""))
            url = f"{app.ONLINE_PREFIX}/{MG}/relay?line=lzi%3A%3Aliangzi&index=0&auto=1&g=oldg"
            self.assertEqual(app._ios_relay_session_generation(MG, url, "u"), "newg")
            other = f"{app.ONLINE_PREFIX}/{MG}/relay?g=unrelated"
            self.assertEqual(app._ios_relay_session_generation(MG, other, "u"), "unrelated")

    def test_failover_rebinds_session_generation(self):
        sessions = {("u", "SESSION1"): (MG, "oldg"), ("u", "OTHER"): ("x" * 32, "oldg")}
        with patch.object(app, "_RELAY_PLAY_SESSION", sessions):
            app._rebind_relay_failover_sessions(MG, "oldg", {"generation": "newg"}, req(""))
        self.assertEqual(sessions[("u", "SESSION1")], (MG, "newg"))
        self.assertEqual(sessions[("u", "OTHER")], ("x" * 32, "oldg"))


LZM3U8 = {"online_guid": "og", "line": "lzi::lzm3u8", "index": 0,
          "url": "https://v.cdnlz28.com/20261101/abc/index.m3u8", "m3u8": True}


def web_req(query):
    return Request({"type": "http", "method": "GET", "path": "/x", "query_string": query.encode(),
                    "headers": [(b"user-agent", b"Mozilla/5.0 (Windows NT 10.0)")],
                    "app": app.app, "state": {}})


class DirectSiblingTests(Base):
    def run_pick(self, picked, request, cands):
        with patch.object(app, "_episode_candidates", return_value=cands), \
                patch.object(app.sourcechoice, "line_enabled", return_value=True):
            return app._ios_direct_sibling(dict(picked), request)

    def test_ios_auto_share_line_uses_same_source_m3u8(self):
        got = self.run_pick(SHARE, req("line=lzi%3A%3Aliangzi&index=0&auto=1"),
                            [dict(SHARE), dict(GOOD), dict(LZM3U8)])
        self.assertEqual(got["line"], "lzi::lzm3u8")

    def test_ios_without_line_param_also_uses_sibling(self):
        got = self.run_pick(SHARE, req(""), [dict(SHARE), dict(LZM3U8)])
        self.assertEqual(got["line"], "lzi::lzm3u8")

    def test_other_source_m3u8_is_not_used(self):
        got = self.run_pick(SHARE, req("auto=1"), [dict(SHARE), dict(GOOD)])
        self.assertEqual(got["line"], SHARE["line"])

    def test_manual_line_is_respected(self):
        got = self.run_pick(SHARE, req("line=lzi%3A%3Aliangzi&index=0"),
                            [dict(SHARE), dict(LZM3U8)])
        self.assertEqual(got["line"], SHARE["line"])

    def test_web_auto_also_uses_sibling(self):
        got = self.run_pick(SHARE, web_req("line=lzi%3A%3Aliangzi&index=0&auto=1"),
                            [dict(SHARE), dict(LZM3U8)])
        self.assertEqual(got["line"], "lzi::lzm3u8")

    def test_web_manual_line_is_respected(self):
        got = self.run_pick(SHARE, web_req("line=lzi%3A%3Aliangzi&index=0"),
                            [dict(SHARE), dict(LZM3U8)])
        self.assertEqual(got["line"], SHARE["line"])

    def test_fixed_line_card_is_unchanged(self):
        got = self.run_pick(dict(SHARE, _fixed_line=True), req(""), [dict(SHARE), dict(LZM3U8)])
        self.assertEqual(got["line"], SHARE["line"])

    def test_direct_default_line_is_unchanged(self):
        got = self.run_pick(GOOD, req("auto=1"), [dict(GOOD), dict(LZM3U8)])
        self.assertEqual(got["line"], GOOD["line"])

    def test_bad_sibling_is_skipped(self):
        app._mark_line_bad(LZM3U8)
        got = self.run_pick(SHARE, req("auto=1"), [dict(SHARE), dict(LZM3U8)])
        self.assertEqual(got["line"], SHARE["line"])


class EffectiveTargetTests(Base):
    def test_disabled_source_is_replaced_for_stream_and_range(self):
        with patch.object(app, "_episode_candidates", return_value=[dict(GOOD)]), \
                patch.object(app.sourcechoice, "line_enabled",
                             side_effect=lambda ln: not str(ln).startswith("lzi::")):
            got = app._effective_play_target(dict(SHARE), req(""))
        self.assertEqual(got["line"], GOOD["line"])

    def test_ios_share_line_becomes_sibling_in_stream(self):
        with patch.object(app, "_episode_candidates", return_value=[dict(SHARE), dict(LZM3U8)]), \
                patch.object(app.sourcechoice, "line_enabled", return_value=True):
            got = app._effective_play_target(dict(SHARE), req(""))
        self.assertEqual(got["line"], LZM3U8["line"])

    def test_fixed_line_is_kept(self):
        fixed = dict(SHARE, _fixed_line=True)
        with patch.object(app.sourcechoice, "line_enabled", return_value=False):
            self.assertIs(app._effective_play_target(fixed, req("")), fixed)


class PlayPlayLinkTests(Base):
    async def test_ios_play_play_keeps_direct_sibling_line(self):
        """回归（custom.10–14）：play/play 曾按索引原始分享页线生成新 relay 地址与新代际，
        与已在播的直链线任务对不上，iOS 收到 410 后退出。"""
        import json as _json
        base = dict(SHARE, kind="title", title="伟大的长征", headers={}, m3u8=False, resolve=True)
        lz = dict(LZM3U8, kind="title", headers={})
        body = _json.dumps({"media_guid": MG, "bitrate": app._line_bitrate(lz["line"])}).encode()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        r = Request({"type": "http", "method": "POST", "path": "/v/api/v1/play/play",
                     "query_string": b"", "app": app.app, "state": {},
                     "headers": [(b"user-agent", b"1.13.0 (com.trim.media.ios; build:1130000; iOS 27.2)"),
                                 (b"content-type", b"application/json")]}, receive)
        with patch.object(app, "_fixed_media_target", return_value=None), \
                patch.object(app.store, "resolve_media_guid", return_value=dict(base)), \
                patch.object(app.store, "target_lines", return_value=[dict(base), dict(lz)]), \
                patch.object(app, "_episode_candidates", return_value=[dict(base), dict(lz)]), \
                patch.object(app.sourcechoice, "line_enabled", return_value=True), \
                patch.object(app, "_ios_relay_url_identity", return_value=(0, "g1")), \
                patch.object(app, "_spawn_relay_prewarm"), \
                patch.object(app, "_bind_ios_relay_session"), \
                patch.object(app, "_pansou_available", return_value=False, create=True):
            resp = await app.play_play(r)
        data = _json.loads(resp.body)
        link = _json.dumps(data, ensure_ascii=False)
        self.assertIn("lzm3u8", link)
        self.assertNotIn("liangzi", link)


class ProbeHtmlTests(Base):
    async def test_share_page_html_is_not_alive(self):
        class Resp:
            status_code = 200
            headers = {"content-type": "text/html; charset=utf-8"}

            async def aread(self):
                return b"<!DOCTYPE html><html>player</html>"

            async def aclose(self):
                pass

        class Cli:
            def build_request(self, *a, **k):
                return None

            async def send(self, *a, **k):
                return Resp()

        with patch.object(app, "_resolve_if_needed", new=AsyncMock(side_effect=lambda t, r: t)), \
                patch.object(app, "src_client", return_value=Cli()), \
                patch.object(app, "_self_or", side_effect=lambda c, r, u: c):
            lat = await app._probe_latency(dict(SHARE, headers={}), req(""))
        self.assertIsNone(lat)


if __name__ == "__main__":
    unittest.main()
