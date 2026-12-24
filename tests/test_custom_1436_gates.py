"""custom：上游 1.4.30–1.4.36 的播放路径/测速改动默认关闭（AGENTS.md：须用户授权）。

- 分片预取（清单出炉拉首片、逐片接力、命中等待）：配置 seg_prefetch_enabled，默认 False；
- 线路墙测速探测：配置 wall_speed_probe_enabled，默认 False。

默认关闭时验证不登记分片链、不发预取；打开开关后在同一进程重跑上游用例，
证明授权后功能完整可用。
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import app as appmod  # noqa: E402
import segprefetch  # noqa: E402
import test_seg_prefetch as seg_up  # noqa: E402
import test_wall_speed_probe as wall_up  # noqa: E402

_REAL_GET = appmod.config.get


def _cfg_with(**kw):
    def _get():
        d = dict(_REAL_GET() or {})
        d.update(kw)
        return d
    return _get


class DefaultOffTests(unittest.TestCase):
    def test_seg_prefetch_on_by_default_after_authorization(self):
        # 用户 2026-12-16 授权：默认开启，可用配置关闭
        with mock.patch.object(appmod.config, "get", return_value={}):
            self.assertEqual(appmod._seg_prefetch_on(), segprefetch.ENABLED)
        with mock.patch.object(appmod.config, "get",
                               return_value={"seg_prefetch_enabled": False}):
            self.assertFalse(appmod._seg_prefetch_on())
        with mock.patch.object(appmod.config, "get",
                               return_value={"seg_prefetch_enabled": True}):
            self.assertEqual(appmod._seg_prefetch_on(), segprefetch.ENABLED)

    def test_playlist_does_not_register_chain_when_switched_off(self):
        body = b"#EXTM3U\n#EXTINF:4,\nhttp://cdn.test/a.ts\n#EXTINF:4,\nhttp://cdn.test/b.ts\n"
        with mock.patch.object(appmod.config, "get",
                               return_value={"seg_prefetch_enabled": False}), \
                mock.patch.object(segprefetch, "register_chain") as reg, \
                mock.patch.object(appmod, "_kick_first_seg") as kick:
            try:
                appmod._m3u8_resp(body, mock.MagicMock())
            except Exception:  # noqa: BLE001 —— 只关心预取是否被触发
                pass
        reg.assert_not_called()
        kick.assert_not_called()

    def test_wall_speed_probe_off_by_default(self):
        with mock.patch.object(appmod.config, "get", return_value={}):
            self.assertFalse(appmod._wall_speed_probe_enabled())


class _SegOn:
    def setUp(self):
        p = mock.patch.object(appmod.config, "get",
                              side_effect=_cfg_with(seg_prefetch_enabled=True))
        p.start()
        self.addCleanup(p.stop)
        super().setUp()


class HlsSegPrefetchOnTests(_SegOn, seg_up.HlsSegPrefetchTests):
    pass


class PlaylistPrefetchOnTests(_SegOn, seg_up.PlaylistPrefetchTests):
    pass


class InflightJoinOnTests(_SegOn, seg_up.InflightJoinTests):
    pass


class _WallOn:
    def setUp(self):
        p = mock.patch.object(appmod.config, "get",
                              side_effect=_cfg_with(wall_speed_probe_enabled=True))
        p.start()
        self.addCleanup(p.stop)
        super().setUp()


class ProbeWorkerOnTests(_WallOn, wall_up.ProbeWorkerTests):
    pass


class WallRouteOrderOnTests(_WallOn, wall_up.WallRouteOrderTests):
    pass


if __name__ == "__main__":
    unittest.main()
