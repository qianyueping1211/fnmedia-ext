"""custom: 局域网内免登录管理（用户选择，默认开启）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402


def req(headers=None, client=("127.0.0.1", 1)):
    hs = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "POST", "path": "/v/api/ext/config",
                    "query_string": b"", "headers": hs, "client": client, "app": app.app})


ANON = {"known": False, "is_admin": False}


class LanBypassTests(unittest.TestCase):
    def allowed(self, headers, cfg=None, client=("127.0.0.1", 1)):
        c = dict(app.config.get(), **(cfg or {}))
        with patch.object(app.fnusers, "resolve", return_value=ANON), \
                patch.object(app.config, "get", return_value=c):
            return app._admin_write_allowed(req(headers, client))

    def test_lan_with_admin_header_allowed_by_default(self):
        self.assertTrue(self.allowed({"x-real-ip": "192.168.3.20", "x-fnmedia-admin": "1"}))
        self.assertTrue(self.allowed({"x-forwarded-for": "8.8.8.8, 10.0.0.5", "x-fnmedia-admin": "1"}))

    def test_missing_header_is_rejected(self):
        self.assertFalse(self.allowed({"x-real-ip": "192.168.3.20"}))

    def test_public_ip_rejected_even_if_first_xff_is_spoofed(self):
        self.assertFalse(self.allowed({"x-real-ip": "114.114.114.114", "x-fnmedia-admin": "1"}))
        self.assertFalse(self.allowed({"x-forwarded-for": "192.168.1.2, 114.114.114.114",
                                       "x-fnmedia-admin": "1"}))

    def test_switch_off_requires_admin(self):
        self.assertFalse(self.allowed({"x-real-ip": "192.168.3.20", "x-fnmedia-admin": "1"},
                                      {"admin_lan_bypass": False}))

    def test_admin_still_allowed_everywhere(self):
        with patch.object(app.fnusers, "resolve", return_value={"known": True, "is_admin": True}):
            self.assertTrue(app._admin_write_allowed(req({"x-real-ip": "114.114.114.114"})))

    def test_ip_classifier(self):
        for ip in ("192.168.1.1", "10.1.2.3", "172.16.0.9", "127.0.0.1", "::1", "fd00::1",
                   "::ffff:192.168.1.5", "fe80::1"):
            self.assertTrue(app._admin_ip_is_lan(ip), ip)
        for ip in ("8.8.8.8", "114.114.114.114", "", "garbage", "0.0.0.0"):
            self.assertFalse(app._admin_ip_is_lan(ip), ip)


if __name__ == "__main__":
    unittest.main()
