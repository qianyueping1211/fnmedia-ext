"""custom：海报本地磁盘缓存（用户授权，覆盖 AGENTS.md「海报纯透传」的默认约束）。

- 只缓存回源成功的原图字节（角标/裁切在读出后照常现画），键 = 规范化后的源 URL；
- 有效期 30 天，总量上限可配（默认 500MB），超限按最久未用删除到 90%；
- 磁盘 IO 走本模块独立的 2 线程池，不占 asyncio 默认线程池，不阻塞事件循环；
- 任何异常都当作未命中，回退原来的现拉逻辑。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TTL = 30 * 86400
MAX_ITEM = 5 * 1024 * 1024
_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
        "image/gif": "gif"}
_CTYPE = {v: k for k, v in _EXT.items()}
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="postercache")
_writes = 0
_trimming = False


def _settings() -> tuple[bool, int]:
    # 单元测试进程默认不读写缓存，避免用例之间经磁盘互相影响（专门用例会自行打开）。
    if os.environ.get("FNM_POSTER_CACHE") == "0" or (
            "unittest" in sys.modules and os.environ.get("FNM_POSTER_CACHE") != "1"):
        return False, 500
    try:
        from config import config
        cfg = config.get()
        on = bool(cfg.get("poster_local_cache", True))
        mb = int(cfg.get("poster_local_cache_mb", 500) or 500)
    except Exception:  # noqa: BLE001
        on, mb = True, 500
    return on, max(50, mb)


def cache_dir() -> Path:
    base = os.environ.get("FNM_STATE_DIR") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state")
    return Path(base) / "poster_cache"


def _key(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8", "ignore")).hexdigest()


def _paths(url: str):
    d = cache_dir() / _key(url)[:2]
    k = _key(url)
    return [d / f"{k}.{ext}" for ext in _CTYPE]


def _get_sync(url: str):
    now = time.time()
    for p in _paths(url):
        try:
            st = p.stat()
        except OSError:
            continue
        if now - st.st_mtime > TTL:
            try:
                p.unlink()
            except OSError:
                pass
            return None
        data = p.read_bytes()
        if not data:
            return None
        try:
            os.utime(p, None)   # 刷新为最近使用（LRU 淘汰依据）
        except OSError:
            pass
        return data, _CTYPE[p.suffix[1:]]
    return None


def _put_sync(url: str, data: bytes, ctype: str) -> None:
    ext = _EXT.get((ctype or "").split(";")[0].strip().lower())
    if not ext or not data or len(data) > MAX_ITEM:
        return
    k = _key(url)
    d = cache_dir() / k[:2]
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{k}.{os.getpid()}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, d / f"{k}.{ext}")


def _trim_sync(max_bytes: int) -> int:
    files = []
    total = 0
    root = cache_dir()
    if not root.is_dir():
        return 0
    for p in root.glob("*/*"):
        try:
            st = p.stat()
        except OSError:
            continue
        files.append((st.st_mtime, st.st_size, p))
        total += st.st_size
    if total <= max_bytes:
        return 0
    files.sort()
    removed = 0
    target = int(max_bytes * 0.9)
    for _m, size, p in files:
        if total <= target:
            break
        try:
            p.unlink()
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def clear_sync() -> int:
    n = 0
    root = cache_dir()
    if not root.is_dir():
        return 0
    for p in root.glob("*/*"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n


def usage_sync() -> dict:
    n, total = 0, 0
    root = cache_dir()
    if root.is_dir():
        for p in root.glob("*/*"):
            try:
                total += p.stat().st_size
                n += 1
            except OSError:
                pass
    return {"files": n, "bytes": total}


async def get(url: str):
    on, _mb = _settings()
    if not on or not url:
        return None
    try:
        return await asyncio.get_running_loop().run_in_executor(_POOL, _get_sync, url)
    except Exception:  # noqa: BLE001
        return None


def put_later(url: str, data: bytes, ctype: str) -> None:
    """后台落盘，不等待；每 50 次写入检查一次总量。"""
    global _writes, _trimming
    on, mb = _settings()
    if not on or not url:
        return
    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(_POOL, _put_sync, url, data, ctype)
        _writes += 1
        if _writes % 50 == 0 and not _trimming:
            _trimming = True

            def _trim():
                global _trimming
                try:
                    _trim_sync(mb * 1024 * 1024)
                finally:
                    _trimming = False
            loop.run_in_executor(_POOL, _trim)
    except Exception:  # noqa: BLE001
        pass


async def clear() -> int:
    return await asyncio.get_running_loop().run_in_executor(_POOL, clear_sync)
