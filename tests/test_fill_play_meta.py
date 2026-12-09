"""custom: 列表接口无海报时，补详情一并补齐 vod_pic 等空字段。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import providers  # noqa: E402


class FillMetaTests(unittest.IsolatedAsyncioTestCase):
    async def test_pic_filled_from_detail(self):
        vods = [{"vod_id": "1", "vod_name": "片", "vod_pic": "", "vod_play_url": ""}]
        detail = {"list": [{"vod_id": "1", "vod_name": "片", "vod_pic": "https://img/x.jpg",
                            "vod_year": "2026", "vod_play_from": "m3u8",
                            "vod_play_url": "正片$https://v/1.m3u8"}]}
        r = SimpleNamespace(status_code=200)
        with patch.object(providers, "cms_request", new=AsyncMock(return_value=r)), \
                patch.object(providers.cmscompat, "decode_body", return_value="{}"), \
                patch.object(providers, "_cms_decode", return_value=detail):
            await providers.fill_play_details(None, "https://cms.test/api.php/provide/vod/", vods)
        self.assertEqual(vods[0]["vod_pic"], "https://img/x.jpg")
        self.assertEqual(vods[0]["vod_year"], "2026")
        self.assertEqual(vods[0]["vod_name"], "片")
