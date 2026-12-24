"""custom: 移植上游 1.4.82 红果短剧一键部署（不含海报墙）。"""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402
import hongguo_deploy  # noqa: E402


def req(path, method="GET"):
    return Request({"type": "http", "method": method, "path": path, "query_string": b"",
                    "headers": [], "app": app.app, "state": {}})


class HongguoTests(unittest.TestCase):
    def test_status_without_docker(self):
        with patch.object(hongguo_deploy.shutil, "which", return_value=None):
            d = hongguo_deploy.status()
        self.assertFalse(d["docker_available"])
        self.assertIn("Docker", d["preflight_message"])
        self.assertFalse(d["container"]["running"])

    def test_resolver_home_not_author_path(self):
        self.assertNotIn("Ai工作区", str(hongguo_deploy.RESOLVER_HOME))

    def test_assets_shipped(self):
        root = Path(hongguo_deploy.ASSETS)
        for rel in ("server.py", "resolver/drivers/hongguo_web.py", "sites/hongguo_web.json",
                    "resolver/registry_standalone.py"):
            self.assertTrue((root / rel).is_file(), rel)

    def test_status_endpoint_reports_source(self):
        fake = {"docker_available": True, "container": {}, "deploy": {}}
        with patch.object(hongguo_deploy, "status", return_value=dict(fake)), \
                patch.object(app.config, "all_sources", return_value=[
                    {"id": "x", "api": hongguo_deploy.RESOLVER_API, "enabled": True,
                     "standalone": True}]), \
                patch.object(app.catalog, "standalone_available", return_value=True):
            r = asyncio.run(app.ext_hongguo_status(req("/v/api/ext/hongguo/status")))
        d = r["data"]
        self.assertTrue(d["source"]["registered"] and d["source"]["standalone"])
        self.assertTrue(d["library_ready"])

    def test_deploy_refuses_without_docker(self):
        with patch.object(hongguo_deploy, "docker_preflight",
                          return_value={"ok": False, "message": "未检测到 Docker"}), \
                patch.object(hongguo_deploy, "start_deploy") as sd:
            r = asyncio.run(app.ext_hongguo_deploy(req("/v/api/ext/hongguo/deploy", "POST")))
        self.assertEqual(r.status_code, 400)
        sd.assert_not_called()

    def test_admin_page_present(self):
        import admin_ui
        html = [v for v in vars(admin_ui).values() if isinstance(v, str) and "page-hongguo" in v][0]
        self.assertIn('data-page="hongguo"', html)
        self.assertNotIn("/v/api/ext/hongguo/wall", html)


if __name__ == "__main__":
    unittest.main()


class HongguoPortTests(unittest.TestCase):
    def test_host_port_38787_local_only(self):
        self.assertEqual(hongguo_deploy.HOST_PORT, 38787)
        self.assertIn('"127.0.0.1:38787:8787"', hongguo_deploy._compose_text("img"))
        self.assertEqual(hongguo_deploy.CONTAINER_BASE, "http://127.0.0.1:38787")

    def test_site_conf_follows_port(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with patch.object(hongguo_deploy, "HOME", Path(d)):
                hongguo_deploy._install_runtime(Path(d) / "rt", standalone=True)
            conf = json.loads((Path(d) / "rt" / "sites" / "hongguo_web.json").read_text())
        self.assertEqual(conf["base"], "http://127.0.0.1:38787")


class HongguoNameTests(unittest.TestCase):
    def test_display_name_has_no_container_suffix(self):
        self.assertEqual(hongguo_deploy.HONGGUO_SOURCE_NAME, "红果短剧")
        conf = json.loads((Path(hongguo_deploy.ASSETS) / "sites" / "hongguo_web.json")
                          .read_text(encoding="utf-8"))
        self.assertEqual(conf["name"], "红果短剧")

    def test_legacy_name_renamed_and_still_aliased(self):
        import sourcechoice
        api = hongguo_deploy.RESOLVER_API
        sid = app.config.make_custom_id(api)
        src = [{"id": sid, "name": "红果短剧(Web容器)", "api": api, "enabled": True}]
        calls = []
        with patch.object(app.config, "all_sources", return_value=src), \
                patch.object(app.config, "update_source",
                             side_effect=lambda s, name=None, api=None: (calls.append((s, name)), (True, s))[1]):
            self.assertTrue(app._rename_legacy_hongguo_source())
        self.assertEqual(calls, [(sid, "红果短剧")])
        with patch.object(app.config, "all_sources", return_value=[]):
            self.assertEqual(sourcechoice._alias_id("红果短剧(Web容器)"), sid)
            self.assertEqual(sourcechoice._alias_id("红果短剧"), sid)

    def test_custom_name_untouched(self):
        src = [{"id": "x", "name": "我的短剧", "api": "http://a/b", "enabled": True}]
        with patch.object(app.config, "all_sources", return_value=src), \
                patch.object(app.config, "update_source") as up:
            self.assertFalse(app._rename_legacy_hongguo_source())
        up.assert_not_called()


class HongguoContainerNameTests(unittest.TestCase):
    def test_compose_has_fixed_container_name(self):
        self.assertIn("container_name: hongguo-web\n", hongguo_deploy._compose_text("img"))

    def test_rename_only_when_default_name(self):
        with patch.object(hongguo_deploy, "COMPOSE", Path(__file__)), \
                patch.object(hongguo_deploy.shutil, "which", return_value="/usr/bin/docker"), \
                patch.object(hongguo_deploy, "_write_compose"), \
                patch.object(hongguo_deploy.subprocess, "run",
                             return_value=hongguo_deploy.subprocess.CompletedProcess([], 0)) as run:
            with patch.object(hongguo_deploy, "container_status",
                              return_value={"exists": True, "name": "hongguo-web"}):
                self.assertFalse(hongguo_deploy.ensure_container_name())
            with patch.object(hongguo_deploy, "container_status",
                              return_value={"exists": True, "name": "hongguo-web-hongguo-web-1"}):
                self.assertTrue(hongguo_deploy.ensure_container_name())
        self.assertEqual(run.call_count, 1)


class HongguoImageTests(unittest.TestCase):
    def test_default_image_is_docker_hub(self):
        self.assertTrue(hongguo_deploy.IMAGE.startswith("kid941005/hongguo-web"))
        self.assertIn("image: kid941005/hongguo-web", hongguo_deploy._compose_text())

    def test_registry_detection(self):
        self.assertEqual(hongguo_deploy._registry_of("kid941005/hongguo-web:latest"), "docker.io")
        self.assertEqual(hongguo_deploy._registry_of("ghcr.io/kid941005/hongguo-web"), "ghcr.io")
        self.assertEqual(hongguo_deploy._image_candidates("kid941005/hongguo-web:latest"),
                         ["kid941005/hongguo-web:latest"])

    def test_docker_hub_not_skipped_by_probe(self):
        import io
        with patch.object(hongguo_deploy, "_registry_reachable", return_value=False), \
                patch.object(hongguo_deploy.subprocess, "run",
                             return_value=hongguo_deploy.subprocess.CompletedProcess([], 0)):
            self.assertEqual(hongguo_deploy._pull_image(io.StringIO(), "kid941005/hongguo-web:latest"),
                             "kid941005/hongguo-web:latest")

    def test_legacy_compose_migrates_image(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        comp = d / "compose.yaml"
        comp.write_text("services:\n  hongguo-web:\n    container_name: hongguo-web\n"
                        "    image: ghcr.io/kid941005/hongguo-web:latest\n", encoding="utf-8")
        with patch.object(hongguo_deploy, "COMPOSE", comp), patch.object(hongguo_deploy, "HOME", d), \
                patch.object(hongguo_deploy, "LOG", d / "log"), \
                patch.object(hongguo_deploy.shutil, "which", return_value="/usr/bin/docker"), \
                patch.object(hongguo_deploy, "container_status",
                             return_value={"exists": True, "name": "hongguo-web"}), \
                patch.object(hongguo_deploy, "_pull_image", return_value="kid941005/hongguo-web:latest"), \
                patch.object(hongguo_deploy.subprocess, "run",
                             return_value=hongguo_deploy.subprocess.CompletedProcess([], 0)):
            self.assertTrue(hongguo_deploy.ensure_container_name())
        self.assertIn("image: kid941005/hongguo-web:latest", comp.read_text(encoding="utf-8"))
