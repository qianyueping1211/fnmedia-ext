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

if __name__=='__main__':unittest.main()

