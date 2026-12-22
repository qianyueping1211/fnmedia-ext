import asyncio,json,sys,tempfile,time,unittest
from pathlib import Path
from contextlib import asynccontextmanager
from unittest.mock import patch,Mock,AsyncMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,providers,store as sm,config,webdisplay

class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.temp=tempfile.TemporaryDirectory();self.guid='a'*32
  self.meta={'guid':self.guid,'title':'首次发现测试','cat':'tv','year':'2026'}
  self.enabled=[{'id':name,'api':'https://fixture/'+name,'enabled':True} for name in ('fast','slow')]
  self.release=asyncio.Event();self.fast_done=asyncio.Event();self.calls=[]
  with patch.object(sm,'_STATE',Path(self.temp.name)/'titles.json'):self.store=sm.Store()
  self.store._schedule_flush=lambda:None
  settings=dict(app.config.get(),source_priority={'fast':1,'slow':50},auto_best_source=False)
  @asynccontextmanager
  async def client():yield object()
  self.patches=[patch.object(providers.netutil,'async_client',new=client),patch.object(app,'store',self.store),patch.object(sm,'store',self.store),patch.object(app,'_chart_resolving',{}),patch.object(app,'_chart_resolved',{}),patch.object(app,'_CHART_FAILED_TS',{}),patch.object(app,'_CHART_FAIL_LEVEL',{}),patch.object(app,'_VISIT_SOURCE_RECENT',{}),patch.object(app,'_VISIT_SOURCE_TASKS',{}),patch.object(app,'_AGG_CACHE',{}),patch.object(app,'_AGG_INFLIGHT',{}),patch.object(app.chart_cache,'get_guid',return_value=self.meta),patch.object(app.config,'enabled_sources',side_effect=lambda:list(self.enabled)),patch.object(app.config,'get',return_value=settings),patch.object(app.config,'is_junk',return_value=False),patch.object(app.catalogmod,'is_redline',return_value=False),patch.object(app,'_brief_line_flags',return_value=('',None,set())),patch.object(app,'_persist_chart_binding'),patch.object(app,'schedule_prewarm_title')]
  for p in self.patches:p.start()
 async def asyncTearDown(self):
  self.release.set()
  for _ in range(400):
   if not app._chart_resolving and not app._VISIT_SOURCE_TASKS:break
   await asyncio.sleep(.005)
  for p in reversed(self.patches):p.stop()
  self.temp.cleanup()
 def title(self,provider,year='2026',title='首次发现测试',count=2):
  return providers.OnlineTitle(provider=provider,vod_id='1',title=title,type_name='电视剧',year=year,area='',updated='',remarks='',score='',poster='',overview='',actor='',director='',sources={'m3u8':[providers.Episode('第%d集'%n,'https://fixture/%s/%d.m3u8'%(provider,n),True) for n in range(1,count+1)]})
 async def search(self,client,source,keyword,**kw):
  self.calls.append(source['id'])
  if source['id']=='slow':await self.release.wait()
  else:self.fast_done.set()
  return [self.title(source['id'],count=3 if source['id']=='slow' else 2)]
 async def completed(self):
  for _ in range(400):
   if self.guid not in app._chart_resolving:return
   await asyncio.sleep(.005)
  self.fail('collector did not finish')
 async def test_first_exact_source_is_visible_before_slow_source_and_tail_is_not_reissued(self):
  with patch.object(providers,'search_source',side_effect=self.search):
   future=app.start_resolve_chart(self.guid)
   result=await asyncio.wait_for(asyncio.shield(future),1)
   self.assertEqual(set(result['lines']),{'fast::m3u8'})
   self.assertIn(self.guid,app._chart_resolving)
   self.assertEqual(len(self.store.tv_episode_guids(self.guid)),2)
   first=self.store.tv_episode_guids(self.guid)[0]
   self.assertIs(app.schedule_visit_source_refresh(self.guid),future)
   self.release.set();await self.completed()
   final=self.store.get_title_by_guid(self.guid)
   self.assertEqual(set(final['lines']),{'fast::m3u8','slow::m3u8'})
   self.assertEqual(len(self.store.tv_episode_guids(self.guid)),3)
   self.assertEqual(first,self.store.tv_episode_guids(self.guid)[0])
   self.assertEqual(self.store.best_line(self.guid),'slow::m3u8')
   self.assertIsNone(app.schedule_visit_source_refresh(self.guid))
   self.assertEqual(sorted(self.calls),['fast','slow'])
 async def test_wrong_or_missing_year_and_name_variant_do_not_publish_early(self):
  for year,title in [('2025','首次发现测试'),('','首次发现测试'),('2026','首次发现测试（普通话）'),('2026','首次发现测试外传')]:
   with self.subTest(year=year,title=title):
    self.release.clear();self.fast_done.clear();self.store._titles.clear();app._AGG_CACHE.clear();app._VISIT_SOURCE_RECENT.clear()
    async def search(client,source,keyword,**kw):
     if source['id']=='slow':await self.release.wait();return [self.title('slow')]
     self.fast_done.set();return [self.title('fast',year,title)]
    with patch.object(providers,'search_source',side_effect=search):
     future=app.start_resolve_chart(self.guid)
     await asyncio.wait_for(self.fast_done.wait(),1);await asyncio.sleep(.01)
     self.assertFalse(future.done());self.assertIsNone(self.store.get_title_by_guid(self.guid))
     self.release.set();await future;await self.completed()
 async def test_both_schedulers_collect_the_same_final_lines(self):
  async def search(client,source,keyword,**kw):
   if source['id']=='slow':await asyncio.sleep(.20)
   return [self.title(source['id'])]
  with patch.object(providers,'search_source',side_effect=search):
   start=time.monotonic();baseline=await app._aggregate_briefs(self.meta["title"],60,fast_only=True,soft_timeout=6,include_t4=False,wait_complete=True);old=time.monotonic()-start
   baseline_default=self.store.best_line(baseline[0]['guid'])
   app._AGG_CACHE.clear();self.store._titles.clear()
   start=time.monotonic();await app.start_resolve_chart(self.guid);early=time.monotonic()-start
   await self.completed();final=self.store.get_title_by_guid(self.guid)
  self.assertLess(early,old*.7)
  self.assertEqual(final['lines'],baseline[0]['lines'])
  self.assertEqual(self.store.best_line(self.guid),baseline_default)
  print('Discovery A/B: full %.3fs, first visible %.3fs; final lines identical'%(old,early))
 async def test_enabling_source_bypasses_recent_check(self):
  app._remember_source_check(self.guid,app._visit_source_signature())
  self.store._titles[self.guid]=dict(self.title('fast').__dict__,guid=self.guid,lines={'fast::m3u8':[]})
  self.assertIsNone(app.schedule_visit_source_refresh(self.guid))
  self.enabled.append({'id':'new','api':'https://fixture/new','enabled':True})
  with patch.object(providers,'search_all',new=AsyncMock(return_value=[])) as lookup:
   task=app.schedule_visit_source_refresh(self.guid);self.assertIsNotNone(task);await task
  self.assertEqual({s['id'] for s in lookup.await_args.args[1]},{'fast','slow','new'})

