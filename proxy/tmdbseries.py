"""Verified series/season fallback for TV names such as Title2 or Title 第四季."""
import asyncio
import json
import re
from collections import OrderedDict
import artcache

_MEMORY=OrderedDict()
_DETAILS=OrderedDict()
_PENDING={}


def _norm(value):return re.sub(r'[\W_]+','',str(value or '')).casefold()


def season_hint(title):
    text=str(title or '').strip()
    match=re.fullmatch(r'(.+?)\s*第\s*([0-9一二三四五六七八九十两]+)\s*季',text)
    if match:
        base,number=match.groups()
        digits={'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
        if number.isdigit():number=int(number)
        elif '十' in number:
            parts=number.split('十')
            if len(parts)!=2:return None
            number=(digits.get(parts[0],1) if parts[0] else 1)*10+(digits.get(parts[1],0) if parts[1] else 0)
        else:number=digits.get(number,0)
    else:
        match=re.fullmatch(r'(.+?)(\d{1,2})',text)
        if not match:return None
        base,number=match.groups();number=int(number)
        # Do not treat a trailing year (or a title consisting of numbers) as a season.
        if base[-1:].isdigit():return None
    base=base.strip()
    return (base,number) if len(_norm(base))>=2 and 1<=number<=50 else None


def valid(raw,binding):
    if not isinstance(raw,dict) or raw.get('id')!=binding.get('id'):return False
    if not any(_norm(name)==_norm(binding['base']) for name in (raw.get('name'),raw.get('original_name')) if name):return False
    return any(isinstance(row,dict) and row.get('season_number')==binding['season']
               and str(row.get('air_date') or '')[:4]==binding['year'] for row in raw.get('seasons',[]))


async def binding(title,year,identifier=None,*,disk=True):
    if not season_hint(title):return None
    key=(title,year);value=_MEMORY.get(key)
    if value is None and disk:
        saved=await artcache.get(('series-season-v1',title,year))
        if saved:
            try:
                candidate=json.loads(saved)
                hint=season_hint(title)
                if hint and candidate.get('base')==hint[0] and candidate.get('season')==hint[1] and candidate.get('year')==year and isinstance(candidate.get('id'),int):
                    value=candidate;_MEMORY[key]=value
            except (ValueError,AttributeError):pass
    if value and (identifier is None or value['id']==identifier):return value
    return None


async def resolve(client,base_url,title,year,*,persist=False):
    hint=season_hint(title)
    if not hint:return None
    cached=await binding(title,year,disk=persist)
    if cached:return cached
    key=(title,year)
    if key in _PENDING:return await asyncio.shield(_PENDING[key])
    if len(_PENDING)>=2:return None
    async def run():
        base,season=hint;generation=artcache._generation
        response=await client.get(base_url+'/search/tv',params={'query':base,'language':'zh-CN'})
        response.raise_for_status()
        matches={row['id'] for row in response.json().get('results',[]) if isinstance(row,dict) and isinstance(row.get('id'),int) and row['id']>0
                 and any(_norm(name)==_norm(base) for name in (row.get('name'),row.get('original_name')) if name)}
        if len(matches)!=1:return None
        identifier=next(iter(matches))
        response=await client.get(f'{base_url}/tv/{identifier}',params={'language':'zh-CN','append_to_response':'credits,aggregate_credits'})
        response.raise_for_status();raw=response.json()
        result={'id':identifier,'base':base,'season':season,'year':year}
        if not valid(raw,result):return None
        _MEMORY[key]=result;_DETAILS[key]=raw
        while len(_MEMORY)>128:_MEMORY.popitem(last=False)
        while len(_DETAILS)>128:_DETAILS.popitem(last=False)
        if persist:await artcache.put(('series-season-v1',title,year),json.dumps(result,ensure_ascii=False).encode(),generation)
        return result
    task=asyncio.create_task(run());_PENDING[key]=task
    def done(future):
        if _PENDING.get(key) is future:_PENDING.pop(key,None)
        if not future.cancelled():future.exception()
    task.add_done_callback(done)
    return await asyncio.shield(task)


async def episode_season(title,year,identifier,season,*,disk=True):
    mapped=await binding(title,year,identifier,disk=disk)
    if not mapped:return season
    return mapped['season'] if season in (1,mapped['season']) else None


def detail(title,year):return _DETAILS.get((title,year))


async def stop():
    tasks=list(_PENDING.values())
    for task in tasks:task.cancel()
    await asyncio.gather(*tasks,return_exceptions=True)
    _PENDING.clear();_MEMORY.clear();_DETAILS.clear()
