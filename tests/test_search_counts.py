import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'proxy'))
import app
import inject
import providers
import store as sm


def show():
    return {'guid':'a'*32,'title':'我心安处是桃源','year':'2026','type_name':'电视剧',
            'lines':{'cms::m3u8':[{'title':f'第{i}集','url':f'https://fixture/{i}.m3u8','direct':True} for i in (1,2,3)]}}


class SearchCountTests(unittest.IsolatedAsyncioTestCase):
    def test_synthetic_season_counts_equal_visible_episode_list(self):
        b=show();st=sm.Store();st._titles={b['guid']:b};st._rebuild_index()
        with patch.object(sm,'store',st):
            rows=inject.episode_list(b)
            season=inject.season_item(b,st.seasons(b['guid'])[0])
            self.assertEqual(season['number_of_episodes'],0)  # CMS compatibility
            self.assertEqual(season['local_number_of_episodes'],len(rows))
            for card in (inject.search_item(b),inject.detail_item(b)):
                self.assertEqual(card['local_number_of_seasons'],1)
                self.assertEqual(card['local_number_of_episodes'],len(rows))

    def test_cached_chart_counts_are_local_and_do_not_change_movie_cards(self):
        b=show();st=sm.Store();st._titles={b['guid']:b};st._rebuild_index()
        with patch.object(app,'store',st),patch.object(sm,'store',st),patch.object(app,'_chart_binding_matches',return_value=True),patch.object(app,'start_resolve_chart',side_effect=AssertionError('no lookup')):
            row=app.chart_card({'guid':b['guid'],'cat':'tv','title':b['title'],'year':'2026'})
            # custom: 热榜卡片不展示集数（详情页仍显示）
            self.assertEqual(row['local_number_of_seasons'],0)
            self.assertEqual(row['local_number_of_episodes'],0)
            self.assertEqual(row['number_of_episodes'],0)
            movie=app.chart_card({'guid':b['guid'],'cat':'movie','title':b['title'],'year':'2026'})
            self.assertEqual(movie['local_number_of_seasons'],0)
            self.assertEqual(movie['local_number_of_episodes'],0)

    def test_unresolved_chart_never_invents_counts(self):
        with patch.object(app.store,'get_title_by_guid',return_value=None),patch.object(app,'start_resolve_chart',side_effect=AssertionError('no lookup')):
            row=app.chart_card({'guid':'b'*32,'cat':'tv','title':'尚未访问','year':'2026'})
        self.assertEqual(row['local_number_of_seasons'],0)
        self.assertEqual(row['local_number_of_episodes'],0)

    async def test_exact_search_survives_result_limit_without_changing_binding_order(self):
        titles=[providers._map_vod({'vod_id':str(i),'vod_name':name,'vod_year':'2026',
                    'vod_play_from':'m3u8','vod_play_url':'第1集$https://fixture/1.m3u8'},
                    {'id':source,'api':'https://fixture/api'})
                for i,(name,source) in enumerate([('我和我们在一起','high'),('我心安处是桃源','low')])]
        with patch.object(app.config,'enabled_sources',return_value=[{'id':s,'api':'https://fixture/api'} for s in ('high','low')]),patch.object(app.providers,'search_all',new=AsyncMock(return_value=titles)),patch.object(app.providers,'source_priority',side_effect=lambda s,_:100 if s['id']=='high' else 1),patch.object(app.sourcehealth,'weight',return_value=(1,1,0)),patch.object(app,'_brief_line_flags',return_value=('',None,set())),patch.object(app.store,'remember_merged',side_effect=lambda rows:rows):
            ranked=await getattr(app,"__aggregate_briefs_inner")('我心安处是桃源',1,True,5.2,False,True)
            binding=await getattr(app,"__aggregate_briefs_inner")('我心安处是桃源',1,True,5.2,False)
        self.assertEqual(ranked[0]['title'],'我心安处是桃源')
        self.assertEqual(binding[0]['title'],'我和我们在一起')

    async def test_superseded_search_does_not_cancel_shared_result(self):
        q='取消隔离测试';entered=asyncio.Event();release=asyncio.Event()
        async def aggregate(*args,**kwargs):
            entered.set();await release.wait();return [show()]
        with patch.dict(app._search_cache,{},clear=True),patch.dict(app._search_inflight,{},clear=True),patch.object(app,'_aggregate_briefs',side_effect=aggregate),patch.object(app,'schedule_prewarm_title'):
            first=asyncio.create_task(app.online_search(q,None))
            await entered.wait()
            second=asyncio.create_task(app.online_search(q,None))
            await asyncio.sleep(0)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):await first
            release.set()
            rows=await second
            self.assertIn('我心安处是桃源',rows[0]['title'])
            self.assertFalse(app._search_inflight)

    async def test_negative_search_cache_retries_after_ten_seconds(self):
        q='空结果测试';key=q+'\x00fast'
        with patch.dict(app._search_cache,{key:(time.time()-11,[])},clear=True),patch.dict(app._search_inflight,{},clear=True),patch.object(app,'_aggregate_briefs',new=AsyncMock(return_value=[show()])) as lookup,patch.object(app,'schedule_prewarm_title'):
            self.assertTrue(await app.online_search(q,None))
            self.assertTrue(lookup.call_args.kwargs['search_rank'])

    async def test_ranked_aggregate_negative_cache_is_short_and_separate(self):
        q='聚合缓存测试';binding=q+'\x001\x001';ranked=binding+'\x00search-ranked'
        old=(time.time()-11,[])
        with patch.dict(app._AGG_CACHE,{binding:old,ranked:old},clear=True),patch.dict(app._AGG_INFLIGHT,{},clear=True),patch.object(app,'__aggregate_briefs_inner',new=AsyncMock(return_value=[show()])) as lookup,patch.object(app.store,'remember_merged'):
            self.assertEqual(await app._aggregate_briefs(q,fast_only=True),[])
            self.assertTrue(await app._aggregate_briefs(q,fast_only=True,search_rank=True))
            self.assertEqual(lookup.await_count,1)


if __name__=='__main__':unittest.main()

