import unittest

import native_dialog as nd

if nd.IS_WINDOWS:
    import ctypes


class NativeDialogTests(unittest.TestCase):
    def test_windows_available(self):
        self.assertTrue(nd.IS_WINDOWS)

    def test_filter_string(self):
        f = nd._filter_string(nd.VIDEO_EXT, "视频文件")
        self.assertTrue(f.startswith("视频文件\0*.mp4;"))
        self.assertIn("\0所有文件\0*.*", f)
        self.assertTrue(f.endswith("\0"))

    def test_parse_single(self):
        self.assertEqual(nd._parse_multi("C:\\Videos\\a.mp4"), ["C:\\Videos\\a.mp4"])

    def test_parse_multi_select(self):
        raw = "C:\\Videos" + "\0" + "a.mp4" + "\0" + "b.mkv" + "\0"
        self.assertEqual(nd._parse_multi(raw),
                         ["C:\\Videos\\a.mp4", "C:\\Videos\\b.mkv"])

    def test_parse_empty(self):
        self.assertEqual(nd._parse_multi(""), [])

    @unittest.skipUnless(nd.IS_WINDOWS, "Windows only")
    def test_build_ofn_keeps_buffers_alive(self):
        """回归：所有字符串缓冲区需用 c_void_p + cast 且保持存活，避免 access violation。"""
        ofn, file_buf, keepalive = nd._build_ofn("video", True, "选择视频", None)
        self.assertTrue(ofn.lpstrFile)
        self.assertTrue(ofn.lpstrFilter)
        self.assertTrue(ofn.lpstrTitle)
        self.assertEqual(len(keepalive), 4)
        self.assertEqual(ofn.lStructSize, 152)
        self.assertEqual(ofn.nMaxFile, len(file_buf))
        self.assertTrue(ofn.Flags & nd.OFN_ALLOWMULTISELECT)

    def test_video_and_image_extensions(self):
        self.assertIn(".mp4", nd.VIDEO_EXT)
        self.assertIn(".mkv", nd.VIDEO_EXT)
        self.assertIn(".jpg", nd.IMAGE_EXT)
        self.assertIn(".png", nd.IMAGE_EXT)


if __name__ == "__main__":
    unittest.main()
