"""On-visit, strictly matched TMDb artwork and credits for native detail pages.

Uses the existing bounded artwork cache/client; never joins playback requests.
"""
import asyncio
import hashlib
import json
import httpx
import re
from collections import OrderedDict
import artcache
import tmdbbinding
import episodeart
import tmdbseries
from displaytext import plain

_PENDING={}
_MEMORY=OrderedDict()


def key(kind,title,year):
    title=str(title or '').strip();year=str(year or '').strip()
    return (kind,title,year) if kind in ('movie','tv') and title and re.fullmatch(r'\d{4}',year) else None


def _path(value):
    return value if isinstance(value,str) and re.fullmatch(r'/[A-Za-z0-9_-]+\.(jpg|png|webp)',value) else ''


def _person_guid(identifier):return hashlib.md5(('fnmedia-tmdb-person:'+str(identifier)).encode()).hexdigest()


def _person(row,job,role,order):
    identifier=row.get('id')
    if not isinstance(identifier,int) or identifier<=0:return None
    name=str(row.get('name') or row.get('original_name') or '')[:200]
    if not name:return None
    path=_path(row.get('profile_path'))
    return {'person_guid':_person_guid(identifier),'tmdb_id':identifier,'name':name,
        'original_name':str(row.get('original_name') or name)[:200],
        'profile_path':'https://image.tmdb.org/t/p/w185'+path if path else '',
        'job':job,'role':str(role or '')[:300],'order':order}


def _credits(data,kind):
    credits=(data.get('aggregate_credits') if kind=='tv' else None) or data.get('credits') or {}
    if not isinstance(credits,dict):return []
    people=[];seen=set()
    for row in credits.get('crew',[]):
        if not isinstance(row,dict):continue
        director=row.get('job')=='Director' or any(isinstance(job,dict) and job.get('job')=='Director' for job in row.get('jobs',[]))
        if director:
            person=_person(row,'Director','',len(people))
            if person and (person['person_guid'],'Director') not in seen:
                people.append(person);seen.add((person['person_guid'],'Director'))
        if len(people)>=4:break
    for row in credits.get('cast',[]):
        if not isinstance(row,dict):continue
        roles=row.get('roles') or []
        role=row.get('character') or ' / '.join(str(r.get('character') or '') for r in roles[:3] if isinstance(r,dict))
        person=_person(row,'Actor',role,len(people))
        if person and (person['person_guid'],'Actor') not in seen:
            people.append(person);seen.add((person['person_guid'],'Actor'))
        if len(people)>=32:break
    return people


async def _movie_id(client,title,year):
    """电影 TMDb ID：统一绑定 → 上游严格校验候选 → 本分支严格搜索（单飞）。"""
    ident=tmdbbinding.identity('movie',title,year)
    if ident is None:return None
    async with tmdbbinding.lock(ident):
        bound=await tmdbbinding.get('movie',title,year)
        if bound:return bound['tmdb_id']
        if tmdbbinding.negative('movie',title,year):return None
        generation=artcache._generation
        upstream=tmdbbinding.upstream_candidate('movie',title,year)
        if upstream:
            await tmdbbinding.put('movie',title,year,upstream,'upstream_verified',generation=generation)
            return upstream
        r=await client.get(episodeart._BASE+'/search/movie',params={'query':title,'primary_release_year':year,'language':'zh-CN'})
        r.raise_for_status()
        matches={row['id'] for row in r.json().get('results',[]) if isinstance(row,dict) and isinstance(row.get('id'),int) and row['id']>0
            and str(row.get('release_date') or '')[:4]==year
            and any(episodeart._norm(name)==episodeart._norm(title) for name in (row.get('title'),row.get('original_title')) if name)}
        identifier=next(iter(matches)) if len(matches)==1 else None
        if identifier:await tmdbbinding.put('movie',title,year,identifier,'strict',generation=generation)
        else:tmdbbinding.mark_negative('movie',title,year,'ambiguous' if len(matches)>1 else 'no_strict_match')
        tmdbbinding.shadow('movie',title,year,identifier,'strict' if identifier else 'miss')
        return identifier


async def _load(identity):
    saved=await artcache.get(('title-detail-v1',identity))
    if saved:
        try:
            data=json.loads(saved)
            if data.get('identity')==list(identity) and isinstance(data.get('persons'),list) and 'overview' in data:return data
        except (ValueError,AttributeError):pass
    client=episodeart._CLIENT
    if client is None:return {}
    kind,title,year=identity;generation=artcache._generation
    if kind=='tv':identifier=await episodeart._series_id(client,title,year)
    else:identifier=await _movie_id(client,title,year)
    if not identifier:return {}
    mapped=await tmdbseries.binding(title,year,identifier) if kind=='tv' else None
    raw=tmdbseries.detail(title,year) if mapped else None
    if raw is None:
        r=await client.get(f'{episodeart._BASE}/{kind}/{identifier}',params={'language':'zh-CN','append_to_response':'credits,aggregate_credits' if kind=='tv' else 'credits'})
        r.raise_for_status();raw=r.json()
    names=(raw.get('title'),raw.get('original_title')) if kind=='movie' else (raw.get('name'),raw.get('original_name'))
    date=raw.get('release_date') if kind=='movie' else raw.get('first_air_date')
    # Validate the detail response as well as the search result.
    if mapped:
        if not tmdbseries.valid(raw,mapped):
            await tmdbbinding.invalidate(kind,title,year,'season_mapping_mismatch')
            return {}
    elif raw.get('id')!=identifier or str(date or '')[:4]!=year or not any(episodeart._norm(name)==episodeart._norm(title) for name in names if name):
        # 详情校验不过：作废该绑定，下次重新严格搜索，绝不展示猜测的数据
        await tmdbbinding.invalidate(kind,title,year,'detail_mismatch')
        return {}
    people=_credits(raw,kind);path=_path(raw.get('backdrop_path'))
    data={'identity':list(identity),'id':identifier,'backdrop':'https://image.tmdb.org/t/p/original'+path if path else '', 'persons':people,'overview':plain(raw.get('overview'))}
    if mapped:
        season=next(row for row in raw['seasons'] if row.get('season_number')==mapped['season'])
        data['mapped_season']=mapped['season']
        data['overview']=plain(season.get('overview')) or data['overview']
    entries=[(('title-detail-v1',identity),json.dumps(data,ensure_ascii=False).encode())]
    existing=await artcache.get_many([('title-person-v1',person['person_guid']) for person in people])
    for person,saved_person in zip(people,existing):
        if saved_person:continue
        # Lightweight person records make native actor links valid, without extra API calls.
        record={k:v for k,v in person.items() if k not in ('job','role','order')}
        record.update(guid=record['person_guid'],biography='',also_known_as=[],birthday='',deathday='',place_of_birth='',gender=0)
        entries.append((('title-person-v1',person['person_guid']),json.dumps(record,ensure_ascii=False).encode()))
    for offset in range(0,len(entries),32):await artcache.put_many(entries[offset:offset+32],generation)
    return data


def cached(identity):
    return episodeart._cached(_MEMORY,identity)


def overview(kind,title,year):
    identity=key(kind,title,year)
    if not identity or not episodeart.enabled():return ''
    found,data=cached(identity)
    return plain(data.get('overview')) if found and isinstance(data,dict) else ''


async def prime(kind,title,year):
    """Hydrate cached descriptions on detail visits, without waiting for a network lookup."""
    identity=key(kind,title,year)
    if not identity or not episodeart.enabled() or cached(identity)[0]:return
    saved=await artcache.get(('title-detail-v1',identity))
    if saved:
        try:
            data=json.loads(saved)
            if data.get('identity')==list(identity) and isinstance(data.get('persons'),list) and 'overview' in data:
                episodeart._remember(_MEMORY,identity,data,86400,128)
                return
        except (ValueError,AttributeError):pass
    # Old cache entries lacked overview. Upgrade on access through the existing
    # bounded shared task, keeping the first response's clean source fallback.
    schedule(*identity)


_NEG_DISK_TTL=7*86400
_NEG_MEMORY_TTL=6*3600


def schedule(kind,title,year):
    identity=key(kind,title,year)
    if not identity or not episodeart.enabled():return None
    if cached(identity)[0] or identity in _PENDING:return _PENDING.get(identity)
    if len(_PENDING)>=2:return None
    try:loop=asyncio.get_running_loop()
    except RuntimeError:return None
    async def run():
        data={};ttl=900
        try:
            # custom: 「TMDb 上查不到」落盘 7 天，重启后也不再反复联网搜索
            if await artcache.get(('title-negative-v1',identity)):
                ttl=_NEG_MEMORY_TTL
            else:
                generation=artcache._generation
                data=await asyncio.wait_for(_load(identity),timeout=9)
                if not data and episodeart._CLIENT is not None:
                    await artcache.put(('title-negative-v1',identity),b'1',generation,ttl=_NEG_DISK_TTL)
                    ttl=_NEG_MEMORY_TTL
        except (asyncio.TimeoutError,ValueError,TypeError,KeyError,AttributeError):ttl=30
        except httpx.HTTPError:ttl=30
        finally:_PENDING.pop(identity,None)
        episodeart._remember(_MEMORY,identity,data,86400 if data else ttl,128)
        return data
    task=loop.create_task(run());_PENDING[identity]=task
    return task


async def cached_or_schedule(kind,title,year):
    """只读本地缓存（内存 → SQLite）；未命中时后台查询并立即返回 None，不等待网络。"""
    identity=key(kind,title,year)
    if not identity or not episodeart.enabled():return None
    found,data=cached(identity)
    if found:return data
    saved=await artcache.get(('title-detail-v1',identity))
    if saved:
        try:
            data=json.loads(saved)
            if data.get('identity')==list(identity) and isinstance(data.get('persons'),list):
                episodeart._remember(_MEMORY,identity,data,86400,128)
                return data
        except (ValueError,AttributeError):pass
    schedule(*identity)
    return None


async def resolve(kind,title,year):
    identity=key(kind,title,year)
    if not identity or not episodeart.enabled():return {}
    found,data=cached(identity)
    if found:return data
    task=schedule(*identity)
    if task:
        try:return await asyncio.wait_for(asyncio.shield(task),timeout=9.5)
        except asyncio.TimeoutError:pass
    return {}


async def stop():
    tasks=list(_PENDING.values())
    for task in tasks:task.cancel()
    await asyncio.gather(*tasks,return_exceptions=True)
    for task in list(_PERSON_TASKS.values()):task.cancel()
    await asyncio.gather(*_PERSON_TASKS.values(),return_exceptions=True)
    _PERSON_TASKS.clear();_PENDING.clear();_MEMORY.clear();tmdbbinding.clear()


_PERSON_TASKS={}


async def _fill_person(guid,data,identifier,generation):
    try:
        r=await asyncio.wait_for(episodeart._CLIENT.get(f'{episodeart._BASE}/person/{identifier}',params={'language':'zh-CN'}),6)
        r.raise_for_status();raw=r.json()
        if raw.get('id')!=identifier:return
        data=dict(data)
        for field in ('biography','birthday','deathday','place_of_birth','gender','also_known_as','imdb_id','known_for_department'):
            data[field]=raw.get(field) or ([] if field=='also_known_as' else '')
        data['detail']=True
        await artcache.put(('title-person-v1',guid),json.dumps(data,ensure_ascii=False).encode(),generation)
    except (asyncio.TimeoutError,ValueError,TypeError,KeyError,AttributeError):pass
    except httpx.HTTPError:pass


async def person(guid,*,detail=True):
    """演员档案：立即返回本地轻量档案；缺简介时后台补齐，下次打开即完整（不等待 TMDb）。"""
    saved=await artcache.get(('title-person-v1',guid))
    if not saved:return None
    try:data=json.loads(saved)
    except ValueError:return None
    if not isinstance(data,dict) or data.get('guid')!=guid:return None
    # The native actor page can open even offline using its cached lightweight record.
    if not detail or data.get('detail') or not episodeart.enabled():return data
    identifier=data.get('tmdb_id')
    if not isinstance(identifier,int) or identifier<=0:return data
    if guid not in _PERSON_TASKS and len(_PERSON_TASKS)<4:
        task=asyncio.get_running_loop().create_task(_fill_person(guid,data,identifier,artcache._generation))
        _PERSON_TASKS[guid]=task
        def done(future):
            _PERSON_TASKS.pop(guid,None)
            if not future.cancelled():future.exception()
        task.add_done_callback(done)
    return data


def picture(guid,kind,title,year,fallback):
    # A URL pointer only. Building a poster wall must never schedule TMDb work.
    if kind=='movie' and episodeart.enabled() and key(kind,title,year) and re.fullmatch('[a-f0-9]{32}',str(guid or '')):
        return f'/online/movie-backdrop/{guid}.jpg?v={episodeart._EPOCH}'
    return fallback
