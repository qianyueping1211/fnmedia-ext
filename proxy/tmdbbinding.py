"""custom: 统一 TMDb 身份绑定（canonical binding）第一阶段。

同一影片（类型 + 片名 + 年份）只确定一次 TMDb ID，简介、演员、背景、单集剧照全部复用。

- 已验证绑定：内存 + SQLite（artcache 键 ``binding-v1``），随剧照缓存一起清除；
- 负缓存：未匹配的身份 15 分钟内不再搜索；
- 单飞：同一身份并发查询共用一把锁，只搜索一次；
- 复用上游：上游 tmdb.py 的缓存结果（只读、不发请求）必须先通过本分支的严格校验
  （类型一致、规范化片名一致、年份一致）才会被采用，校验不过仍走自己的严格搜索；
- shadow 日志：记录两套匹配的 TMDb ID 是否一致，不改变线上结果。
"""
import asyncio
import json
import logging
import re
import time
from collections import OrderedDict

import artcache

_log = logging.getLogger("fnmedia")
_MEMORY = OrderedDict()   # identity -> binding dict
_NEGATIVE = {}            # identity -> expires (monotonic)
_LOCKS = {}
_SHADOWED = set()
NEGATIVE_TTL = 900
MEMORY_LIMIT = 512


def norm(value):
    return re.sub(r'[\W_]+', '', str(value or '')).casefold()


def identity(kind, title, year):
    """绑定身份：媒体类型 + 规范化片名 + 年份（空格/标点差异不会产生两份绑定）。"""
    kind = 'tv' if kind == 'tv' else 'movie'
    key = norm(title)
    if not key or not re.fullmatch(r'\d{4}', str(year or '')):
        return None
    return (kind, key, str(year))


def lock(ident):
    found = _LOCKS.get(ident)
    if found is None:
        found = _LOCKS[ident] = asyncio.Lock()
        while len(_LOCKS) > 256:
            stale = next(iter(_LOCKS))
            if _LOCKS[stale].locked():
                break
            _LOCKS.pop(stale)
    return found


def _remember(ident, binding):
    _MEMORY[ident] = binding
    _MEMORY.move_to_end(ident)
    while len(_MEMORY) > MEMORY_LIMIT:
        _MEMORY.popitem(last=False)


async def get(kind, title, year):
    """已验证绑定（内存 → SQLite）；无则 None。只读本地，不发请求。"""
    ident = identity(kind, title, year)
    if ident is None:
        return None
    found = _MEMORY.get(ident)
    if found:
        _MEMORY.move_to_end(ident)
        return found
    saved = await artcache.get(('binding-v1',) + ident)
    if saved:
        try:
            data = json.loads(saved)
            if isinstance(data.get('tmdb_id'), int) and data['tmdb_id'] > 0:
                _remember(ident, data)
                return data
        except (ValueError, AttributeError, TypeError):
            pass
    return None


async def put(kind, title, year, tmdb_id, match_mode, *, mapped_season=None, generation=None):
    """写入经严格校验的绑定。generation 不一致（期间清过缓存）时只留内存。"""
    ident = identity(kind, title, year)
    if ident is None or not isinstance(tmdb_id, int) or tmdb_id <= 0:
        return None
    binding = {'tmdb_id': tmdb_id, 'media_type': ident[0], 'title': str(title),
               'normalized_title': ident[1], 'year': ident[2], 'match_mode': match_mode, 'verified': True,
               'mapped_season': mapped_season, 'bound_at': int(time.time())}
    _remember(ident, binding)
    _NEGATIVE.pop(ident, None)
    gen = artcache._generation if generation is None else generation
    await artcache.put(('binding-v1',) + ident, json.dumps(binding, ensure_ascii=False).encode(), gen)
    _log.info('metadata binding identity=%s/%s/%s tmdb_id=%s match_mode=%s',
              ident[0], title, ident[2], tmdb_id, match_mode)
    return binding


def negative(kind, title, year):
    ident = identity(kind, title, year)
    expires = _NEGATIVE.get(ident) if ident else None
    if expires and expires > time.monotonic():
        return True
    if expires:
        _NEGATIVE.pop(ident, None)
    return False


def mark_negative(kind, title, year, reason=''):
    ident = identity(kind, title, year)
    if ident is None:
        return
    _NEGATIVE[ident] = time.monotonic() + NEGATIVE_TTL
    while len(_NEGATIVE) > 1024:
        _NEGATIVE.pop(next(iter(_NEGATIVE)))
    _log.info('metadata miss identity=%s/%s/%s reason=%s', ident[0], title, ident[2], reason or '-')


async def invalidate(kind, title, year, reason=''):
    """作废绑定：删除内存与 SQLite 中的 binding-v1，并写负缓存，重启后也不会复活。"""
    ident = identity(kind, title, year)
    if ident is None:
        return False
    _MEMORY.pop(ident, None)
    deleted = await artcache.delete(('binding-v1',) + ident)
    mark_negative(kind, title, year, reason or 'invalidated')
    _log.info('metadata binding invalidated identity=%s/%s/%s reason=%s disk_rows=%s',
              ident[0], title, ident[2], reason or '-', deleted)
    return True


def _upstream_record(kind, title, year):
    try:
        import tmdb
        return tmdb.lookup(tmdb._clean_title(title), year, kind == 'tv')
    except Exception:  # noqa: BLE001 — 上游缓存不可用时只是没有候选
        return None


def upstream_candidate(kind, title, year):
    """上游已缓存的 TMDb ID，且通过本分支严格校验（类型/片名/年份）；否则 None。不发请求。"""
    ident = identity(kind, title, year)
    if ident is None:
        return None
    data = _upstream_record(ident[0], title, ident[2])
    if not isinstance(data, dict):
        return None
    tmdb_id = data.get('tmdb_id')
    if not isinstance(tmdb_id, int) or tmdb_id <= 0:
        return None
    if data.get('tmdb_type') and data.get('tmdb_type') != ident[0]:
        return None
    if str(data.get('release_date') or '')[:4] != ident[2]:
        return None
    names = (data.get('title'), data.get('original_title'))
    if not any(norm(name) == ident[1] for name in names if name):
        return None
    return tmdb_id


def shadow(kind, title, year, custom_id, match_mode):
    """shadow 比对：每个身份每次进程只记一条，不影响结果。"""
    ident = identity(kind, title, year)
    if ident is None or ident in _SHADOWED:
        return
    data = _upstream_record(ident[0], title, ident[2])
    upstream_id = data.get('tmdb_id') if isinstance(data, dict) else None
    if upstream_id is None and custom_id is None:
        return
    _SHADOWED.add(ident)
    if len(_SHADOWED) > 4096:
        _SHADOWED.clear()
    _log.info('metadata shadow identity=%s/%s/%s custom=%s upstream=%s match_mode=%s agree=%s',
              ident[0], title, ident[2], custom_id, upstream_id, match_mode,
              'yes' if custom_id and custom_id == upstream_id else 'no')


def clear():
    _MEMORY.clear()
    _NEGATIVE.clear()
    _SHADOWED.clear()
    for key in [k for k, v in _LOCKS.items() if not v.locked()]:
        _LOCKS.pop(key, None)
