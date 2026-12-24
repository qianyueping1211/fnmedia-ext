import asyncio,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,artcache,episodeart,titlemeta,inject,store as storemodule
from starlette.requests import Request
from starlette.responses import Response


def _pu(p):
    """custom：上游 1.4.28 起海报 token 带片名/年份（JSON），按解码后的图源 URL 比较。"""
    import app as _a
    tok=_a._online_tok(p)
    return _a._decode_poster_tok(tok.split('?')[0][:-4])[0] if tok else p

class TitleMetadataTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.temp=tempfile.TemporaryDirectory();self.disk=patch.object(artcache,'_PATH',Path(self.temp.name)/'cache.sqlite');self.disk.start()
  await artcache.call('init');await titlemeta.stop();episodeart._TITLES.clear();episodeart._IMAGES.clear();self.calls=[]
 async def asyncTearDown(self):
  await episodeart.stop();await artcache.call('init');self.disk.stop();self.temp.cleanup()
 def handler(self,req):
  self.calls.append(req.url.path)
  if req.url.path.endswith('/search/movie'):return httpx.Response(200,json={'results':[{'id':42,'title':'每时每刻','release_date':'2026-01-01'}]})
  if req.url.path.endswith('/search/tv'):return httpx.Response(200,json={'results':[{'id':43,'name':'长征','first_air_date':'2026-01-01'}]})
  if req.url.path.endswith('/movie/42'):
   self.assertEqual(req.url.params['append_to_response'],'credits')
   return httpx.Response(200,json={'id':42,'title':'每时每刻','release_date':'2026-01-01','backdrop_path':'/movie.jpg','credits':{'crew':[{'id':1,'name':'导演','job':'Director','profile_path':'/director.jpg'}],'cast':[{'id':2,'name':'演员','character':'角色','profile_path':'/actor.jpg'}]}})
  if req.url.path.endswith('/tv/43'):
   return httpx.Response(200,json={'id':43,'name':'长征','first_air_date':'2026-01-01','backdrop_path':'/tv.jpg','aggregate_credits':{'crew':[{'id':1,'name':'导演','jobs':[{'job':'Director'}]}],'cast':[{'id':2,'name':'演员','roles':[{'character':'角色A'},{'character':'角色B'}],'profile_path':'/actor.jpg'}]}})
  if req.url.path.endswith('/person/2'):return httpx.Response(200,json={'id':2,'biography':'演员简介','birthday':'1990-01-01'})
  raise AssertionError(req.url.path)
 async def test_movie_backdrop_credits_identity_and_disk_reuse_share_two_requests(self):
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
  a,b=await asyncio.gather(titlemeta.resolve('movie','每时每刻','2026'),titlemeta.resolve('movie','每时每刻','2026'))
  self.assertEqual(len(self.calls),2);self.assertEqual(a,b)
  self.assertEqual(a['backdrop'],'https://image.tmdb.org/t/p/original/movie.jpg')
  self.assertEqual([row['job'] for row in a['persons']],['Director','Actor']);self.assertEqual(a['persons'][1]['role'],'角色')
  await titlemeta.stop()
  self.assertEqual(await titlemeta.resolve('movie','每时每刻','2026'),a);self.assertEqual(len(self.calls),2)
  guid=a['persons'][1]['person_guid'];info=await titlemeta.person(guid)
  # custom: 首次立即返回轻量档案（不等 TMDb），简介在后台补齐
  self.assertEqual(info['biography'],'');self.assertEqual(info['name'],'演员')
  await asyncio.gather(*list(titlemeta._PERSON_TASKS.values()))
  self.assertEqual(len(self.calls),3)
  self.assertEqual((await titlemeta.person(guid))['biography'],'演员简介');self.assertEqual(len(self.calls),3)
 async def test_tv_aggregate_cast_is_director_first_and_preserves_roles(self):
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
  data=await titlemeta.resolve('tv','长征','2026')
  self.assertEqual([p['job'] for p in data['persons']],['Director','Actor']);self.assertEqual(data['persons'][1]['role'],'角色A / 角色B')
  self.assertEqual(len(self.calls),2)
 async def test_ambiguous_wrong_year_and_mismatched_detail_fail_closed(self):
  for results in ([{'id':42,'title':'每时每刻','release_date':'2025-01-01'}],[{'id':i,'title':'每时每刻','release_date':'2026-01-01'} for i in (42,43)]):
   await titlemeta.stop();calls=[]
   # custom: 「查不到」会落盘 7 天；本用例逐个场景验证，场景之间清掉该记录
   await artcache.delete(('title-negative-v1',titlemeta.key('movie','每时每刻','2026')))
   def handler(req):calls.append(req);return httpx.Response(200,json={'results':results})
   episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(handler))
   self.assertEqual(await titlemeta.resolve('movie','每时每刻','2026'),{});self.assertEqual(len(calls),1)
   await episodeart.stop()
  def changed(req):
   if '/search/' in req.url.path:return self.handler(req)
   return httpx.Response(200,json={'id':42,'title':'另一电影','release_date':'2026-01-01','credits':{'cast':[]}})
  await artcache.delete(('title-negative-v1',titlemeta.key('movie','每时每刻','2026')))
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(changed))
  self.assertEqual(await titlemeta.resolve('movie','每时每刻','2026'),{})
 async def test_cache_clear_removes_title_and_person_without_touching_settings(self):
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
  data=await titlemeta.resolve('movie','每时每刻','2026');guid=data['persons'][0]['person_guid']
  self.assertIsNotNone(await titlemeta.person(guid,detail=False))
  await episodeart.clear_cache();self.assertFalse(titlemeta._MEMORY);self.assertIsNone(await titlemeta.person(guid,detail=False))
 async def test_person_module_handles_cold_chart_and_preserves_native_local_forwarding(self):
  meta={'guid':'a'*32,'cat':'movie','title':'每时每刻','year':'2026','cover':'https://poster.test/cover.jpg'}
  req=Request({'type':'http','method':'POST','path':'/v/api/v1/person/list/'+meta['guid'],'headers':[],'query_string':b'','app':app.app})
  req._body=b'{}'
  episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
  with patch.object(app.store,'get_title_by_guid',return_value=None),patch.object(app.store,'get_episode',return_value=None),patch.object(app.store,'get_season',return_value=None),patch.object(app.chart_cache,'is_chart_guid',return_value=True),patch.object(app.chart_cache,'get_guid',return_value=meta):
   # 冷缓存：不等待 TMDb，交给上游兜底，同时后台补齐。
   self.assertIsNone(await app._custom_person_list(meta['guid'],req))
   self.assertTrue(titlemeta._PENDING)
   await asyncio.gather(*list(titlemeta._PENDING.values()))
   result=await app.person_list(meta['guid'],req)
  data=json.loads(result.body)['data'];self.assertEqual(data['total'],2)
  self.assertEqual(data['list'][0]['job'],'Director');self.assertTrue(data['list'][1]['profile_path'].startswith('/online/'))
  with patch.object(app,'_metadata_context',return_value=None),patch.object(app,'forward_upstream',new=AsyncMock(return_value=Response(b'native'))) as forward:
   result=await app.person_list('native',req);self.assertEqual(result.body,b'native');forward.assert_awaited_once()
 def test_season_and_variety_use_parent_tv_identity(self):
  st=storemodule.Store();brief={'guid':'a'*32,'title':'综艺','year':'2026','type_name':'综艺','lines':{'s::a':[{'title':'第1集','url':'https://fixture/1.m3u8','direct':True}]}}
  st._titles={brief['guid']:brief};st._rebuild_index();season=st.seasons(brief['guid'])[0]['guid']
  with patch.object(app,'store',st):
   context=app._metadata_context(season)
  self.assertEqual(context[:4],(brief['guid'],'tv','综艺','2026'))
 def test_movie_categories_are_not_misclassified_as_tv(self):
  for category in ('剧情片','喜剧片','动画电影','纪录片'):
   brief={'guid':'a'*32,'title':'电影','year':'2026','type_name':category,'lines':{}}
   with patch.object(app.store,'get_episode',return_value=None),patch.object(app.store,'get_season',return_value=None),patch.object(app.store,'get_title_by_guid',return_value=brief):
    self.assertEqual(app._metadata_context(brief['guid'])[1],'movie')
 async def test_movie_fallback_remains_original_poster_on_missing_or_bad_backdrop(self):
  req=Request({'type':'http','method':'GET','path':'/online/movie-backdrop/'+('a'*32)+'.jpg','headers':[],'query_string':b'','app':app.app})
  context=('a'*32,'movie','每时每刻','2026','https://source.test/poster.jpg')
  serve=AsyncMock(side_effect=[Response(b'bad',status_code=502),Response(b'poster',media_type='image/jpeg')])
  with patch.object(app,'_metadata_context',return_value=context),patch.object(titlemeta,'resolve',new=AsyncMock(return_value={'backdrop':'https://image.tmdb.org/t/p/original/movie.jpg'})),patch.object(app,'_serve_online_poster',new=serve):
   response=await app.movie_backdrop_image('a'*32,req)
  self.assertEqual(response.body,b'poster');self.assertEqual(response.headers['cache-control'],'no-store')
 def test_native_card_navigation_has_artwork_pointer_without_remote_warmup(self):
  item={'guid':'a'*32,'cat':'movie','title':'每时每刻','year':'2026','cover':'https://douban.test/poster.jpg'}
  brief={'guid':'a'*32,'type_name':'剧情片','title':'每时每刻','year':'2026','poster':item['cover'],'lines':{}}
  with patch.object(episodeart,'enabled',return_value=True),patch.object(titlemeta,'schedule',side_effect=AssertionError('poster wall must not start lookup')):
   chart=app.chart_card(item);search=inject.search_item(brief)
  for row in (chart,search):
   self.assertEqual(_pu(row['posters']),_pu(inject._poster(item['cover'])));self.assertIn('/movie-backdrop/',row['backdrops'])
 def test_detail_art_only_updates_backdrop_and_does_not_change_playback_fields(self):
  data={'guid':'a'*32,'type':'Movie','title':'每时每刻','release_date':'2026','can_play':1,'play_item_guid':'a'*32,'posters':'douban','backdrops':'douban'}
  with patch.object(episodeart,'enabled',return_value=True),patch.object(titlemeta,'schedule'):
   app._apply_title_artwork(data)
  self.assertIn('/movie-backdrop/',data['backdrops']);self.assertEqual(data['posters'],'douban');self.assertEqual(data['can_play'],1);self.assertEqual(data['play_item_guid'],'a'*32)
