import asyncio,sys,unittest,tempfile
from pathlib import Path
from unittest.mock import patch,AsyncMock
from collections import OrderedDict
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import episodeart

class EpisodeArtTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.images=patch.dict(episodeart._IMAGES,{},clear=True);self.images.start()
  self.titles=patch.dict(episodeart._TITLES,{},clear=True);self.titles.start()
  self.client=patch.object(episodeart,'_CLIENT',None);self.client.start()
  self.temp=tempfile.TemporaryDirectory()
  self.disk=patch.object(episodeart.artcache,"_PATH",Path(self.temp.name)/"cache.sqlite");self.disk.start()
  self.calls=[]
 async def asyncTearDown(self):
  await episodeart.stop();self.client.stop();self.titles.stop();self.images.stop();self.disk.stop();self.temp.cleanup()
 def handler(self,req):
  self.calls.append(req)
  if '/search/' in req.url.path:
   self.assertEqual(req.url.params['first_air_date_year'],'2026')
   return httpx.Response(200,json={'results':[{'id':42,'name':'伟大的长征','first_air_date':'2026-10-09'},{'id':43,'name':'伟大的长征','first_air_date':'2025-01-01'}]})
  self.assertTrue(req.url.path.endswith('/tv/42/season/1/episode/2'))
  return httpx.Response(200,json={'season_number':1,'episode_number':2,'still_path':'/verified.jpg'})
 async def test_exact_year_season_episode_and_reuse_series_identity(self):
  async with httpx.AsyncClient(transport=httpx.MockTransport(self.handler)) as c:
   url=await episodeart._lookup(c,('伟大的长征','2026',1,2))
   self.assertEqual(url,'https://image.tmdb.org/t/p/w780/verified.jpg')
   await episodeart._lookup(c,('伟大的长征','2026',1,2))
  self.assertEqual(sum('/search/' in r.url.path for r in self.calls),1)
 async def test_ambiguous_or_wrong_year_never_uses_an_episode_image(self):
  for results in ([{'id':42,'name':'伟大的长征','first_air_date':'2025-01-01'}],[{'id':i,'name':'伟大的长征','first_air_date':'2026-01-01'} for i in (42,43)]):
   episodeart._TITLES.clear();calls=[]
   def h(req):calls.append(req);return httpx.Response(200,json={'results':results})
   async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
    self.assertEqual(await episodeart._lookup(c,('伟大的长征','2026',1,2)),'')
   self.assertEqual(len(calls),1)
 async def test_missing_or_mismatched_episode_still_returns_no_image(self):
  for data in ({'season_number':1,'episode_number':2,'still_path':None},{'season_number':1,'episode_number':3,'still_path':'/wrong.jpg'}):
   def h(req):return self.handler(req) if '/search/' in req.url.path else httpx.Response(200,json=data)
   async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
    self.assertEqual(await episodeart._lookup(c,('伟大的长征','2026',1,2)),'')
 async def test_nonblocking_bounded_requests_and_negative_cooldown(self):
  entered=asyncio.Event();release=asyncio.Event()
  async def h(req):entered.set();await release.wait();raise httpx.ConnectTimeout('private message',request=req)
  async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
   episodeart._CLIENT=c
   for ep in range(1,20):self.assertEqual(episodeart.get('伟大的长征','2026',1,ep),'')
   self.assertEqual(len(episodeart._PENDING),2)
   await entered.wait();release.set();await asyncio.gather(*list(episodeart._PENDING.values()))
   self.assertEqual(episodeart.get('伟大的长征','2026',1,1),'')
   self.assertFalse(episodeart._PENDING)
 async def test_missing_year_or_token_keeps_original_thumbnail(self):
  fallback='/online/old.jpg'
  self.assertEqual(episodeart.picture('e'*32,'伟大的长征','2026',1,2,fallback),fallback)
  async with httpx.AsyncClient(transport=httpx.MockTransport(self.handler)) as c:
   episodeart._CLIENT=c
   self.assertEqual(episodeart.picture('e'*32,'伟大的长征','',1,2,fallback),fallback)
   self.assertEqual(episodeart.get('伟大的长征','',1,2),'')
   self.assertFalse(episodeart._PENDING)
 async def test_image_fetch_failure_uses_original_resource_thumbnail(self):
  import app
  from starlette.requests import Request
  from starlette.responses import Response
  ep={'online_guid':'show','season':1,'episode_number':2}
  brief={'guid':'show','title':'伟大的长征','year':'2026','poster':'https://source.test/poster.jpg'}
  req=Request({'type':'http','method':'GET','path':'/v/api/v1/sys/img/online/episode-still/'+('e'*32)+'.jpg','headers':[],'query_string':b'','app':app.app})
  serve=AsyncMock(side_effect=[Response('failed',status_code=502),Response(b'original',media_type='image/jpeg')])
  with patch.object(app.store,'get_episode',return_value=ep),patch.object(app.store,'get_title_by_guid',return_value=brief),patch.object(episodeart,'resolve',new=AsyncMock(return_value='https://image.tmdb.org/t/p/w780/verified.jpg')),patch.object(app,'_serve_online_poster',new=serve):
   result=await app.episode_still_image('e'*32,req)
  self.assertEqual(result.body,b'original');self.assertEqual(result.headers['cache-control'],'no-store')
  self.assertEqual(app._decode_poster_tok(serve.await_args_list[-1].args[0][:-4])[0],brief['poster'])

 def test_artwork_coordinates_never_guess_a_missing_episode_label(self):
  self.assertEqual(episodeart.coordinates({'season':1,'index':1,'ep_title':'第100集'}),(1,100))
  self.assertIsNone(episodeart.coordinates({'season':1,'index':1,'ep_title':'未知版本'}))
  self.assertIsNone(episodeart.coordinates({'season':1,'index':1,'ep_title':'S02E03'}))
  self.assertEqual(episodeart.coordinates({'season':2,'episode_number':3}),(2,3))

 async def test_detail_route_uses_original_but_continue_route_keeps_thumbnail(self):
  import app
  from starlette.responses import Response
  ep={'online_guid':'show','season':1,'episode_number':2}
  brief={'guid':'show','title':'伟大的长征','year':'2026','poster':'https://source.test/poster.jpg'}
  serve=AsyncMock(side_effect=lambda *args:Response(b'hd',media_type='image/jpeg'))
  with patch.object(app.store,'get_episode',return_value=ep),patch.object(app.store,'get_title_by_guid',return_value=brief),patch.object(episodeart,'resolve',new=AsyncMock(return_value='https://image.tmdb.org/t/p/w780/verified.jpg')),patch.object(app,'_serve_online_poster',serve):
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url='http://test') as c:
    for path,size in [('episode-still-hd','original'),('episode-still','w780')]:
     result=await c.get('/v/api/v1/sys/img/online/'+path+'/'+('e'*32)+'.jpg')
     self.assertEqual(result.content,b'hd')
     url=app._decode_poster_tok(serve.await_args.args[0][:-4])[0]
     self.assertEqual(url,'https://image.tmdb.org/t/p/'+size+'/verified.jpg')


class ArtworkProxyTests(unittest.IsolatedAsyncioTestCase):
 async def test_proxy_handles_api_and_image_without_leaking_api_token(self):
  seen=[]
  def handler(req):
   seen.append(req)
   return httpx.Response(200,json={'still_path':'/ok.jpg'})
  primary=httpx.AsyncClient(transport=httpx.MockTransport(handler))
  backup=httpx.AsyncClient(transport=httpx.MockTransport(lambda req: self.fail('Unexpected direct request')))
  with patch.object(episodeart.httpx,'AsyncClient',side_effect=[primary,backup]) as factory:
   client=episodeart._ArtworkHTTP('test-secret',proxy='http://127.0.0.1:7893')
  self.assertEqual(factory.call_args_list[0].kwargs['proxy'],'http://127.0.0.1:7893')
  try:
   await client.get('https://api.themoviedb.org/3/tv/42')
   await client.get('https://image.tmdb.org/t/p/w780/ok.jpg')
   self.assertEqual(seen[0].headers['authorization'],'Bearer test-secret')
   self.assertNotIn('authorization',seen[1].headers)
  finally:await client.aclose()

 async def test_proxy_failure_retries_direct_for_api_and_image(self):
  seen=[]
  def fail(req):seen.append(('proxy',req.url.host));raise httpx.ConnectError('unavailable',request=req)
  def ok(req):seen.append(('direct',req.url.host));return httpx.Response(200,content=b'ok')
  primary=httpx.AsyncClient(transport=httpx.MockTransport(fail))
  backup=httpx.AsyncClient(transport=httpx.MockTransport(ok))
  with patch.object(episodeart.httpx,'AsyncClient',side_effect=[primary,backup]):client=episodeart._ArtworkHTTP('secret',proxy='http://127.0.0.1:7893')
  try:
   for host in ('api.themoviedb.org','image.tmdb.org'):
    self.assertEqual((await client.get('https://'+host+'/test')).status_code,200)
    self.assertEqual(seen[-2:],[('proxy',host),('direct',host)])
  finally:await client.aclose()

 async def test_broken_proxy_is_not_retried_for_every_thumbnail(self):
  calls=[]
  def fail(req):calls.append('proxy');raise httpx.ConnectError('offline',request=req)
  def ok(req):calls.append('direct');return httpx.Response(200,content=b'ok')
  primary=httpx.AsyncClient(transport=httpx.MockTransport(fail));backup=httpx.AsyncClient(transport=httpx.MockTransport(ok))
  with patch.object(episodeart.httpx,'AsyncClient',side_effect=[primary,backup]):client=episodeart._ArtworkHTTP('secret',proxy='http://fixture.test:7893')
  try:
   for i in range(3):await client.get(f'https://image.tmdb.org/t/p/w300/{i}.jpg')
   self.assertEqual(calls,['proxy','direct','direct','direct'])
   client._proxy_retry_after['image.tmdb.org']=0
   await client.get('https://image.tmdb.org/t/p/w300/retry.jpg')
   self.assertEqual(calls[-2:],['proxy','direct'])
  finally:await client.aclose()
 async def test_api_auth_failure_does_not_repeat_or_use_unrelated_hosts(self):
  primary=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(401)))
  backup=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:self.fail('Auth must not retry')))
  with patch.object(episodeart.httpx,'AsyncClient',side_effect=[primary,backup]):client=episodeart._ArtworkHTTP('secret',proxy='http://127.0.0.1:7893')
  try:
   self.assertEqual((await client.get('https://api.themoviedb.org/3/tv/42')).status_code,401)
   with self.assertRaises(ValueError):await client.get('https://other.example/test')
  finally:await client.aclose()

 async def test_tmdb_image_uses_scoped_proxy_but_other_posters_keep_original_client(self):
  import app
  image=AsyncMock(return_value=httpx.Response(200,content=b'jpeg'))
  poster=AsyncMock(return_value=httpx.Response(200,content=b'poster'))
  from types import SimpleNamespace
  with patch.object(episodeart,'fetch_image',image),patch.object(app,'_poster_http',return_value=SimpleNamespace(get=poster)):
   await app._poster_fetch(None,'https://image.tmdb.org/t/p/w780/still.jpg',{},'image.tmdb.org')
   await app._poster_fetch(None,'https://img.doubanio.com/poster.jpg',{},'img.doubanio.com')
  image.assert_awaited_once();poster.assert_awaited_once()
