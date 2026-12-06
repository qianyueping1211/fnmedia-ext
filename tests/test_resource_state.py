import asyncio,json,sys,unittest
from pathlib import Path
from unittest.mock import patch,Mock,AsyncMock
from starlette.requests import Request
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,store as sm,webdisplay

class ResourceStateTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.guid='9'*32
  self.meta={'guid':self.guid,'title':'冷启动测试','year':'2026','cat':'tv'}
  self.store=sm.Store()
  self.patches=[patch.object(app,'store',self.store),patch.object(sm,'store',self.store),patch.object(app.chart_cache,'get_guid',side_effect=lambda g:self.meta if g==self.guid else None),patch.object(app.chart_cache,'is_chart_guid',side_effect=lambda g:g==self.guid),patch.object(app,'_viewer_can_open_lib',return_value=True),patch.object(app,'_chart_binding_matches',return_value=True)]
  for p in self.patches:p.start()
 async def asyncTearDown(self):
  for p in reversed(self.patches):p.stop()
 def req(self):return Request({'type':'http','method':'GET','path':'/v/api/ext/resource-state/'+self.guid,'headers':[],'query_string':b'','app':app.app})
 async def test_status_progresses_without_search_or_playback(self):
  future=asyncio.get_running_loop().create_future()
  with patch.dict(app._chart_resolving,{self.guid:future},clear=True),patch.object(app,'start_resolve_chart',side_effect=AssertionError('read only')),patch.object(app,'_try_local_playback',side_effect=AssertionError('read only')):
   response=await app.resource_state(self.guid,self.req())
   self.assertEqual(json.loads(response.body)['data']['state'],'pending')
   self.store._titles[self.guid]={'guid':self.guid,'title':'冷启动测试','year':'2026','lines':{'source::m3u8':[{'title':'第1集','url':'https://fixture/1'}]}}
   self.assertEqual(json.loads((await app.resource_state(self.guid,self.req())).body)['data']['state'],'ready')
   self.store._titles.clear();app._chart_resolving.clear()
   self.assertEqual(json.loads((await app.resource_state(self.guid,self.req())).body)['data']['state'],'unavailable')
   self.assertEqual(response.headers['cache-control'],'no-store')
  future.cancel()
 async def test_private_library_and_unknown_title_are_not_exposed(self):
  with patch.object(app,'_viewer_can_open_lib',return_value=False):
   self.assertEqual((await app.resource_state(self.guid,self.req())).status_code,403)
  self.assertEqual((await app.resource_state('f'*32,self.req())).status_code,404)
 async def test_cold_detail_marks_pending_and_completed_detail_marks_ready(self):
  future=asyncio.get_running_loop().create_future()
  with patch.dict(app._chart_resolving,{self.guid:future},clear=True),patch.object(app,'start_resolve_chart',return_value=future),patch.object(app,'_chart_cooldown_left',return_value=0),patch.object(app,'_load_t4_detail',new=AsyncMock(return_value=None)),patch.object(app,'_apply_title_artwork'),patch.object(app,'_xlib_on',return_value=False,create=True),patch.object(app.titlemeta,'prime',new=AsyncMock()),patch.object(app,'schedule_visit_source_refresh'),patch.object(app.history,'get',return_value=None):
   first=json.loads((await app.item_detail(self.guid,self.req())).body)['data']
   self.assertEqual(first['_fnmedia_resource_state'],'pending')
   self.assertEqual(first['can_play'],1)
   self.store._titles[self.guid]={'guid':self.guid,'title':'冷启动测试','year':'2026','type_name':'电视剧','lines':{'source::m3u8':[{'title':'第1集','url':'https://fixture/1','direct':True}]}}
   self.store._rebuild_index();future.set_result(True)
   second=json.loads((await app.item_detail(self.guid,self.req())).body)['data']
   self.assertEqual(second['_fnmedia_resource_state'],'ready')
   self.assertEqual(second['local_number_of_episodes'],1)
 async def test_unavailable_resource_detail_disables_play_without_starting_search(self):
  with patch.dict(app._chart_resolving,{},clear=True),patch.object(app,'_chart_cooldown_left',return_value=30),patch.object(app,'start_resolve_chart',side_effect=AssertionError('cooldown')),patch.object(app,'_apply_title_artwork'),patch.object(app,'_xlib_on',return_value=False,create=True),patch.object(app.titlemeta,'prime',new=AsyncMock()),patch.object(app.history,'get',return_value=None):
   data=json.loads((await app.item_detail(self.guid,self.req())).body)['data']
   self.assertEqual(data['_fnmedia_resource_state'],'unavailable')
   self.assertEqual(data['can_play'],0)
 def test_real_tv_module_is_atomic_and_idempotent(self):
  fixture=Path(__file__).resolve().parents[3]/'current-tv.js'
  if not fixture.exists():self.skipTest('local native bundle fixture absent')
  name='bf29a647181e25c03987ab8cc8f81a1a-BRT55qJe.js'
  original=fixture.read_text(encoding='utf-8');modified=webdisplay.module(name,original)
  self.assertNotEqual(original,modified)
  self.assertIn('watchResource(o,',modified)
  self.assertIn('fnmedia-resource-ready',modified)
  self.assertEqual(webdisplay.module(name,modified),modified)
  unknown=original.replace('U=(0,N.useRef)(0);return c(','U=(0,N.useRef)(1);return c(')
  self.assertEqual(webdisplay.module(name,unknown),unknown)

 def test_virtual_button_never_uses_season_zero_as_episode_number(self):
  import subprocess,shutil
  if not shutil.which('node'):self.skipTest('Node unavailable')
  fixture=Path(__file__).resolve().parents[3]/'current-detail-hook.js'
  if not fixture.exists():self.skipTest('local native bundle fixture absent')
  original=fixture.read_text(encoding='utf-8')
  modified=webdisplay.module('ea5f6bdc79b884c397d6163ed999deaf-BCB-unNM.js',original)
  script="const vm=require('vm'),assert=require('assert');\nconst s=SOURCE_PLACEHOLDER;\nconst a=s.indexOf('H=(0,Y.useMemo)(()=>{'),b=s.indexOf(',U=(0,Y.useMemo)',a);assert(a>=0&&b>a);\nconst fn=s.slice(a,b);\nfunction label({plugin=true,item,season,only=false}={}){\n const context={Y:{useMemo:f=>f()},n:plugin?{_fnmedia_resource_state:'pending'}:{},window:{__fnmediaEpisodeView:{preview:()=>false}},h:'title',b:item?{playData:{item}}:undefined,R:undefined,r:[season||{season_number:1,episode_number:0}],z:only,B:n=>'第'+n+'集',V:n=>'第'+n+'季',a:x=>x==null,l:x=>({seasonNumber:x.season_number,episodeNumber:x.episode_number})};\n vm.createContext(context);vm.runInContext('var '+fn,context);return context.H;\n}\nassert.equal(label({item:{season_number:1,episode_number:0}}),'第1集');\nassert.equal(label({season:{season_number:1,episode_number:0,play_episode_number:1}}),'第1季 第1集');\nassert.equal(label({item:{season_number:1,episode_number:3},season:{season_number:1,episode_number:0,play_episode_number:1}}),'第1季 第3集');\nassert.equal(label({item:{season_number:1,episode_number:2},only:true}),'第2集');\nassert.equal(label({plugin:false}),'第1季 第0集'); // original native special/season semantics unchanged\nconsole.log('PASS: no episode zero for virtual placeholders; confirmed resume wins; native label path preserved.');\n"
  script=script.replace('SOURCE_PLACEHOLDER',json.dumps(modified))
  result=subprocess.run(['node'],input=script,text=True,capture_output=True,timeout=10)
  self.assertEqual(result.returncode,0,result.stderr)
