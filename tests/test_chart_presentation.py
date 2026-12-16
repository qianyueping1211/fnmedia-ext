import sys,unittest,json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,inject,charts,store as sm
from store import Store


def _pu(p):
    """custom：上游 1.4.28 起海报 token 带片名/年份（JSON），按解码后的图源 URL 比较。"""
    import app as _a
    tok=_a._online_tok(p)
    return _a._decode_poster_tok(tok.split('?')[0][:-4])[0] if tok else p

class ChartPresentationTests(unittest.TestCase):
 def setUp(self):
  self.item={'guid':'chart-cover','id':'123','cat':'tv','title':'榜单片名','year':'2026','rating':8.6,'cover':'https://douban.test/cover.jpg'}
  self.b={'guid':self.item['guid'],'title':'资源站片名','year':'2025','score':'3','poster':'https://source.test/cover.jpg','type_name':'电视剧',
   'chart':dict(self.item),'lines':{'lzi::a':[{'title':'第1集','url':'https://source.test/1.m3u8','direct':True}]}}
 def test_chart_cover_does_not_change_after_source_binding(self):
  with patch.object(app.store,'get_title_by_guid',return_value=None):before=app.chart_card(self.item)
  with patch.object(app.store,'get_title_by_guid',return_value=self.b):after=app.chart_card(self.item)
  self.assertEqual(before['poster'],inject._poster(self.item['cover']))
  self.assertEqual(after['poster'],before['poster']);self.assertEqual(after['vote_average'],'8.6')
 def test_bound_cards_detail_and_season_keep_current_chart_presentation(self):
  st=Store();st._titles={self.b['guid']:self.b};st._rebuild_index()
  with patch.object(charts.chart_cache,'get_guid',return_value=self.item),patch.object(sm,'store',st):
   card=inject.search_item(self.b);detail=inject.detail_item(self.b);season=inject.season_item(self.b,st.seasons(self.b['guid'])[0])
  poster=inject._poster(self.item['cover'])
  self.assertEqual(_pu(card['poster']),_pu(poster));self.assertEqual(_pu(detail['posters']),_pu(poster));self.assertEqual(_pu(season['posters']),_pu(poster))
  self.assertEqual(detail['title'],self.item['title']);self.assertEqual(detail['release_date'],'2026');self.assertEqual(card['vote_average'],'8.6')
  self.assertEqual(self.b['poster'],'https://source.test/cover.jpg')
 def test_chart_refresh_and_missing_cover_use_local_fallbacks(self):
  current=dict(self.item,cover='https://douban.test/new.jpg',rating=0)
  with patch.object(charts.chart_cache,'get_guid',return_value=current):
   self.assertEqual(inject._f(self.b,'poster'),current['cover']);self.assertEqual(inject._f(self.b,'score'),'0')
  with patch.object(charts.chart_cache,'get_guid',return_value=None):self.assertEqual(inject._f(self.b,'poster'),self.item['cover'])
  self.b['chart']['cover']=''
  with patch.object(charts.chart_cache,'get_guid',return_value=None):self.assertEqual(inject._f(self.b,'poster'),self.b['poster'])
  item=dict(self.item,cover='')
  with patch.object(app.store,'get_title_by_guid',return_value=self.b),patch.object(charts.chart_cache,'get_guid',return_value=None):
   self.assertEqual(_pu(app.chart_card(item)['poster']),_pu(inject._poster(self.b['poster'])))
 def test_non_chart_resources_still_use_their_own_poster(self):
  self.b.pop('chart')
  with patch.object(charts.chart_cache,'get_guid',side_effect=AssertionError('not a chart')):
   self.assertEqual(_pu(inject.search_item(self.b)['poster']),_pu(inject._poster(self.b['poster'])))


class ColdChartDetailTests(unittest.IsolatedAsyncioTestCase):
 async def test_unbound_movie_detail_has_same_origin_poster_and_backdrop(self):
  from starlette.requests import Request
  guid='9de408bd085d77a3d50fe25bc3b9b2a9'
  meta={'guid':guid,'cat':'movie','title':'每时每刻','year':'2026','rating':7.5,'cover':'https://douban.test/poster.jpg'}
  req=Request({'type':'http','method':'GET','path':'/v/api/v1/item/'+guid,'headers':[(b'user-agent',b'Mozilla/5.0')],'query_string':b'','app':app.app})
  with patch.object(app.chart_cache,'is_chart_guid',return_value=True),patch.object(app.chart_cache,'get_guid',return_value=meta),patch.object(app.store,'get_title_by_guid',return_value=None),patch.object(app,'start_resolve_chart',return_value=None),patch.object(app,'_chart_cooldown_left',return_value=0):
   response=await app.item_detail(guid,req)
  row=json.loads(response.body)['data'];poster=inject._poster(meta['cover'])
  self.assertEqual(row['posters'],poster);self.assertEqual(row['backdrops'],poster);self.assertEqual(row['poster'],poster)
  self.assertEqual(row['title'],'每时每刻');self.assertEqual(row['release_date'],'2026')
  self.assertEqual(row['can_play'],0);self.assertEqual(row['_fnmedia_resource_state'],'unavailable');self.assertEqual(row['play_item_guid'],guid)
