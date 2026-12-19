"""custom: 豆瓣热度表——海量片库「按热门资源优先排序」的依据。

从豆瓣官方 search_subjects（按“推荐”= 热度排序）拉取电影/剧集各常用标签的前若干页，
把每部片在各标签里的名次折算成热度分并合并成「归一化片名 → 热度」表，落盘缓存，
24 小时刷新一次。纯后台任务，不在请求路径上联网；拉取失败沿用旧表。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from pathlib import Path

import httpx

_log = logging.getLogger(__name__)

STATE = Path(__file__).resolve().parent.parent / "state" / "douban_hot.json"
SUBJECTS = "https://movie.douban.com/j/search_subjects"
CHART_LIST = "https://movie.douban.com/j/chart/top_list"
TTL = 24 * 3600
PAGE = 50
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

# (类型, 标签, 页数, 权重)：「热门」最重；其余标签补齐各题材/地区的热门片。
TAGS: list[tuple[str, str, int, float]] = [
    ("movie", "热门", 8, 3.0), ("movie", "最新", 3, 1.5),
    ("movie", "豆瓣高分", 4, 1.2), ("movie", "冷门佳片", 2, 0.6),
    ("movie", "华语", 4, 1.5), ("movie", "欧美", 4, 1.5),
    ("movie", "韩国", 2, 1.0), ("movie", "日本", 2, 1.0),
    ("movie", "动作", 2, 1.0), ("movie", "喜剧", 2, 1.0),
    ("movie", "爱情", 2, 1.0), ("movie", "科幻", 2, 1.0),
    ("movie", "悬疑", 2, 1.0), ("movie", "恐怖", 2, 1.0),
    ("movie", "动画", 2, 1.0), ("movie", "纪录片", 2, 1.0),
    # 豆瓣 search_subjects 对多数 tv tag（国产剧/美剧/日剧/纪录片/日本动画…）
    # 已返回空列表，只保留实测可用的；动漫改走分类榜 top_list（type=25 动画）。
    ("tv", "热门", 10, 3.0), ("tv", "韩剧", 4, 1.2), ("tv", "综艺", 4, 1.2),
    ("chart", "25", 5, 1.2),
]

_lock = threading.Lock()
_table: dict[str, dict] = {}
_ts: float = 0.0
_loaded = False
_refreshing = False


def norm(title: str) -> str:
    t = (title or "").strip().lower()
    t = re.sub(r"[\s·・:：,，.。!！?？'’\"\-—_()（）\[\]【】]+", "", t)
    return re.sub(r"(19|20)\d{2}$", "", t)


def _load() -> None:
    global _table, _ts, _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
        try:
            data = json.loads(STATE.read_text(encoding="utf-8"))
            _table = dict(data.get("table") or {})
            _ts = float(data.get("ts") or 0)
        except Exception:  # noqa: BLE001 - 无缓存/损坏：空表
            _table, _ts = {}, 0.0


def _save() -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        with _lock:
            payload = {"ts": _ts, "table": _table}
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE)
    except Exception:  # noqa: BLE001
        _log.debug("douban hot save failed", exc_info=True)


def score(title: str) -> float:
    """片名的豆瓣热度分；不在表里为 0。纯本地。"""
    _load()
    k = norm(title)
    if not k:
        return 0.0
    with _lock:
        hit = _table.get(k)
    return float(hit.get("s") or 0) if hit else 0.0


def size() -> int:
    _load()
    with _lock:
        return len(_table)


def age() -> float:
    _load()
    return time.time() - _ts if _ts else float("inf")


async def _fetch_chart(client: httpx.AsyncClient, type_id: str,
                       pages: int) -> list[dict]:
    """豆瓣分类排行榜 top_list（每页 20 条），字段归一成 search_subjects 的 title/id/rate。"""
    out: list[dict] = []
    for pg in range(pages):
        try:
            r = await client.get(CHART_LIST, params={
                "type": int(type_id), "interval_id": "100:90", "action": "",
                "start": pg * 20, "limit": 20},
                headers={"User-Agent": _UA, "Referer": "https://movie.douban.com/chart",
                         "Accept": "application/json"}, timeout=10)
            r.raise_for_status()
            rows = r.json()
        except Exception:  # noqa: BLE001
            break
        if not isinstance(rows, list) or not rows:
            break
        out.extend({"title": x.get("title"), "id": x.get("id"), "rate": x.get("score")}
                   for x in rows if isinstance(x, dict))
        await asyncio.sleep(0.4)
    return out


async def _fetch_tag(client: httpx.AsyncClient, typ: str, tag: str,
                     pages: int) -> list[dict]:
    out: list[dict] = []
    for pg in range(pages):
        try:
            r = await client.get(SUBJECTS, params={
                "type": typ, "tag": tag, "sort": "recommend",
                "page_limit": PAGE, "page_start": pg * PAGE},
                headers={"User-Agent": _UA, "Referer": "https://movie.douban.com/",
                         "Accept": "application/json"}, timeout=10)
            r.raise_for_status()
            subs = (r.json() or {}).get("subjects") or []
        except Exception:  # noqa: BLE001
            break
        if not subs:
            break
        out.extend(subs)
        await asyncio.sleep(0.4)  # 轻量限流
    return out


def build(results: list[tuple[str, str, float, list[dict]]]) -> dict[str, dict]:
    """把各标签名次折算成热度分：名次越靠前分越高，乘以标签权重后累加。"""
    table: dict[str, dict] = {}
    for _typ, _tag, weight, subs in results:
        n = max(1, len(subs))
        for i, s in enumerate(subs):
            k = norm(str(s.get("title") or ""))
            if not k:
                continue
            pts = weight * (1.0 - i / (n + 1)) * 10
            cur = table.setdefault(k, {"s": 0.0, "id": str(s.get("id") or ""),
                                       "r": str(s.get("rate") or "")})
            cur["s"] = round(cur["s"] + pts, 2)
    return table


async def refresh(force: bool = False) -> bool:
    """拉取并替换热度表；成功返回 True。失败沿用旧表。"""
    global _table, _ts, _refreshing
    _load()
    if _refreshing or (not force and age() < TTL):
        return False
    _refreshing = True
    try:
        sem = asyncio.Semaphore(2)
        async with httpx.AsyncClient(follow_redirects=True, trust_env=False) as client:
            async def one(typ, tag, pages, w):
                async with sem:
                    if typ == "chart":
                        return (typ, tag, w, await _fetch_chart(client, tag, pages))
                    return (typ, tag, w, await _fetch_tag(client, typ, tag, pages))
            results = await asyncio.gather(*(one(*t) for t in TAGS))
        table = build(list(results))
        if len(table) < 50:
            _log.info("douban hot refresh too small (%s), keep old", len(table))
            return False
        with _lock:
            _table, _ts = table, time.time()
        await asyncio.to_thread(_save)
        _log.info("douban hot refreshed titles=%s", len(table))
        return True
    except Exception as exc:  # noqa: BLE001
        _log.info("douban hot refresh failed: %r", exc)
        return False
    finally:
        _refreshing = False


async def loop(stop_event: asyncio.Event, enabled=lambda: True) -> None:
    """后台：启动 30 秒后检查一次，之后每小时检查是否过期。"""
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=30)
        return
    except asyncio.TimeoutError:
        pass
    while not stop_event.is_set():
        try:
            if enabled():
                await refresh()
        except Exception:  # noqa: BLE001
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=3600)
        except asyncio.TimeoutError:
            pass
