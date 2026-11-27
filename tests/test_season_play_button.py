import json,sys,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,inject,store as storemodule
from history import history
from store import Store,season_guid,episode_guid,ep_media_guid
from starlette.requests import Request

def sample():
 return {'guid':'season-button','title':'季播放测试','year':'2026','type_name':'电视剧','lines':{'lzi::a':[{'title':f'第{i}集','url':f'https://test/{i}.m3u8','direct':True} for i in (1,2,3)]}}

class SeasonButtonTests(unittest.IsolatedAsyncioTestCase):
 def setUp(self):
  self.b=sample();self.st=Store();self.st._titles={self.b['guid']:self.b};self.st._rebuild_index()
  self.season=self.st.seasons(self.b['guid'])[0]
  self.a=patch.object(app,'store',self.st);self.a.start()
  self.bpatch=patch.object(storemodule,'store',self.st);self.bpatch.start()
 def tearDown(self):self.bpatch.stop();self.a.stop()
 def test_season_button_has_first_episode_target_without_history(self):
  with patch.object(history,'get',return_value=None):row=inject.season_item(self.b,self.season,playable_state=True)
  eg=episode_guid(self.b['guid'],'',0)
  self.assertEqual(row['type'],'Season');self.assertEqual(row['can_play'],1)
  self.assertEqual(row['play_item_guid'],eg);self.assertEqual(row['media_guid'],ep_media_guid(eg))
 def test_resume_uses_recent_playback_in_this_season(self):
  eg1=episode_guid(self.b['guid'],'',0);eg3=episode_guid(self.b['guid'],'',2)
  records={eg1:{'updated_at':200,'ts':100,'position_ts':40},eg3:{'updated_at':100,'ts':500}}
  with patch.object(history,'get',side_effect=lambda g:records.get(g)):
   row=inject.season_item(self.b,self.season,playable_state=True)
  self.assertEqual(row['play_item_guid'],eg1);self.assertEqual(row['ts'],40)
 def test_empty_season_remains_unplayable(self):
  with patch.object(history,'get',return_value=None):row=inject.season_item(self.b,dict(self.season,episode_guids=[]),playable_state=True)
  self.assertEqual(row['can_play'],0);self.assertEqual(row['play_item_guid'],'')
 def test_episode_cards_still_have_native_episode_identity(self):
  rows=inject.episode_list(self.b)
  self.assertEqual(rows[0]['type'],'Episode')
  self.assertEqual(rows[0]['guid'],episode_guid(self.b['guid'],'',0))
 async def test_play_info_accepts_season_without_waiting_for_metadata(self):
  body=json.dumps({'item_guid':self.season['guid']}).encode()
  async def receive():return {'type':'http.request','body':body}
  req=Request({'type':'http','method':'POST','path':'/v/api/v1/play/info','query_string':b'','headers':[],'app':app.app},receive)
  with patch.object(history,'get',return_value=None),patch.object(app,'_load_t4_detail',new=AsyncMock(side_effect=AssertionError('metadata must not block seasonal play'))):
   response=await app.play_info(req)
  data=json.loads(response.body)['data']
  self.assertEqual(data['type'],'Episode');self.assertEqual(data['guid'],episode_guid(self.b['guid'],'',0))

 def test_default_season_keeps_upstream_wrapper_shape(self):
  with patch.object(history,'get',return_value=None):row=inject.season_item(self.b,self.season)
  self.assertIsNone(row['can_play'])
