"""custom: 接管守护——强杀残留自愈；退出时不删官方重建的 socket。"""
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import supervise  # noqa: E402

EXE = Path(os.readlink(f"/proc/{os.getpid()}/exe")).name


def listen(path):
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    s.listen(1)
    return s


class RecoverTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.target, self.up = d / "t.sock", d / "u.sock"
        self.p = [patch.object(supervise, "TARGET", self.target),
                  patch.object(supervise, "UPSTREAM", self.up),
                  patch.object(supervise, "OFFICIAL", EXE),
                  patch.object(supervise, "move", side_effect=lambda a, b: os.rename(a, b))]
        for x in self.p:
            x.start()
        self.socks = []

    def tearDown(self):
        for s in self.socks:
            s.close()
        for x in self.p:
            x.stop()
        self.td.cleanup()

    def test_dead_target_live_official_upstream_restored(self):
        dead = listen(self.target); dead.close()          # 残留死 socket
        self.socks.append(listen(self.up))                # 官方在 upstream 存活
        self.assertTrue(supervise.recover_stale_takeover())
        self.assertTrue(self.target.exists())
        self.assertFalse(self.up.exists())
        self.assertTrue(supervise.is_official(self.target)[0])

    def test_live_target_untouched(self):
        self.socks.append(listen(self.target))
        self.socks.append(listen(self.up))
        self.assertFalse(supervise.recover_stale_takeover())
        self.assertTrue(self.up.exists())

    def test_no_upstream_noop(self):
        dead = listen(self.target); dead.close()
        self.assertFalse(supervise.recover_stale_takeover())

    def test_same_inode(self):
        self.socks.append(listen(self.target))
        ino = os.stat(self.target).st_ino
        self.assertTrue(supervise._same_inode(self.target, ino))
        self.assertFalse(supervise._same_inode(self.target, ino + 1))
        self.assertFalse(supervise._same_inode(self.target, None))
