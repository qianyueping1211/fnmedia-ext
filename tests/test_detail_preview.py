import sys,json,time,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,inject,store as sm,history as hm,charts
from starlette.requests import Request

class DetailPreviewTests(unittest.IsolatedAsyncioTestCase):
 def setUp(self):
  self.guid='a'*32
  self.brief={'guid':self.guid,'title':'剧集','year':'2026','type_name':'电视剧','poster':'https://fixture/poster.jpg','lines':{'lzi::m3u8':[{'title':f'第{i}集','url':f'https://fixture/{i}.m3u8','direct':True} for i in range(1,4)]}}
  self.store=sm.Store();self.store._titles={self.guid:self.brief};self.store._rebuild_index()
  self.season=self.store.seasons(self.guid)[0]['guid'];self.episodes=self.store.tv_episode_guids(self.guid)
  self.records={'u1':{self.episodes[1]:{'ts':20,'position_ts':20,'duration':100,'updated_at':100}},'u2':{self.episodes[2]:{'ts':30,'position_ts':30,'duration':100,'updated_at':200}}}
  self.hist=hm.History();self.hist._users=self.records;self.hist._adopted={'u1','u2'}
  self.patches=[patch.object(app,'schedule_visit_source_refresh',return_value=None),patch.object(app,'store',self.store),patch.object(sm,'store',self.store),patch.object(app,'history',self.hist),patch.object(hm,'history',self.hist)]
  for p in self.patches:p.start()
 def tearDown(self):
  for p in reversed(self.patches):p.stop()
 def request(self,path):return Request({'type':'http','method':'GET','path':path,'headers':[],'query_string':b'','app':app.app})
 async def test_preview_matches_local_resume_without_network_or_warmup(self):
  tokens=hm.set_current_user('u1')
  try:
   with patch.object(app,'start_resolve_chart',side_effect=AssertionError('no lookup')),patch.object(app,'_warm_playlist',side_effect=AssertionError('no warmup')),patch.object(app,'_qualities',return_value=[]),patch.object(app,'_load_t4_detail',new=AsyncMock(side_effect=AssertionError('no remote metadata'))):
    start=time.monotonic();response=await app.detail_preview(self.guid,self.request('/v/api/ext/detail-preview/'+self.guid));elapsed=time.monotonic()-start
   data=json.loads(response.body)['data']
   app.schedule_visit_source_refresh.assert_called_once_with(self.guid)
   self.assertEqual(data['playData']['guid'],self.episodes[1]);self.assertEqual(data['playData']['ts'],20)
   self.assertEqual(data['streamData']['video_streams'][0]['media_guid'],sm.ep_media_guid(self.episodes[1]))
   self.assertEqual(response.headers['cache-control'],'no-store');self.assertLess(elapsed,0.1)
  finally:hm.reset_current_user(tokens)
 async def test_preview_endpoint_is_user_partitioned(self):
  with patch.object(app.fnusers,'resolve',side_effect=lambda r:{'known':True,'guid':r.headers.get('x-fixture-user'),'is_admin':False}),patch.object(app,'_qualities',return_value=[]):
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url='http://fixture.test') as c:
    for user,episode,ts in [('u1',self.episodes[1],20),('u2',self.episodes[2],30)]:
     response=await c.get('/v/api/ext/detail-preview/'+self.season,headers={'x-fixture-user':user})
     data=response.json()['data'];self.assertEqual(data['playData']['guid'],episode);self.assertEqual(data['playData']['ts'],ts)
 async def test_synthetic_season_stream_list_never_forwards_unknown_guid(self):
  tokens=hm.set_current_user('u2')
  try:
   with patch.object(app,'_load_t4_detail',new=AsyncMock(return_value=None)),patch.object(app,'_xlib_on',return_value=False,create=True),patch.object(app,'_qualities',return_value=[]),patch.object(app,'_warm_playlist'),patch.object(app,'forward_upstream',new=AsyncMock(side_effect=AssertionError('season must stay local'))):
    response=await app._stream_list_impl(self.season,self.request('/v/api/v1/stream/list/'+self.season))
   data=json.loads(response.body)['data'];self.assertEqual(data['video_streams'][0]['media_guid'],sm.ep_media_guid(self.episodes[2]))
  finally:hm.reset_current_user(tokens)
 async def test_unknown_title_preview_does_not_start_binding_or_fake_an_episode(self):
  with patch.object(app,'start_resolve_chart',side_effect=AssertionError('do not start source search')):
   response=await app.detail_preview('f'*32,self.request('/v/api/ext/detail-preview/'+('f'*32)))
  data=json.loads(response.body)['data'];self.assertIsNone(data['playData']);self.assertEqual(data['streamData']['files'],[])
 async def test_stale_wrong_chart_binding_is_never_used_for_preview(self):
  with patch.object(app.chart_cache,'is_chart_guid',return_value=True),patch.object(app,'_chart_binding_matches',return_value=False):
   response=await app.detail_preview(self.guid,self.request('/v/api/ext/detail-preview/'+self.guid))
   titles,seasons=app._cached_detail_ids()
  self.assertIsNone(json.loads(response.body)['data']['playData']);self.assertNotIn(self.guid,titles);self.assertNotIn(self.season,seasons)
 def test_cached_cms_season_is_known_before_any_episode_api_request(self):
  self.assertNotIn(self.season,self.store._season_index)
  titles,seasons=app._cached_detail_ids()
  self.assertIn(self.guid,titles);self.assertIn(self.season,seasons)
 def test_anime_rename_keeps_category_and_guid(self):
  self.assertEqual(charts.chart_cat_title('anime'),'🌸热门动漫')
  self.assertEqual(app.CHART_LIB_GUIDS['anime'],'18372cada44b72c305343c2bfcc026f0')
