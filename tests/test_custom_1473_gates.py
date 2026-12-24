"""custom：上游 1.4.47–1.4.73 的新预热/播放策略改动默认关闭（AGENTS.md：须用户授权）。

- 详情/线路墙清单与首片预热：fast_start_prewarm_enabled，默认 False；
- 剧集下一集首片预取：next_episode_prefetch_enabled，默认 False；
- 网页自动竞速早停/就绪优先：adaptive_web_race_enabled，默认 False；
- 上游 posterstore（ETag/304）与列表页首屏海报预热：
  upstream_poster_store_enabled / upstream_poster_warm_enabled，默认 False。
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app as appmod  # noqa: E402


class Custom1473GatesTests(unittest.TestCase):
    def test_new_prewarm_and_race_gates_off_by_default(self):
        with mock.patch.object(appmod.config, "get", return_value={}):
            self.assertFalse(appmod._fast_start_prewarm_on())
            self.assertFalse(appmod._next_episode_prefetch_on())
            self.assertFalse(appmod._adaptive_web_race_on())
            self.assertFalse(appmod._upstream_poster_warm_on())
            self.assertFalse(appmod._poster_cache_enabled())

    def test_startup_pair_empty_when_fast_start_off(self):
        cands = [{"line": "lzi::a", "url": "https://cdn.example/a.m3u8", "headers": {}}]
        with mock.patch.object(appmod.config, "get", return_value={}):
            self.assertEqual(appmod._startup_pair(cands), set())

    def test_wall_prewarm_and_next_ep_noop_when_off(self):
        with mock.patch.object(appmod.config, "get", return_value={}), \
                mock.patch.object(appmod, "_bg_task") as bg:
            appmod._wall_prewarm_rows([{"media_guid": "m", "guid": "g"}], object(), "og", 0, "t")
            appmod._warm_playlist("m", {"url": "https://cdn.example/a.m3u8"}, object())
            appmod._schedule_next_episode_prewarm({"online_guid": "og", "line": "lzi::a", "index": 0}, object())
            appmod._poster_warm_kick([{"poster": "/v/api/v1/sys/img/online/abc.jpg"}])
        bg.assert_not_called()

    def test_gates_can_be_enabled_by_config(self):
        cfg = {
            "fast_start_prewarm_enabled": True,
            "next_episode_prefetch_enabled": True,
            "adaptive_web_race_enabled": True,
            "upstream_poster_warm_enabled": True,
        }
        with mock.patch.object(appmod.config, "get", return_value=cfg):
            self.assertTrue(appmod._fast_start_prewarm_on())
            self.assertTrue(appmod._next_episode_prefetch_on())
            self.assertTrue(appmod._adaptive_web_race_on())
            self.assertTrue(appmod._upstream_poster_warm_on())

    def test_admin_ui_no_duplicate_top_level_js_let_const(self):
        import re
        admin_py = Path(__file__).resolve().parents[1] / "proxy" / "admin_ui.py"
        text = admin_py.read_text(encoding="utf-8")
        seen = {}
        dups = []
        for lineno, line in enumerate(text.splitlines(), 1):
            m = re.match(r"^(let|const)\s+(.+?);", line)
            if not m:
                continue
            decl = m.group(2)
            depth = 0
            buf = []
            in_str = None
            esc = False
            for ch in decl:
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == in_str:
                        in_str = None
                    continue
                if ch in ('"', "'", "`"):
                    in_str = ch
                    continue
                if ch in "([{":
                    depth += 1
                    continue
                if ch in ")]}":
                    depth -= 1
                    continue
                if depth == 0:
                    buf.append(ch)
            for part in "".join(buf).split(","):
                name = part.split("=")[0].strip()
                if re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*$", name):
                    if name in seen:
                        dups.append((name, seen[name], lineno))
                    else:
                        seen[name] = lineno
        self.assertEqual(dups, [], f"Duplicate top-level JS let/const: {dups}")


if __name__ == "__main__":
    unittest.main()
