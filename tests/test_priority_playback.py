import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'proxy'))
import app, sourcechoice
from store import Store
from starlette.requests import Request

def ep(n): return {'title':f'第{n}集','url':f'https://test/{n}.m3u8','direct':True}
def brief(): return {'guid':'og','title':'测试','type_name':'电视剧','year':'2026','lines':{'lzi::a':[ep(1),ep(3)],'ffzy::b':[ep(1),ep(2),ep(3)]}}

class PriorityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.sources=patch.object(app.config,'enabled_sources',return_value=[{'id':'lzi'},{'id':'ffzy'}]);self.sources.start()
        self.cfg=patch.object(app.config,'get',return_value={'source_priority':{'lzi':80,'ffzy':20}});self.cfg.start()
        self.b=brief()
        self.lookup=patch.object(app.store,'get_title_by_guid',return_value=self.b);self.lookup.start()
    def tearDown(self):
        self.lookup.stop();self.cfg.stop();self.sources.stop();self.temp.cleanup()
    def test_quality_order(self):
        self.assertEqual(sourcechoice.ordered_lines('og',self.b['lines']),['lzi::a','ffzy::b'])
    def test_order_never_injects_a_saved_or_disabled_source(self):
        lines={'lzi::a':self.b['lines']['lzi::a'],'disabled::a':[ep(1)]}
        with patch.object(app.config,'enabled_sources',return_value=[{'id':'lzi'}]):
            self.assertEqual(sourcechoice.ordered_lines('og',lines),['lzi::a'])
        self.assertEqual(set(lines),{'lzi::a','disabled::a'})
    def test_disabled_unremembered_source_excluded(self):
        with patch.object(app.config,'enabled_sources',return_value=[{'id':'lzi'}]):
            self.assertEqual(sourcechoice.ordered_lines('og',self.b['lines']),['lzi::a'])
    def test_union_and_missing_episode_does_not_play_next(self):
        st=Store();st._titles={'og':self.b};st._rebuild_index()
        self.assertEqual(st.episode_count('og'),3)
        self.assertIsNone(st.resolve_episode('og','lzi::a',1))
        self.assertEqual(st.resolve_episode('og','ffzy::b',1)['ep_title'],'第2集')
        self.assertIsNone(st.resolve_episode('og','lzi::a',9))
    def test_card_keeps_tv_identity(self):
        row={'guid':'og','type':'TV','can_play':1}
        self.assertEqual(app._vod_directory_card(row),row)
        self.assertEqual(row['guid'],'og')
    async def test_fastest_runs_first_then_quality_order_after_its_failure(self):
        high={'online_guid':'og','line':'lzi::a','index':0}
        fast={'online_guid':'og','line':'ffzy::b','index':0}
        req=Request({'type':'http','query_string':b'auto=1','headers':[]})
        build=AsyncMock(side_effect=[None,'#EXTM3U\n#EXTINF:1,\nhttps://test/s.ts\n'])
        with patch.object(app,'_episode_candidates',return_value=[high,fast]),patch.object(app,'_race_fastest',new=AsyncMock(return_value=fast)) as race,patch.object(app,'_probe_target',new=AsyncMock(return_value=True)),patch.object(app,'_get_playlist_cached',new=build),patch.object(app,'_verify_rewritten_first_seg',new=AsyncMock(return_value=True)):
            response=await app._serve_priority_episode('mg',high,req)
        self.assertEqual(response.status_code,200)
        self.assertEqual([call.args[1]['line'] for call in build.call_args_list],['ffzy::b','lzi::a'])
        race.assert_awaited_once()
        self.assertFalse(list(Path(self.temp.name).glob('*.json')))
    async def test_all_disabled_makes_no_network_calls(self):
        req=Request({'type':'http','query_string':b'auto=1','headers':[]})
        with patch.object(app,'_episode_candidates',return_value=[]),patch.object(app,'_race_fastest',new=AsyncMock()) as race:
            response=await app._serve_priority_episode('mg',{},req)
        self.assertEqual(response.status_code,502);race.assert_not_awaited()
    def test_menu_excludes_disabled_cached_sources(self):
        raw=[{'line':'lzi::a','url':'https://a/1.m3u8','m3u8':True},{'line':'ffzy::b','url':'https://b/1.m3u8','m3u8':True}]
        with patch.object(app.store,'target_lines',return_value=raw),patch.object(app.config,'enabled_sources',return_value=[{'id':'lzi'}]):
            rows=app._line_choices({'line':'ffzy::b'},include_pansou=False)
        self.assertEqual([r['line'] for r in rows],['lzi::a'])
    async def test_every_automatic_start_runs_a_new_race(self):
        picked={'online_guid':'og','line':'lzi::a','index':0}
        winners=[dict(picked,line='ffzy::b'),picked]
        req=Request({'type':'http','query_string':b'auto=1','headers':[]})
        with patch.object(app,'_episode_candidates',return_value=[picked]),patch.object(app,'_race_fastest',new=AsyncMock(side_effect=winners)) as race:
            one=await app._ensure_playable(picked,req,auto=True)
            two=await app._ensure_playable(picked,req,auto=True)
        self.assertEqual([one['line'],two['line']],['ffzy::b','lzi::a']);self.assertEqual(race.await_count,2)
    def test_disabled_stale_manual_target_cannot_start(self):
        req=Request({'type':'http','query_string':b'line=disabled%3A%3Aa','headers':[]})
        with patch.object(app,'_pick_episode_unfiltered',return_value={'line':'disabled::a','online_guid':'og'}):
            self.assertIsNone(app._pick_episode('mg',req))
    async def test_race_chooses_current_lowest_latency_without_previous_source_bias(self):
        slow={'online_guid':'og','line':'lzi::a','index':0,'url':'https://a/1.mp4'}
        fast={'online_guid':'og','line':'ffzy::b','index':0,'url':'https://b/1.mp4'}
        req=Request({'type':'http','query_string':b'auto=1','headers':[]})
        async def probe(cand,*args,**kwargs):return 0.3 if cand['line']=='lzi::a' else 0.1
        with patch.object(app,'_race_candidates',return_value=[slow,fast]),patch.object(app,'_probe_latency',new=probe),patch.object(app,'_remember_fast'):
            winner=await app._race_fastest(slow,req)
        self.assertEqual(winner['line'],'ffzy::b')
    def test_disabled_target_is_not_reused_as_original_quality(self):
        req=Request({'type':'http','query_string':b'auto=1','headers':[]})
        enabled={'line':'lzi::a','online_guid':'og'}
        with patch.object(app,'_episode_candidates',return_value=[enabled]):
            self.assertEqual(app._enabled_target({'line':'disabled::a','online_guid':'og'},req),enabled)
    async def test_master_playlist_excludes_disabled_cached_variants(self):
        picked={'online_guid':'og','line':'lzi::a','index':0,'url':'https://a/1.m3u8','m3u8':True,'headers':{},'ep_title':'第1集'}
        disabled=dict(picked,line='disabled::b',url='https://b/1.m3u8')
        req=Request({'type':'http','method':'GET','scheme':'http','path':'/v/media/online/mg/preset.m3u8','query_string':b'auto=1','headers':[(b'host',b'test')],'app':app.app})
        with patch.object(app,'_pick_episode',return_value=picked),patch.object(app.store,'target_lines',return_value=[picked,disabled]),patch.object(app,'_pansou_available',return_value=False):
            response=await app.hls_preset('mg',req)
        self.assertEqual(response.status_code,200)
        self.assertNotIn('disabled',response.body.decode())
        self.assertIn('lzi',response.body.decode())

class SeasonDetailTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_source_season_resolves_without_local_media_lookup(self):
        from store import store, season_guid
        b=brief()
        season={'guid':season_guid('og'),'season':1,'episode_guids':['e1','e2','e3']}
        guid=app._line_season_guid('og','lzi::a',1)
        req=Request({'type':'http','method':'GET','query_string':b'','headers':[],'app':app.app})
        with patch.object(store,'get_title_by_guid',return_value=b), patch.object(store,'seasons',return_value=[season]), patch.object(app,'forward_upstream',new=AsyncMock(side_effect=AssertionError('must not query local TV library'))):
            response=await app.item_detail(guid,req)
        import json
        payload=json.loads(response.body)
        self.assertEqual(payload['code'],0)
        self.assertEqual(payload['data']['guid'],guid)
        self.assertEqual(payload['data']['type'],'Season')
        self.assertEqual(payload['data']['parent_guid'],app._line_item_guid('og','lzi::a',0))
