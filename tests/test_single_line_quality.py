"""custom: 只有一个资源站时「视频质量」菜单也要有这一项（否则网页端一直“视频信息解析中”）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402

ONE = {"line": "lzi::lzm3u8", "url": "https://v/1.m3u8", "m3u8": True, "label": "量子"}


class SingleLineQualityTests(unittest.TestCase):
    def test_single_source_still_has_one_quality(self):
        with patch.object(app, "_line_choices", return_value=[dict(ONE)]):
            q = app._qualities({"line": "lzi::lzm3u8"})
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["resolution"], "量子")
        self.assertFalse(q[0]["is_m3u8"])

    def test_no_source_is_empty(self):
        with patch.object(app, "_line_choices", return_value=[]):
            self.assertEqual(app._qualities({"line": "x"}), [])


if __name__ == "__main__":
    unittest.main()
