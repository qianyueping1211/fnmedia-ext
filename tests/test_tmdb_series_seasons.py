import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import artcache,episodeart,titlemeta,tmdbseries


class SeriesSeasonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.disk=patch.object(artcache,'_PATH',Path(self.temp.name)/'cache.sqlite');self.disk.start()
        await artcache.call('init');await episodeart.stop();episodeart._TITLES.clear();episodeart._IMAGES.clear()
        self.calls=[];self.base='一饭封神';self.season=2;self.season_year='2026';self.ambiguous=False;self.exact=False
        episodeart._CLIENT=httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    async def asyncTearDown(self):
        await episodeart.stop();self.disk.stop();self.temp.cleanup()

    def handler(self,request):
        self.calls.append((request.url.path,dict(request.url.params)))
        if request.url.path.endswith('/search/tv'):
            query=request.url.params['query']
            if self.exact:return httpx.Response(200,json={'results':[{'id':42,'name':query,'first_air_date':'2026-01-01'}]})
            rows=[{'id':identifier,'name':self.base,'first_air_date':'2023-08-13'} for identifier in ((42,43) if self.ambiguous else (42,))] if query==self.base else []
            if query==self.base:self.assertNotIn('first_air_date_year',request.url.params)
            return httpx.Response(200,json={'results':rows})
        if request.url.path.endswith('/tv/42'):
            return httpx.Response(200,json={'id':42,'name':self.base,'first_air_date':'2023-08-13','overview':'系列简介',
                'seasons':[{'season_number':self.season,'air_date':self.season_year+'-07-01','overview':'对应季简介'}],
                'aggregate_credits':{'cast':[{'id':1,'name':'演员','roles':[{'character':'本人'}]}]}})
        if request.url.path.endswith(f'/season/{self.season}'):
            return httpx.Response(200,json={'season_number':self.season,'episodes':[{'season_number':self.season,'episode_number':1,'still_path':'/correct.jpg'}]})
        if request.url.path.endswith(f'/season/{self.season}/episode/1'):
            return httpx.Response(200,json={'season_number':self.season,'episode_number':1,'still_path':'/correct.jpg'})
        raise AssertionError(request.url.path)

    def test_suffix_patterns_include_digits_and_chinese_season_numbers(self):
        for title,expected in [('一饭封神2',('一饭封神',2)),('现在就出发 第四季',('现在就出发',4)),('现在就出发第4季',('现在就出发',4)),('测试 第十四季',('测试',14)),('测试 第十一季',('测试',11)),('1984',None),('测试2026',None),('普通名称',None)]:
            self.assertEqual(tmdbseries.season_hint(title),expected)

    async def test_numeric_sequel_maps_verified_season_for_description_credits_and_episode_still(self):
        data=await titlemeta.resolve('tv','一饭封神2','2026')
        self.assertEqual(data['id'],42);self.assertEqual(data['mapped_season'],2)
        self.assertEqual(data['overview'],'对应季简介');self.assertEqual(len(data['persons']),1)
        image=await episodeart._lookup(episodeart._CLIENT,('一饭封神2','2026',1,1))
        self.assertIn('/correct.jpg',image)
        self.assertTrue(any('/season/2/episode/1' in path for path,_ in self.calls))
        self.assertFalse(any('/season/1/' in path for path,_ in self.calls))

    async def test_chinese_season_batch_and_mapping_survive_memory_reset(self):
        self.base='现在就出发';self.season=4
        key=('现在就出发 第四季','2026',1,1)
        await episodeart._seed_season([key])
        self.assertTrue(any(path.endswith('/season/4') for path,_ in self.calls))
        self.assertTrue(await artcache.get(('episode',key)))
        before=len(self.calls)
        await tmdbseries.stop();episodeart._TITLES.clear();episodeart._IMAGES.clear()
        self.assertEqual(await episodeart._series_id(episodeart._CLIENT,key[0],key[1]),42)
        self.assertEqual(await tmdbseries.episode_season(key[0],key[1],42,1),4)
        self.assertEqual(await tmdbseries.episode_season(key[0],key[1],42,3),None)
        self.assertEqual(len(self.calls),before)

    async def test_wrong_season_year_and_ambiguous_series_do_not_match(self):
        self.season_year='2025'
        self.assertEqual(await titlemeta.resolve('tv','一饭封神2','2026'),{})
        await titlemeta.stop();await tmdbseries.stop();episodeart._TITLES.clear()
        self.ambiguous=True;self.season_year='2026';self.calls.clear()
        self.assertEqual(await titlemeta.resolve('tv','一饭封神2','2026'),{})
        self.assertFalse(any(path.endswith('/tv/42') for path,_ in self.calls))

    async def test_full_title_year_search_remains_first_choice(self):
        self.exact=True
        self.assertEqual(await episodeart._series_id(episodeart._CLIENT,'一饭封神2','2026'),42)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0][1]['query'],'一饭封神2')
        self.assertEqual(self.calls[0][1]['first_air_date_year'],'2026')
        self.assertIsNone(await tmdbseries.binding('一饭封神2','2026'))


if __name__=='__main__':unittest.main()
