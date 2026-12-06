"""custom: 从「继续观看」删除剧集卡片时删掉整部剧的所有集记录。"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import app  # noqa: E402

EPS = {"ep1": "showA", "ep2": "showA", "ep3": "showA", "epB": "showB"}


class FakeHistory:
    def __init__(self, ids):
        self.rows = {g: {"item_guid": g} for g in ids}

    def all(self):
        return [dict(r) for r in self.rows.values()]

    def get(self, g):
        return self.rows.get(g)

    def has_show(self, g):
        return False

    def delete(self, ids, shows=None):
        for g in ids:
            self.rows.pop(g, None)


def delete_req(payload):
    body = json.dumps(payload).encode()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request({"type": "http", "method": "DELETE", "path": "/v/api/v1/play/record",
                    "query_string": b"", "headers": [], "app": app.app, "state": {}}, receive)


class HistoryDeleteShowTests(unittest.IsolatedAsyncioTestCase):
    def patches(self, hist, snapshot=None):
        return [patch.object(app, "history", hist),
                patch.object(app.store, "get_episode",
                             side_effect=lambda g: {"online_guid": EPS[g]} if g in EPS else None),
                patch.object(app.store, "get_title_by_guid",
                             side_effect=lambda g: {"guid": g} if g in ("showA", "showB") else None),
                patch.object(app, "_normalize_history_guid", side_effect=lambda g: g),
                patch.object(app, "_history_from_snapshot",
                             side_effect=snapshot or (lambda rec: (None, None))),
                patch.object(app.store, "resolve_media_guid",
                             side_effect=lambda g: {"online_guid": "movieM"} if g == "mgM" else None)]

    async def run_delete(self, hist, payload, snapshot=None):
        ps = self.patches(hist, snapshot)
        for p in ps:
            p.start()
        try:
            return await app.play_record_delete(delete_req(payload))
        finally:
            for p in reversed(ps):
                p.stop()

    async def test_deleting_one_episode_removes_whole_show(self):
        hist = FakeHistory(["ep1", "ep2", "ep3", "epB"])
        resp = await self.run_delete(hist, {"item_guid": "ep3"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(set(hist.rows), {"epB"})

    async def test_deleting_show_guid_removes_episodes_and_title_record(self):
        hist = FakeHistory(["showA", "ep1", "ep2", "epB"])
        await self.run_delete(hist, {"item_guid": "showA"})
        self.assertEqual(set(hist.rows), {"epB"})

    async def test_snapshot_only_records_are_deleted_too(self):
        """片源缓存已淘汰、只靠观看记录快照显示的剧，也要能删掉。"""
        hist = FakeHistory(["old1", "old2", "epB"])
        snap = lambda rec: (({"guid": "showOld"}, {"online_guid": "showOld"})
                            if rec["item_guid"].startswith("old") else (None, None))
        await self.run_delete(hist, {"item_guid": "old2"}, snapshot=snap)
        self.assertEqual(set(hist.rows), {"epB"})

    async def test_evicted_movie_card_deleted_by_show_guid(self):
        """片源缓存已淘汰的电影：卡片 guid 只出现在记录快照里，也要本地删除而不是转官方。"""
        hist = FakeHistory(["recM", "epB"])
        snap = lambda rec: (({"guid": "movieM"}, None) if rec["item_guid"] == "recM" else (None, None))
        with patch.object(app, "forward_upstream") as fwd:
            resp = await self.run_delete(hist, {"item_guid": "movieM"}, snapshot=snap)
        fwd.assert_not_called()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(set(hist.rows), {"epB"})

    async def test_other_field_names_are_understood(self):
        hist = FakeHistory(["ep1", "ep2", "epB"])
        await self.run_delete(hist, {"guids": ["ep1"]})
        self.assertEqual(set(hist.rows), {"epB"})

    async def test_media_guid_maps_to_movie(self):
        hist = FakeHistory(["movieM", "epB"])
        with patch.object(app.store, "get_title_by_guid",
                          side_effect=lambda g: {"guid": g} if g in ("movieM",) else None):
            await self.run_delete(hist, {"media_guid": "mgM"})
        self.assertEqual(set(hist.rows), {"epB"})

    async def test_unknown_guid_still_forwarded_to_native(self):
        hist = FakeHistory(["epB"])

        async def fwd(request):
            return "native"

        with patch.object(app, "forward_upstream", side_effect=fwd):
            resp = await self.run_delete(hist, {"item_guid": "nativeLocal"})
        self.assertEqual(resp, "native")
        self.assertEqual(set(hist.rows), {"epB"})


if __name__ == "__main__":
    unittest.main()
