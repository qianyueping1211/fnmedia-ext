"""custom: iPhone 不支持的 AAC 规格（如量子片源的 AAC-LTP）——识别、按资源站记住、重启为音频转码。"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
LZ = {"online_guid": "og", "line": "lzi::lzm3u8", "index": 0,
      "url": "https://v.example/1/index.m3u8", "m3u8": True, "_relay_start": 0}


def make_audio(path, profile):
    args = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:a", "aac"]
    if profile == "ltp":
        args += ["-strict", "-2", "-profile:a", "aac_ltp"]
    subprocess.run(args + ["-f", "matroska", path], check=True)


class AudioFixTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fix = {}
        self.jobs = {}
        self.p = [patch.object(app, "_RELAY_AUDIO_FIX", self.fix),
                  patch.object(app, "_RELAY_AUDIO_FIX_PATH", str(Path(self.tmp.name, "fix.json"))),
                  patch.object(app, "_RELAY_JOBS", self.jobs),
                  patch.object(app, "_RELAY_RESERVED_GENERATION", {})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()
        self.tmp.cleanup()

    def job(self, path, delivered=0):
        key = app._relay_key(LZ)
        j = {"proc": SimpleNamespace(returncode=None), "path": path, "key": key,
             "generation": "gen1", "delivered": delivered, "compatible_delivered": 0,
             "spawn_target": dict(LZ), "autofail": True, "mg": "m" * 32}
        self.jobs[key] = j
        return j

    @unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg")
    async def test_profile_detection_on_real_files(self):
        ltp, lc = str(Path(self.tmp.name, "ltp.mkv")), str(Path(self.tmp.name, "lc.mkv"))
        make_audio(ltp, "ltp")
        make_audio(lc, "lc")
        self.assertEqual(await app._relay_audio_profile(ltp), ("aac", "LTP"))
        self.assertEqual(await app._relay_audio_profile(lc), ("aac", "LC"))

    async def test_ltp_marks_source_and_restarts_with_same_generation(self):
        path = str(Path(self.tmp.name, "x.mkv"))
        Path(path).write_bytes(b"\0" * 8192)
        j = self.job(path)
        reserved = {}

        async def ensure(t, r):
            reserved["gen"] = app._RELAY_RESERVED_GENERATION.get(j["key"])
            reserved["fix"] = app._relay_audio_fix_needed(t)
            return {"key": j["key"]}

        with patch.object(app, "_relay_audio_profile", new=AsyncMock(return_value=("aac", "LTP"))), \
                patch.object(app, "_relay_drop", side_effect=lambda k: self.jobs.pop(k, None)), \
                patch.object(app, "_ensure_relay_job", new=AsyncMock(side_effect=ensure)) as ens:
            await app._relay_audio_check(j, dict(LZ))
        self.assertIn("lzi", self.fix)
        ens.assert_awaited_once()
        self.assertEqual(reserved, {"gen": "gen1", "fix": True})
        self.assertTrue(Path(app._RELAY_AUDIO_FIX_PATH).exists())

    async def test_lc_audio_is_left_alone(self):
        path = str(Path(self.tmp.name, "x.mkv"))
        Path(path).write_bytes(b"\0" * 8192)
        j = self.job(path)
        with patch.object(app, "_relay_audio_profile", new=AsyncMock(return_value=("aac", "LC"))), \
                patch.object(app, "_ensure_relay_job", new=AsyncMock()) as ens:
            await app._relay_audio_check(j, dict(LZ))
        self.assertEqual(self.fix, {})
        ens.assert_not_awaited()

    async def test_already_delivered_job_is_not_restarted_but_source_is_learned(self):
        path = str(Path(self.tmp.name, "x.mkv"))
        Path(path).write_bytes(b"\0" * 8192)
        j = self.job(path, delivered=100000)
        with patch.object(app, "_relay_audio_profile", new=AsyncMock(return_value=("aac", "LTP"))), \
                patch.object(app, "_ensure_relay_job", new=AsyncMock()) as ens:
            await app._relay_audio_check(j, dict(LZ))
        self.assertIn("lzi", self.fix)
        ens.assert_not_awaited()
        self.assertIs(self.jobs[j["key"]], j)

    async def test_learned_source_spawns_with_audio_transcode(self):
        self.fix["lzi"] = {"profile": "LTP"}
        spawned = {}

        async def fake_exec(*cmd, **kw):
            spawned.setdefault("cmd", list(cmd))
            return SimpleNamespace(returncode=None, pid=1)

        with patch.object(app.asyncio, "create_subprocess_exec", new=AsyncMock(side_effect=fake_exec)), \
                patch.object(app, "_relay_index_worker", new=AsyncMock()), \
                patch.object(app, "_relay_probe_meta", new=AsyncMock()), \
                patch.object(app, "_relay_audio_check", new=AsyncMock()) as chk:
            j = await app._ensure_relay_job(dict(LZ), None)
        cmd = spawned["cmd"]
        i = cmd.index("-c:a")
        self.assertEqual(cmd[i:i + 4], ["-c:a", "aac", "-b:a", "192k"])
        self.assertTrue(j["audio_fix"])
        chk.assert_not_called()


if __name__ == "__main__":
    unittest.main()
