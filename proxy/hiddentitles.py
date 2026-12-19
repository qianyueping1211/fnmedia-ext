"""custom: 用户在热播/榜单里“删除”的在线条目（隐藏名单）。

热播/榜单条目由豆瓣榜单生成，飞牛媒体库里没有对应文件；客户端的“删除”请求
（DELETE /v/api/v1/item/<guid>）原样转给官方会失败或“成功后又出现”。这里把删除
理解为“以后不再在热播/榜单里显示”，可在管理页恢复。只隐藏显示，不动任何文件，
搜索、观看记录与已打开的详情不受影响。
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

STATE = Path(__file__).resolve().parent.parent / "state" / "hidden_titles.json"
_LOCK = threading.Lock()
_ITEMS: dict[str, dict] | None = None


def _norm(title) -> str:
    return re.sub(r"[\s\W_]+", "", str(title or "")).lower()


def _ident(title, year) -> str:
    t = _norm(title)
    return f"{t}|{str(year or '').strip()[:4]}" if t else ""


def _load() -> dict[str, dict]:
    global _ITEMS
    if _ITEMS is None:
        try:
            data = json.loads(STATE.read_text(encoding="utf-8"))
            _ITEMS = {k: v for k, v in (data.get("items") or {}).items() if isinstance(v, dict)}
        except Exception:
            _ITEMS = {}
    return _ITEMS


def _save() -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"items": _ITEMS or {}}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE)
    except OSError:
        pass


def hide(guid: str, title: str = "", year: str = "", cat: str = "") -> None:
    if not guid:
        return
    with _LOCK:
        items = _load()
        items[guid] = {"title": str(title or ""), "year": str(year or ""),
                       "cat": str(cat or ""), "ident": _ident(title, year),
                       "ts": int(time.time())}
        _save()


def restore(guid: str) -> bool:
    with _LOCK:
        items = _load()
        ok = items.pop(guid, None) is not None
        if ok:
            _save()
        return ok


def list_all() -> list[dict]:
    with _LOCK:
        return sorted(({"guid": g, **v} for g, v in _load().items()),
                      key=lambda r: -int(r.get("ts") or 0))


def is_hidden(item: dict) -> bool:
    """榜单条目是否被隐藏：按 guid，或按“片名+年份”（防榜单换 guid 后又冒出来）。"""
    if not isinstance(item, dict):
        return False
    with _LOCK:
        items = _load()
        if not items:
            return False
        if item.get("guid") in items:
            return True
        ident = _ident(item.get("title"), item.get("year"))
        return bool(ident) and any(v.get("ident") == ident for v in items.values())


def reset_for_tests() -> None:
    global _ITEMS
    with _LOCK:
        _ITEMS = None
