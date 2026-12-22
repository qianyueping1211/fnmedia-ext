import asyncio,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock,Mock
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import artcache,episodeart,webdisplay,app

class CacheTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.temp=tempfile.TemporaryDirectory()
  self.disk=patch.object(artcache,'_PATH',Path(self.temp.name)/'cache.sqlite');self.disk.start()
  await artcache.call('init');episodeart._IMAGES.clear();episodeart._TITLES.clear()
 async def asyncTearDown(self):
  await episodeart.stop();await artcache.call('clear');self.disk.stop();self.temp.cleanup();episodeart._EPOCH=0
 async def test_persistent_identity_and_small_image_avoid_repeated_network(self):
  calls=[]
  def handler(req):
   calls.append(req.url.path)
   if '/search/' in req.url.path:return httpx.Response(200,json={'results':[{'id':42,'name':'Title','first_air_date':'2026-01-01'}]})
   if '/episode/' in req.url.path:return httpx.Response(200,json={'season_number':1,'episode_number':2,'still_path':'/test.jpg'})
   return httpx.Response(200,content=b'\xff\xd8\xffpicture',headers={'content-type':'image/jpeg'})
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(handler))
  await artcache.put(('episode',('Title','2026',1,2)),b'invalid\xff',artcache._generation)
  await artcache.put(('image','https://image.tmdb.org/t/p/w300/test.jpg'),b'invalid image',artcache._generation)
  url=await episodeart.resolve('Title','2026',1,2)
  await episodeart.fetch_image(episodeart.thumbnail_image(url))
  self.assertEqual(len(calls),3)
  episodeart._IMAGES.clear();episodeart._TITLES.clear()
  url=await episodeart.resolve('Title','2026',1,2)
  response=await episodeart.fetch_image(episodeart.thumbnail_image(url))
  self.assertEqual(len(calls),3);self.assertEqual(response.content,b'\xff\xd8\xffpicture')
  await episodeart.clear_cache()
  self.assertIn('?v=',episodeart.picture('a'*32,'Title','2026',1,2,'fallback',thumbnail=True))
  self.assertIsNone(await artcache.get(('episode',('Title','2026',1,2))))
 async def test_many_cached_cards_are_not_rejected_by_network_queue_limit(self):
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(AssertionError('must use cache'))))
  for ep in range(1,31):
   await artcache.put(('episode',('Title','2026',1,ep)),f'https://image.tmdb.org/t/p/w780/ep{ep}.jpg'.encode(),artcache._generation)
  urls=await asyncio.gather(*(episodeart.resolve('Title','2026',1,ep) for ep in range(1,31)))
  self.assertTrue(all(urls));self.assertFalse(episodeart._PENDING)
 async def test_clear_generation_prevents_old_task_repopulating_disk(self):
  generation=artcache._generation
  await artcache.call('clear')
  await artcache.put('old',b'data',generation)
  self.assertIsNone(await artcache.get('old'))
 async def test_bounds_expiry_and_invalid_images(self):
  await artcache.put('large',b'x'*(1024*1024+1),artcache._generation)
  self.assertIsNone(await artcache.get('large'))
  with patch.object(artcache,'MAX_ROWS',2):
   for i in range(3):await artcache.put(i,b'x',artcache._generation)
   self.assertIsNone(await artcache.get(0));self.assertEqual(await artcache.get(2),b'x')
  self.assertFalse(episodeart._mime(b'<html>bad</html>'))
  with patch.object(artcache,'TTL',-1):await artcache.put('expired',b'x',artcache._generation)
  self.assertIsNone(await artcache.get('expired'))
 async def test_background_is_bounded_and_uses_one_season_query(self):
  entered=asyncio.Event();release=asyncio.Event();calls=[]
  async def handler(req):
   calls.append(req.url.path)
   if '/search/' in req.url.path:return httpx.Response(200,json={'results':[{'id':42,'name':'Title','first_air_date':'2026-01-01'}]})
   if '/season/' in req.url.path:
    entered.set();await release.wait()
    self.assertTrue(req.url.path.endswith('/season/1'))
    return httpx.Response(200,json={'season_number':1,'episodes':[{'season_number':1,'episode_number':i,'still_path':f'/ep{i}.jpg'} for i in range(1,56)]})
   return httpx.Response(200,content=b'\xff\xd8\xffpicture')
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(handler))
  episodeart.prepare('Title','2026',[(1,i) for i in range(1,56)])
  episodeart.prepare('Other','2026',[(1,1)])
  self.assertEqual(len(episodeart._BACKGROUND),1)
  await entered.wait()
  # A foreground fourth-episode request joins the season batch, not a second API call.
  fourth=asyncio.create_task(episodeart.resolve('Title','2026',1,4))
  release.set();await asyncio.gather(*list(episodeart._BACKGROUND.values()))
  self.assertTrue((await fourth).endswith('/ep4.jpg'))
  self.assertEqual(sum('/season/' in path for path in calls),1)
  self.assertEqual(sum('/t/p/w300/' in path for path in calls),30)
  self.assertEqual(await artcache.get(('episode',('Title','2026',1,31))),None)
  before=len(calls)
  episodeart._IMAGES.clear();episodeart._TITLES.clear()
  episodeart.prepare('Title','2026',[(1,i) for i in range(1,31)])
  await asyncio.gather(*list(episodeart._BACKGROUND.values()))
  self.assertEqual(len(calls),before)
 async def test_slow_thumbnail_does_not_block_later_episode_images(self):
  first=asyncio.Event();second=asyncio.Event();release=asyncio.Event()
  async def seed(keys):
   for key in keys:episodeart._remember(episodeart._IMAGES,key,f'https://image.tmdb.org/t/p/w780/ep{key[3]}.jpg',86400,512)
  async def fetch(url):
   if url.endswith('/ep1.jpg'):first.set();await release.wait()
   if url.endswith('/ep2.jpg'):second.set()
  with patch.object(episodeart,'_CLIENT',object()),patch.object(episodeart,'_seed_season',new=seed),patch.object(episodeart,'fetch_image',new=fetch):
   episodeart.prepare('Title','2026',[(1,1),(1,2),(1,3)])
   await asyncio.wait_for(first.wait(),1);await asyncio.wait_for(second.wait(),1)
   release.set();await asyncio.gather(*list(episodeart._BACKGROUND.values()))
 async def test_failed_season_batch_does_not_expand_to_thirty_timeouts(self):
  calls=[]
  def handler(req):
   calls.append(req.url.path)
   if '/search/' in req.url.path:return httpx.Response(200,json={'results':[{'id':42,'name':'Title','first_air_date':'2026-01-01'}]})
   raise httpx.ConnectTimeout('offline',request=req)
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(handler))
  episodeart.prepare('Title','2026',[(1,i) for i in range(1,31)])
  await asyncio.gather(*list(episodeart._BACKGROUND.values()))
  self.assertEqual(len(calls),2)
  self.assertEqual(await episodeart.resolve('Title','2026',1,4),'')
  self.assertEqual(len(calls),2)
 async def test_readiness_only_reports_real_local_thumbnails_without_network(self):
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(AssertionError('readiness must be local only'))))
  key=('Title','2026',1,4);url='https://image.tmdb.org/t/p/w780/fourth.jpg'
  await artcache.put(('episode',key),url.encode(),artcache._generation)
  self.assertFalse((await episodeart.ready([key]))[key]['ready'])
  await artcache.put(('image',episodeart.thumbnail_image(url)),b'\xff\xd8\xffpicture',artcache._generation)
  result=await episodeart.ready([key]);self.assertRegex(result[key]['revision'],r'^[a-f0-9]{16}$')
  self.assertTrue(result[key]['ready'])
  await episodeart.clear_cache();self.assertEqual(await episodeart.ready([key]),{})
 async def test_online_episode_route_marks_season_and_supplies_thumbnail_urls(self):
  import store as storemodule
  from starlette.requests import Request
  st=storemodule.Store();brief={'guid':'a'*32,'title':'Title','year':'2026','type_name':'电视剧','lines':{'s::m':[{'title':'第1集','url':'https://fixture/1.m3u8','direct':True}]}}
  st._titles={brief['guid']:brief};st._rebuild_index();season=st.seasons(brief['guid'])[0]['guid']
  req=Request({'type':'http','method':'GET','path':'/v/api/v1/episode/list/'+season,'headers':[],'query_string':b'','app':app.app})
  with patch.object(app,'store',st),patch.object(storemodule,'store',st),patch.object(app,'_load_t4_detail',new=AsyncMock(return_value=None)),patch.object(episodeart,'_CLIENT',object()),patch.object(episodeart,'prepare',new=Mock()) as prepare:
   response=await app.episode_list_route(season,req)
  self.assertEqual(response.headers['X-Fnmedia-Online-Season'],season)
  self.assertIn(b'/episode-still-thumb/',response.body);prepare.assert_called_once()
 async def test_artwork_cache_is_cleared_from_upstream_cache_manager(self):
  with patch.object(episodeart,'clear_cache',new=AsyncMock()) as clear,patch.object(app,'_admin_write_allowed',return_value=True):
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url='http://fixture.test') as c:
    sizes=(await c.get('/v/api/ext/cache')).json()['data']
    self.assertIn('artwork',sizes)
    r=(await c.post('/v/api/ext/cache/clear',json={'targets':['search']})).json()
    clear.assert_not_awaited()
    r=(await c.post('/v/api/ext/cache/clear',json={'targets':['artwork']})).json()
  self.assertEqual(r['data']['cleared'],['artwork']);self.assertFalse(r['data']['restart'])
  clear.assert_awaited_once()
  self.assertEqual((await asyncio.sleep(0)),None)
 async def test_artwork_clear_failure_is_reported_not_swallowed(self):
  with patch.object(episodeart,'clear_cache',new=AsyncMock(side_effect=OSError('database is locked'))),patch.object(app,'_admin_write_allowed',return_value=True):
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url='http://fixture.test') as c:
    r=(await c.post('/v/api/ext/cache/clear',json={'targets':['search','artwork']})).json()
  self.assertEqual(r['code'],1)
  self.assertEqual(r['data']['cleared'],['search'])
  self.assertEqual(r['data']['failed'],[{'target':'artwork','reason':'database is locked'}])
  self.assertIsInstance(r['data']['elapsed_ms'],int)
  self.assertIn('database is locked',r['msg'])
 def test_old_tmdb_artwork_settings_routes_are_gone(self):
  paths={getattr(r,'path','') for r in app.app.routes}
  self.assertFalse({p for p in paths if p.startswith('/v/api/ext/tmdb-artwork')})

class DisplayTests(unittest.TestCase):
 def test_current_native_modules_patch_once_and_unknown_version_fails_open(self):
  root=Path(__file__).resolve().parents[4]
  for filename,local in [(list(webdisplay.MODULES)[0],'current-ui-0.js'),(list(webdisplay.MODULES)[1],'current-episode-widgets.js')]:
   path=root/'work'/local
   if not path.exists():continue
   original=path.read_text(encoding='utf-8')
   modified=webdisplay.module(filename,original)
   self.assertNotEqual(original,modified)
   self.assertEqual(webdisplay.module(filename,modified),modified)
  self.assertEqual(webdisplay.module('unknown.js','original'),'original')
 def test_importmap_precedes_native_modules_and_scopes_virtual_seasons(self):
  name=next(iter(webdisplay.MODULES))
  text='<html><head><script type="module" src="/v/assets/main.js"></script><link rel="modulepreload" href="/v/assets/'+name+'"></head></html>'
  result=webdisplay.html(text,['a'*32,'invalid'])
  self.assertLess(result.index('type="importmap"'),result.index('type="module"'))
  self.assertIn('/v/assets/fnmedia-ui-130-'+name,result)
  self.assertNotIn('"invalid"',result)
  self.assertIn('48vh + 40px',result)
  self.assertEqual(webdisplay.html(result,[]),result)
