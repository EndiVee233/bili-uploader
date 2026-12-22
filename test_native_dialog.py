import unittest

import native_dialog as nd

if nd.IS_WINDOWS:
    import ctypes


class NativeDialogTests(unittest.TestCase):
    def test_windows_available(self):
        self.assertTrue(nd.IS_WINDOWS)

    def test_filter_string(self):
        f = nd._filter_string(nd.VIDEO_EXT, "视频文件")
        self.assertTrue(f.startswith("视频文件|*.mp4;"))
        self.assertIn("所有文件|*.*", f)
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
    def test_openfilename_struct_accepts_buffer(self):
        """回归：lpstrFile 必须是 c_void_p + cast，否则赋值 c_wchar_Array 会报类型错误。"""
        buf = ctypes.create_unicode_buffer(65536)
        ofn = nd.OPENFILENAMEW()
        ofn.lStructSize = ctypes.sizeof(nd.OPENFILENAMEW)
        ofn.lpstrFilter = nd._filter_string(nd.VIDEO_EXT, "视频文件")
        ofn.lpstrFile = ctypes.cast(buf, ctypes.c_void_p)
        ofn.nMaxFile = len(buf)
        ofn.Flags = nd.OFN_EXPLORER | nd.OFN_FILEMUSTEXIST | nd.OFN_ALLOWMULTISELECT
        self.assertTrue(ofn.lpstrFile)
        self.assertEqual(ofn.lStructSize, 152)

    def test_video_and_image_extensions(self):
        self.assertIn(".mp4", nd.VIDEO_EXT)
        self.assertIn(".mkv", nd.VIDEO_EXT)
        self.assertIn(".jpg", nd.IMAGE_EXT)
        self.assertIn(".png", nd.IMAGE_EXT)


if __name__ == "__main__":
    unittest.main()
