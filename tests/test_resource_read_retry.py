import json, shutil, subprocess, sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import webdisplay

class ReadRetryTests(unittest.TestCase):
 def test_no_opening_banner(self):
  self.assertNotIn('正在打开剧集',webdisplay.BOOTSTRAP)
  self.assertNotIn('finishOpening',webdisplay.BOOTSTRAP)
 def test_real_native_read_adapters(self):
  work=Path(__file__).resolve().parents[3]
  for kind,file in [('detail','current-detail-hook.js'),('tv','current-tv.js'),('toggle','current-episode-widgets.js')]:
   path=work/file
   if not path.exists():continue
   name=next(n for n,k in webdisplay.MODULES.items() if k==kind)
   out=webdisplay.module(name,path.read_text(encoding='utf-8'))
   self.assertIn('readResource(',out)
 def test_bounded_timeout_cancellation_and_native_passthrough(self):
  if not shutil.which('node'):self.skipTest('node unavailable')
  script=webdisplay.BOOTSTRAP.split('// Retry only virtual-library read requests; never cancel shared source workers.')[1].split('window.__fnmediaEpisodeView=api;')[0]
  harness=r'''
const assert=require('assert');let next=0;const timers=new Map();
global.setTimeout=(fn,ms)=>{assert.equal(ms,2000);timers.set(++next,fn);return next};global.clearTimeout=id=>timers.delete(id);
const location={pathname:'/v/tv/a'},window={addEventListener(){}},api={},hotTitles=new Set(['a']),titles=new Set(),known=new Set(),previewKnown=new Set();
'''+script+r'''
const flush=async()=>{for(let i=0;i<15;i++)await Promise.resolve()};
const fire=async()=>{const f=[...timers.values()][0];assert(f);f();await flush()};
(async()=>{
 let calls=0;assert.equal(await api.readResource('a',()=>{calls++;return 'ok'}),'ok');assert.equal(calls,1);assert.equal(timers.size,0);
 let signals=[],resolveOld;calls=0;
 let result=api.readResource('a',opts=>{signals.push(opts.signal);calls++;return calls===1?new Promise(r=>resolveOld=r):'new'});
 await flush();await fire();assert.equal(await result,'new');assert.equal(calls,2);assert(signals[0].aborted);assert(!signals[1].aborted);resolveOld('old');await flush();assert.equal(timers.size,0);
 calls=0;result=api.readResource('a',()=>{calls++;return new Promise(()=>{})});let failure=result.catch(e=>e);await flush();await fire();await fire();assert.equal((await failure).message,'resource read timeout');assert.equal(calls,2);assert.equal(timers.size,0);
 let signal;result=api.readResource('a',opts=>{signal=opts.signal;return new Promise(()=>{})});failure=result.catch(e=>e);await flush();location.pathname='/v/tv/b';cancelStaleReads();assert.equal((await failure).name,'AbortError');assert(signal.aborted);assert.equal(timers.size,0);
 location.pathname='/v/tv/a';calls=0;const forbidden=new Error('403');await assert.rejects(api.readResource('a',()=>{calls++;throw forbidden}),e=>e===forbidden);assert.equal(calls,1);
 let options='untouched';assert.equal(await api.readResource('native',o=>{options=o;return 42}),42);assert.equal(options,undefined);assert.equal(timers.size,0);
 assert.equal(reads.size,0);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
  done=subprocess.run(['node','-e',harness],capture_output=True,text=True,timeout=10)
  self.assertEqual(done.returncode,0,done.stderr)

