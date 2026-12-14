import asyncio,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,AsyncMock,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,providers
from starlette.requests import Request


class VisitSourceTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.brief={'guid':'cached-chart','title':'同名剧','year':'2026','poster':'douban-poster','chart':{'title':'同名剧'},
              'lines':{'dytt::m3u8':[{'title':'第1集','url':'https://old/1.m3u8','direct':True}]}}
  self.enabled=[{'id':'dytt','api':'https://dytt.test','enabled':True},{'id':'jisu','api':'https://jisu.test','enabled':True}]
  self.saved=[]
  def save(rows):self.saved.extend(rows);self.brief=rows[0]
  self.store=SimpleNamespace(get_episode=lambda guid:None,get_season=lambda guid:None,get_title_by_guid=lambda guid:dict(self.brief,guid=guid),remember_merged=save)
  self.patches=[patch.object(app,'store',self.store),patch.object(app,'_VISIT_SOURCE_TASKS',{}),patch.object(app,'_VISIT_SOURCE_RECENT',{}),
                patch.object(app,'_LINE_FILL_SEM',asyncio.Semaphore(2)),patch.object(app.config,'enabled_sources',side_effect=lambda:list(self.enabled)),
                patch.object(app,'_persist_chart_binding',new=Mock())]
  for p in self.patches:p.start()
 async def asyncTearDown(self):
  pending=list(app._VISIT_SOURCE_TASKS.values())
  for task in pending:task.cancel()
  await asyncio.gather(*pending,return_exceptions=True)
  for p in reversed(self.patches):p.stop()
 def candidate(self,provider='jisu',year='2026',title='同名剧',count=2):
  return SimpleNamespace(provider=provider,year=year,title=title,remarks='',locator={},
   sources={'m3u8':[providers.Episode(f'第{i+1}集',f'https://new/{i+1}.m3u8',True) for i in range(count)]})

 async def test_cached_chart_adds_enabled_matching_source_and_preserves_existing_identity(self):
  search=AsyncMock(return_value=[self.candidate(),self.candidate('disabled'),self.candidate(year='2025'),self.candidate(title='同名剧外传')])
  with patch.object(app.providers,'search_all',search):await app.schedule_visit_source_refresh('cached-chart')
  self.assertEqual({s['id'] for s in search.await_args.args[1]},{'dytt','jisu'})
  self.assertEqual(set(self.brief['lines']),{'dytt::m3u8','jisu::m3u8'})
  self.assertEqual(self.brief['guid'],'cached-chart');self.assertEqual(self.brief['poster'],'douban-poster')
  self.assertEqual(self.brief['chart'],{'title':'同名剧'})

 async def test_hot_title_detail_cached_return_still_schedules_source_recheck(self):
  self.brief['type_name']='国产剧'
  req=Request({'type':'http','method':'GET','path':'/v/api/v1/item/cached-chart','headers':[],'query_string':b'','app':app.app})
  def is_chart(guid):return guid=='cached-chart'
  with patch.object(app,'_load_t4_detail',new=AsyncMock(return_value=None)),patch.object(app,'_viewer_can_open_lib',return_value=True),patch.object(app.chart_cache,'is_chart_guid',side_effect=is_chart),patch.object(app.chart_cache,'get_guid',return_value={'title':'同名剧','cat':'tv','year':'2026'}),patch.object(app,'schedule_visit_source_refresh',new=Mock()) as refresh:
   response=await app.item_detail('cached-chart',req)
  self.assertEqual(response.status_code,200)
  refresh.assert_called_once_with('cached-chart')

 async def test_same_visit_is_nonblocking_and_coalesced_but_later_visit_rechecks(self):
  release=asyncio.Event()
  async def search(*args,**kwargs):await release.wait();return []
  with patch.object(app.providers,'search_all',new=AsyncMock(side_effect=search)) as mocked:
   first=app.schedule_visit_source_refresh('cached-chart')
   self.assertFalse(first.done())
   self.assertIs(first,app.schedule_visit_source_refresh('cached-chart'))
   release.set();await first
   self.assertIsNone(app.schedule_visit_source_refresh('cached-chart'))
   app._VISIT_SOURCE_RECENT.clear()
   again=app.schedule_visit_source_refresh('cached-chart');self.assertIsNot(first,again);await again
   self.assertEqual(mocked.await_count,2)

 async def test_failure_or_empty_result_keeps_existing_source_cache(self):
  before=dict(self.brief['lines'])
  for search in (AsyncMock(side_effect=TimeoutError()),AsyncMock(return_value=[])):
   app._VISIT_SOURCE_RECENT.clear()
   with patch.object(app.providers,'search_all',search):await app.schedule_visit_source_refresh('cached-chart')
  self.assertEqual(self.brief['lines'],before);self.assertEqual(self.saved,[])

 async def test_source_disabled_during_check_is_not_added(self):
  async def search(*args,**kwargs):self.enabled=self.enabled[:1];return [self.candidate()]
  with patch.object(app.providers,'search_all',new=AsyncMock(side_effect=search)):await app.schedule_visit_source_refresh('cached-chart')
  self.assertNotIn('jisu::m3u8',self.brief['lines'])

 async def test_visit_checks_share_two_job_gate_and_have_bounded_pending_work(self):
  release=asyncio.Event();active=peak=0
  async def search(*args,**kwargs):
   nonlocal active,peak
   active+=1;peak=max(peak,active)
   try:await release.wait();return []
   finally:active-=1
  with patch.object(app.providers,'search_all',new=AsyncMock(side_effect=search)):
   jobs=[app.schedule_visit_source_refresh(str(i)) for i in range(10)]
   await asyncio.sleep(0)
   self.assertEqual(sum(job is not None for job in jobs),4)
   self.assertLessEqual(peak,2)
   release.set();await asyncio.gather(*(job for job in jobs if job is not None))
