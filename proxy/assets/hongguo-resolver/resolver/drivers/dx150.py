#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dx150-edge-v1 站点 driver —— 完全由站点配置(sites/*.json)驱动。

配置示例见 sites/hghub.json。任何同协议站点只需一份配置即可接入，无需改本文件。
"""
from __future__ import annotations

import urllib.parse

from ..base import BaseDriver, DriverError
from ..models import Category, Episode, MediaCard, MediaDetail, Page
from ..dx150_client import Dx150Client, http_get_bytes
from .. import imgdecode


class Dx150Driver(BaseDriver):
    protocol = "dx150"

    def __init__(self, site_id: str, conf: dict):
        super().__init__(site_id, conf)
        self.client = Dx150Client(conf["bases"], timeout=float(conf.get("timeout", 12)))
        self.scopes = conf.get("scopes", {})
        self.paths = conf.get("paths", {})
        self.page_size = int(conf.get("page_size", 20))
        # 封面解密（可选）
        self.cover_cfg = conf.get("cover") or {}
        self._cover_key = self.cover_cfg.get("key", "").encode() or None
        self._cover_iv = self.cover_cfg.get("iv", "").encode() or None
        # 静态分类（配置提供则优先；否则动态拉 home 的 cate_rec）
        self._static_cats = [Category(str(c["id"]), c["name"])
                             for c in conf.get("categories", [])]
        # 分类数字 ID 与上游 route 的映射（如 24 -> ai-duanju）。
        self._cat_routes = {str(c["id"]): str(c.get("route") or "")
                            for c in conf.get("categories", []) if c.get("id") is not None}

    # ---- 路径模板 ----
    def _p(self, key: str, **kw) -> str:
        tpl = self.paths.get(key)
        if not tpl:
            raise DriverError(f"站点 {self.site_id} 缺少路径配置: {key}")
        return tpl.format(**kw)

    def _call(self, purpose: str, method: str, path: str) -> dict:
        scope = self.scopes.get(purpose) or self.scopes.get("default", "public")
        r = self.client.call(scope, method, path)
        j = r.get("json")
        if not isinstance(j, dict):
            raise DriverError(f"{purpose} 返回异常")
        if j.get("status") not in (1, None):
            raise DriverError(j.get("msg") or f"{purpose} 业务失败")
        return j.get("data") or {}

    # ---- Driver API ----
    def categories(self) -> list[Category]:
        if self._static_cats:
            return list(self._static_cats)
        try:
            if self.paths.get("categories"):
                data = self._call("home_meta", "GET", self._p("categories"))
                out = []
                for c in data.get("items") or []:
                    if c.get("id") is None:
                        continue
                    cid = str(c["id"])
                    self._cat_routes[cid] = str(c.get("route") or "")
                    out.append(Category(cid, str(c.get("name") or cid)))
                return out
            data = self._call("home_meta", "GET", self._p("home"))
            rec = data.get("cate_rec") or []
            return [Category(str(c["cate_id"]), c["cate_name"]) for c in rec if "cate_id" in c]
        except Exception:
            return []

    def home(self, page: int = 1) -> Page:
        path = self._p("home_feed", page=page, size=self.page_size)
        return self._to_page(self._call("feed", "GET", path), page)

    def category(self, cat_id: str, page: int = 1) -> Page:
        cid = str(cat_id)
        route = self._cat_routes.get(cid)
        if not route and not self._static_cats:
            # 动态分类尚未加载时先取 route 映射，避免把数字 ID 错当 route。
            self.categories()
            route = self._cat_routes.get(cid)
        if route:
            path = self._p("category", route=urllib.parse.quote(route, safe=""),
                           cat_id=cid, page=page, size=self.page_size)
        else:
            # 兼容仅支持 cate_id 查询的镜像；不能再请求会忽略分类的 recommend。
            path = (f"/api/videos?cate_id={urllib.parse.quote(cid)}"
                    f"&page={page}&size={self.page_size}")
        return self._to_page(self._call("category", "GET", path), page)

    def search(self, keyword: str, page: int = 1) -> Page:
        q = urllib.parse.quote(keyword)
        path = self._p("search", q=q, page=page, size=self.page_size)
        page_obj = self._to_page(self._call("search", "GET", path), page)
        # 配置允许且无结果时回退首页（健康探测友好），由 server 决定是否启用
        if not page_obj.items and self.conf.get("fallback_home_on_empty", True) and page <= 1:
            return self.home(1)
        return page_obj

    def detail(self, media_id: str) -> MediaDetail:
        path = self._p("detail", id=media_id)
        d = self._call("detail", "GET", path)
        eps = []
        for ep in d.get("episodes") or []:
            n = ep.get("ep_num")
            if n is not None:
                eps.append(Episode(title=f"第{n}集", play_ref=str(n)))
        actors = d.get("actors") or []
        return MediaDetail(
            id=str(d.get("id", media_id)),
            title=d.get("title", ""),
            poster=d.get("cover", ""),
            type_name="/".join(d.get("tags") or []),
            year=(d.get("created_at") or "")[:4],
            intro=d.get("description") or "",
            score=str(d.get("score") or ""),
            actor=",".join(a.get("name", "") for a in actors if isinstance(a, dict)),
            remarks=(f"共{d.get('total_episodes') or len(eps)}集"
                     + (" · 完结" if d.get("is_finished") else "")),
            episodes=eps,
        )

    def resolve_stream(self, media_id: str, play_ref: str) -> dict:
        path = self._p("play", id=media_id, ep=play_ref)
        d = self._call("play", "POST", path)
        streams = d.get("streams") or {}
        manifest = streams.get("main") or streams.get("preview") or ""
        if not manifest:
            raise DriverError("未取得播放地址（可能需要登录/付费）")
        kind = "hls" if ".m3u8" in manifest.lower() else "file"
        return {"manifest": manifest, "kind": kind, "headers": {}}

    def decode_poster(self, raw: bytes) -> tuple[bytes, str]:
        if self._cover_key and self._cover_iv:
            return imgdecode.decode_aes_cbc(raw, self._cover_key, self._cover_iv)
        return imgdecode.image_kind(raw) and (raw, imgdecode.image_kind(raw)) or (raw, "image/jpeg")

    # ---- 映射辅助 ----
    def _to_page(self, data: dict, page: int) -> Page:
        items = data.get("items") or []
        pg = data.get("pagination") or {}
        cards = [
            MediaCard(
                id=str(x.get("id", "")),
                title=x.get("title", ""),
                poster=x.get("cover", ""),
                remarks=(f"{x.get('total_episodes') or x.get('episode_count') or 0}集"
                         if (x.get("total_episodes") or x.get("episode_count")) else ""),
                score=str(x.get("score") or ""),
                type_name="/".join(x.get("tags") or [])[:60],
                intro=(x.get("description") or "")[:200],
                extra={
                    "total_episodes": x.get("total_episodes"),
                    "episode_count": x.get("episode_count"),
                },
            ) for x in items
        ]
        return Page(
            items=cards,
            page=int(pg.get("page") or page),
            pagecount=int(pg.get("pages") or 1),
            total=int(pg.get("total") or len(cards)),
            limit=int(pg.get("size") or len(cards)),
        )
