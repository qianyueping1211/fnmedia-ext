"""Account-scoped, bounded native-library lookup for virtual playback entries.

Only searches the official backend with the caller's credentials. No filesystem
scan, admin identity, persisted binding, media probing or playback URL fetching.
"""
import asyncio
import hashlib
import logging
import re
import time
from collections import OrderedDict

_log=logging.getLogger('fnmedia')
_CACHE=OrderedDict()
# (scope, identity, season, episode) -> (expires, target guid | None, title guid)。
# 只缓存 GUID：不缓存凭据和播放响应；按账号隔离；本地失效时立即删除。
_TARGETS=OrderedDict()
POSITIVE_TTL=600
NEGATIVE_TTL=30
_PENDING={}
_ALIASES=OrderedDict()
_LOOP=None
_GATE=None
BUDGET=.8


def _norm(value):
    return re.sub(r'[\s·・:：,，.。!！?？\x27’"\-—_()（）\[\]【】]+','',str(value or '')).casefold()


def _guid(value):return isinstance(value,str) and re.fullmatch('[a-f0-9]{32}',value) is not None


def native_identity(row,credential):
    if not credential or not isinstance(row,dict):return None
    scope=hashlib.sha256(credential.encode()).hexdigest()
    found=_ALIASES.get((scope,row.get('guid')))
    if found:return found
    kind='TV' if row.get('type') in ('TV','Season','Episode') else 'Movie' if row.get('type')=='Movie' else ''
    title=row.get('tv_title') if kind=='TV' and row.get('type')!='TV' else row.get('title')
    year=str(row.get('first_air_date') or row.get('release_date') or row.get('air_date') or '')[:4]
    return (kind,str(title),year) if kind and title and re.fullmatch(r'\d{4}',year) else None


def _rows(data):
    return data if isinstance(data,list) else data.get('list',[]) if isinstance(data,dict) else []


async def _title(identity,credential,call):
    kind,title,year=identity
    scope=hashlib.sha256(credential.encode()).hexdigest()
    key=(scope,identity)
    found=_CACHE.get(key)
    if found and found[0]>time.monotonic():
        _CACHE.move_to_end(key)
        return found[1]
    task=_PENDING.get(key)
    if task is None:
        if len(_PENDING)>=4:return None
        async def search():
            result=None
            data=await call('GET','/v/api/v1/search/list',params={'q':title})
            matches=set()
            for row in _rows(data):
                if not isinstance(row,dict) or row.get('type')!=kind:continue
                date=str(row.get('first_air_date') or row.get('release_date') or row.get('air_date') or '')
                if _norm(row.get('title'))!=_norm(title) or date[:4]!=year:continue
                guid=row.get('guid')
                if _guid(guid):matches.add(guid)
            if len(matches)==1:result=next(iter(matches))
            # IDs only; never cache a user's playback payload or credentials.
            if data is not None:
                _CACHE[key]=(time.monotonic()+(POSITIVE_TTL if result else NEGATIVE_TTL),result)
                _CACHE.move_to_end(key)
                while len(_CACHE)>256:_CACHE.popitem(last=False)
            return result
        task=asyncio.create_task(asyncio.wait_for(search(),timeout=BUDGET))
        _PENDING[key]=task
        def done(future):
            if _PENDING.get(key) is future:_PENDING.pop(key,None)
            if not future.cancelled():future.exception()
        task.add_done_callback(done)
    return await asyncio.shield(task)


async def _target(title_guid,season,episode,call):
    if season is None:return title_guid
    seasons=_rows(await call('GET','/v/api/v1/season/list/'+title_guid))
    candidates=[row for row in seasons if isinstance(row,dict) and row.get('season_number')==season and _guid(row.get('guid'))]
    if len(candidates)!=1:return None
    guid=candidates[0]['guid']
    if episode is None:return guid
    episodes=_rows(await call('GET','/v/api/v1/episode/list/'+guid))
    matches=[row for row in episodes if isinstance(row,dict) and row.get('episode_number')==episode
             and row.get('season_number',season)==season and _guid(row.get('guid')) and row.get('can_play')!=0]
    return matches[0]['guid'] if len(matches)==1 else None


async def playback(identity,credential,call,*,season=None,episode=None,options=None):
    """Return native info+streams, or None so the existing online path continues."""
    if not credential or not identity:return None
    kind,title,year=identity
    if kind not in ('TV','Movie') or not title or not re.fullmatch(r'\d{4}',str(year)):return None
    if kind=='Movie' and (season is not None or episode is not None):return None
    global _LOOP,_GATE
    loop=asyncio.get_running_loop()
    if loop is not _LOOP:
        _LOOP=loop;_GATE=asyncio.Semaphore(2)
    scope=hashlib.sha256(credential.encode()).hexdigest()
    bkey=(scope,tuple(identity),season,episode)
    trace={'cache_hit':False}
    def forget(reason='invalid'):
        _TARGETS.pop(bkey,None)
        _CACHE.pop((scope,tuple(identity)),None)
        _log.info('local-play reject identity=%s/%s/%s s=%s e=%s cache_hit=%s reason=%s',
                  kind,title,year,season,episode,trace['cache_hit'],reason)
        return None
    async def resolve_target():
        cached=_TARGETS.get(bkey)
        if cached and cached[0]>time.monotonic():
            _TARGETS.move_to_end(bkey)
            trace['cache_hit']=True
            return cached[1],cached[2]
        title_guid=await _title(identity,credential,call)
        target=await _target(title_guid,season,episode,call) if title_guid else None
        _TARGETS[bkey]=(time.monotonic()+(POSITIVE_TTL if target else NEGATIVE_TTL),target,title_guid)
        _TARGETS.move_to_end(bkey)
        while len(_TARGETS)>512:_TARGETS.popitem(last=False)
        return target,title_guid
    async def run():
        async with _GATE:
            target,title_guid=await resolve_target()
            if not target:
                _log.info('local-play miss identity=%s/%s/%s s=%s e=%s cache_hit=%s origin=online',
                          kind,title,year,season,episode,trace['cache_hit'])
                return None
            info=await call('POST','/v/api/v1/play/info',body=dict(options or {},item_guid=target))
            if not isinstance(info,dict) or not _guid(info.get('video_guid')):return forget('no_video')
            item=info.get('item') or {}
            if not isinstance(item,dict) or item.get('can_play')==0 or item.get('play_error'):return forget('not_playable')
            selected=item.get('guid') or info.get('guid') or target
            if not _guid(selected):return forget('bad_item')
            if episode is not None and selected!=target:return forget('episode_mismatch')
            streams=await call('GET','/v/api/v1/stream/list/'+selected)
            if not isinstance(streams,dict):return forget('no_streams')
            videos=[v for v in streams.get('video_streams',[]) if isinstance(v,dict)
                    and v.get('ext1') not in (-1,-2)
                    and _guid(v.get('media_guid'))
                    and (v.get('guid')==info['video_guid'] or v.get('media_guid')==info.get('media_guid'))]
            if not videos:return forget('no_valid_stream')
            media_guid=videos[0]['media_guid']
            if info.get('media_guid') and info['media_guid']!=media_guid:return forget('media_mismatch')
            # Web onPlay requires media_guid even if this backend version only
            # returned the video selector. Resolve it from the verified stream.
            info=dict(info,media_guid=media_guid)
            if not _guid(info.get('guid')):info['guid']=selected
            for guid in {title_guid,target,selected}-{None}:
                _ALIASES[(scope,guid)]=identity
                _ALIASES.move_to_end((scope,guid))
            while len(_ALIASES)>512:_ALIASES.popitem(last=False)
            _log.info('local-play select identity=%s/%s/%s s=%s e=%s cache_hit=%s origin=local',
                      kind,title,year,season,episode,trace['cache_hit'])
            return {'playData':info,'streamData':streams}
    try:return await asyncio.wait_for(run(),timeout=BUDGET)
    except (asyncio.TimeoutError,OSError,ValueError,TypeError,KeyError):return None


async def stop():
    tasks=list(_PENDING.values())
    for task in tasks:task.cancel()
    await asyncio.gather(*tasks,return_exceptions=True)
    _PENDING.clear();_CACHE.clear();_ALIASES.clear();_TARGETS.clear()
