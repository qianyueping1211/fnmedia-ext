"""TMDb 剧照/元数据所用凭据：统一读取上游「关于与更新 → 影视元数据（豆瓣 + TMDB）」配置。

本分支早期在「虚拟媒体库」页有独立的 TMDb 设置卡片（state/tmdb-artwork.json）。
自上游 v1.2 起已有同类配置，卡片取消，所有 TMDb 访问共用：

- ``tmdb_enabled``  关闭后本分支剧照/背景/演员信息也一并停用；
- ``tmdb_api_key``  32 位 TMDB API Key；
- ``source_proxy`` / ``update_proxy``  与上游 tmdb.py 相同的持久代理（访问失败时退避直连）。

旧文件只在启动时做一次迁移：上游 Key 为空且旧文件里有合法 API 密钥时写入上游配置。
读访问令牌（Bearer）上游配置不支持，不再使用；旧文件保留原样，不删除。
"""
import json
import re
from pathlib import Path

_LEGACY=Path(__file__).resolve().parent.parent/'state'/'tmdb-artwork.json'
_KEY_RE=re.compile(r'[a-fA-F0-9]{32}')


def _config():
    try:
        import config
        return config.config.get() or {}
    except Exception:
        return {}


def _proxy(c):
    for name in ('source_proxy','update_proxy'):
        value=str(c.get(name) or '').strip()
        if value.startswith(('http://','https://')):return value
    return ''


def effective():
    """当前实际使用的设置；未启用或未配置 Key 时 api_key 为空。"""
    c=_config()
    key=str(c.get('tmdb_api_key') or '').strip()
    if c.get('tmdb_enabled',True) is False or not _KEY_RE.fullmatch(key):key=''
    return {'token':'','api_key':key,'proxy':_proxy(c) if key else ''}


def legacy():
    """旧版独立设置文件内容（仅供迁移）。"""
    try:data=json.loads(_LEGACY.read_text(encoding='utf-8'))
    except (OSError,ValueError):return {}
    return data if isinstance(data,dict) else {}


def migrate_legacy():
    """上游 Key 为空时，把旧卡片里的 API 密钥迁入上游配置。返回是否迁移。"""
    old=str(legacy().get('api_key') or '').strip()
    if not _KEY_RE.fullmatch(old):return False
    c=_config()
    if str(c.get('tmdb_api_key') or '').strip():return False
    try:
        import config
        config.config.save({'tmdb_api_key':old})
        return True
    except Exception:
        return False
