"""custom：上游 test_web_episode_type 的「集卡 |ep 标记」用例，在真实 store 数据上重跑。

上游用例只 patch ``store.get_title_by_guid``；custom 的 ``inject.episode_list``
（随 1.4.91 私有构建合入）按 store 的集索引出卡，需要标题真正在 store 里。
这里把同一份测试数据放进 store 再跑同样的断言，证明 1.4.17 的修复在本分支生效。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_web_episode_type as up  # noqa: E402

appmod = up.appmod


class _StoreBacked:
    EP_COUNT = 8

    async def asyncSetUp(self):
        st = appmod.store
        self._saved = st._titles
        st._titles = {"og": up.tv_brief(self.EP_COUNT)}
        st._index_dirty = True

    async def asyncTearDown(self):
        st = appmod.store
        st._titles = self._saved
        st._index_dirty = True


class EpisodeDetailStoreTests(_StoreBacked, up.EpisodeDetailTests):
    EP_COUNT = 8
    test_movie_card_guid_still_movie = None
    test_wall_card_guid_still_tv = None


class EpisodeListStoreTests(_StoreBacked, up.EpisodeListGuidTests):
    EP_COUNT = 6



if __name__ == "__main__":
    unittest.main()
