#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Driver 注册中心：按 sites/*.json 的 driver 字段实例化，并缓存站点 driver。"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .base import BaseDriver, DriverError
from .drivers.dx150 import Dx150Driver
from .drivers.hongguo_web import HongguoWebDriver
from .drivers.maccms import MacCmsDriver

_REGISTRY: dict[str, type[BaseDriver]] = {
    Dx150Driver.protocol: Dx150Driver,
    HongguoWebDriver.protocol: HongguoWebDriver,
    MacCmsDriver.protocol: MacCmsDriver,
}

_SITES_DIR = Path(os.environ.get(
    "MEDIA_RESOLVER_SITES",
    str(Path(__file__).resolve().parent.parent / "sites")))

_lock = threading.Lock()
_site_cache: dict[str, BaseDriver] = {}
_conf_cache: dict[str, dict] | None = None


def register_driver(protocol: str, cls: type[BaseDriver]) -> None:
    """供外部扩展注册自定义 driver。"""
    _REGISTRY[protocol] = cls


def load_site_configs() -> dict[str, dict]:
    """加载 sites 目录全部 *.json 站点配置。"""
    global _conf_cache
    if _conf_cache is not None:
        return _conf_cache
    confs: dict[str, dict] = {}
    if _SITES_DIR.is_dir():
        for fp in sorted(_SITES_DIR.glob("*.json")):
            try:
                conf = json.loads(fp.read_text(encoding="utf-8"))
                sid = str(conf.get("id") or fp.stem)
                conf["_file"] = fp.name
                confs[sid] = conf
            except Exception:
                continue
    _conf_cache = confs
    return confs


def reload_configs() -> None:
    global _conf_cache
    _conf_cache = None
    with _lock:
        _site_cache.clear()
    load_site_configs()


def list_sites() -> list[dict]:
    out = []
    for sid, conf in load_site_configs().items():
        out.append({
            "id": sid, "name": conf.get("name", sid),
            "driver": conf.get("driver"), "enabled": conf.get("enabled", True),
        })
    return [s for s in out if s["enabled"]]


def get_driver(site_id: str) -> BaseDriver:
    with _lock:
        cached = _site_cache.get(site_id)
        if cached:
            return cached
        conf = load_site_configs().get(site_id)
        if not conf:
            raise DriverError(f"未知站点: {site_id}")
        if not conf.get("enabled", True):
            raise DriverError(f"站点已禁用: {site_id}")
        proto = conf.get("driver")
        cls = _REGISTRY.get(proto)
        if not cls:
            raise DriverError(f"未知 driver 协议: {proto}")
        inst = cls(site_id, conf)
        _site_cache[site_id] = inst
        return inst
