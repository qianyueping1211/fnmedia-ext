"""Enabled resource filtering and quality order; no last-source persistence.

普通 CMS/T4 线路只在其资源站启用时可用（停用或已删除都过滤）。内置虚拟线路
（builtin-pansou、builtin-xiaoya 等）不在资源站列表里，由各自模块的开关与可用性
判断（如 _pansou_available），这里放行，避免被普通资源站开关误伤。
"""


def _provider(line):
    return str(line or '').split('::', 1)[0]


def enabled_ids():
    from config import config
    return {s['id'] for s in config.enabled_sources()}


# 内置虚拟线路前缀（PanSou 网盘、小雅等），由各自模块的开关与可用性控制。
# 只认这个前缀：被删除/停用的普通资源站即使残留在缓存里也一律过滤。
VIRTUAL_PREFIX = 'builtin-'


def is_virtual(line):
    return _provider(line).startswith(VIRTUAL_PREFIX)


def _alias_id(provider):
    """上游 1.4.1：早期内置线（如红果 Web 容器）用显示名作前缀，按显示名映射回源 id。"""
    try:
        from config import config
        for source in config.all_sources():
            if str(source.get('name') or '').strip() == provider:
                return str(source.get('id') or '')
    except Exception:  # noqa: BLE001
        pass
    try:
        import hongguo_deploy as _hg
        from config import config
        if provider == _hg.HONGGUO_SOURCE_NAME or provider in _hg.LEGACY_SOURCE_NAMES:
            return config.make_custom_id(_hg.RESOLVER_API)
    except Exception:  # noqa: BLE001
        pass
    return ''


def line_enabled(line):
    provider = _provider(line)
    if not provider:
        return False
    if provider.startswith(VIRTUAL_PREFIX):
        return True
    ids = enabled_ids()
    if provider in ids:
        return True
    alias = _alias_id(provider)
    return bool(alias) and alias in ids


def ordered_lines(og, lines):
    """自动起播候选：只含启用的资源站线路，按质量优先级排序。

    内置虚拟线路（网盘/小雅）永不作为自动候选或默认线，因此不在此列。"""
    from config import config
    import providers
    cfg = config.get()
    sources = {s['id']: s for s in config.enabled_sources()}
    def sid(ln):
        p = _provider(ln)
        return p if p in sources else _alias_id(p)
    eligible = [ln for ln in lines if sid(ln) in sources]
    eligible.sort(key=lambda ln: -providers.source_priority(
        sources[sid(ln)], cfg.get('source_priority') or {}))
    return eligible
