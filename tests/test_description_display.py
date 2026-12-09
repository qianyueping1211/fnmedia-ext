import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,artcache,client,displaytext,episodeart,inject,store as sm,titlemeta


class DescriptionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.disk=patch.object(artcache,'_PATH',Path(self.temp.name)/'cache.sqlite');self.disk.start()
        await artcache.call('init');await titlemeta.stop()
        self.identity=('tv','测试剧','2026')

    async def asyncTearDown(self):
        await titlemeta.stop();self.disk.stop();self.temp.cleanup()

    def test_entities_tags_and_indentation_become_plain_paragraphs(self):
        raw='<p>剧情介绍。 &nbsp;&nbsp; &amp;nbsp;</p><p>　　1934年，  故事继续。</p><script>hidden()</script><style>bad{}</style>'
        self.assertEqual(displaytext.plain(raw),'剧情介绍。\n1934年， 故事继续。')
        self.assertEqual(displaytext.plain('&lt;p&gt;Hello&nbsp;  world&lt;/p&gt;'),'Hello world')
        self.assertEqual(displaytext.plain('A &amp; B'),'A & B')

    def test_every_native_profile_gets_plain_text_without_changing_source_or_play_fields(self):
        source={'guid':'fixture','type':'Season','overview':'<p>剧情&nbsp; &nbsp;继续</p>','can_play':1,'item':{'overview':'&lt;p&gt;另一段&lt;/p&gt;'},'media_guid':'keep'}
        for ua in ('trimemedia-web','com.trim.media.ios','Dalvik/2.1.0 Android','com.trim.tv'):
            profile=client.parse_user_agent(ua)
            result=client.normalize_detail(source,profile)
            self.assertEqual(result['overview'],'剧情 继续')
            self.assertEqual(result['item']['overview'],'另一段')
            self.assertEqual(result['media_guid'],'keep');self.assertEqual(result['can_play'],1)
            self.assertEqual(client.normalize_cards([source],profile)[0]['overview'],'剧情 继续')
        self.assertEqual(source['overview'],'<p>剧情&nbsp; &nbsp;继续</p>')

    def test_matched_cached_tmdb_intro_wins_for_series_season_search_and_movie(self):
        b={'guid':'a'*32,'title':'测试剧','year':'2026','type_name':'电视剧','overview':'<p>旧简介</p>','lines':{'cms::a':[{'title':'第1集','url':'https://fixture/1.mp4','direct':True}]}}
        st=sm.Store();st._titles={b['guid']:b};st._rebuild_index()
        episodeart._remember(titlemeta._MEMORY,self.identity,{'overview':'<p>TMDb&nbsp;简介</p>'},86400,128)
        with patch.object(episodeart,'enabled',return_value=True),patch.object(app,'store',st),patch.object(sm,'store',st),patch.object(client,'_overview_provider',app._display_overview):
            rows=[inject.search_item(b),inject.detail_item(b),inject.season_item(b,st.seasons(b['guid'])[0])]
            for row in rows:
                self.assertEqual(client.normalize_card(row,client.parse_user_agent('trimemedia-web'))['overview'],'TMDb 简介')
            # A different year must never inherit this cached overview.
            with patch.object(app,'_metadata_context',return_value=(b['guid'],'tv','测试剧','2025','')):
                self.assertEqual(client.normalize_card(rows[0],client.parse_user_agent('com.trim.media.ios'))['overview'],'旧简介')

    async def test_legacy_cache_is_upgraded_once_and_reused_after_memory_reset(self):
        calls=[]
        async def handler(req):
            calls.append(req.url.path)
            return httpx.Response(200,json={'id':42,'name':'测试剧','first_air_date':'2026-01-01','overview':'<p>优先&nbsp;&nbsp;简介</p>','aggregate_credits':{}})
        old={'identity':list(self.identity),'id':42,'persons':[],'backdrop':''}
        await artcache.put(('title-detail-v1',self.identity),json.dumps(old).encode(),artcache._generation)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            with patch.object(episodeart,'_CLIENT',http),patch.object(episodeart,'_series_id',new=AsyncMock(return_value=42)):
                self.assertEqual((await titlemeta.resolve(*self.identity))['overview'],'优先 简介')
                self.assertEqual(len(calls),1)
                await titlemeta.stop()
                await titlemeta.prime(*self.identity)
                self.assertEqual(titlemeta.overview(*self.identity),'优先 简介')
                self.assertEqual(len(calls),1)

    async def test_cold_detail_prime_never_waits_for_network(self):
        release=asyncio.Event();entered=asyncio.Event()
        async def slow(identity):entered.set();await release.wait();return {}
        with patch.object(episodeart,'enabled',return_value=True),patch.object(artcache,'get',new=AsyncMock(return_value=None)),patch.object(titlemeta,'_load',side_effect=slow):
            await asyncio.wait_for(titlemeta.prime(*self.identity),timeout=.1)
            await entered.wait()
            self.assertEqual(titlemeta.overview(*self.identity),'')
            release.set();await asyncio.gather(*list(titlemeta._PENDING.values()))

    def test_empty_tmdb_description_keeps_clean_source_fallback(self):
        episodeart._remember(titlemeta._MEMORY,self.identity,{'overview':''},86400,128)
        with patch.object(episodeart,'enabled',return_value=True),patch.object(app,'_metadata_context',return_value=('a'*32,*self.identity,'')):
            row={'guid':'a'*32,'type':'TV','overview':'<p>原简介&nbsp;&nbsp;保留</p>'}
            self.assertEqual(client.normalize_card(row,client.parse_user_agent('com.trim.media.ios'))['overview'],'原简介 保留')


if __name__=='__main__':unittest.main()
