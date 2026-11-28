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


if __name__ == "__main__":
    unittest.main()
