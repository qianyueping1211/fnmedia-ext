import asyncio
import json
import hashlib
import urllib.parse
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock,patch

from starlette.requests import Request
from starlette.responses import JSONResponse
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,history as hm,inject,localplay,store as sm


class LocalPlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await localplay.stop()
        self.b={'guid':'a'*32,'title':'本地优先测试','year':'2026','type_name':'电视剧',
                'lines':{'cms::a':[{'title':f'第{i}集','url':f'https://fixture/{i}.m3u8','direct':True} for i in (1,2,3)]}}
        self.store=sm.Store();self.store._titles={self.b['guid']:self.b};self.store._rebuild_index()
        self.episodes=self.store.tv_episode_guids(self.b['guid'])
        self.season=self.store.seasons(self.b['guid'])[0]['guid']
        self.title='b'*32;self.native_season='c'*32;self.native_eps={1:'d'*32,3:'e'*32}
        self.media='f'*32;self.video='1'*32;self.calls=[];self.cookies=[];self.available=True;self.broken=False;self.rows=None;self.native_ts=77
        self.patches=[patch.object(app,'store',self.store),patch.object(sm,'store',self.store),
                      patch.object(app,'forward_upstream',side_effect=self.upstream),
                      patch.object(app.history,'get',return_value=None),patch.object(app,'schedule_visit_source_refresh')]
        for p in self.patches:p.start()

    async def asyncTearDown(self):
        await localplay.stop()
        for p in reversed(self.patches):p.stop()

    def request(self,path='/v/api/v1/play/info',body=None,token='alice-fixture',method='POST'):
        headers=[(b'authorization',token.encode())] if token else []
        r=Request({'type':'http','method':method,'path':path,'raw_path':path.encode(),'headers':headers,'query_string':b'','app':app.app,'state':{}})
        r._body=json.dumps(body if body is not None else {'item_guid':self.b['guid']}).encode()
        return r

    async def upstream(self,request):
        body=json.loads(await request.body() or b'{}');path=request.url.path;token=request.headers.get('authorization','')
        self.calls.append((request.method,path,token,body))
        self.cookies.append(request.headers.get('cookie',''))
        if path not in ('/v/api/v1/play/play','/v/api/v1/play/record'):
            auth=dict(urllib.parse.parse_qsl(request.headers.get('authx','')))
            self.assertEqual(set(auth),{'nonce','timestamp','sign'})
            value=urllib.parse.unquote(request.url.query.replace('+','%20')) if request.method=='GET' else (await request.body()).decode()
            key=bytes(x ^ 169 for x in [152,159,234,234,236,235,154,237,132,232,235,157,155,132,153,158,158,237,132,154,159,232,152,132,239,154,156,156,154,155,157,236,157,155,154,158]).decode()
            digest=lambda v:hashlib.md5(v.encode()).hexdigest()
            self.assertEqual(auth['sign'],digest('_'.join(['NDzZTVxnRKP8Z0jXg1VAMonaG8akvh',path,auth['nonce'],auth['timestamp'],digest(value),key])))
        if path=='/v/api/v1/search/list':
            rows=self.rows if self.rows is not None else [{'guid':self.title,'title':self.b['title'],'type':'TV','release_date':'2026'}]
            data=rows if self.available and token!='restricted-fixture' else []
        elif path=='/v/api/v1/season/list/'+self.title:data=[{'guid':self.native_season,'season_number':1}]
        elif path=='/v/api/v1/episode/list/'+self.native_season:
            data=[{'guid':guid,'type':'Episode','season_number':1,'episode_number':n,'can_play':1} for n,guid in self.native_eps.items()]
        elif path=='/v/api/v1/play/info':
            target=body['item_guid'];eg=self.native_eps[1] if target==self.title else self.native_eps[3] if target==self.native_season else target
            # The native model need not carry media_guid in play/info.
            data={'guid':eg,'type':'Episode','video_guid':self.video,'audio_guid':'2'*32,'subtitle_guid':'3'*32,'ts':self.native_ts,
                  'item':{'guid':eg,'type':'Episode','can_play':1}}
        elif path.startswith('/v/api/v1/item/'):
            eg=path.rsplit('/',1)[1]
            data={'guid':eg,'type':'Episode','title':'本地单集','can_play':1,'file_path':'/vol3/fixture/episode.mkv'}
        elif path.startswith('/v/api/v1/stream/list/'):
            self.assertEqual(request.method,'GET')
            data={'files':[],'video_streams':[{'guid':self.video,'media_guid':self.media,'ext1':-1 if self.broken else 0}],
                  'audio_streams':[{'guid':'2'*32,'title':'原生音轨'}],'subtitle_streams':[{'guid':'3'*32,'title':'原生字幕'}]}
        elif path=='/v/api/v1/stream/list':
            return JSONResponse({'code':-1,'data':None},status_code=501)
        else:data=True
        return JSONResponse({'code':0,'data':data})

    async def test_cold_chart_seasons_join_binding_instead_of_forwarding_virtual_id(self):
        guid='9'*32
        future=asyncio.get_running_loop().create_future()
        def bind():
            self.store._titles[guid]=dict(self.b,guid=guid)
            self.store._rebuild_index()
            future.set_result(self.store._titles[guid])
        asyncio.get_running_loop().call_later(.02,bind)
        req=self.request('/v/api/v1/season/list/'+guid,method='GET')
        with patch.object(app.chart_cache,'is_chart_guid',side_effect=lambda g:g==guid),patch.object(app,'start_resolve_chart',return_value=future),patch.object(app,'_load_t4_detail',new=AsyncMock(return_value=None)),patch.object(app,'_chart_cooldown_left',return_value=0),patch.object(app,'_xlib_on',return_value=False,create=True):
            result=json.loads((await app.season_list_route(guid,req)).body)
        self.assertEqual(result['code'],0)
        self.assertEqual(len(result['data']),1)
        self.assertEqual(result['data'][0]['local_number_of_episodes'],3)
        self.assertEqual(self.calls,[])

    async def test_unmatched_chart_never_forwards_virtual_season_id(self):
        guid='9'*32
        req=self.request('/v/api/v1/season/list/'+guid,method='GET')
        with patch.object(app.chart_cache,'is_chart_guid',side_effect=lambda g:g==guid),patch.object(app,'start_resolve_chart',return_value=None),patch.object(app,'_load_t4_detail',new=AsyncMock(return_value=None)),patch.object(app,'_chart_cooldown_left',return_value=0),patch.object(app,'_xlib_on',return_value=False,create=True):
            result=json.loads((await app.season_list_route(guid,req)).body)
        self.assertEqual(result,{'code':0,'msg':'','data':[]})
        self.assertEqual(self.calls,[])

    async def test_local_episode_detail_has_native_identity_and_file_path(self):
        eg=self.episodes[0]
        req=self.request('/v/api/v1/item/'+eg,method='GET')
        result=json.loads((await app.item_detail(eg,req)).body)['data']
        self.assertEqual(result['guid'],self.native_eps[1])
        self.assertEqual(result['file_path'],'/vol3/fixture/episode.mkv')
        self.assertNotIn('在线',str(result))

    async def test_changed_request_replaces_stale_signature_and_keeps_original(self):
        req=self.request()
        req.scope['headers'].append((b'authx',b'nonce=old&timestamp=old&sign=old'))
        await app._native_library_call(req,'GET','/v/api/v1/search/list',params={'q':self.b['title']})
        self.assertEqual(req.headers['authx'],'nonce=old&timestamp=old&sign=old')

    async def test_native_play_info_wins_and_keeps_upstream_resume_and_tracks(self):
        req=self.request();before=await req.body()
        with patch.object(app,'start_resolve_chart',side_effect=AssertionError('no CMS binding')):
            result=json.loads((await app.play_info(req)).body)['data']
        self.assertEqual(result['guid'],self.native_eps[1]);self.assertEqual(result['ts'],77)
        self.assertEqual(result['media_guid'],self.media)
        self.assertEqual(result['audio_guid'],'2'*32);self.assertEqual(result['subtitle_guid'],'3'*32)
        self.assertEqual(await req.body(),before);self.assertEqual(req.url.path,'/v/api/v1/play/info')
        self.assertTrue(all(call[2]=='alice-fixture' for call in self.calls))
        self.assertFalse(any(call[1]=='/v/api/v1/play/play' for call in self.calls))

    async def test_detail_preview_and_stream_menu_use_same_native_identity(self):
        req=self.request('/v/api/ext/detail-preview/'+self.b['guid'],method='GET')
        preview=json.loads((await app.detail_preview(self.b['guid'],req)).body)['data']
        req=self.request('/v/api/v1/stream/list',{'guid':self.b['guid']})
        streams=json.loads((await app._stream_list_impl(self.b['guid'],req)).body)['data']
        self.assertEqual(preview['streamData'],streams)
        self.assertEqual(preview['playData']['guid'],self.native_eps[1])
        self.assertEqual(streams['video_streams'][0]['media_guid'],self.media)
        self.assertEqual(streams['subtitle_streams'][0]['title'],'原生字幕')
        self.assertNotIn('qualities',streams)

    async def test_explicit_episode_is_mapped_by_season_and_number(self):
        req=self.request(body={'item_guid':self.episodes[2]})
        result=json.loads((await app.play_info(req)).body)['data']
        self.assertEqual(result['guid'],self.native_eps[3])
        self.assertIn(('POST','/v/api/v1/play/info','alice-fixture',{'item_guid':self.native_eps[3]}),self.calls)

    async def test_missing_episode_keeps_original_cms_episode_instead_of_playing_next(self):
        req=self.request(body={'item_guid':self.episodes[1]})
        result=json.loads((await app.play_info(req)).body)['data']
        self.assertEqual(result['guid'],self.episodes[1])
        self.assertFalse(any(c[1]=='/v/api/v1/play/info' for c in self.calls))

    async def test_online_resume_is_not_silently_replaced_with_native_first_episode(self):
        with patch.object(app.history,'get',side_effect=lambda eg:{'updated_at':12,'ts':80} if eg==self.episodes[1] else None),patch.object(app.history,'resume_episode',return_value=(self.episodes[1],80)):
            result=json.loads((await app.play_info(self.request())).body)['data']
        self.assertEqual(result['guid'],self.episodes[1])

    async def test_synthetic_season_uses_native_season_resume_when_online_history_is_empty(self):
        result=json.loads((await app.play_info(self.request(body={'item_guid':self.season}))).body)['data']
        self.assertEqual(result['guid'],self.native_eps[3]);self.assertEqual(result['ts'],77)

    async def test_existing_cms_resume_selection_policy_is_reused_for_local_matching(self):
        with patch.object(app.history,'get',side_effect=lambda eg:{'updated_at':100 if eg==self.episodes[0] else 50,'ts':80} if eg in (self.episodes[0],self.episodes[2]) else None),patch.object(app.history,'resume_episode',return_value=(self.episodes[2],80)):
            result=json.loads((await app.play_info(self.request())).body)['data']
        self.assertEqual(result['guid'],self.native_eps[3])
        self.assertEqual(result['ts'],77)  # Existing native position remains authoritative.

    async def test_first_local_play_can_resume_existing_online_position_without_writing_history(self):
        self.native_ts=0
        with patch.object(app.history,'get',side_effect=lambda eg:{'updated_at':1,'ts':80} if eg==self.episodes[2] else None):
            result=json.loads((await app.play_info(self.request(body={'item_guid':self.episodes[2]}))).body)['data']
        self.assertEqual(result['guid'],self.native_eps[3]);self.assertEqual(result['ts'],80)

    async def test_wrong_name_year_kind_and_ambiguous_matches_never_override_cms(self):
        good={'guid':self.title,'title':self.b['title'],'type':'TV','release_date':'2026'}
        for rows in ([dict(good,title=self.b['title']+'外传')],[dict(good,release_date='2025')],[dict(good,type='Movie')],[good,dict(good,guid='9'*32)]):
            await localplay.stop();self.rows=rows
            self.assertIsNone(await app._try_local_playback(self.b['guid'],self.request()))

    async def test_native_missing_file_falls_back_to_cms(self):
        self.broken=True
        result=json.loads((await app.play_info(self.request(body={'item_guid':self.episodes[0]}))).body)['data']
        self.assertEqual(result['guid'],self.episodes[0])

    async def test_account_scope_does_not_share_visible_library_hits(self):
        self.assertIsNotNone(await app._try_local_playback(self.b['guid'],self.request()))
        self.assertIsNone(await app._try_local_playback(self.b['guid'],self.request(token='restricted-fixture')))
        searches=[c for c in self.calls if c[1]=='/v/api/v1/search/list']
        self.assertEqual(len(searches),2)

    async def test_unauthenticated_or_explicit_fixed_source_never_searches_native_library(self):
        self.assertIsNone(await app._try_local_playback(self.b['guid'],self.request(token='')))
        fixed=app._line_item_guid(self.b['guid'],'cms::a',0)
        self.assertIsNone(await app._try_local_playback(fixed,self.request()))
        self.assertEqual(self.calls,[])

    async def test_movie_uses_native_movie_id_without_season_queries(self):
        self.b['type_name']='电影';self.rows=[{'guid':self.title,'title':self.b['title'],'type':'Movie','release_date':'2026'}]
        self.assertIsNotNone(await app._try_local_playback(self.b['guid'],self.request()))
        self.assertFalse(any('/season/' in c[1] or '/episode/' in c[1] for c in self.calls))

    async def test_native_ids_use_existing_passthrough_for_actual_play_and_progress(self):
        req=self.request('/v/api/v1/play/play',{'media_guid':self.media,'video_guid':self.video})
        with patch.object(app,'chart_guid_by_media',return_value=''):
            self.assertEqual(json.loads((await app.play_play(req)).body)['data'],True)
        req=self.request('/v/api/v1/play/record',{'item_guid':self.native_eps[1],'ts':77,'duration':100})
        with patch.object(app.history,'record',side_effect=AssertionError('native progress must stay native')):
            self.assertEqual(json.loads((await app.play_record(req)).body)['data'],True)
        self.assertEqual(self.calls[-1][1],'/v/api/v1/play/record')

    async def test_native_timeout_is_bounded_and_falls_back(self):
        async def slow(*args,**kwargs):await asyncio.sleep(2)
        started=asyncio.get_running_loop().time()
        with patch.object(app,'_native_library_call',side_effect=slow),patch.object(localplay,'BUDGET',.03):
            self.assertIsNone(await app._try_local_playback(self.b['guid'],self.request()))
        self.assertLess(asyncio.get_running_loop().time()-started,.15)

    async def test_denied_native_response_does_not_replace_online_info(self):
        with patch.object(app,'forward_upstream',new=AsyncMock(return_value=JSONResponse({'code':5000,'data':None}))):
            self.assertIsNone(await app._try_local_playback(self.b['guid'],self.request()))

    async def test_web_local_handoff_marks_only_confirmed_native_responses_and_drops_stale_cms_selector(self):
        cms_media=sm.ep_media_guid(self.episodes[0])
        req=self.request(body={'item_guid':self.episodes[0],'media_guid':cms_media})
        req.scope['headers'].append((b'user-agent',b'trimemedia-web'))
        result=json.loads((await app.play_info(req)).body)['data']
        self.assertTrue(result['_fnmedia_local'])
        sent=[c[3] for c in self.calls if c[1]=='/v/api/v1/play/info'][0]
        self.assertNotIn('media_guid',sent)
        self.assertEqual(json.loads(await req.body())['media_guid'],cms_media)

    # ---- custom: 显式在线选择 vs 本地优先（评审 §3.1 必测用例） ----
    def _local_hit(self):
        return any(c[1]=='/v/api/v1/search/list' for c in self.calls)

    async def test_initial_play_with_local_copy_selects_local(self):
        req=self.request(body={'item_guid':self.episodes[0]})
        data=json.loads((await app.play_info(req)).body)['data']
        self.assertEqual(data['video_guid'],self.video)

    async def test_fixed_cms_line_card_never_selects_local(self):
        eg=self.episodes[0];line='cms::a'
        guid=app._line_item_guid(self.b['guid'],line,0)
        self.assertEqual(app.explicit_online_selection(guid,{}),'fixed_line_guid')
        self.assertIsNone(await app._try_local_playback(guid,self.request(body={'item_guid':guid})))
        self.assertFalse(self._local_hit())

    async def test_quality_menu_cms_bitrate_never_selects_local(self):
        bitrate=app._line_bitrate('cms::a')
        body={'item_guid':self.episodes[0],'bitrate':bitrate}
        self.assertEqual(app.explicit_online_selection(self.episodes[0],body),'line_bitrate')
        self.assertIsNone(await app._try_local_playback(self.episodes[0],self.request(body=body),options=body))
        self.assertFalse(self._local_hit())

    async def test_explicit_line_name_never_selects_local(self):
        body={'item_guid':self.episodes[0],'line':'cms::a'}
        self.assertIsNone(await app._try_local_playback(self.episodes[0],self.request(body=body),options=body))
        self.assertFalse(self._local_hit())

    async def test_line_encoded_media_guid_never_selects_local(self):
        mg=sm.ep_media_guid(self.episodes[0],'cms::a')
        body={'item_guid':self.episodes[0],'media_guid':mg}
        self.assertEqual(app.explicit_online_selection(self.episodes[0],body),'media_guid_line')
        self.assertIsNone(await app._try_local_playback(self.episodes[0],self.request(body=body),options=body))

    async def test_base_media_guid_is_not_a_manual_selection(self):
        body={'item_guid':self.episodes[0],'media_guid':sm.ep_media_guid(self.episodes[0])}
        self.assertEqual(app.explicit_online_selection(self.episodes[0],body),'')

    async def test_unknown_or_native_bitrate_is_not_a_manual_selection(self):
        for br in (0,8_000_000,'bad'):
            self.assertEqual(app.explicit_online_selection(self.episodes[0],{'bitrate':br}),'')

    async def test_stream_list_post_line_selection_is_respected(self):
        # POST 体里的线路码率与 play/info 同规则判断；本地不接管，且不把 POST 体转给原生接口
        body={'guid':self.episodes[0],'bitrate':app._line_bitrate('cms::a')}
        req=self.request(path='/v/api/v1/stream/list',body=body)
        data=json.loads((await app.stream_list_post(req)).body)['data']
        self.assertFalse(self._local_hit())
        self.assertNotEqual(data['video_streams'][0].get('guid'),self.video)

    async def test_stream_list_post_without_selection_still_allows_local(self):
        req=self.request(path='/v/api/v1/stream/list',body={'guid':self.episodes[0]})
        data=json.loads((await app.stream_list_post(req)).body)['data']
        self.assertEqual(data['video_streams'][0]['guid'],self.video)
        sent=[c[3] for c in self.calls if c[1]=='/v/api/v1/play/info'][0]
        self.assertNotIn('guid',sent)

    async def test_local_missing_current_episode_keeps_online_episode(self):
        # 本地只有第 1、3 集；第 2 集请求不得被本地第 1/3 集替代。
        req=self.request(body={'item_guid':self.episodes[1]})
        data=json.loads((await app.play_info(req)).body)['data']
        self.assertNotEqual(data.get('video_guid'),self.video)

    async def test_local_same_title_but_different_year_is_rejected(self):
        self.rows=[{'guid':self.title,'title':self.b['title'],'type':'TV','release_date':'2025'}]
        req=self.request(body={'item_guid':self.episodes[0]})
        data=json.loads((await app.play_info(req)).body)['data']
        self.assertNotEqual(data.get('video_guid'),self.video)

    async def test_local_same_title_but_different_type_is_rejected(self):
        self.rows=[{'guid':self.title,'title':self.b['title'],'type':'Movie','release_date':'2026'}]
        req=self.request(body={'item_guid':self.episodes[0]})
        data=json.loads((await app.play_info(req)).body)['data']
        self.assertNotEqual(data.get('video_guid'),self.video)

    async def test_continue_watching_has_one_native_card_for_confirmed_local_match(self):
        native={'guid':self.native_eps[1],'type':'Episode','tv_title':self.b['title'],'release_date':'2026','ts':77}
        online={'guid':self.episodes[0],'_show':self.b['guid'],'_updated_at':1}
        local,remote=await app._dedupe_native_continue([native],[online],self.request())
        self.assertEqual(local,[native]);self.assertEqual(remote,[])
        self.assertEqual(native['ts'],77)

    async def test_continue_watching_keeps_online_entry_if_its_episode_is_missing_locally(self):
        native={'guid':self.native_eps[1],'type':'Episode','tv_title':self.b['title'],'release_date':'2026'}
        online={'guid':self.episodes[1],'_show':self.b['guid']}
        local,remote=await app._dedupe_native_continue([native],[online],self.request())
        self.assertEqual(local,[]);self.assertEqual(remote,[online])

    async def test_continue_watching_never_merges_other_year_or_unknown_identity(self):
        online={'guid':self.episodes[0],'_show':self.b['guid']}
        for year in ('2025',''):
            native={'guid':self.native_eps[1],'type':'Episode','tv_title':self.b['title'],'release_date':year}
            local,remote=await app._dedupe_native_continue([native],[online],self.request())
            self.assertEqual(local,[native]);self.assertEqual(remote,[online])
        self.assertEqual(self.calls,[])

    async def test_browser_cookie_credentials_are_forwarded_without_admin_impersonation(self):
        req=self.request(token='');cookie='Trim-MC-token=cookie-fixture; other=kept'
        req.scope['headers'].append((b'cookie',cookie.encode()))
        self.assertIsNotNone(await app._try_local_playback(self.b['guid'],req))
        self.assertTrue(self.cookies)
        self.assertTrue(all(value==cookie for value in self.cookies))

    async def test_parallel_preview_requests_share_the_native_title_lookup(self):
        a,b=await asyncio.gather(app._try_local_playback(self.b['guid'],self.request()),app._try_local_playback(self.b['guid'],self.request()))
        self.assertIsNotNone(a);self.assertIsNotNone(b)
        self.assertEqual(sum(c[1]=='/v/api/v1/search/list' for c in self.calls),1)


if __name__=='__main__':unittest.main()


class LocalBindingCacheTests(unittest.IsolatedAsyncioTestCase):
 """custom: 本地绑定缓存——同账号复用、不同账号隔离、失效立即清除。"""
 async def asyncSetUp(self):
  import localplay
  self.lp=localplay;await localplay.stop()
  self.calls=[];self.can_play=1
 async def asyncTearDown(self):await self.lp.stop()
 async def call(self,method,path,**kw):
  self.calls.append(path)
  if path=='/v/api/v1/search/list':return {'list':[{'guid':'a'*32,'type':'TV','title':'长征','first_air_date':'2026-01-01'}]}
  if path.startswith('/v/api/v1/season/list/'):return [{'guid':'b'*32,'season_number':1}]
  if path.startswith('/v/api/v1/episode/list/'):return [{'guid':'c'*32,'episode_number':2,'season_number':1}]
  if path=='/v/api/v1/play/info':return {'video_guid':'d'*32,'media_guid':'e'*32,'item':{'guid':'c'*32,'can_play':self.can_play}}
  if path.startswith('/v/api/v1/stream/list/'):return {'video_streams':[{'guid':'d'*32,'media_guid':'e'*32}]}
 def searches(self):return sum(1 for p in self.calls if p in ('/v/api/v1/search/list',) or '/season/list/' in p or '/episode/list/' in p)
 async def test_same_account_reuses_binding_without_searching_again(self):
  ident=('TV','长征','2026')
  for _ in range(3):self.assertIsNotNone(await self.lp.playback(ident,'tok-a',self.call,season=1,episode=2))
  self.assertEqual(self.searches(),3)  # search + season + episode only once
  self.assertEqual(self.calls.count('/v/api/v1/play/info'),3)
  self.assertEqual(self.lp.native_identity({'guid':'a'*32},'tok-a'),ident)
 async def test_accounts_do_not_share_bindings(self):
  ident=('TV','长征','2026')
  await self.lp.playback(ident,'tok-a',self.call,season=1,episode=2)
  await self.lp.playback(ident,'tok-b',self.call,season=1,episode=2)
  self.assertEqual(self.searches(),6)
 async def test_invalid_local_file_drops_binding_immediately(self):
  ident=('TV','长征','2026')
  await self.lp.playback(ident,'tok-a',self.call,season=1,episode=2)
  self.can_play=0
  self.assertIsNone(await self.lp.playback(ident,'tok-a',self.call,season=1,episode=2))
  self.can_play=1
  self.assertIsNotNone(await self.lp.playback(ident,'tok-a',self.call,season=1,episode=2))
  self.assertEqual(self.searches(),6)
