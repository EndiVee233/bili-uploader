"""Windows 原生文件选择对话框（纯标准库，通过 ctypes 调用 comdlg32）。

浏览器出于安全限制拿不到本机完整路径，所以「选择本机文件」必须走服务端弹出的
原生对话框。本模块只依赖 Windows 自带 API，不需要 tkinter / PowerShell。
"""

from __future__ import annotations

import os
import sys

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", ctypes.c_void_p),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", ctypes.c_void_p),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p),
            ("lpTemplateName", wintypes.LPCWSTR),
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
    patterns = ";".join("*" + e for e in exts)
    return f"{label}|{patterns}|所有文件|*.*\0"


def _parse_multi(buf: str) -> list[str]:
    """解析 GetOpenFileNameW 的多选返回：目录\\0文件1\\0文件2\\0\\0。"""
    parts = buf.split("\0")
    parts = [p for p in parts if p]
    if not parts:
        return []
    if len(parts) == 1:
        return [os.path.abspath(parts[0])]
    directory = parts[0]
    return [os.path.abspath(os.path.join(directory, name)) for name in parts[1:]]


def pick_files(kind: str = "video", multiselect: bool = True,
               title: str | None = None, initial_dir: str | None = None) -> list[str]:
    """弹出原生文件选择框，返回选中的绝对路径列表；用户取消返回空列表。"""
    if not IS_WINDOWS:
        raise RuntimeError("原生文件选择框仅支持 Windows")
    exts = VIDEO_EXT if kind == "video" else IMAGE_EXT
    label = "视频文件" if kind == "video" else "图片文件"
    title = title or ("选择视频（可多选）" if multiselect else "选择封面图片")

    buffer = ctypes.create_unicode_buffer(65536)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = None
    ofn.lpstrFilter = _filter_string(exts, label)
    ofn.lpstrFile = ctypes.cast(buffer, ctypes.c_void_p)
    ofn.nMaxFile = len(buffer)
    ofn.lpstrFileTitle = None
    ofn.nMaxFileTitle = 0
    ofn.lpstrInitialDir = initial_dir or None
    ofn.lpstrTitle = title
    flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY | OFN_LONGNAMES
    if multiselect:
        flags |= OFN_ALLOWMULTISELECT
    ofn.Flags = flags

    dll = ctypes.WinDLL("comdlg32", use_last_error=True)
    ok = dll.GetOpenFileNameW(ctypes.byref(ofn))
    if not ok:
        return []
    return _parse_multi(buffer.value)


if __name__ == "__main__":
    print(pick_files("video", True))
