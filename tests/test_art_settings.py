import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'proxy'))
import app,artsettings,episodeart


class SettingsTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.temp=tempfile.TemporaryDirectory()
  self.path=Path(self.temp.name)/'tmdb-artwork.json'
  self.state=patch.object(artsettings,'_STATE',self.path);self.state.start()
  self.user=patch.object(app.fnusers,'resolve',return_value={'known':False});self.user.start()
  self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url='http://fixture.test',headers={'X-Fnmedia-Artwork-Csrf':app._ARTWORK_CSRF_TOKEN})
 async def asyncTearDown(self):
  await self.client.aclose();self.user.stop();self.state.stop();self.temp.cleanup()

 async def test_blank_install_does_not_read_legacy_token_or_environment(self):
  (self.path.parent/'tmdb-still-token').write_text('old-private-token')
  with patch.dict('os.environ',{'FNM_TMDB_STILL_TOKEN':'old-environment-token'}),patch.object(episodeart,'_CLIENT',None):
   episodeart.start();self.assertFalse(episodeart.enabled())
  self.assertEqual(artsettings.read(),{'proxy':'','token':'','api_key':''})
  self.assertFalse(self.path.exists())

 def test_mask_preserves_length_and_only_reveals_the_outer_fifths(self):
  for length in (0,1,4,5,17,32,100):
   raw=('0123456789abcdefghijklmnopqrstuvwxyz'*4)[:length];edge=length//5
   masked=artsettings.mask(raw)
   self.assertEqual(len(masked),length)
   self.assertEqual(masked[edge:length-edge] if edge else masked,'*'*(length-2*edge))
   if edge:self.assertEqual(masked[:edge],raw[:edge]);self.assertEqual(masked[-edge:],raw[-edge:])

 async def test_partial_mask_roundtrip_test_uses_saved_secret_and_rejects_stale_mask(self):
  artsettings.save({'token':'old-credential-for-masking'})
  masked=artsettings.public()['token'];test=AsyncMock(return_value={'ok':True,'message':'连接成功'})
  with patch.object(episodeart,'test_settings',test):
   await self.client.post('/v/api/ext/tmdb-artwork/test',json={'token':masked})
  self.assertEqual(test.await_args.args[0]['token'],'old-credential-for-masking')
  artsettings.save({'token':'new-credential-for-masking'})
  r=await self.client.post('/v/api/ext/tmdb-artwork',json={'token':masked})
  self.assertEqual(r.status_code,400)
  self.assertEqual(artsettings.read()['token'],'new-credential-for-masking')

 async def test_save_masks_both_credentials_and_mask_roundtrip_preserves_values(self):
  body={'proxy':'http://127.0.0.1:7893','token':'private-read-token','api_key':'a'*32}
  with patch.object(episodeart,'reload_settings',new=AsyncMock()) as reload:
   r=await self.client.post('/v/api/ext/tmdb-artwork',json=body)
   self.assertEqual(r.status_code,200);reload.assert_awaited_once()
   for value in (body['token'],body['api_key']):self.assertNotIn(value,r.text)
   masked=(await self.client.get('/v/api/ext/tmdb-artwork')).json()['data']
   self.assertEqual(masked['token'],artsettings.mask(body['token']))
   masked['proxy']=''
   await self.client.post('/v/api/ext/tmdb-artwork',json=masked)
   self.assertEqual(artsettings.read(),dict(body,proxy=''))
   await self.client.post('/v/api/ext/tmdb-artwork',json={'token':'','api_key':''})
   self.assertFalse(artsettings.public()['configured'])

 async def test_test_button_uses_unsaved_input_without_persisting_or_echoing_it(self):
  artsettings.save({'token':'saved-token','api_key':'b'*32})
  before=self.path.read_bytes()
  test=AsyncMock(return_value={'ok':True,'message':'接口连接成功'})
  with patch.object(episodeart,'test_settings',test):
   r=await self.client.post('/v/api/ext/tmdb-artwork/test',json={'token':'unsaved-token','api_key':artsettings.MASK,'proxy':'http://127.0.0.1:7893'})
  self.assertEqual(r.json()['code'],0)
  self.assertEqual(test.await_args.args[0]['token'],'unsaved-token')
  self.assertEqual(test.await_args.args[0]['api_key'],'b'*32)
  self.assertEqual(self.path.read_bytes(),before)
  self.assertNotIn('unsaved-token',r.text)

 async def test_invalid_settings_do_not_overwrite_saved_settings(self):
  artsettings.save({'token':'keep'})
  before=self.path.read_bytes()
  for body in ({'proxy':'file:///etc/passwd'},{'api_key':'wrong'},{'token':'bad\nheader'},{'proxy':'http://user:password@localhost:7893'}):
   r=await self.client.post('/v/api/ext/tmdb-artwork',json=body)
   self.assertEqual(r.status_code,400)
   self.assertEqual(self.path.read_bytes(),before)

 async def test_nonadmin_and_cross_origin_requests_cannot_change_settings(self):
  with patch.object(app.fnusers,'resolve',return_value={'known':True,'is_admin':False}):
   r=await self.client.get('/v/api/ext/tmdb-artwork');self.assertEqual(r.status_code,403)
   r=await self.client.post('/v/api/ext/tmdb-artwork',json={'token':'blocked'});self.assertEqual(r.status_code,403)
  r=await self.client.post('/v/api/ext/tmdb-artwork',json={'token':'blocked'},headers={'origin':'https://other.example'})
  self.assertEqual(r.status_code,403);self.assertFalse(self.path.exists())

 async def test_desktop_gateway_port_rewrite_allows_save_test_and_reopen_with_page_proof(self):
  # nginx forwards Host: fixture.test but the desktop browser uses :37376.
  headers={'origin':'http://fixture.test:37376'}
  with patch.object(episodeart,'reload_settings',new=AsyncMock()),patch.object(episodeart,'test_settings',new=AsyncMock(return_value={'ok':True,'message':'连接成功'})):
   r=await self.client.post('/v/api/ext/tmdb-artwork',headers=headers,json={'token':'saved-on-desktop'})
   self.assertEqual(r.status_code,200)
   r=await self.client.post('/v/api/ext/tmdb-artwork/test',headers=headers,json={'token':artsettings.MASK})
   self.assertEqual(r.json()['code'],0)
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url='http://fixture.test',headers=dict(headers,**{'X-Fnmedia-Artwork-Csrf':app._ARTWORK_CSRF_TOKEN})) as reopened:
   r=await reopened.get('/v/api/ext/tmdb-artwork')
  self.assertTrue(r.json()['data']['configured'])
  self.assertEqual(r.json()['data']['token'],artsettings.mask('saved-on-desktop'))
  self.assertEqual(artsettings.read()['token'],'saved-on-desktop')

 async def test_missing_or_stale_page_proof_cannot_write_even_from_same_host(self):
  for proof in ('','stale-proof'):
   r=await self.client.post('/v/api/ext/tmdb-artwork',json={'token':'blocked'},headers={'origin':'http://fixture.test:37376','X-Fnmedia-Artwork-Csrf':proof})
   self.assertEqual(r.status_code,403)
   self.assertIn('重新打开管理页',r.json()['msg'])
  self.assertFalse(self.path.exists())

 async def test_admin_page_supplies_fresh_process_proof_without_caching_html(self):
  r=await self.client.get('/v/online-admin')
  self.assertIn(app._ARTWORK_CSRF_TOKEN,r.text)
  self.assertNotIn('__FNMEDIA_ARTWORK_CSRF__',r.text)
  self.assertIn('no-store',r.headers['cache-control'])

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
