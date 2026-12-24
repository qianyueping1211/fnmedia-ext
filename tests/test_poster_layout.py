import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,inject,episodeart,store as sm
from store import Store

def _pu(path):
 tok=str(path or '').split('?',1)[0].split('online/',1)[-1]
 return app._decode_poster_tok(tok)[0]

class PosterLayoutTests(unittest.TestCase):
 def sample(self):
  return {'guid':'poster-show','title':'海报测试','year':'2026','type_name':'电视剧','poster':'https://img.test/portrait.jpg','lines':{'lzi::a':[{'title':'第1集','url':'https://test/1.m3u8','direct':True}]}}
 def test_portrait_and_season_cards_declare_portrait_layout_without_image_request(self):
  b=self.sample();st=Store();st._titles={b['guid']:b};st._rebuild_index()
  with patch.object(sm,'store',st):
   rows=[inject.search_item(b),inject.detail_item(b),inject.season_item(b,st.seasons(b['guid'])[0]),app.chart_card({'guid':'chart-poster','cat':'tv','title':'海报测试','year':'2026','cover':b['poster']})]
  for row in rows:self.assertAlmostEqual(row['poster_width']/row['poster_height'],2/3)
  self.assertEqual(b['poster'],'https://img.test/portrait.jpg')
 def test_continue_artwork_prefers_existing_provider_landscape_and_keeps_progress(self):
  b=self.sample();still='https://image.tmdb.org/t/p/w780/verified.jpg'
  rec={'item_guid':'ep','media_guid':'mg','ts':75,'duration':300,'updated_at':1}
  ep={'ep_guid':'ep','season':2,'episode_number':3,'index':2,'ep_title':'第3集'}
  with patch.object(episodeart,'get',return_value=still):row=inject.history_item(b,rec,ep)
  self.assertEqual(_pu(row['poster']),still)
  self.assertEqual((row['poster_width'],row['poster_height']),(0,0))
  self.assertEqual((row['guid'],row['media_guid'],row['ts'],row['season_number'],row['episode_number']),('ep','mg',75,2,3))
 def test_continue_has_fitted_fallback_when_only_portrait_exists(self):
  b=self.sample();row=inject.history_item(b,{'ts':15,'duration':300})
  # 上游 v1.4：无剧照时回退为源海报 16:9 中心裁切横幅（inject._backdrop）。
  self.assertEqual(_pu(row['poster']),b['poster'])
  self.assertIn('crop=16x9',row['poster'])
  self.assertEqual((row['poster_width'],row['poster_height']),(0,0))
 def test_verified_episode_still_is_shared_by_detail_and_continue(self):
  b=self.sample();ep={'ep_guid':'e'*32,'online_guid':b['guid'],'season':1,'episode_number':2,'index':1,'ep_title':'第2集'}
  still='https://image.tmdb.org/t/p/w780/verified.jpg'
  with patch.object(episodeart,'get',return_value=still):
   detail=inject.episode_item(ep,b)
   row=inject.history_item(b,{'ts':30,'duration':300},ep)
  self.assertEqual(_pu(detail['backdrops']),_pu(row['poster']))
  self.assertEqual(_pu(detail['posters']),_pu(row['poster']))
  self.assertEqual((detail['guid'],detail['play_item_guid']),('e'*32,'e'*32))
 def test_no_poster_does_not_turn_placeholder_into_a_fitted_image(self):
  self.assertEqual(inject.poster_layout(''),{'poster_width':0,'poster_height':0})
  row=inject._base_item(title='无图')
  self.assertEqual((row['poster_width'],row['poster_height']),(0,0))

 def test_detail_requests_hd_in_cold_and_warm_cache_without_changing_playback_identity(self):
  b=self.sample();ep={'ep_guid':'e'*32,'online_guid':b['guid'],'season':1,'episode_number':2,'ep_title':'第2集'}
  for cached in ('','https://image.tmdb.org/t/p/w780/verified.jpg'):
   with patch.object(episodeart,'get',return_value=cached),patch.object(episodeart,'enabled',return_value=True):
    row=inject.episode_item(ep,b,artwork_lookup=True)
    self.assertEqual(row['backdrops'],'/online/episode-still-hd/'+('e'*32)+'.jpg')
    self.assertEqual(row['play_item_guid'],'e'*32)
