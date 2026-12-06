#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""苹果CMS V10 (type=1, provide/vod/at/json) 透传 driver。

把任意标准苹果 CMS 站点纳入统一框架，输出同一套中性模型。
用于验证多协议抽象，也方便把既有 CMS 与加密站统一管理/统一解析入口。
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

from ..base import BaseDriver, DriverError
from ..models import Category, Episode, MediaCard, MediaDetail, Page

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
_MEDIA_RE = __import__("re").compile(r"\.(m3u8|mp4|flv|mkv|ts)(\?|$)", __import__("re").I)


class MacCmsDriver(BaseDriver):
    protocol = "maccms"
    poster_needs_proxy = False  # 普通 CMS 海报为明文外链，直接透传

    def __init__(self, site_id: str, conf: dict):
        super().__init__(site_id, conf)
        self.api = conf["api"].rstrip("/")
        self.page_size = int(conf.get("page_size", 20))

    def _get(self, params: dict) -> dict:
        qs = urllib.parse.urlencode(params)
        url = f"{self.api}?{qs}"
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.loads(r.read().decode())
        if j.get("code") not in (1, "1"):
            raise DriverError(j.get("msg") or "CMS 返回失败")
        return j

    def categories(self) -> list[Category]:
        j = self._get({"ac": "list"})
        return [Category(str(c.get("type_id")), c.get("type_name", ""))
                for c in (j.get("class") or [])]

    def home(self, page: int = 1) -> Page:
        return self._to_page(self._get({"ac": "list", "pg": page}), page)

    def category(self, cat_id: str, page: int = 1) -> Page:
        return self._to_page(self._get({"ac": "list", "t": cat_id, "pg": page}), page)

    def search(self, keyword: str, page: int = 1) -> Page:
        return self._to_page(
            self._get({"ac": "detail", "wd": keyword, "pg": page}), page)

    def detail(self, media_id: str) -> MediaDetail:
        j = self._get({"ac": "detail", "ids": media_id})
        lst = j.get("list") or []
        if not lst:
            raise DriverError("详情为空")
        v = lst[0]
        episodes: list[Episode] = []
        groups = (v.get("vod_play_url") or "").split("$$$")
        for grp in groups:
            for item in grp.split("#"):
                item = item.strip()
                if "$" in item:
                    name, url = item.split("$", 1)
                    episodes.append(Episode(title=name or f"第{len(episodes)+1}集",
                                            play_ref=url))
        return MediaDetail(
            id=str(v.get("vod_id", media_id)),
            title=v.get("vod_name", ""),
            poster=v.get("vod_pic", ""),
            type_name=v.get("type_name", ""),
            year=str(v.get("vod_year") or ""),
            intro=v.get("vod_content") or v.get("vod_blurb") or "",
            score=str(v.get("vod_score") or ""),
            actor=v.get("vod_actor", ""),
            remarks=v.get("vod_remarks", ""),
            episodes=episodes,
        )

    def resolve_stream(self, media_id: str, play_ref: str) -> dict:
        # 苹果 CMS 的 play_ref 即真实/可跟随的媒体地址
        kind = "hls" if _MEDIA_RE.search(play_ref) and ".m3u8" in play_ref.lower() else "file"
        return {"manifest": play_ref, "kind": kind, "headers": {}}

    def _to_page(self, j: dict, page: int) -> Page:
        cards = [
            MediaCard(
                id=str(v.get("vod_id", "")),
                title=v.get("vod_name", ""),
                poster=v.get("vod_pic", ""),
                remarks=v.get("vod_remarks", ""),
                score=str(v.get("vod_score") or ""),
                type_name=v.get("type_name", ""),
                intro=v.get("vod_content") or "",
            ) for v in (j.get("list") or [])
        ]
        return Page(items=cards, page=page, pagecount=j.get("pagecount", 1) or 1,
                    total=j.get("total", len(cards)) or len(cards),
                    limit=j.get("limit", len(cards)) or len(cards))
