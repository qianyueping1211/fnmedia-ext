#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用媒体解析框架 —— 统一 HTTP 服务
====================================
对外提供三类入口，背后由可插拔 driver 支撑，站点差异全部在 sites/*.json：

1. 飞牛影视/TVBox 苹果CMS（每站点独立路径，可单独订阅）：
   GET /s/<site>/provide/vod/at/json?ac=list|detail&t=&pg=&wd=&ids=
2. 通用解析端点（TVBox/第三方播放器/脚本）：
   GET /parse?site=<id>&id=<media>&ep=<ref>          -> 302 到真实流
   GET /parse.m3u8?site=<id>&id=<media>&ep=<ref>     -> 直出 m3u8 文本
3. 海报代理（自动按 driver 解密）：
   GET /img/<site>?u=<原始海报URL>
另：GET /subscription.json 生成包含全部启用站点的 TVBox 订阅。
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from resolver import registry
from resolver.base import DriverError
try:
    from resolver.dx150_client import http_get_bytes
except ModuleNotFoundError:
    # 独立红果运行环境不强制安装 cryptography；海报仍可用标准库获取。
    def http_get_bytes(url: str, timeout: float = 20.0, headers: dict | None = None) -> bytes:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

HOST = os.environ.get("MR_HOST", "0.0.0.0")
PORT = int(os.environ.get("MR_PORT", "18821"))
# 未设置 MR_PUBLIC_BASE 时按请求 Host 生成；这里仅作无 Host 时的安全回退。
PUBLIC_BASE = os.environ.get("MR_PUBLIC_BASE", "http://127.0.0.1:18821")
# 旧版根级兼容路径默认指向的站点
DEFAULT_SITE = os.environ.get("MR_DEFAULT_SITE", "hghub")


def _base_url(handler) -> str:
    configured = os.environ.get("MR_PUBLIC_BASE", "").strip()
    if configured:
        return configured.rstrip("/")
    headers = getattr(handler, "headers", {}) or {}
    host = (headers.get("X-Forwarded-Host") or headers.get("Host") or "").split(",")[0].strip()
    if not host:
        return PUBLIC_BASE.rstrip("/")
    scheme = (headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
    if scheme not in ("http", "https"):
        scheme = "http"
    return f"{scheme}://{host}"


def _poster(driver, site_id: str, url: str, base: str = PUBLIC_BASE) -> str:
    if not url:
        return ""
    if getattr(driver, "poster_needs_proxy", True):
        return f"{base}/img/{site_id}?u={urllib.parse.quote(url, safe='')}"
    return url


def _card_episode_count(card) -> int:
    """列表卡的总集数；缺省为单集。用于 CMS 选集展开，而非展示备注。"""
    extra = getattr(card, "extra", None) or {}
    for key in ("total_episodes", "episode_count"):
        try:
            n = int(extra.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if n > 0:
            # 防止异常上游数量制造超大 CMS 响应；完整详情仍可按需获取。
            return min(n, 1000)
    return 1


def _card_to_cms(driver, site_id: str, c, base: str = PUBLIC_BASE) -> dict:
    vid = c.id
    out = {
        "vod_id": vid,
        "vod_name": c.title,
        "vod_pic": _poster(driver, site_id, c.poster, base),
        "vod_remarks": c.remarks,
        "vod_score": c.score,
        "vod_year": "",
        "vod_area": "",
        "type_name": c.type_name,
        "vod_content": c.intro,
    }
    if vid:
        out["vod_play_from"] = driver.name
        # 多集剧必须在列表阶段就给出全部选集：fnmedia 仅在播放条目数
        # 大于 1 时识别为 TV；写死第1集会把整部作品误判成单集电影。
        episodes = range(1, _card_episode_count(c) + 1)
        suffix = getattr(driver, "stream_suffix", ".m3u8")
        out["vod_play_url"] = "#".join(
            f"第{ep}集${base}/s/{site_id}/play/{vid}/{ep}{suffix}"
            for ep in episodes)
    return out


def _detail_to_cms(driver, site_id: str, det, base: str = PUBLIC_BASE) -> dict:
    names = [ep.title for ep in det.episodes]
    suffix = getattr(driver, "stream_suffix", ".m3u8")
    urls = [f"{base}/s/{site_id}/play/{det.id}/{urllib.parse.quote(ep.play_ref, safe='')}{suffix}"
            for ep in det.episodes]
    return {
        "vod_id": det.id,
        "vod_name": det.title,
        "vod_pic": _poster(driver, site_id, det.poster, base),
        "type_name": det.type_name,
        "vod_year": det.year,
        "vod_content": det.intro,
        "vod_score": det.score,
        "vod_actor": det.actor,
        "vod_remarks": det.remarks,
        "vod_play_from": driver.name,
        "vod_play_url": "#".join(f"{n}${u}" for n, u in zip(names, urls)),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "MediaResolver/2.0"

    # ---------- 响应工具 ----------
    def _json(self, obj: dict, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, body: bytes, ctype: str, cache: str = "public, max-age=86400"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    # ---------- 业务 ----------
    def do_GET(self):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path, qs = parsed.path, urllib.parse.parse_qs(parsed.query)

            # 根：健康检查 + 站点清单
            if path in ("/", "/health", "/sites"):
                return self._json({"ok": True, "sites": registry.list_sites()})

            # 聚合订阅
            if path in ("/subscription.json", "/tvbox.json"):
                return self._subscription()

            # 海报代理 /img/<site>?u=
            m = re.match(r"^/img/([A-Za-z0-9_\-]+)$", path)
            if m:
                return self._image(m.group(1), qs)
            # 旧版适配器兼容：/cover?u= 等价默认站点 hghub 的海报
            if path == "/cover":
                return self._image(DEFAULT_SITE, qs)

            # 站点命名空间 /s/<site>/...
            m = re.match(r"^/s/([A-Za-z0-9_\-]+)(/.*)?$", path)
            if m:
                return self._site(m.group(1), m.group(2) or "/", qs)

            # 旧版适配器兼容：默认站点 hghub 的根级 CMS/播放路径
            if path in ("/provide/vod/at/json", "/api.php/provide/vod"):
                return self._cms(registry.get_driver(DEFAULT_SITE), DEFAULT_SITE, qs)
            m_legacy_play = re.match(r"^/play/(\d+)/(\d+)\.m3u8$", path)
            if m_legacy_play:
                return self._serve_manifest(
                    registry.get_driver(DEFAULT_SITE), m_legacy_play.group(1),
                    m_legacy_play.group(2))

            # 通用解析 /parse[.m3u8]
            if path in ("/parse", "/parse.m3u8"):
                return self._parse(qs, want_m3u8=path.endswith(".m3u8"))

            return self._json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            return self._json({"code": 0, "msg": str(e)[:160], "list": []}, 200)

    def _subscription(self):
        sites = []
        for s in registry.list_sites():
            sites.append({
                "key": "mr_" + s["id"],
                "name": s["name"],
                "type": 1,
                "api": f"{base}/s/{s['id']}/provide/vod/at/json",
                "searchable": 1, "quickSearch": 1, "filterable": 1,
            })
        self._json({"spider": "", "sites": sites, "lives": [],
                    "parses": [], "flags": ["youxiang"], "wallpapers": []})

    def _image(self, site_id: str, qs: dict):
        u = (qs.get("u") or [""])[0]
        if not u:
            return self._json({"error": "missing u"}, 400)
        driver = registry.get_driver(site_id)
        raw = http_get_bytes(u)
        img, mime = driver.decode_poster(raw)
        self._bytes(img, mime)

    def _site(self, site_id: str, sub: str, qs: dict):
        base = _base_url(self)
        driver = registry.get_driver(site_id)

        # 播放：/s/<site>/play/<id>/<ref>.m3u8|.mp4 直出清单或重定向
        m = re.match(r"^/play/(\d+)/(.+)\.(m3u8|mp4)$", sub)
        if m:
            return self._serve_manifest(driver, m.group(1), urllib.parse.unquote(m.group(2)))

        # 苹果CMS：/s/<site>/provide/vod/at/json
        if "/provide/vod" in sub:
            return self._cms(driver, site_id, qs)
        return self._json({"error": "not found"}, 404)

    def _serve_manifest(self, driver, media_id: str, play_ref: str):
        st = driver.resolve_stream(media_id, play_ref)
        manifest = st["manifest"]
        if st.get("kind") == "hls":
            body = http_get_bytes(manifest)
            text = body.decode("utf-8", "replace")
            if not text.lstrip("\ufeff").lstrip().startswith("#EXTM3U"):
                raise DriverError("上游返回的不是 HLS 清单")
            return self._bytes(body, "application/vnd.apple.mpegurl", "no-store")
        # 非 HLS（mp4 等）：302 到直链
        self.send_response(302)
        self.send_header("Location", manifest)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _cms(self, driver, site_id: str, qs: dict):
        base = _base_url(self)
        ac = (qs.get("ac") or ["list"])[0]
        pg = int((qs.get("pg") or [1])[0])

        if qs.get("ids"):
            det = driver.detail(qs["ids"][0])
            return self._json({"code": 1, "msg": "success",
                               "list": [_detail_to_cms(driver, site_id, det, base)]})
        if qs.get("wd"):
            page = driver.search(qs["wd"][0], pg)
            return self._json({"code": 1, "msg": "success", **_page_cms(driver, site_id, page, base)})
        tid = (qs.get("t") or [""])[0]
        if tid:
            # 苹果CMS 分类浏览使用 ac=detail&t=<id>，不能落入下方
            # “仅分类元数据”分支，否则独立媒体库永远拿不到分类条目。
            page = driver.category(tid, pg)
        elif ac == "detail":
            return self._json({"code": 1, "msg": "success",
                               "class": [{"type_id": c.id, "type_name": c.name}
                                         for c in driver.categories()], "list": []})
        else:
            page = driver.home(pg)
        out = {"code": 1, "msg": "success",
               "class": [{"type_id": c.id, "type_name": c.name} for c in driver.categories()]}
        out.update(_page_cms(driver, site_id, page, base))
        self._json(out)

    def _parse(self, qs: dict, want_m3u8: bool):
        site_id = (qs.get("site") or [""])[0]
        media_id = (qs.get("id") or [""])[0]
        ep = (qs.get("ep") or ["1"])[0]
        if not site_id or not media_id:
            return self._json({"error": "需要 site 与 id 参数"}, 400)
        driver = registry.get_driver(site_id)
        st = driver.resolve_stream(media_id, ep)
        if want_m3u8 and st.get("kind") == "hls":
            body = http_get_bytes(st["manifest"])
            return self._bytes(body, "application/vnd.apple.mpegurl", "no-store")
        self.send_response(302)
        self.send_header("Location", st["manifest"])
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


def _page_cms(driver, site_id: str, page, base: str = PUBLIC_BASE) -> dict:
    return {
        "list": [_card_to_cms(driver, site_id, c, base) for c in page.items],
        "page": page.page, "pagecount": page.pagecount,
        "total": page.total, "limit": page.limit,
    }


def main():
    registry.load_site_configs()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"MediaResolver 监听 http://{HOST}:{PORT}  public={PUBLIC_BASE}")
    print(f"订阅: {PUBLIC_BASE}/subscription.json  站点: {[s['id'] for s in registry.list_sites()]}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
