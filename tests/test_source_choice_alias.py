"""custom: 停用源过滤识别上游 1.4.1 的显示名前缀线（红果 Web 容器等）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import sourcechoice  # noqa: E402
from config import config  # noqa: E402

SRC = [{"id": "custom_0a98", "name": "红果短剧(Web容器)", "api": "https://x/api", "enabled": True},
       {"id": "lzi", "name": "量子资源", "api": "https://y/api", "enabled": False}]


class AliasTests(unittest.TestCase):
    def test_display_name_prefixed_line_follows_its_source_switch(self):
        with patch.object(config, "all_sources", return_value=SRC), \
                patch.object(config, "enabled_sources", return_value=[SRC[0]]):
            self.assertTrue(sourcechoice.line_enabled("红果短剧(Web容器)::m3u8"))
            self.assertTrue(sourcechoice.line_enabled("custom_0a98::m3u8"))
            self.assertFalse(sourcechoice.line_enabled("lzi::lzm3u8"))
            self.assertFalse(sourcechoice.line_enabled("量子资源::lzm3u8"))
            self.assertFalse(sourcechoice.line_enabled("deleted_src::m3u8"))
            self.assertTrue(sourcechoice.line_enabled("builtin-xiaoya::x"))
            self.assertEqual(sourcechoice.ordered_lines("g", ["lzi::a", "红果短剧(Web容器)::m3u8"]),
                             ["红果短剧(Web容器)::m3u8"])


if __name__ == "__main__":
    unittest.main()
