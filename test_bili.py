"""后端单元测试 + 本地假 B 站集成测试。

运行：python -m unittest -v test_bili
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import parse

import bili
from bili import (
    BiliClient,
    build_cover_form,
    build_edit_payload,
    build_submit_payload,
    cover_query,
    locale_json,
    normalize_lang,
    parse_cookies,
    pre_lang,
    run_upload_job,
    submit_query,
)


class FakeBili:
    """记录请求的假 B 站。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.preupload_queries = []
        self.put_requests = []
        self.complete_bodies = []
        self.cover_requests = []
        self.submit_requests = []
        self.pre_queries = []
        self.human_type_queries = []
        self.probe_requests = []
        self.nav_calls = 0
        self.server = None

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send_json(self, obj, status=200):
                body = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def do_GET(self):
                parsed = parse.urlparse(self.path)
                query = parse.parse_qs(parsed.query)
                path = parsed.path
                if path == "/x/web-interface/nav":
                    with fake.lock:
                        fake.nav_calls += 1
                    return self._send_json({"code": 0, "data": {
                        "isLogin": True, "uname": "测试UP", "mid": 42, "face": ""}})
                if path == "/x/vupre/web/archive/pre":
                    with fake.lock:
                        fake.pre_queries.append(query)
                    return self._send_json({"code": 0, "data": {"typelist": [
                        {"id": 1, "name": "动画", "children": [
                            {"id": 24, "name": "MAD·AMV", "descr": "动音混合"},
                            {"id": 25, "name": "MMD·3D"},
                        ]},
                        {"typeid": 188, "name": "科技", "children": [
                            {"tid": 95, "name": "数码"},
                        ]},
                    ]}})
                if path == "/x/vupre/web/archive/human/type2/list":
                    with fake.lock:
                        fake.human_type_queries.append(query)
                    return self._send_json({"code": 0, "data": {"type_list": [
                        {"id": 1001, "name": "影视"}, {"id": 1002, "name": "娱乐"},
                    ]}})
                if path == "/preupload":
                    if query.get("r") == ["probe"]:
                        with fake.lock:
                            fake.probe_requests.append(query)
                        port = fake.server.server_address[1]
                        return self._send_json({"OK": 1, "lines": [
                            {"os": "upos", "query": "zone=cs&upcdn=slowline&probe_version=20221109",
                             "probe_url": "//127.0.0.1:%d/OK" % port},
                            {"os": "upos", "query": "zone=cs&upcdn=fastline&probe_version=20221109",
                             "probe_url": "//127.0.0.1:%d/OK" % port},
                        ], "probe": {"get": 1}})
                    with fake.lock:
                        fake.preupload_queries.append(query)
                    port = fake.server.server_address[1]
                    return self._send_json({
                        "OK": 1, "chunk_size": 4, "auth": "auth-token", "biz_id": 7,
                        "endpoint": "//127.0.0.1:%d" % port,
                        "upos_uri": "upos://bucket/video123.mp4",
                    })
                if path == "/OK":
                    body = b"OK"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                return self._send_json({"code": -404, "message": "not found"}, 404)

            def do_PUT(self):
                parsed = parse.urlparse(self.path)
                body = self._body()
                with fake.lock:
                    fake.put_requests.append({
                        "path": parsed.path,
                        "query": parse.parse_qs(parsed.query),
                        "auth": self.headers.get("X-Upos-Auth"),
                        "length": len(body),
                    })
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                parsed = parse.urlparse(self.path)
                query = parse.parse_qs(parsed.query, keep_blank_values=True)
                path = parsed.path
                body = self._body()
                if path == "/bucket/video123.mp4":
                    if "uploads" in query:
                        if self.headers.get("X-Upos-Auth") != "auth-token":
                            return self._send_json({"OK": 0, "message": "bad auth"}, 403)
                        return self._send_json({"upload_id": "up-1"})
                    if "uploadId" in query:
                        with fake.lock:
                            fake.complete_bodies.append({
                                "query": query, "json": json.loads(body or b"{}"),
                                "auth": self.headers.get("X-Upos-Auth"),
                            })
                        return self._send_json({"OK": 1})
                if path == "/x/vu/web/cover/up":
                    form = parse.parse_qs(body.decode())
                    with fake.lock:
                        fake.cover_requests.append({"query": query, "form": form})
                    return self._send_json({"code": 0, "data": {
                        "url": "https://archive.biliimg.com/bfs/archive/cover.jpg"}})
                if path == "/x/vu/web/add/v3":
                    with fake.lock:
                        fake.submit_requests.append({
                            "query": query, "json": json.loads(body or b"{}"),
                            "cookie": self.headers.get("Cookie"),
                        })
                    return self._send_json({"code": 0, "data": {"aid": 1001, "bvid": "BV1test"}})
                return self._send_json({"code": -404}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()


class PureFunctionTests(unittest.TestCase):
    def test_normalize_lang(self):
        self.assertEqual(normalize_lang("en"), "en")
        self.assertEqual(normalize_lang(" EN-us "), "en")
        self.assertEqual(normalize_lang("ja_JP"), "ja")
        self.assertEqual(normalize_lang("zh-Hant"), "zh-Hant")
        self.assertEqual(normalize_lang("zh-Hans"), "zh-Hans")
        for value in (None, "", "zh", "zh-CN", "ch", "cn", "klingon"):
            self.assertIsNone(normalize_lang(value), value)

    def test_pre_lang(self):
        self.assertEqual(pre_lang("zh-Hans"), "ch")
        self.assertEqual(pre_lang("zh-Hant"), "ch")
        self.assertEqual(pre_lang("ja"), "jp")
        self.assertEqual(pre_lang("en"), "en")
        self.assertEqual(pre_lang("es-MX"), "en")

    def test_submit_query_domestic_unchanged(self):
        query = submit_query(None, 42, "jct")
        self.assertEqual([k for k, _ in query], ["t", "csrf"])
        self.assertEqual(dict(query), {"t": "42", "csrf": "jct"})

    def test_submit_query_overseas(self):
        query = submit_query("en", 42, "jct")
        self.assertEqual([k for k, _ in query], [
            "web_location", "x-bili-locale-json", "x-bili-device-req-json", "t", "csrf"])
        values = dict(query)
        self.assertEqual(values["web_location"], "333.1024")
        locale = json.loads(values["x-bili-locale-json"])
        self.assertEqual(locale, {"c_locale": {"language": "en"}, "always_translate": True})
        device = json.loads(values["x-bili-device-req-json"])
        self.assertEqual(device["mobi_app"], "web_i")
        self.assertEqual(device["spmid"], "333.1024")
        self.assertIn("zh-hans", locale_json("zh-Hans").lower())

    def test_cover_query(self):
        self.assertEqual(cover_query(None, 1, "jct"), [])
        self.assertEqual([k for k, _ in cover_query("en", 1, "jct")],
                         ["x-bili-locale-json", "x-bili-device-req-json", "t", "csrf"])

    def test_parse_cookies_formats(self):
        header = "SESSDATA=abc%2C1; bili_jct=jct; DedeUserID=42"
        self.assertEqual(parse_cookies(header)["bili_jct"], "jct")
        biliup_json = json.dumps({"cookie_info": {"cookies": [
            {"name": "SESSDATA", "value": "s"}, {"name": "bili_jct", "value": "j"}]}})
        self.assertEqual(parse_cookies(biliup_json), {"SESSDATA": "s", "bili_jct": "j"})
        self.assertEqual(parse_cookies('{"SESSDATA":"s","bili_jct":"j"}'),
                         {"SESSDATA": "s", "bili_jct": "j"})

    def test_build_submit_payload(self):
        videos = [{"filename": "v1", "title": "p1", "desc": ""}]
        payload = build_submit_payload({
            "title": " 标题 ", "desc": "简介", "tag": "a,b", "tid": 0,
            "copyright": 1, "source": "忽略", "cover": "https://c",
            "dolby": 1, "up_close_reply": True, "mission_id": 555,
            "extra_fields": {"watermark": {"state": 1}},
        }, videos)
        self.assertEqual(payload["title"], "标题")
        self.assertEqual(payload["tid"], 0)
        self.assertEqual(payload["source"], "")
        self.assertEqual(payload["mission_id"], 555)
        self.assertEqual(payload["dolby"], 1)
        self.assertIs(payload["up_close_reply"], True)
        self.assertEqual(payload["watermark"], {"state": 1})
        self.assertNotIn("csrf", payload)
        for absent in ("tid_v2", "dtime", "is_only_self", "lang"):
            self.assertNotIn(absent, payload)
        self.assertEqual(payload["videos"], videos)
        reprint = build_submit_payload({"title": "t", "tid": 1, "copyright": 2,
                                        "source": "某处", "is_only_self": 1}, videos)
        self.assertEqual(reprint["source"], "某处")
        self.assertEqual(reprint["is_only_self"], 1)


class FakeBiliIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeBili()
        self.base = self.fake.start()
        self._old = os.environ.get("BILI_MOCK_BASE")
        os.environ["BILI_MOCK_BASE"] = self.base
        self.client = BiliClient({"SESSDATA": "sess", "bili_jct": "jct"})
        self.tmp = tempfile.TemporaryDirectory()
        self.video = os.path.join(self.tmp.name, "my clip.mp4")
        with open(self.video, "wb") as fh:
            fh.write(b"0123456789")  # 10 字节，按 4 字节分 3 片

    def tearDown(self):
        self.fake.stop()
        self.tmp.cleanup()
        if self._old is None:
            os.environ.pop("BILI_MOCK_BASE", None)
        else:
            os.environ["BILI_MOCK_BASE"] = self._old

    def test_nav_and_archive_pre(self):
        self.assertTrue(self.client.nav()["logged_in"])
        raw = self.client.archive_pre("en")
        self.assertEqual(raw["code"], 0)
        query = self.fake.pre_queries[-1]
        self.assertEqual(query["lang"], ["en"])
        self.assertIn("x-bili-locale-json", query)
        self.assertEqual(json.loads(query["x-bili-locale-json"][0])["c_locale"]["language"], "en")
        self.assertEqual(json.loads(query["x-bili-device-req-json"][0])["mobi_app"], "web_i")
        self.assertIn("t", query)

    def _run(self, meta, cover=b"\xff\xd8\xff\xe0fakejpg"):
        events = []
        out = run_upload_job(
            self.client, meta, [{"path": self.video, "title": "第一P"}],
            limit=2, cover_bytes=cover, progress=events.append,
        )
        return out, events

    def test_domestic_upload_flow(self):
        meta = {"title": "国内投稿", "desc": "d", "tag": "a,b", "tid": 171,
                "copyright": 1}
        out, events = self._run(meta)
        self.assertEqual(out["result"]["bvid"], "BV1test")
        self.assertEqual(events[-1]["percent"], 100)
        self.assertEqual(events[-1]["stage"], "投稿完成")

        # 选线：两条线路都会测速，preupload 使用选中线路的 query
        self.assertEqual(len(self.fake.probe_requests), 1)
        self.assertEqual(self.fake.preupload_queries[-1]["profile"], ["ugcupos/bup"])
        self.assertEqual(self.fake.preupload_queries[-1]["name"], ["my clip.mp4"])
        self.assertEqual(self.fake.preupload_queries[-1]["size"], ["10"])

        # 分片 PUT：3 片，范围正确
        puts = sorted(self.fake.put_requests, key=lambda r: int(r["query"]["partNumber"][0]))
        self.assertEqual([p["length"] for p in puts], [4, 4, 2])
        self.assertEqual([p["query"]["partNumber"][0] for p in puts], ["1", "2", "3"])
        self.assertEqual([p["query"]["start"][0] for p in puts], ["0", "4", "8"])
        self.assertEqual([p["query"]["end"][0] for p in puts], ["4", "8", "10"])
        self.assertEqual([p["query"]["chunks"][0] for p in puts], ["3", "3", "3"])
        self.assertEqual(puts[0]["auth"], "auth-token")

        complete = self.fake.complete_bodies[-1]
        self.assertEqual(complete["query"]["uploadId"], ["up-1"])
        self.assertEqual(complete["query"]["profile"], ["ugcupos/bup"])
        self.assertEqual([p["partNumber"] for p in complete["json"]["parts"]], [1, 2, 3])

        # 封面
        cover = self.fake.cover_requests[-1]
        self.assertNotIn("x-bili-locale-json", cover["query"])
        self.assertEqual(cover["form"]["csrf"], ["jct"])
        self.assertTrue(cover["form"]["cover"][0].startswith("data:image/jpeg;base64,"))

        # 提交：国内 query 只有 t + csrf，体内无 csrf / lang
        submit = self.fake.submit_requests[-1]
        self.assertEqual(sorted(submit["query"].keys()), ["csrf", "t"])
        body = submit["json"]
        self.assertNotIn("csrf", body)
        self.assertNotIn("lang", body)
        self.assertEqual(body["tid"], 171)
        self.assertEqual(body["cover"], "https://archive.biliimg.com/bfs/archive/cover.jpg")
        self.assertEqual(body["videos"], [{"filename": "video123", "title": "第一P", "desc": ""}])
        self.assertEqual(submit["cookie"], "SESSDATA=sess; bili_jct=jct")

    def test_human_type_list_and_payload_for_type_mode2(self):
        types = self.client.human_type_list("en")
        self.assertEqual(types, [{"id": 1001, "name": "影视"}, {"id": 1002, "name": "娱乐"}])
        query = self.fake.human_type_queries[-1]
        self.assertEqual(query["lang"], ["en"])
        self.assertIn("x-bili-locale-json", query)

        videos = [{"filename": "v1", "title": "p1", "desc": ""}]
        old = build_submit_payload({"title": "t", "tid": 171}, videos)
        self.assertEqual(old["human_type2"], 0)
        self.assertEqual(old["desc_format_id"], 0)

        chosen = build_submit_payload(
            {"title": "t", "tid": 0, "type_mode": 2, "human_type2": 1001}, videos)
        self.assertEqual(chosen["tid"], 21)
        self.assertEqual(chosen["human_type2"], 1001)
        self.assertNotIn("desc_format_id", chosen)

        unset = build_submit_payload({"title": "t", "tid": 0, "type_mode": 2}, videos)
        self.assertEqual(unset["tid"], 21)
        self.assertEqual(unset["human_type2"], -1)
        kept = build_submit_payload(
            {"title": "t", "tid": 95, "type_mode": 2, "human_type2": 1001}, videos)
        self.assertEqual(kept["tid"], 95)

    def test_overseas_en_upload_flow(self):
        meta = {"title": "Hello", "desc": "d", "tag": "life,daily", "tid": 0,
                "copyright": 1, "lang": "en"}
        out, _ = self._run(meta)
        self.assertEqual(out["result"]["aid"], 1001)

        cover = self.fake.cover_requests[-1]
        self.assertEqual(json.loads(cover["query"]["x-bili-locale-json"][0])["c_locale"]["language"], "en")
        self.assertIn("csrf", cover["query"])

        submit = self.fake.submit_requests[-1]
        q = submit["query"]
        self.assertEqual(q["web_location"], ["333.1024"])
        self.assertEqual(json.loads(q["x-bili-locale-json"][0])["c_locale"]["language"], "en")
        self.assertEqual(json.loads(q["x-bili-device-req-json"][0])["mobi_app"], "web_i")
        self.assertEqual(q["csrf"], ["jct"])
        self.assertTrue(q["t"][0].isdigit())
        body = submit["json"]
        self.assertEqual(body["csrf"], "jct")
        self.assertEqual(body["tid"], 0)
        self.assertEqual(body["tag"], "life,daily")
        self.assertNotIn("lang", body)

    def test_overseas_normalizes_lang_alias(self):
        meta = {"title": "Hi", "tag": "a", "tid": 0, "lang": "en-US"}
        self._run(meta, cover=None)
        submit = self.fake.submit_requests[-1]
        self.assertEqual(json.loads(submit["query"]["x-bili-locale-json"][0])["c_locale"]["language"], "en")
        self.assertEqual(self.fake.cover_requests, [])

    def test_server_error_from_add_v3_raises(self):
        # 让提交接口返回业务错误
        original = self.client.submit_web
        self.client.submit_web = lambda meta, videos: (_ for _ in ()).throw(bili.BiliError("分区不存在", 21002))
        with self.assertRaises(bili.BiliError) as ctx:
            self._run({"title": "x", "tag": "a", "tid": 1}, cover=None)
        self.assertEqual(ctx.exception.code, 21002)
        self.client.submit_web = original

    def test_build_cover_form_sniffs_mime(self):
        png = parse.parse_qs(build_cover_form(b"\x89PNG\r\n\x1a\nxx", "c").decode())["cover"][0]
        self.assertTrue(png.startswith("data:image/png;base64,"))
        webp = parse.parse_qs(build_cover_form(b"RIFF0000WEBPxx", "c").decode())["cover"][0]
        self.assertTrue(webp.startswith("data:image/webp;base64,"))


class EditAndSeasonPayloadTests(unittest.TestCase):
    def _view(self):
        return {"code": 0, "data": {
            "archive": {
                "aid": 123, "bvid": "BV1test", "title": "旧标题",
                "cover": "//i0.hdslb.com/c.jpg", "cover43": "//i0.hdslb.com/c43.jpg",
                "ai_cover": 0, "is_ab_cover": 0, "ab_cover_info": None,
                "copyright": 2, "source": "https://src", "tid": 21,
                "human_type2": {"id": -1, "name": ""}, "tag": "a,b", "desc": "旧简介",
                "dynamic": "", "recreate": {"switch": -1}, "interactive": 0,
                "is_only_self": 1, "no_reprint": 0, "is_360": -1, "is_dolby": 0,
                "lossless_music": 0, "mission_id": 0, "creation_statement": {"id": -2},
                "charging_pay": 0,
            },
            "videos": [
                {"filename": "f1", "title": "P1", "desc": "", "cid": 11},
                {"filename": "f2", "title": "P2", "desc": "", "cid": 22},
            ],
            "no_disturbance": 0, "space_hidden": 2, "watermark": {"state": 0},
        }}

    def test_build_edit_payload_roundtrip(self):
        view = self._view()
        p = build_edit_payload(view, {
            "title": "新标题", "tag": "x,y", "no_disturbance": 1,
            "dynamic_video": 1, "is_only_self": 0,
        })
        self.assertEqual(p["aid"], 123)
        self.assertEqual(p["title"], "新标题")
        self.assertEqual(p["tag"], "x,y")
        self.assertEqual(p["videos"], [
            {"filename": "f1", "title": "P1", "desc": "", "cid": 11},
            {"filename": "f2", "title": "P2", "desc": "", "cid": 22}])
        self.assertEqual((p["no_disturbance"], p["dynamic_video"], p["is_only_self"]), (1, 1, 0))
        self.assertEqual((p["web_os"], p["new_web_edit"], p["human_type2"]), (1, 1, -1))
        self.assertNotIn("desc_format_id", p)
        self.assertNotIn("csrf", p)
        self.assertEqual(p["cover"], "//i0.hdslb.com/c.jpg")

        swapped = build_edit_payload(view, {"cover": "https://new/cover.jpg"})
        self.assertEqual((swapped["cover"], swapped["cover43"]),
                         ("https://new/cover.jpg", "https://new/cover.jpg"))
        self.assertEqual(build_edit_payload(view, {"copyright": 1})["source"], "")
        kept = build_edit_payload(view, {})
        self.assertEqual((kept["title"], kept["copyright"], kept["source"], kept["is_only_self"]),
                         ("旧标题", 2, "https://src", 1))

    def test_build_submit_payload_collection_and_dynamic_video(self):
        videos = [{"filename": "v1", "title": "p", "desc": ""}]
        plain = build_submit_payload({"title": "t", "tid": 21}, videos)
        self.assertNotIn("no_disturbance", plain)
        self.assertNotIn("dynamic_video", plain)
        with_season = build_submit_payload({
            "title": "t", "tid": 21, "type_mode": 2, "human_type2": 1001,
            "season_id": 9490026, "section_id": 10630330, "no_disturbance": 1,
            "dynamic_video": 1,
        }, videos)
        self.assertEqual((with_season["no_disturbance"], with_season["dynamic_video"]), (1, 1))
        push = build_submit_payload({"title": "t", "tid": 21, "section_id": 5,
                                     "no_disturbance": 0}, videos)
        self.assertEqual(push["no_disturbance"], 0)

    def test_mock_manage_flow(self):
        bili.MockBiliClient._mock_state = None
        try:
            m = bili.MockBiliClient({})
            listed = m.list_archives(client_type=2)["data"]
            self.assertEqual(listed["page"]["count"], 1)
            bvid = listed["arc_audits"][0]["Archive"]["bvid"]
            m.edit_web(bvid, {"title": "改后", "dynamic_video": 1})
            arc = m.view_archive(bvid=bvid)["data"]["archive"]
            self.assertEqual((arc["title"], arc["dynamic_video"]), ("改后", 1))
            seasons = m.list_seasons()
            audit = m.season_state([117812764870506])["117812764870506"]
            self.assertEqual(audit["code"], 0)
            m.add_to_season(117812764870506, audit["cid"], seasons[1]["sections"][1]["id"], "t")
            self.assertIn("mock", m.add_to_season(1, 1, 2, "t"))
        finally:
            bili.MockBiliClient._mock_state = None


class EditQueryTests(unittest.TestCase):
    def test_edit_query_uses_web_cn_client(self):
        q = dict(bili.edit_query(None, 12345, "csrf"))
        self.assertEqual(json.loads(q["x-bili-device-req-json"])["mobi_app"], "web_cn")
        self.assertEqual(q["csrf"], "csrf")
        self.assertEqual(q["t"], "12345")

    def test_device_req_json_customizable(self):
        d = json.loads(bili.device_req_json("web_i", "333.1024"))
        self.assertEqual(d["mobi_app"], "web_i")
        self.assertEqual(d["spmid"], "333.1024")

    def test_edit_query_overseas_client(self):
        q = dict(bili.edit_query("en", 12345, "csrf", mobi_app="web_i"))
        self.assertEqual(json.loads(q["x-bili-device-req-json"])["mobi_app"], "web_i")
        locale = json.loads(q["x-bili-locale-json"])
        self.assertEqual(locale["c_locale"]["language"], "en")

    def test_edit_web_picks_client_by_archive_source(self):
        calls = []

        class StubClient(bili.BiliClient):
            def __init__(self):  # 不调 super，避免真实 Cookie 校验
                self.cookies = {"bili_jct": "csrf"}
                self.csrf = "csrf"

            def view_archive(self, bvid=None, aid=None, lang=None):
                return {"code": 0, "data": {
                    "archive": {"title": "T", "is_from_white_version": self._overseas},
                    "videos": [],
                }}

            def _json(self, method, url, **kw):
                q = dict(bili.parse.parse_qs(url.split("?", 1)[1]))
                calls.append((json.loads(q["x-bili-locale-json"][0])["c_locale"]["language"],
                              json.loads(q["x-bili-device-req-json"][0])["mobi_app"]))
                if self._fail_first and len(calls) == 1:
                    return {"code": 266008, "message": "not supported"}
                return {"code": 0, "data": {}}

        # 国内稿件：先 web_cn + zh-Hans
        c = StubClient()
        c._overseas = False
        c._fail_first = True  # 第一次故意失败，验证降级顺序
        c.edit_web("BV1x", {"title": "n"})
        self.assertEqual(calls[0], ("zh-Hans", "web_cn"))
        self.assertEqual(calls[1], ("en", "web_i"))

        # Global 稿件：先 web_i + en
        calls.clear()
        c2 = StubClient()
        c2._overseas = True
        c2._fail_first = False
        c2.edit_web("BV1x", {"title": "n"})
        self.assertEqual(calls, [("en", "web_i")])

        # 传入 source_global=True 提示：即使 view 里没有 is_from_white_version（实际接口不返回），
        # 也只发 1 个海外请求，不会先白发一个必 266008 的国内请求
        calls.clear()
        c3 = StubClient()
        c3._overseas = None  # view 返回的 archive 缺该字段
        c3._fail_first = False
        c3.edit_web("BV1x", {"title": "n"}, source_global=True)
        self.assertEqual(calls, [("en", "web_i")])

        # source_global=False：只发 1 个国内请求
        calls.clear()
        c4 = StubClient()
        c4._overseas = True  # 即使 view 误标，也以提示为准
        c4._fail_first = False
        c4.edit_web("BV1x", {"title": "n"}, source_global=False)
        self.assertEqual(calls, [("zh-Hans", "web_cn")])


class QrLoginTests(unittest.TestCase):
    def test_qrcode_poll_states(self):
        class FakeHeaders:
            def __init__(self, cookies=None):
                self._cookies = cookies or []

            def get_all(self, name):
                return self._cookies if name.lower() == "set-cookie" else []

        c = BiliClient({})
        cases = [
            (86101, "wait"), (86090, "scanned"), (86038, "expired"),
        ]
        for code, expected in cases:
            c.request_full = lambda *a, _c=code, **kw: (
                200, json.dumps({"code": 0, "data": {"code": _c, "message": "m"}}).encode(), FakeHeaders()
            )
            self.assertEqual(c.qrcode_poll("key")["status"], expected)

        # 成功：从 Set-Cookie 提取登录凭据
        c.request_full = lambda *a, **kw: (
            200, json.dumps({"code": 0, "data": {"code": 0, "url": "https://ok"}}).encode(),
            FakeHeaders(["SESSDATA=abc; Path=/; HttpOnly", "bili_jct=tok123; Path=/",
                         "DedeUserID=42; Path=/"]),
        )
        res = c.qrcode_poll("key")
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["cookies"]["SESSDATA"], "abc")
        self.assertEqual(res["cookies"]["bili_jct"], "tok123")
        self.assertEqual(c.csrf, "tok123")

    def test_qrcode_poll_missing_cookie_raises(self):
        class FakeHeaders:
            def get_all(self, name):
                return []

        c = BiliClient({})
        c.request_full = lambda *a, **kw: (
            200, json.dumps({"code": 0, "data": {"code": 0}}).encode(), FakeHeaders()
        )
        with self.assertRaises(bili.BiliError):
            c.qrcode_poll("key")

    def test_cover_up_alias_exists(self):
        c = BiliClient({})
        self.assertTrue(callable(getattr(c, "cover_up", None)))
        self.assertTrue(callable(getattr(c, "cover_up_for", None)))
        self.assertEqual(c.cover_up_for, c.cover_up)

    def test_json_403_html_is_friendly(self):
        c = BiliClient({})
        c.request = lambda *a, **kw: (403, b'<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01"><html>err</html>')
        with self.assertRaises(bili.BiliError) as ctx:
            c._json("GET", "https://member.bilibili.com/preupload")
        self.assertIn("403", ctx.exception.message)
        self.assertIn("Cookie", ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
