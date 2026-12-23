"""Windows 原生文件选择对话框（纯标准库，通过 ctypes 调用 comdlg32）。

浏览器出于安全限制拿不到本机完整路径，所以「选择本机文件」必须走服务端弹出的
原生对话框。本模块只依赖 Windows 自带 API，不需要 tkinter。
"""

from __future__ import annotations

import os
import sys
import threading

IS_WINDOWS = sys.platform == "win32"

# comdlg32 的对话框状态是进程全局的；多线程同时弹窗会触发 access violation
_DIALOG_LOCK = threading.Lock()

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", ctypes.c_void_p),
            ("lpstrCustomFilter", ctypes.c_void_p),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", ctypes.c_void_p),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", ctypes.c_void_p),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", ctypes.c_void_p),
            ("lpstrTitle", ctypes.c_void_p),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", ctypes.c_void_p),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p),
            ("lpTemplateName", ctypes.c_void_p),
            ("pvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    OFN_ALLOWMULTISELECT = 0x00000200
    OFN_EXPLORER = 0x00080000
    OFN_FILEMUSTEXIST = 0x00001000
    OFN_PATHMUSTEXIST = 0x00000800
    OFN_HIDEREADONLY = 0x00000004
    OFN_LONGNAMES = 0x00200000

VIDEO_EXT = [
    ".mp4", ".flv", ".mov", ".mkv", ".webm", ".mpeg4", ".ts", ".mpg",
    ".rm", ".rmvb", ".avi", ".wmv", ".m4v", ".vob", ".swf", ".3gp",
    ".mts", ".m2v", ".m2ts", ".f4v", ".m2t", ".3g2", ".asf",
]
IMAGE_EXT = [".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"]


def _filter_string(exts: list[str], label: str) -> str:
    """Windows OPENFILENAME 过滤器：名称\\0模式\\0名称\\0模式\\0\\0。"""
    patterns = ";".join("*" + e for e in exts)
    return f"{label}\0{patterns}\0所有文件\0*.*\0"


def _parse_multi(buf: str) -> list[str]:
    """解析 GetOpenFileNameW 的多选返回：目录\\0文件1\\0文件2\\0\\0。"""
    parts = [p for p in buf.split("\0") if p]
    if not parts:
        return []
    if len(parts) == 1:
        return [os.path.abspath(parts[0])]
    directory = parts[0]
    return [os.path.abspath(os.path.join(directory, name)) for name in parts[1:]]


def _build_ofn(kind: str, multiselect: bool, title: str, initial_dir: str | None):
    """构造 OPENFILENAMEW 并连同缓冲区一起返回（保持 ctypes 缓冲区存活）。"""
    exts = VIDEO_EXT if kind == "video" else IMAGE_EXT
    label = "视频文件" if kind == "video" else "图片文件"
    file_buf = ctypes.create_unicode_buffer(65536)
    filter_buf = ctypes.create_unicode_buffer(_filter_string(exts, label))
    title_buf = ctypes.create_unicode_buffer(title)
    dir_buf = ctypes.create_unicode_buffer(initial_dir or "")

    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = None
    ofn.lpstrFilter = ctypes.cast(filter_buf, ctypes.c_void_p)
    ofn.lpstrFile = ctypes.cast(file_buf, ctypes.c_void_p)
    ofn.nMaxFile = len(file_buf)
    ofn.lpstrFileTitle = None
    ofn.nMaxFileTitle = 0
    ofn.lpstrInitialDir = ctypes.cast(dir_buf, ctypes.c_void_p) if initial_dir else None
    ofn.lpstrTitle = ctypes.cast(title_buf, ctypes.c_void_p)
    flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY | OFN_LONGNAMES
    if multiselect:
        flags |= OFN_ALLOWMULTISELECT
    ofn.Flags = flags
    return ofn, file_buf, (file_buf, filter_buf, title_buf, dir_buf)


def pick_files(kind: str = "video", multiselect: bool = True,
               title: str | None = None, initial_dir: str | None = None) -> list[str]:
    """弹出原生文件选择框，返回选中的绝对路径列表；用户取消返回空列表。"""
    if not IS_WINDOWS:
        raise RuntimeError("原生文件选择框仅支持 Windows")
    title = title or ("选择视频（可多选）" if multiselect else "选择封面图片")

    # 串行化弹窗，避免并发调用 comdlg32 导致 access violation
    with _DIALOG_LOCK:
        # 对话框走 shell/COM 实现，调用线程必须初始化 COM（STA），
        # 否则部分环境下 GetOpenFileNameW 会直接 access violation
        co_init = False
        try:
            ole32 = ctypes.WinDLL("ole32", use_last_error=True)
            hr = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
            co_init = hr == 0  # S_OK 时才需要配对 CoUninitialize
        except OSError:
            pass
        try:
            ofn, file_buf, _keepalive = _build_ofn(kind, multiselect, title, initial_dir)
            dll = ctypes.WinDLL("comdlg32", use_last_error=True)
            dll.GetOpenFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
            dll.GetOpenFileNameW.restype = wintypes.BOOL
            ok = dll.GetOpenFileNameW(ctypes.byref(ofn))
            if not ok:
                return []
            return _parse_multi(file_buf.value)
        finally:
            if co_init:
                try:
                    ole32.CoUninitialize()
                except OSError:
                    pass


if __name__ == "__main__":
    print(pick_files("video", True))
