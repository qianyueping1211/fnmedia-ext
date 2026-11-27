"""Enabled resource filtering and quality order; no last-source persistence."""

def enabled_ids():
    from config import config
    return {s['id'] for s in config.enabled_sources()}


def line_enabled(line):
    return str(line or '').split('::', 1)[0] in enabled_ids()


def ordered_lines(og, lines):
    from config import config
    import providers
    cfg = config.get()
    sources = {s['id']: s for s in config.enabled_sources()}
    eligible = [ln for ln in lines if ln.split('::', 1)[0] in sources]
    eligible.sort(key=lambda ln: -providers.source_priority(
        sources[ln.split('::', 1)[0]], cfg.get('source_priority') or {}))
    return eligible
