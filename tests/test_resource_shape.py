"""custom: 资源状态 shape（季×集）——只多合并线路不变，网页端据此避免二次整页刷新。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import store as sm  # noqa: E402
import webdisplay  # noqa: E402

G = "e" * 32


def ep(t, i):
    return {"title": t, "url": f"https://x/{i}.m3u8", "direct": True}


class ShapeTests(unittest.TestCase):
    def status(self, lines):
        st = sm.Store()
        st._titles = {G: {"guid": G, "title": "综艺", "year": "2026", "type_name": "综艺",
                          "chart": {"cat": "variety"}, "lines": lines}}
        st._rebuild_index()
        with patch.object(app, "store", st), patch.object(sm, "store", st), \
                patch.object(app, "_chart_binding_matches", return_value=True):
            return app._chart_resource_status(G)

    def test_extra_line_same_episodes_keeps_shape_but_changes_revision(self):
        a = self.status({"a::m": [ep("第1期", 1), ep("第2期", 2)]})
        b = self.status({"a::m": [ep("第1期", 1), ep("第2期", 2)],
                         "b::m": [ep("第1期", 3), ep("第2期", 4)]})
        c = self.status({"a::m": [ep("第1期", 1), ep("第2期", 2)], "b::m": [ep("第3期", 5)]})
        self.assertNotEqual(a["revision"], b["revision"])
        self.assertEqual(a["shape"], b["shape"])
        self.assertNotEqual(b["shape"], c["shape"])

    def test_web_watcher_uses_shape(self):
        src = "\n".join(v for v in vars(webdisplay).values() if isinstance(v, str))
        self.assertIn("value.data.shape||value.data.revision", src)


if __name__ == "__main__":
    unittest.main()
