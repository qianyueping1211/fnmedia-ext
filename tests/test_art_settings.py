"""custom: TMDb 凭据统一来自上游「影视元数据（豆瓣 + TMDB）」配置。"""
import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,admin_ui,artsettings,episodeart
import config as cfgmod

KEY='a'*32


class _Cfg:
 def __init__(self,data):self.data=dict(data);self.saved=[]
 def get(self):return self.data


class SharedSettingsTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory()
  self.legacy=Path(self.temp.name)/'tmdb-artwork.json'
  self.p=patch.object(artsettings,'_LEGACY',self.legacy);self.p.start()
 def tearDown(self):self.p.stop();self.temp.cleanup()

 def cfg(self,**data):
  c=_Cfg(data)
  def save(patch):c.saved.append(patch);c.data.update(patch)
  return patch.object(cfgmod.config,'get',c.get),patch.object(cfgmod.config,'save',save),c

 def test_uses_upstream_key_and_proxy(self):
  g,s,_=self.cfg(tmdb_api_key=KEY,source_proxy='http://10.0.0.2:7890')
  with g,s:self.assertEqual(artsettings.effective(),{'token':'','api_key':KEY,'proxy':'http://10.0.0.2:7890'})

 def test_update_proxy_is_fallback_and_socks_is_ignored(self):
  g,s,_=self.cfg(tmdb_api_key=KEY,source_proxy='socks5://x:1',update_proxy='http://u:1')
  with g,s:self.assertEqual(artsettings.effective()['proxy'],'http://u:1')

 def test_disabled_or_invalid_key_turns_artwork_off(self):
  for data in ({'tmdb_api_key':KEY,'tmdb_enabled':False},{'tmdb_api_key':'bad'},{}):
   g,s,_=self.cfg(**data)
   with g,s:self.assertEqual(artsettings.effective()['api_key'],'')
   with g,s,patch.object(episodeart,'_CLIENT',None):
    episodeart.start();self.assertFalse(episodeart.enabled())

 def test_enabled_key_starts_artwork_client(self):
  g,s,_=self.cfg(tmdb_api_key=KEY)
  with g,s,patch.object(episodeart,'_CLIENT',None):
   episodeart.start();self.assertTrue(episodeart.enabled())

 def test_legacy_key_migrates_once_and_plaintext_is_removed(self):
  self.legacy.write_text(json.dumps({'token':'old-bearer','api_key':'b'*32,'proxy':'http://x:1'}))
  g,s,c=self.cfg()
  with g,s:
   self.assertEqual(artsettings.migrate_legacy(),'migrated')
   self.assertEqual(artsettings.migrate_legacy(),'')
  self.assertEqual(c.saved,[{'tmdb_api_key':'b'*32}])
  self.assertFalse(self.legacy.exists())
  retired=self.legacy.with_name(self.legacy.name+'.migrated').read_text()
  self.assertNotIn('b'*32,retired);self.assertNotIn('old-bearer',retired)

 def test_existing_upstream_key_is_kept_and_legacy_file_retired(self):
  self.legacy.write_text(json.dumps({'api_key':'b'*32}))
  g,s,c=self.cfg(tmdb_api_key=KEY)
  with g,s:self.assertEqual(artsettings.migrate_legacy(),'retired')
  self.assertEqual(c.saved,[]);self.assertFalse(self.legacy.exists())

 def test_failed_config_write_keeps_legacy_for_retry(self):
  self.legacy.write_text(json.dumps({'api_key':'b'*32}))
  g,_,c=self.cfg()
  def boom(patch):raise OSError('disk')
  with g,patch.object(cfgmod.config,'save',boom):self.assertEqual(artsettings.migrate_legacy(),'failed')
  self.assertTrue(self.legacy.exists())

 def test_legacy_token_only_is_retired_without_migrating(self):
  self.legacy.write_text(json.dumps({'token':'old-bearer'}))
  g,s,c=self.cfg()
  with g,s:self.assertEqual(artsettings.migrate_legacy(),'retired')
  self.assertEqual(c.saved,[])


class AdminPageTests(unittest.TestCase):
 def test_library_page_has_no_separate_tmdb_card(self):
  html=admin_ui.ADMIN_HTML
  for token in ('tmdbArtworkCard','artProxy','artToken','artKey','/v/api/ext/tmdb-artwork'):
   self.assertNotIn(token,html)
  self.assertIn('id="tmdbCard"',html)
  self.assertIn('["artwork","TMDB 剧照与元数据"',html)


class HttpClientTests(unittest.IsolatedAsyncioTestCase):
 async def test_api_key_only_works_and_never_goes_to_image_host(self):
  calls=[]
  def handler(req):calls.append(req);return httpx.Response(200,json={'images':{}})
  raw=httpx.AsyncClient(transport=httpx.MockTransport(handler))
  with patch.object(episodeart.httpx,'AsyncClient',return_value=raw):client=episodeart._ArtworkHTTP(api_key='c'*32)
  try:
   await client.get('https://api.themoviedb.org/3/configuration')
   await client.get('https://image.tmdb.org/t/p/w780/image.jpg')
   self.assertEqual(calls[0].url.params['api_key'],'c'*32)
   self.assertNotIn('api_key',calls[1].url.params)
   self.assertNotIn('authorization',calls[1].headers)
  finally:await client.aclose()
