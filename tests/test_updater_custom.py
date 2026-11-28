"""custom: 自更新从自定义分支 Release 获取，原作者新版仅提示。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import updater  # noqa: E402


class CustomUpdaterTests(unittest.TestCase):
    def test_releases_come_from_custom_fork(self):
        self.assertEqual(updater.REPO_SLUG, "qianyueping1211/fnmedia-ext")
        self.assertIn("qianyueping1211/fnmedia-ext", updater.API_BASE)
        self.assertIn("yujian0815/fnmedia-ext", updater.UPSTREAM_API)

    def test_custom_revision_ordering(self):
        order = ["1.4.0", "1.4.1-beta.1", "1.4.1-beta.1-custom.1",
                 "1.4.1-beta.1-custom.2", "1.4.1-beta.1-custom.10",
                 "1.4.1-beta.2", "1.4.1", "1.4.1-custom.1"]
        keys = [updater._version_key(v) for v in order]
        self.assertEqual(keys, sorted(keys))
        self.assertTrue(updater.is_newer("v1.4.1-beta.1-custom.2", "1.4.1-beta.1-custom.1"))
        self.assertFalse(updater.is_newer("v1.4.1-beta.1", "1.4.1-beta.1-custom.1"))

    def test_upstream_key_ignores_custom_revision(self):
        self.assertEqual(updater._upstream_key("1.4.1-beta.1-custom.5"),
                         updater._upstream_key("v1.4.1-beta.1"))
        self.assertGreater(updater._upstream_key("1.4.1-beta.2"),
                           updater._upstream_key("1.4.1-beta.1-custom.9"))

    def test_check_reports_upstream_without_offering_it(self):
        fork = {"tag_name": "v1.4.1-beta.1-custom.2", "assets": [
            {"name": "fnmedia-ext-1.4.1-beta.1-custom.2.fpk",
             "browser_download_url": "https://example/f.fpk", "size": 1},
            {"name": "fnmedia-ext-1.4.1-beta.1-custom.2.fpk.sha256",
             "browser_download_url": "https://example/f.sha"}]}
        upstream = {"tag_name": "v1.4.2", "assets": []}

        def fetch(api_base=""):
            return upstream if api_base == updater.UPSTREAM_API else fork

        with patch.object(updater, "_fetch_release_sync", side_effect=fetch), \
             patch.object(updater, "current_version", return_value="1.4.1-beta.1-custom.1"), \
             patch.object(updater, "_persist"):
            view = updater.check_sync(force=True)
        info = view["update"]
        self.assertTrue(info["update_available"])
        self.assertEqual(info["version"], "1.4.1-beta.1-custom.2")
        self.assertTrue(info["asset"].endswith("f.fpk"))
        self.assertEqual(info["upstream_version"], "1.4.2")
        self.assertTrue(info["upstream_newer"])


class StuckInstallRecoveryTests(unittest.TestCase):
    """custom: 升级脚本没写回结果时，“等待脚本结果确认”不能永久卡住、挡住下一次更新。"""

    def setUp(self):
        self.state = dict(updater._STATE)
        self.p = [patch.object(updater, "_STATE", self.state),
                  patch.object(updater, "_apply_result_text", return_value=""),
                  patch.object(updater, "_persist")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in reversed(self.p):
            x.stop()

    def test_manual_install_of_target_or_newer_marks_done(self):
        self.state.update(status="installing", updated_version="1.4.1-beta.1-custom.6",
                          started_at=1000.0)
        with patch.object(updater, "current_version", return_value="1.4.1-beta.1-custom.7"):
            snap = updater.status()
        self.assertEqual(snap["status"], "done")
        self.assertEqual(snap["updated_version"], "1.4.1-beta.1-custom.7")

    def test_stale_installing_without_result_unblocks_retry(self):
        import time
        self.state.update(status="installing", updated_version="1.4.1-beta.1-custom.6",
                          started_at=time.time() - updater.INSTALL_STALE_SECONDS - 5)
        with patch.object(updater, "current_version", return_value="1.4.1-beta.1-custom.5"):
            snap = updater.status()
        self.assertEqual(snap["status"], "error")
        self.assertIn("没有返回结果", snap["progress"])

    def test_local_test_build_newer_than_release_is_flagged(self):
        self.state.update(status="idle", info={"version": "1.4.1-beta.1-custom.6"})
        with patch.object(updater, "current_version", return_value="1.4.1-beta.1-custom.8"):
            self.assertTrue(updater.status()["update"]["ahead_of_release"])
        with patch.object(updater, "current_version", return_value="1.4.1-beta.1-custom.6"):
            self.assertFalse(updater.status()["update"]["ahead_of_release"])

    def test_new_install_does_not_reuse_previous_target(self):
        """回归：上次目标 custom.9 已装好，开始装 custom.10 的瞬间不能被判成“已更新到 9”。"""
        self.state.update(status="done", updated_version="1.4.1-beta.1-custom.9",
                          info={"version": "1.4.1-beta.1-custom.10", "update_available": True,
                                "asset": "https://x/a.fpk", "asset_name": "a.fpk"})
        import asyncio
        with patch.object(updater, "current_version", return_value="1.4.1-beta.1-custom.9"), \
                patch.object(updater.os, "geteuid", return_value=0), \
                patch.object(updater, "_blocking_install"):
            asyncio.run(updater.start_update())
            self.state["status"] = "installing"  # 模拟下载完成、脚本刚启动
            snap = updater.status()
        self.assertEqual(snap["status"], "installing")
        self.assertEqual(snap["updated_version"], "1.4.1-beta.1-custom.10")

    def test_recent_installing_keeps_waiting(self):
        import time
        self.state.update(status="installing", updated_version="1.4.1-beta.1-custom.6",
                          started_at=time.time() - 30)
        with patch.object(updater, "current_version", return_value="1.4.1-beta.1-custom.5"):
            snap = updater.status()
        self.assertEqual(snap["status"], "installing")


if __name__ == "__main__":
    unittest.main()
