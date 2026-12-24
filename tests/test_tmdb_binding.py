"""custom: 统一 TMDb 绑定——单次搜索、跨模块共用、上游候选严格校验、负缓存、持久化。"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import artcache  # noqa: E402
import episodeart  # noqa: E402
import titlemeta  # noqa: E402
import tmdbbinding  # noqa: E402

MOVIE = {'id': 42, 'title': '每时每刻', 'release_date': '2026-01-01', 'backdrop_path': '/m.jpg',
         'credits': {'cast': [{'id': 2, 'name': '演员', 'character': '角色'}], 'crew': []}}
TV = {'id': 43, 'name': '长征', 'first_air_date': '2026-01-01', 'backdrop_path': '/t.jpg',
      'aggregate_credits': {'cast': [], 'crew': []}}


class BindingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.disk = patch.object(artcache, '_PATH', Path(self.temp.name) / 'cache.sqlite')
        self.disk.start()
        await artcache.call('init')
        await episodeart.stop()
        episodeart._TITLES.clear()
        self.calls = []
        self.upstream = patch.object(tmdbbinding, '_upstream_record', return_value=None)
        self.upstream_mock = self.upstream.start()
        episodeart._CLIENT = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    async def asyncTearDown(self):
        self.upstream.stop()
        await episodeart.stop()
        self.disk.stop()
        self.temp.cleanup()

    def handler(self, req):
        self.calls.append(req.url.path)
        path = req.url.path
        if path.endswith('/search/movie'):
            return httpx.Response(200, json={'results': [MOVIE]})
        if path.endswith('/search/tv'):
            return httpx.Response(200, json={'results': [TV]})
        if path.endswith('/movie/42'):
            return httpx.Response(200, json=MOVIE)
        if path.endswith('/movie/77'):
            return httpx.Response(200, json=dict(MOVIE, id=77, title='另一部'))
        if path.endswith('/tv/43'):
            return httpx.Response(200, json=TV)
        raise AssertionError(path)

    def searches(self):
        return sum(1 for p in self.calls if '/search/' in p)

    async def test_concurrent_detail_and_episode_share_one_tv_search(self):
        client = episodeart._CLIENT
        a, b, c = await asyncio.gather(
            titlemeta.resolve('tv', '长征', '2026'),
            episodeart._series_id(client, '长征', '2026'),
            episodeart._series_id(client, '长征', '2026'))
        self.assertEqual(a['id'], 43)
        self.assertEqual((b, c), (43, 43))
        self.assertEqual(self.searches(), 1)

    async def test_binding_persists_and_is_reused_after_memory_reset(self):
        await titlemeta.resolve('movie', '每时每刻', '2026')
        self.assertEqual(self.searches(), 1)
        binding = await tmdbbinding.get('movie', '每时每刻', '2026')
        self.assertEqual((binding['tmdb_id'], binding['match_mode']), (42, 'strict'))
        tmdbbinding.clear()
        titlemeta._MEMORY.clear()
        await artcache.call('put', ('title-detail-v1', ('movie', '每时每刻', '2026')), b'{}', artcache._generation)
        self.assertEqual((await tmdbbinding.get('movie', '每时每刻', '2026'))['tmdb_id'], 42)

    async def test_upstream_candidate_reused_only_after_strict_check(self):
        self.upstream_mock.return_value = {'tmdb_id': 42, 'tmdb_type': 'movie', 'title': '每时每刻',
                                           'original_title': '', 'release_date': '2026-03-01'}
        data = await titlemeta.resolve('movie', '每时每刻', '2026')
        self.assertEqual(data['id'], 42)
        self.assertEqual(self.searches(), 0)
        self.assertEqual((await tmdbbinding.get('movie', '每时每刻', '2026'))['match_mode'], 'upstream_verified')

    async def test_upstream_candidate_with_wrong_year_title_or_type_is_ignored(self):
        bad = [{'tmdb_id': 77, 'tmdb_type': 'movie', 'title': '每时每刻', 'release_date': '2025-01-01'},
               {'tmdb_id': 77, 'tmdb_type': 'movie', 'title': '另一部', 'release_date': '2026-01-01'},
               {'tmdb_id': 77, 'tmdb_type': 'tv', 'title': '每时每刻', 'release_date': '2026-01-01'}]
        for record in bad:
            self.upstream_mock.return_value = record
            self.assertIsNone(tmdbbinding.upstream_candidate('movie', '每时每刻', '2026'))

    async def test_detail_mismatch_invalidates_binding_and_shows_nothing(self):
        await tmdbbinding.put('movie', '每时每刻', '2026', 77, 'upstream_verified')
        self.assertEqual(await titlemeta.resolve('movie', '每时每刻', '2026'), {})
        self.assertIsNone(await tmdbbinding.get('movie', '每时每刻', '2026'))
        self.assertTrue(tmdbbinding.negative('movie', '每时每刻', '2026'))

    async def test_invalidated_binding_does_not_revive_from_sqlite_after_memory_reset(self):
        await tmdbbinding.put('movie', '每时每刻', '2026', 77, 'upstream_verified')
        self.assertEqual(await titlemeta.resolve('movie', '每时每刻', '2026'), {})
        tmdbbinding.clear()  # 清空内存（含负缓存）
        self.assertIsNone(await tmdbbinding.get('movie', '每时每刻', '2026'))

    async def test_invalidated_binding_does_not_revive_after_restart(self):
        await tmdbbinding.put('movie', '每时每刻', '2026', 77, 'upstream_verified')
        await tmdbbinding.invalidate('movie', '每时每刻', '2026', 'detail_mismatch')
        # 模拟服务重启：停止所有模块、清空全部内存状态，只保留 SQLite 文件
        await episodeart.stop()
        tmdbbinding.clear()
        self.assertIsNone(await tmdbbinding.get('movie', '每时每刻', '2026'))
        # 重启后重新严格搜索得到正确 ID（42），而不是复活错误的 77
        episodeart._CLIENT = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        self.assertEqual((await titlemeta.resolve('movie', '每时每刻', '2026'))['id'], 42)
        self.assertEqual((await tmdbbinding.get('movie', '每时每刻', '2026'))['tmdb_id'], 42)

    async def test_identity_ignores_spacing_and_punctuation(self):
        await tmdbbinding.put('movie', '每时 每刻：', '2026', 42, 'strict')
        tmdbbinding.clear()
        self.assertEqual((await tmdbbinding.get('movie', '每时每刻', '2026'))['tmdb_id'], 42)
        self.assertEqual(tmdbbinding.identity('movie', '每时 每刻：', '2026'),
                         tmdbbinding.identity('movie', '每时每刻', '2026'))

    async def test_clear_drops_idle_locks(self):
        tmdbbinding.lock(tmdbbinding.identity('movie', '甲', '2026'))
        tmdbbinding.clear()
        self.assertEqual(tmdbbinding._LOCKS, {})

    async def test_negative_cache_prevents_repeat_search(self):
        def empty(req):
            self.calls.append(req.url.path)
            return httpx.Response(200, json={'results': []})
        episodeart._CLIENT = httpx.AsyncClient(transport=httpx.MockTransport(empty))
        self.assertIsNone(await titlemeta._movie_id(episodeart._CLIENT, '不存在', '2026'))
        self.assertIsNone(await titlemeta._movie_id(episodeart._CLIENT, '不存在', '2026'))
        self.assertEqual(self.searches(), 1)

    async def test_shadow_log_records_agreement_once(self):
        self.upstream_mock.return_value = {'tmdb_id': 99}
        with self.assertLogs('fnmedia', level='INFO') as logs:
            tmdbbinding.shadow('movie', '每时每刻', '2026', 42, 'strict')
            tmdbbinding.shadow('movie', '每时每刻', '2026', 42, 'strict')
        lines = [l for l in logs.output if 'metadata shadow' in l]
        self.assertEqual(len(lines), 1)
        self.assertIn('agree=no', lines[0])


if __name__ == '__main__':
    unittest.main()
