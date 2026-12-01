"""custom: 伦理片按账号可见（管理员也可关）；管理员开启单独授权后同样按勾选生效。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import vlibs  # noqa: E402

ADMIN = {"known": True, "guid": "a1", "is_admin": True}
KID = {"known": True, "guid": "k1", "is_admin": False}


def cfg(**kw):
    return patch.object(app.config, "get", return_value=dict(app.config.get(), **kw))


class EthicsTests(unittest.TestCase):
    def test_default_hidden_even_for_admin(self):
        with cfg(ethics_users={}, ethics_default_visible=False):
            self.assertFalse(vlibs.ethics_visible(ADMIN))
            self.assertFalse(vlibs.ethics_visible(KID))

    def test_per_account_overrides_default(self):
        with cfg(ethics_users={"a1": False, "k1": True}, ethics_default_visible=True):
            self.assertFalse(vlibs.ethics_visible(ADMIN))
            self.assertTrue(vlibs.ethics_visible(KID))
            self.assertTrue(vlibs.ethics_visible({"known": True, "guid": "x"}))

    def test_is_ethics_by_meta_or_name(self):
        c = app.catalog
        with patch.object(c, "_fine_meta", {"x": {"title": "情色", "ethics": True}, "动作片": {"title": "动作片"}}):
            self.assertTrue(c.is_ethics("x"))
            self.assertTrue(c.is_ethics("伦理片"))
            self.assertFalse(c.is_ethics("动作片"))

    def test_defaults_persistable(self):
        for k in ("ethics_users", "ethics_default_visible"):
            self.assertIn(k, app.config.DEFAULTS if hasattr(app.config, "DEFAULTS") else __import__("config").DEFAULTS)


class AdminAclTests(unittest.TestCase):
    def test_admin_unconfigured_sees_all(self):
        with cfg(lib_acl={}, acl_default_visible=False, acl_default_online=False, lib_hidden=[]):
            self.assertTrue(vlibs.account_can_see(ADMIN, "chart:tv"))
            self.assertTrue(vlibs.account_online_allowed(ADMIN))
            self.assertFalse(vlibs.account_can_see(KID, "chart:tv"))

    def test_admin_configured_obeys_acl(self):
        with cfg(lib_acl={"a1": ["chart:movie"]}, lib_hidden=[]):
            self.assertTrue(vlibs.account_can_see(ADMIN, "chart:movie"))
            self.assertFalse(vlibs.account_can_see(ADMIN, "chart:tv"))
            self.assertFalse(vlibs.account_online_allowed(ADMIN))


if __name__ == "__main__":
    unittest.main()


class VirtualDirPlayInfoTests(unittest.IsolatedAsyncioTestCase):
    async def test_category_play_info_is_local_not_upstream(self):
        import json
        from starlette.requests import Request
        guid = app.fine_lib_guid("伦理片")
        scope = {"type": "http", "method": "POST", "path": "/v/api/v1/play/info",
                 "query_string": b"", "headers": [], "app": app.app, "state": {}}
        req = Request(scope)
        req._body = json.dumps({"item_guid": guid}).encode()

        async def boom(*a, **k):
            raise AssertionError("不应透传官方后端")
        with patch.object(app, "forward_upstream", side_effect=boom):
            r = await app.play_info(req)
        d = json.loads(r.body)
        self.assertEqual(d["code"], 0)
        self.assertEqual(d["data"]["item"]["can_play"], 0)
        self.assertTrue(app._is_virtual_dir_guid(app.CATALOG_LIB_GUIDS["movie"]))
        self.assertFalse(app._is_virtual_dir_guid("76e733d89156d5e78e70556924fcdc8c"))
