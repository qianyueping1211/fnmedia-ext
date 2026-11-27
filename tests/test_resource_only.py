import asyncio
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,inject,sourcechoice,history as hm,store as sm
from store import Store


def sample():
 return {'guid':'resource-show','title':'资源测试剧','year':'2026','type_name':'电视剧','lines':{
  'lzi::a':[{'title':f'第{i}集','url':f'https://a/{i}.m3u8','direct':True} for i in (1,3)],
  'jisu::b':[{'title':'第2集','url':'https://b/2.m3u8','direct':True}]}}

class ResourceOnlyTests(unittest.IsolatedAsyncioTestCase):
 def test_retired_metadata_cannot_filter_resource_episodes(self):
  b=sample();b['tmdb']={'kind':'tv','id':42,'mapped':True,'episodes':{'1':[{'episode_number':1}]}}
  st=Store();st._titles={b['guid']:b};st._rebuild_index()
  self.assertEqual(st.episode_count(b['guid']),3)
  self.assertIsNone(st.resolve_episode(b['guid'],'lzi::a',1))
  self.assertEqual(st.resolve_episode(b['guid'],'jisu::b',1)['url'],'https://b/2.m3u8')
  with patch.object(sm,'store',st):
   season=inject.season_item(b,st.seasons(b['guid'])[0],playable_state=True)
   self.assertEqual(season['can_play'],1)
   self.assertEqual(len(inject.episode_list(b)),3)
 async def test_resource_detail_entry_makes_no_external_metadata_request(self):
  from starlette.requests import Request
  req=Request({'type':'http','method':'GET','path':'/v/api/v1/item/resource-show','headers':[],'query_string':b'','app':app.app})
  with patch.object(app,'_t4_sources',return_value=[]),patch.object(app,'ext_client',side_effect=AssertionError('no network client needed')):
   self.assertIsNone(await app._load_t4_detail('resource-show',req))
 def test_ui_routes_and_runtime_no_longer_have_metadata_feature(self):
  from admin_ui import ADMIN_HTML
  self.assertNotIn('查看元数据更新进度',ADMIN_HTML)
  self.assertNotIn('清理本地数据',ADMIN_HTML)
  self.assertNotIn('metadataProgress',ADMIN_HTML)
  self.assertFalse(any(getattr(r,'path','').startswith('/v/api/ext/metadata/') for r in app.app.routes))
  self.assertFalse(hasattr(app,'tmdbmeta'))
 async def test_accounts_keep_separate_progress_and_sources_without_metadata(self):
  b=sample();st=Store();st._titles={b['guid']:b};st._rebuild_index();eg=st.episode_guid_at(b['guid'],0)
  with tempfile.TemporaryDirectory() as temp,patch.object(hm,'_STATE',Path(temp)/'history.json'):
   h=hm.History()
   def viewer(req):return {'known':True,'guid':req.headers.get('authorization'),'is_admin':False}
   with patch.object(app,'store',st),patch.object(app,'history',h),patch.object(app.fnusers,'resolve',side_effect=viewer):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url='http://test') as c:
     for user,ts in [('alice',20),('bob',80)]:
      r=await c.post('/v/api/v1/play/record',headers={'Authorization':user},json={'item_guid':eg,'ts':ts,'duration':200})
      self.assertEqual(r.json()['code'],0)
   h.flush();loaded=hm.History()
   for user,ts,source in [('alice',20,'lzi'),('bob',80,'jisu')]:
    rec=loaded.get(eg,user=user)
    self.assertEqual(rec['position_ts'],ts);self.assertNotIn('last_source_id',rec)
    self.assertEqual(rec['online_guid'],b['guid']);self.assertNotIn('metadata_key',rec)
   self.assertFalse(loaded.get(eg,user=''))
