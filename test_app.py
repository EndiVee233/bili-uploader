"""app.py 提交参数校验的单元测试（不启动 HTTP 服务）。"""

from __future__ import annotations

import base64
import os
import tempfile
import time
import unittest

import app


class AppValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.video = os.path.join(self.tmp.name, "abc123_demo clip.mp4")
        with open(self.video, "wb") as fh:
            fh.write(b"123")
        self._state = dict(app.STATE)
        app.STATE.update({"cookies": {"SESSDATA": "s", "bili_jct": "j"}, "mock": False})
        app.TOKENS.clear()
        app.TOKENS["tok1"] = {"path": self.video, "name": "demo clip.mp4", "size": 3}

    def tearDown(self):
        app.STATE.clear()
        app.STATE.update(self._state)
        app.TOKENS.clear()
        self.tmp.cleanup()

    def body(self, **meta):
        base = {"title": "标题", "tag": "a", "tid": 171, "copyright": 1}
        base.update(meta)
        return {"files": [{"token": "tok1", "title": ""}], "meta": base}

    def test_browser_temp_file_uses_original_name_for_part_title(self):
        meta, files, cover, limit, chunk = app.validate_submit(self.body())
        self.assertEqual(files[0]["title"], "demo clip")
        self.assertEqual(meta["tag"], "a")
        self.assertIsNone(cover)
        self.assertEqual(limit, 3)
        self.assertIsNone(chunk)

    def test_overseas_requires_tag_and_allows_tid_zero(self):
        with self.assertRaises(app.ApiError) as ctx:
            app.validate_submit(self.body(lang="en", tid=0, tag=""))
        self.assertIn("标签", ctx.exception.message)

        meta, *_ = app.validate_submit(self.body(lang="en", tid=0, tag="life, daily"))
        self.assertEqual(meta["lang"], "en")
        self.assertEqual(meta["tid"], 0)
        self.assertEqual(meta["tag"], "life,daily")

    def test_domestic_requires_tid(self):
        with self.assertRaises(app.ApiError) as ctx:
            app.validate_submit(self.body(tid=0))
        self.assertIn("分区", ctx.exception.message)

    def test_reprint_requires_source(self):
        with self.assertRaises(app.ApiError):
            app.validate_submit(self.body(copyright=2, source=""))
        meta, *_ = app.validate_submit(self.body(copyright=2, source="某处"))
        self.assertEqual(meta["source"], "某处")

    def test_cover_data_url_is_decoded(self):
        data_url = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nxx").decode()
        _, _, cover, *_ = app.validate_submit(self.body(cover=data_url))
        self.assertTrue(cover.startswith(b"\x89PNG"))

    def test_dtime_window_is_five_minutes_to_fifteen_days(self):
        with self.assertRaises(app.ApiError) as ctx:
            app.validate_submit(self.body(dtime=int(time.time()) + 60))
        self.assertIn("5 分钟", ctx.exception.message)
        with self.assertRaises(app.ApiError) as ctx:
            app.validate_submit(self.body(dtime=int(time.time()) + 16 * 24 * 3600))
        self.assertIn("15 天", ctx.exception.message)
        meta, *_ = app.validate_submit(self.body(dtime=int(time.time()) + 3600))
        self.assertIsNotNone(meta["dtime"])

    def test_type_mode_requires_human_type_domestically(self):
        with self.assertRaises(app.ApiError) as ctx:
            app.validate_submit(self.body(type_mode=2, human_type2=None, tid=0))
        self.assertIn("类型", ctx.exception.message)

        meta, *_ = app.validate_submit(self.body(type_mode=2, human_type2=1001, tid=0))
        self.assertEqual((meta["tid"], meta["human_type2"], meta["type_mode"]), (21, 1001, 2))

        # 海外投稿不要求选类型，默认 human_type2=-1、tid=21
        meta, *_ = app.validate_submit(self.body(
            type_mode=2, human_type2=None, tid=0, lang="en", tag="life"))
        self.assertEqual((meta["tid"], meta["human_type2"]), (21, -1))

        # 旧模式（type_mode=0）保持原规则：国内必须选 tid
        with self.assertRaises(app.ApiError):
            app.validate_submit(self.body(tid=0))

    def test_normalize_human_types(self):
        self.assertEqual(
            app.normalize_human_types([{"id": "1001", "name": "影视"}, {"id": "x"}, "bad"]),
            [{"id": 1001, "name": "影视"}])

    def test_extract_pre_meta_reads_identify_check_and_deftime(self):
        meta = app.extract_pre_meta({"data": {
            "type_mode": 2,
            "myinfo": {
                "identify_check": {"code": 2, "msg": "您需要绑定手机号"},
                "deftime": 100, "deftime_end": 200, "deftime_msg": "5分钟到15天",
            },
        }})
        self.assertEqual(meta["type_mode"], 2)
        self.assertEqual(meta["identify_check"], {"code": 2, "msg": "您需要绑定手机号"})
        self.assertEqual((meta["deftime"], meta["deftime_end"]), (100, 200))
        self.assertEqual(app.extract_pre_meta({}), {})
        self.assertEqual(app.extract_pre_meta({"data": {"myinfo": {}}})["identify_check"],
                         {"code": 0, "msg": ""})

    def test_clean_edit_changes_validates_and_casts(self):
        changes = app.clean_edit_changes({
            "title": " 新标题 ", "desc": "d", "tag": "a，b,c",
            "copyright": 2, "source": " src ", "no_disturbance": True,
            "dynamic_video": 1, "is_only_self": False, "human_type2": "1001",
            "unknown": "x",
        }, None)
        self.assertEqual(changes["title"], "新标题")
        self.assertEqual(changes["tag"], "a,b,c")
        self.assertEqual((changes["copyright"], changes["source"]), (2, "src"))
        self.assertEqual(
            (changes["no_disturbance"], changes["dynamic_video"], changes["is_only_self"],
             changes["human_type2"]), (1, 1, 0, 1001))
        self.assertNotIn("unknown", changes)
        for bad in ({}, {"title": "  "}, {"tag": ""},
                    {"tag": ",".join("t%d" % i for i in range(13))},
                    {"copyright": 2}, {"copyright": 3},
                    {"desc": "x" * 2001}, {"dynamic": "x" * 234}):
            with self.assertRaises(app.ApiError, msg=str(bad)):
                app.clean_edit_changes(bad, None)
        self.assertEqual(app.clean_edit_changes({"copyright": 1, "source": "abc"}, None)["source"], "")

    def test_normalize_archive_item(self):
        item = app.normalize_archive_item({
            "Archive": {"aid": 5, "bvid": "BV1x", "title": "T", "is_from_white_version": True,
                        "state": -50, "state_desc": "稿件仅自己可见", "duration": 70,
                        "ctime": 100, "is_only_self": 1, "copyright": 2},
            "stat": {"view": 3, "like": 1}, "typename": "日常", "parent_tname": "生活",
        })
        self.assertEqual((item["aid"], item["bvid"], item["source_global"], item["is_only_self"]),
                         (5, "BV1x", True, 1))
        self.assertEqual((item["views"], item["likes"], item["typename"], item["parent_tname"]),
                         (3, 1, "日常", "生活"))
        self.assertIsNone(app.normalize_archive_item({}))

    def test_title_and_extra_fields_validation(self):
        with self.assertRaises(app.ApiError):
            app.validate_submit(self.body(title="  "))
        with self.assertRaises(app.ApiError) as ctx:
            app.validate_submit(self.body(extra_fields="{bad json"))
        self.assertIn("JSON", ctx.exception.message)
        meta, *_ = app.validate_submit(self.body(extra_fields='{"watermark":{"state":1}}'))
        self.assertEqual(meta["extra_fields"], {"watermark": {"state": 1}})


if __name__ == "__main__":
    unittest.main()
