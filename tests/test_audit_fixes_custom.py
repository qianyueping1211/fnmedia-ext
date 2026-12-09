"""custom: 审计报告中确认属实的问题回归。"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proxy"))
import store  # noqa: E402


class StoreCfgTests(unittest.TestCase):
    def test_cache_cfg_reads_config(self):
        from config import config
        with patch.object(config, "get", return_value={"titles_cache_max_entries": 1234,
                                                       "titles_cache_max_mb": 2,
                                                       "titles_flush_debounce": 7}):
            n, mb, deb = store._cache_cfg()
        self.assertEqual((n, deb), (1234, 7.0))
        self.assertEqual(mb, 2 * 1024 * 1024)

    def test_schedule_flush_extends_debounce(self):
        s = store.Store.__new__(store.Store)
        import threading
        s._lock = threading.RLock()
        s._dirty = True             # 调用方先置脏
        s._dirty_at = 0.0
        s._dirty_first = 0.0
        with patch.object(s, "_ensure_writer", create=True):
            s._schedule_flush()
        self.assertGreater(s._dirty_at, time.time() - 5)


class InstallAgreeTests(unittest.TestCase):
    def _run(self, val):
        env = dict(os.environ, wizard_agree_terms=val, TRIM_PKGVAR=tempfile.mkdtemp())
        return subprocess.run(["bash", str(ROOT / "packaging/fpk/cmd/install_init")],
                              env=env, capture_output=True, text=True).returncode

    def test_disagree_rejected(self):
        self.assertNotEqual(self._run('["disagree"]'), 0)
        self.assertNotEqual(self._run("false"), 0)
