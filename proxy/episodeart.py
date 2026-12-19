"""Optional TMDb episode artwork for visible continue-watching cards only.

Strict title/year/season/episode matching; bounded, local episode still cache.
Only the visited season is prepared. No playback dependencies or full metadata sync.
"""
import asyncio
import hashlib
import re
import time
from collections import OrderedDict
import httpx
import artsettings
import artcache
import tmdbseries
import tmdbbinding

_BASE='https://api.themoviedb.org/3'
_CLIENT=None
_PENDING={}
_IMAGES=OrderedDict()
_TITLES=OrderedDict()
_MAX_PENDING=2
_BACKGROUND={}
_IMAGE_TASKS={}
_EPOCH=0
_SEASON_TASKS={}


class _ArtworkHTTP:
    """Only TMDb artwork traffic: configured proxy first, then direct."""
    def __init__(self, token='', *, api_key='', proxy=''):
        self._token=token.replace('\\_', '_')
        self._api_key=api_key
        self.last_route=''
        self._proxy_retry_after={}
        # custom: 连接池放大到 8，但 API 仍由 _sem 限 2 并发（保护 TMDb 速率）；图片 CDN
        # 单独 _img_sem 限 6 并发。原先 API 与图片共用 2 个位置，详情页十几张头像/剧照
        # 只能两两排队，单张约 0.8s 时排到后面要等 1.5～2s。
        opts=dict(timeout=httpx.Timeout(4,connect=1.5),trust_env=False,
                  limits=httpx.Limits(max_connections=8,max_keepalive_connections=8))
        self._clients=[]
        if proxy:self._clients.append(('proxy',httpx.AsyncClient(proxy=proxy,**opts)))
        self._clients.append(('direct',httpx.AsyncClient(**opts)))
        self._sem=asyncio.Semaphore(2)
        self._img_sem=asyncio.Semaphore(6)

    async def get(self,url,**kwargs):
        host=httpx.URL(url).host
        if host not in ('api.themoviedb.org','image.tmdb.org'):
            raise ValueError('Not a TMDb artwork host')
        headers=dict(kwargs.pop('headers',{}) or {})
        # Never send the API credential to the image CDN.
        if host=='api.themoviedb.org':
            if self._token:headers['Authorization']='Bearer '+self._token
            elif self._api_key:
                params=dict(kwargs.pop('params',{}) or {})
                params['api_key']=self._api_key
                kwargs['params']=params
        async with (self._img_sem if host=='image.tmdb.org' else self._sem):
            for index,(route,client) in enumerate(self._clients):
                if route=='proxy' and self._proxy_retry_after.get(host,0)>time.monotonic():continue
                try:
                    r=await client.get(url,headers=headers,**kwargs)
                    if index<len(self._clients)-1 and (r.status_code>=500 or r.status_code in (403,429)):
                        self._proxy_retry_after[host]=time.monotonic()+60
                        await r.aclose()
                        continue
                    self.last_route=route
                    return r
                except httpx.TransportError:
                    if route=='proxy':self._proxy_retry_after[host]=time.monotonic()+60
                    if index==len(self._clients)-1:raise

    async def aclose(self):
        await asyncio.gather(*(c.aclose() for _,c in self._clients))


async def fetch_image(url):
    if _CLIENT is None:raise ValueError('Episode artwork is disabled')
    if httpx.URL(url).host!='image.tmdb.org':raise ValueError('Not a TMDb image')
    small='/t/p/w300/' in url or '/t/p/w185/' in url
    if small:
        cached=await artcache.get(('image',url))
        if cached and _mime(cached):return httpx.Response(200,content=cached,headers={'content-type':_mime(cached)},request=httpx.Request('GET',url))
    if url in _IMAGE_TASKS:return await asyncio.shield(_IMAGE_TASKS[url])
    async def fetch():
        generation=artcache._generation
        r=await asyncio.wait_for(_CLIENT.get(url),timeout=5.5)
        if small and r.status_code==200 and _mime(r.content) and len(r.content)<=1024*1024:
            await artcache.put(('image',url),r.content,generation)
        return r
    if len(_IMAGE_TASKS)>=32:raise ValueError('Artwork image queue is full')
    task=asyncio.create_task(fetch());_IMAGE_TASKS[url]=task
    def done(future):
        if _IMAGE_TASKS.get(url) is future:_IMAGE_TASKS.pop(url,None)
        if not future.cancelled():future.exception()
    task.add_done_callback(done)
    try:return await asyncio.shield(task)
    finally:
        if task.done():_IMAGE_TASKS.pop(url,None)


_PREFETCHING=set()


def prefetch_images(urls, limit=12):
    """custom: 后台预取一批 TMDb 小图（演员头像 w185 / 剧照缩略 w300）进本地缓存，
    浏览器随后来取时直接命中。已缓存/在途的跳过；失败静默；不阻塞调用方。"""
    if _CLIENT is None:return
    todo=[]
    for url in urls or []:
        url=str(url or '')
        if not url.startswith('https://image.tmdb.org/t/p/'):continue
        if not ('/t/p/w185/' in url or '/t/p/w300/' in url):continue
        if url in _PREFETCHING or url in _IMAGE_TASKS or url in todo:continue
        todo.append(url)
        if len(todo)>=limit:break
    if not todo:return
    async def one(url):
        try:
            if await artcache.get(('image',url)):return
            await fetch_image(url)
        except Exception:  # noqa: BLE001
            pass
        finally:
            _PREFETCHING.discard(url)
    for url in todo:
        _PREFETCHING.add(url)
        try:
            task=asyncio.get_event_loop().create_task(one(url))
            task.add_done_callback(lambda t:None if t.cancelled() else t.exception())
        except RuntimeError:
            _PREFETCHING.discard(url)


def start():
    global _CLIENT
    settings=artsettings.effective()
    if not (settings['token'] or settings['api_key']):return
    if _CLIENT is None:
        _CLIENT=_ArtworkHTTP(settings['token'],api_key=settings['api_key'],proxy=settings['proxy'])


async def reload_settings():
    await stop()
    _IMAGES.clear();_TITLES.clear()
    start()


async def test_settings(settings):
    if not (settings['token'] or settings['api_key']):
        return {'ok':False,'message':'请填写 API 读访问令牌或 API 密钥'}
    client=_ArtworkHTTP(settings['token'],api_key=settings['api_key'],proxy=settings['proxy'])
    try:
        response=await asyncio.wait_for(client.get(_BASE+'/configuration'),timeout=6)
        if response.status_code in (401,403):return {'ok':False,'message':'认证失败，请检查令牌或密钥'}
        response.raise_for_status()
        if not isinstance(response.json().get('images'),dict):
            return {'ok':False,'message':'接口返回内容不正确'}
        return {'ok':True,'message':'TMDb 接口连接成功（'+('代理' if client.last_route=='proxy' else '直连')+'）'}
    except (httpx.HTTPError,asyncio.TimeoutError,ValueError,AttributeError):
        return {'ok':False,'message':'接口测试失败，请检查代理、网络和凭据'}
    finally:await client.aclose()


async def stop():
    global _CLIENT
    import titlemeta
    await titlemeta.stop()
    tasks=list(_PENDING.values())+list(_BACKGROUND.values())+list(_IMAGE_TASKS.values())+list(_SEASON_TASKS.values())
    for task in tasks:task.cancel()
    await asyncio.gather(*tasks,return_exceptions=True)
    _PENDING.clear();_BACKGROUND.clear();_IMAGE_TASKS.clear();_SEASON_TASKS.clear()
    await tmdbseries.stop()
    if _CLIENT is not None:await _CLIENT.aclose()
    _CLIENT=None


def _remember(cache,key,value,ttl,limit):
    cache[key]=(time.monotonic()+ttl,value)
    cache.move_to_end(key)
    while len(cache)>limit:cache.popitem(last=False)


def _cached(cache,key):
    record=cache.get(key)
    if record is None:return False,None
    if record[0]<=time.monotonic():
        cache.pop(key,None)
        return False,None
    cache.move_to_end(key)
    return True,record[1]


def _key(title,year,season,episode):
    title=str(title or '').strip();year=str(year or '').strip()
    if not title or not re.fullmatch(r'\d{4}',year):return None
    if not str(season).isdigit() or not str(episode).isdigit():return None
    sn,en=int(season),int(episode)
    if sn<0 or en<1:return None
    return title,year,sn,en


def get(title,year,season,episode,*,schedule=True):
    key=_key(title,year,season,episode)
    if key is None:return ''
    found,value=_cached(_IMAGES,key)
    if found:return value
    if not schedule or _CLIENT is None or key in _PENDING or len(_PENDING)>=_MAX_PENDING:return ''
    try:loop=asyncio.get_running_loop()
    except RuntimeError:return ''
    async def run():
        image=''
        ttl=900
        try:image=await asyncio.wait_for(_lookup(_CLIENT,key),timeout=5)
        except (httpx.HTTPError,asyncio.TimeoutError):ttl=30
        except (ValueError,TypeError,KeyError,AttributeError):pass
        finally:
            _PENDING.pop(key,None)
        _remember(_IMAGES,key,image,86400 if image else ttl,512)
    _PENDING[key]=loop.create_task(run())
    return ''


def _norm(title):
    return re.sub(r'[\W_]+','',str(title or '')).casefold()


async def _series_id(client,title,year):
    ident=tmdbbinding.identity('tv',title,year)
    if ident is None:return await _series_id_unlocked(client,title,year)
    # custom: 同一身份单飞，并发的剧照/简介/演员只搜索一次
    async with tmdbbinding.lock(ident):
        return await _series_id_unlocked(client,title,year)


async def _series_id_unlocked(client,title,year):
    found,series_id=_cached(_TITLES,(title,year))
    if found:return series_id
    persist=client is _CLIENT
    generation=artcache._generation
    # 1) 已验证的统一绑定（简介/演员/背景/剧照共用）
    bound=await tmdbbinding.get('tv',title,year) if persist else None
    if bound:
        _remember(_TITLES,(title,year),bound['tmdb_id'],86400,128)
        return bound['tmdb_id']
    if persist and tmdbbinding.negative('tv',title,year):return None
    saved=await artcache.get(('title',title,year)) if persist else None
    if saved:
        try:series_id=int(saved)
        except ValueError:series_id=None
        if series_id:
            _remember(_TITLES,(title,year),series_id,86400,128)
            await tmdbbinding.put('tv',title,year,series_id,'strict',generation=generation)
            return series_id
    mapped=await tmdbbinding_series(title,year,persist)
    if mapped:
        _remember(_TITLES,(title,year),mapped['id'],86400,128)
        if persist:await tmdbbinding.put('tv',title,year,mapped['id'],'season_suffix',mapped_season=mapped.get('season'),generation=generation)
        return mapped['id']
    # 2) 上游已缓存且通过本分支严格校验的 ID（不发请求）
    upstream=tmdbbinding.upstream_candidate('tv',title,year) if persist else None
    if upstream:
        _remember(_TITLES,(title,year),upstream,86400,128)
        await tmdbbinding.put('tv',title,year,upstream,'upstream_verified',generation=generation)
        return upstream
    # 3) 本分支严格搜索
    r=await client.get(_BASE+'/search/tv',params={'query':title,'first_air_date_year':year,'language':'zh-CN'})
    r.raise_for_status()
    matches={row['id'] for row in r.json().get('results',[]) if isinstance(row.get('id'),int) and row['id']>0
        and str(row.get('first_air_date') or '')[:4]==year
        and any(_norm(name)==_norm(title) for name in (row.get('name'),row.get('original_name')) if name)}
    series_id=next(iter(matches)) if len(matches)==1 else None
    strict=bool(series_id)
    mode='strict'
    if not matches:
        mapped=await tmdbseries.resolve(client,_BASE,title,year,persist=persist)
        if mapped:series_id=mapped['id'];mode='season_suffix'
    _remember(_TITLES,(title,year),series_id,86400 if series_id else 900,128)
    if strict and persist:await artcache.put(('title',title,year),str(series_id).encode(),generation)
    if persist:
        if series_id:
            await tmdbbinding.put('tv',title,year,series_id,mode,
                                  mapped_season=(mapped or {}).get('season') if mode=='season_suffix' else None,
                                  generation=generation)
        else:
            tmdbbinding.mark_negative('tv',title,year,'ambiguous' if len(matches)>1 else 'no_strict_match')
        tmdbbinding.shadow('tv',title,year,series_id,mode if series_id else 'miss')
    return series_id


async def tmdbbinding_series(title,year,persist):
    return await tmdbseries.binding(title,year,disk=persist)


def _still(data,season,episode):
    if data.get('season_number')!=season or data.get('episode_number')!=episode:return ''
    path=data.get('still_path')
    return 'https://image.tmdb.org/t/p/w780'+path if isinstance(path,str) and re.fullmatch(r'/[a-zA-Z0-9_-]+\.(jpg|png|webp)',path) else ''


async def _lookup(client,key):
    saved=await artcache.get(('episode',key)) if client is _CLIENT else None
    if saved:
        url=saved.decode('utf-8',errors='replace')
        if re.fullmatch(r'https://image\.tmdb\.org/t/p/w780/[a-zA-Z0-9_-]+\.(jpg|png|webp)',url):return url
    generation=artcache._generation
    title,year,season,episode=key
    series_id=await _series_id(client,title,year)
    if not series_id:return ''
    season=await tmdbseries.episode_season(title,year,series_id,season,disk=client is _CLIENT)
    if season is None:return ''
    r=await client.get(f'{_BASE}/tv/{series_id}/season/{season}/episode/{episode}',params={'language':'zh-CN'})
    r.raise_for_status()
    url=_still(r.json(),season,episode)
    if url and client is _CLIENT:await artcache.put(('episode',key),url.encode(),generation)
    return url


def _mime(data):
    if data.startswith(b'\xff\xd8\xff'):return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):return 'image/png'
    if data.startswith(b'RIFF') and data[8:12]==b'WEBP':return 'image/webp'
    return ''


def thumbnail_image(url):return url.replace('/t/p/w780/','/t/p/w300/')


def _saved_url(saved):
    if not saved:return ''
    url=saved.decode('utf-8',errors='replace')
    return url if re.fullmatch(r'https://image\.tmdb\.org/t/p/w780/[a-zA-Z0-9_-]+\.(jpg|png|webp)',url) else ''


async def _seed_season(keys):
    """Only still paths for at most 30 requested episodes; one season API query."""
    title,year,season=keys[0][:3]
    saved=await artcache.get_many([('episode',key) for key in keys])
    missing=[]
    for key,record in zip(keys,saved):
        url=_saved_url(record)
        if url:_remember(_IMAGES,key,url,86400,512)
        elif not _cached(_IMAGES,key)[0]:missing.append(key)
    if not missing:return
    generation=artcache._generation
    try:
        series_id=await asyncio.wait_for(_series_id(_CLIENT,title,year),6)
        if not series_id:
            for key in missing:_remember(_IMAGES,key,'',900,512)
            return
        season=await tmdbseries.episode_season(title,year,series_id,season)
        if season is None:return
        response=await asyncio.wait_for(_CLIENT.get(f'{_BASE}/tv/{series_id}/season/{season}',params={'language':'zh-CN'}),6)
        response.raise_for_status();data=response.json()
        if data.get('season_number')!=season or not isinstance(data.get('episodes'),list):raise ValueError('Wrong season')
        candidates={}
        for row in data['episodes']:
            if not isinstance(row,dict):continue
            number=row.get('episode_number')
            if isinstance(number,int) and number>0:
                url=_still(row,season,number)
                if url:candidates.setdefault(number,set()).add(url)
        entries=[]
        for key in missing:
            matches=candidates.get(key[3],set())
            url=next(iter(matches)) if len(matches)==1 else ''
            _remember(_IMAGES,key,url,86400 if url else 900,512)
            if url:entries.append((('episode',key),url.encode()))
        if entries:await artcache.put_many(entries,generation)
    except (httpx.HTTPError,asyncio.TimeoutError,ValueError,TypeError,KeyError,AttributeError):
        # A failed batch must not expand into thirty serial timeout requests.
        for key in missing:_remember(_IMAGES,key,'',30,512)


def prepare(title,year,episodes):
    """One bounded job for the visited season, never awaited by page/playback."""
    if not enabled() or not episodes:return
    keys=[_key(title,year,*coords) for coords in episodes[:30]]
    keys=list(dict.fromkeys(key for key in keys if key))
    if not keys:return
    identity=keys[0][:3]
    keys=[key for key in keys if key[:3]==identity]
    if identity in _BACKGROUND or len(_BACKGROUND)>=1:return
    seed=asyncio.create_task(_seed_season(keys));_SEASON_TASKS[identity]=seed
    async def run():
        try:
            await seed
            remaining=iter(keys)
            async def worker():
                for key in remaining:
                    if _CLIENT is None:break
                    try:
                        url=get(*key,schedule=False)
                        if url:await fetch_image(thumbnail_image(url))
                    except (httpx.HTTPError,asyncio.TimeoutError,ValueError,TypeError,KeyError,AttributeError):pass
                    await asyncio.sleep(0)
            # Two workers prevent one slow image from holding every later episode.
            await asyncio.gather(worker(),worker())
        finally:
            _BACKGROUND.pop(identity,None);_SEASON_TASKS.pop(identity,None)
    _BACKGROUND[identity]=asyncio.create_task(run())


async def ready(keys):
    """Local cache readiness only: never query TMDb or schedule a download."""
    keys=list(dict.fromkeys(key for key in keys if key))[:30]
    if not enabled() or not keys:return {}
    records=await artcache.get_many([('episode',key) for key in keys])
    urls=[_saved_url(record) for record in records]
    pictures=await artcache.get_many([('image',thumbnail_image(url)) for url in urls])
    result={}
    for key,url,picture in zip(keys,urls,pictures):
        if not url:continue
        complete=bool(picture and _mime(picture))
        revision=hashlib.sha256((url+':'+str(_EPOCH)+('ready' if complete else 'matched')).encode()).hexdigest()[:16]
        result[key]={'revision':revision,'ready':complete}
    return result


async def clear_cache():
    global _EPOCH
    import titlemeta
    await titlemeta.stop()
    tasks=list(_PENDING.values())+list(_BACKGROUND.values())+list(_IMAGE_TASKS.values())+list(_SEASON_TASKS.values())
    for task in tasks:task.cancel()
    await asyncio.gather(*tasks,return_exceptions=True)
    _PENDING.clear();_BACKGROUND.clear();_IMAGE_TASKS.clear();_SEASON_TASKS.clear()
    await tmdbseries.stop()
    _IMAGES.clear();_TITLES.clear();tmdbbinding.clear()
    epoch=await artcache.call('clear')
    if epoch is None:raise OSError('Artwork cache could not be cleared')
    _EPOCH=epoch


def enabled():
    return _CLIENT is not None


def picture(episode_guid,title,year,season,episode,fallback,*,original=False,thumbnail=False):
    if not enabled() or not re.fullmatch(r'[0-9a-f]{32}',str(episode_guid or '')) or _key(title,year,season,episode) is None:
        return fallback
    path='/online/episode-still-hd/' if original else ('/online/episode-still-thumb/' if thumbnail else '/online/episode-still/')
    return path+episode_guid+'.jpg'+('?v='+str(_EPOCH) if _EPOCH else '')


def original_image(url):
    prefix='https://image.tmdb.org/t/p/w780/'
    return 'https://image.tmdb.org/t/p/original/'+url[len(prefix):] if url.startswith(prefix) else url


async def resolve(title,year,season,episode):
    # Disk hits do not enter the bounded network queue: all cached cards can load
    # together after a restart, even while two unrelated cold lookups are running.
    key=_key(title,year,season,episode)
    if key and _CLIENT is not None:
        found,value=_cached(_IMAGES,key)
        if found:return value
        saved=await artcache.get(('episode',key))
        if saved:
            url=saved.decode('utf-8',errors='replace')
            if re.fullmatch(r'https://image\.tmdb\.org/t/p/w780/[a-zA-Z0-9_-]+\.(jpg|png|webp)',url):
                _remember(_IMAGES,key,url,86400,512)
                return url
    batch=_SEASON_TASKS.get(key[:3]) if key else None
    if batch is not None:
        try:await asyncio.wait_for(asyncio.shield(batch),timeout=6.5)
        except (asyncio.TimeoutError,httpx.HTTPError,ValueError):pass
    image=get(title,year,season,episode)
    if image:return image
    key=_key(title,year,season,episode)
    task=_PENDING.get(key)
    if task is not None:
        try:await asyncio.wait_for(asyncio.shield(task),timeout=5.5)
        except (asyncio.TimeoutError,httpx.HTTPError,ValueError,TypeError,KeyError):pass
    return get(title,year,season,episode,schedule=False)


def coordinates(ep):
    """Use explicit season/episode data or a numbered source label; never guess by index."""
    try:
        season=int(ep.get('season',1))
        if ep.get('episode_number') is not None:
            number=int(ep['episode_number'])
            return (season,number) if season>=0 and number>0 else None
        import t4
        key=t4.episode_key(ep.get('ep_title') or '', '')
        number=t4.episode_number(key)
        labelled_season=t4.episode_season(key)
        if number>0 and labelled_season==season:return season,number
    except (TypeError,ValueError):pass
    return None
