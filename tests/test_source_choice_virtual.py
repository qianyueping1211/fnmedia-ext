"""custom: 普通资源站开关只过滤已配置的 CMS/T4 来源，不误伤内置虚拟线路。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import sourcechoice  # noqa: E402
from config import config  # noqa: E402

ALL = [{"id": "lzi", "enabled": True}, {"id": "jisu", "enabled": False},
       {"id": "t4-demo", "enabled": True}]


class VirtualLineTests(unittest.TestCase):
    def setUp(self):
        self.p1 = patch.object(config, "enabled_sources",
                               return_value=[s for s in ALL if s["enabled"]])
        self.p2 = patch.object(config, "all_sources", return_value=ALL)
        self.p3 = patch.object(config, "get", return_value={})
        for p in (self.p1, self.p2, self.p3):
            p.start()

    def tearDown(self):
        for p in (self.p1, self.p2, self.p3):
            p.stop()

    def test_enabled_and_disabled_cms(self):
        self.assertTrue(sourcechoice.line_enabled("lzi::量子"))
        self.assertFalse(sourcechoice.line_enabled("jisu::极速"))
        self.assertTrue(sourcechoice.line_enabled("t4-demo::线路1"))

    def test_builtin_virtual_lines_are_not_filtered_by_cms_switches(self):
        self.assertTrue(sourcechoice.line_enabled("builtin-pansou::PanSou网盘高清"))
        self.assertTrue(sourcechoice.line_enabled("builtin-xiaoya::小雅资源"))
        self.assertTrue(sourcechoice.is_virtual("builtin-pansou::PanSou网盘高清"))
        self.assertFalse(sourcechoice.is_virtual("jisu::极速"))

    def test_deleted_source_is_filtered_not_treated_as_virtual(self):
        self.assertFalse(sourcechoice.line_enabled("removed::旧线路"))
        self.assertFalse(sourcechoice.is_virtual("removed::旧线路"))

    def test_empty_line_is_rejected(self):
        self.assertFalse(sourcechoice.line_enabled(""))
        self.assertFalse(sourcechoice.line_enabled(None))

    def test_auto_candidates_never_include_virtual_or_disabled_lines(self):
        lines = {"builtin-pansou::PanSou网盘高清": [], "jisu::极速": [], "lzi::量子": []}
        with patch("providers.source_priority", return_value=0):
            self.assertEqual(sourcechoice.ordered_lines("x", lines), ["lzi::量子"])


if __name__ == "__main__":
    unittest.main()
