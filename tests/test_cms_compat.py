"""custom: 移植自上游 1.4.32 的 CMS 兼容测试（去掉本版未移植的独立库 / JSON 变体探测用例）。"""
"""海洋CMS / 飞飞CMS / 赞片CMS / 苹果CMS10 兼容性回归。

这些站（如 api.wujinapi.me）的共同坑：
1. RSS(XML) 接口 at/xml、at/xmlsea 与 JSON 接口输出结构不同；
2. XML 的播放地址后面挂着 `$线路标识`，直接当 URL 用会播不了；
3. 分页信息只在 <list pagecount="..."> 属性里；
4. WAF 只放行 POST 表单，GET 带 wd 一律 403（搜索、探活全废）。
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "proxy"))

import httpx

import catalog
import providers

XML_FEED = """<?xml version="1.0" encoding="utf-8"?>
<rss version="5.1"><list page="2" pagecount="6267" pagesize="20" recordcount="125332">
<video><last>2026-12-01 18:37:18</last><id>175787</id><tid>13</tid>
<name><![CDATA[多喜一家人]]></name><type>国产剧</type><pic>https://p/x.jpg</pic>
<lang>汉语普通话</lang><area>中国大陆</area><year>2026</year>
<note><![CDATA[更新至23集]]></note>
<dl><dd flag="wjm3u8"><![CDATA[第01集$https://v6.example.com/a/index.m3u8$wjm3u8#第02集$https://v7.example.com/b/index.m3u8$wjm3u8]]></dd></dl>
</video></list><class><ty id="13" pid="2">国产剧</ty><ty id="6" pid="1">动作片</ty></class></rss>"""


class CmsXmlTests(unittest.TestCase):
    def test_xml_feed_parsed_with_paging(self):
        j = providers.parse_cms_xml(XML_FEED)
        self.assertEqual(j["code"], 1)
        self.assertEqual(j["page"], 2)
        self.assertEqual(j["pagecount"], 6267)
        self.assertEqual(j["total"], 125332)
        v = j["list"][0]
        self.assertEqual(v["vod_name"], "多喜一家人")
        self.assertEqual(v["vod_play_from"], "wjm3u8")
        self.assertIn("https://v6.example.com/a/index.m3u8", v["vod_play_url"])

    def test_play_url_tail_dropped(self):
        """海洋/赞片 XML 的 `$线路标识` 尾巴必须裁掉，否则判不出直链。"""
        j = providers.parse_cms_xml(XML_FEED)
        v = j["list"][0]
        src = {"id": "s1", "api": "https://api.example.com/api.php/provide/vod/at/xml/"}
        t = providers._map_vod(v, src)
        self.assertIsNotNone(t)
        eps = t.sources["wjm3u8"]
        self.assertEqual(len(eps), 2)
        self.assertTrue(all(e.url.endswith(".m3u8") for e in eps))
        self.assertTrue(all("$" not in e.url for e in eps))
        self.assertTrue(all(e.direct for e in eps))

    def test_class_list_parsed(self):
        cls = catalog._parse_xml_class_list(XML_FEED)
        self.assertEqual({c["type_name"] for c in cls}, {"国产剧", "动作片"})
        self.assertEqual(cls[0]["type_pid"], "2")

    def test_xml_variants_share_style_key(self):
        a = "https://api.wujinapi.me/api.php/provide/vod/from/wjm3u8/at/xmlsea/"
        b = "https://api.wujinapi.me/api.php/provide/vod/from/wjm3u8/at/xml/"
        c = "https://api.wujinapi.me/api.php/provide/vod/at/xmlsea/"
        d = "https://api.wujinapi.me/api.php/provide/vod/from/wjm3u8/"
        # /at/xml 与 /at/xmlsea 只是输出格式变体，必须共用同一份风格缓存
        self.assertEqual(providers.cms_style_key(a), providers.cms_style_key(b))
        self.assertEqual(providers.cms_style_key(a), providers.cms_style_key(d))
        self.assertEqual(providers.cms_style_key(c),
                         "https://api.wujinapi.me/api.php/provide/vod")
        self.assertTrue(providers._is_xml_api(a))
        self.assertTrue(providers._is_xml_api("https://x/api.php/provide/vod/at/xml/?ac=list"))
        # 裸 JSON 接口不按 XML 解析
        self.assertFalse(providers._is_xml_api(d))

class CmsPostFallbackTests(unittest.TestCase):
    def setUp(self):
        providers._CMS_POST_STYLE.clear()

    def test_get_403_falls_back_to_post(self):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.method)
            if request.method == "GET":
                return httpx.Response(403, text="blocked")
            body = request.content.decode()
            assert "wd=" in body
            return httpx.Response(200, json={"code": 1, "pagecount": 1,
                                             "list": [{"vod_id": 1, "vod_name": "庆余年"}]})

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                j1 = await providers.cms_list(c, "https://api.wujinapi.me/api.php/provide/vod/", {"wd": "庆余年"})
                j2 = await providers.cms_list(c, "https://api.wujinapi.me/api.php/provide/vod/", {"wd": "狂飙"})
                return j1, j2

        j1, j2 = asyncio.run(run())
        self.assertTrue(providers._cms_has_list(j1))
        self.assertTrue(providers._cms_has_list(j2))
        # 首次 GET→POST 各一次；第二次直接 POST（记住站点偏好）
        self.assertEqual(seen, ["GET", "POST", "POST"])

    def test_get_ok_keeps_get(self):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.method)
            return httpx.Response(200, json={"code": 1, "list": [{"vod_id": 1, "vod_name": "x"}]})

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                return await providers.cms_list(c, "https://ok.example.com/api.php/provide/vod/", {"pg": 1})

        self.assertTrue(providers._cms_has_list(asyncio.run(run())))
        self.assertEqual(seen, ["GET"])

    def test_xml_over_post(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                return httpx.Response(403, text="blocked")
            return httpx.Response(200, text=XML_FEED)

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                return await providers.cms_list(
                    c, "https://api.wujinapi.me/api.php/provide/vod/at/xml/", {"wd": "多喜"})

        j = asyncio.run(run())
        self.assertTrue(providers._cms_has_list(j))
        self.assertEqual(j["list"][0]["vod_name"], "多喜一家人")


class CmsClassifyTests(unittest.TestCase):
    def test_derived_tv_names(self):
        # 上游 1.4.6 去掉了「XX剧」通用兜底（防红果等独立库真人剧泄漏进聚合四库），
        # 这里只保留关键词直接命中的剧集分类。
        for name in ("国产剧",):
            self.assertEqual(catalog.classify(name), "tv", name)

    def test_noise_excluded(self):
        for name in ("公告", "头条", "篮球", "足球", "演唱会", "儿童儿歌",
                     "擦边短剧", "漫剧", "资讯", "影视解说"):
            self.assertIsNone(catalog.classify(name), name)

    def test_movie_and_variety(self):
        self.assertEqual(catalog.classify("Netflix电影"), "movie")
        self.assertEqual(catalog.classify("邵氏电影"), "movie")
        self.assertEqual(catalog.classify("大陆综艺"), "variety")
        self.assertEqual(catalog.classify("有声动漫"), "anime")

if __name__ == "__main__":
    unittest.main()
