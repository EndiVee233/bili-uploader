"""Windows 原生文件选择对话框（纯标准库，通过 ctypes 调用系统 API）。

浏览器出于安全限制拿不到本机完整路径，所以「选择本机文件」必须走服务端弹出的
原生对话框。本模块只依赖 Windows 自带 API，不需要 tkinter。

提供两条实现，主路径失败时自动降级：
  legacy  comdlg32.GetOpenFileNameW（传统通用对话框）
  com     IFileOpenDialog（Vista+ 现代 shell 对话框）

可用环境变量 BILIUP_DIALOG_MODE=legacy|com 强制指定。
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


def _co_init_sta() -> tuple | None:
    """在调用线程初始化 COM STA；成功返回 (ole32, need_uninit)。"""
    try:
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        hr = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        return ole32, hr == 0  # S_OK 时才需要配对 CoUninitialize
    except OSError:
        return None


def _pick_legacy(kind: str, multiselect: bool, title: str,
                 initial_dir: str | None) -> list[str]:
    ofn, file_buf, _keepalive = _build_ofn(kind, multiselect, title, initial_dir)
    dll = ctypes.WinDLL("comdlg32", use_last_error=True)
    dll.GetOpenFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
    dll.GetOpenFileNameW.restype = wintypes.BOOL
    ok = dll.GetOpenFileNameW(ctypes.byref(ofn))
    if not ok:
        return []
    return _parse_multi(file_buf.value)


# ---------------------------------------------------------------------------
# COM 路径：IFileOpenDialog（现代对话框，legacy 崩溃时的备用方案）
# ---------------------------------------------------------------------------
if IS_WINDOWS:
    def _guid(s: str) -> ctypes.Structure:
        """把 '{XXXXXXXX-XXXX-...}' 字符串转成 GUID 结构体。"""
        s = s.strip("{}")
        g = type("GUID", (ctypes.Structure,), {"_fields_": [
            ("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]})()
        g.Data1 = int(s[:8], 16)
        g.Data2 = int(s[9:13], 16)
        g.Data3 = int(s[14:18], 16)
        hexs = s[19:].replace("-", "")
        for i in range(8):
            g.Data4[i] = int(hexs[i * 2:i * 2 + 2], 16)
        return g

    CLSID_FileOpenDialog = _guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
    IID_IFileOpenDialog = _guid("D57C7288-D4AD-4768-BE02-9D969532D960")
    IID_IShellItem = _guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")
    IID_IShellItemArray = _guid("B63EA76D-1F85-456F-A19C-48159EFA858B")

    CLSCTX_INPROC_SERVER = 0x1
    SIGDN_FILESYSPATH = 0x80058000
    FOS_ALLOWMULTISELECT = 0x200
    FOS_FILEMUSTEXIST = 0x1000
    FOS_PATHMUSTEXIST = 0x800
    FOS_FORCEFILESYSTEM = 0x40


def _vtable(obj) -> ctypes.POINTER(ctypes.c_void_p):
    """取 COM 接口对象的虚表。"""
    return ctypes.cast(
        ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p)).contents,
        ctypes.POINTER(ctypes.c_void_p))


def _com_call(vt, index, proto, *args):
    fn = ctypes.WINFUNCTYPE(*proto)(vt[index])
    return fn(*args)


def _com_release(obj) -> None:
    try:
        _com_call(_vtable(obj), 2,
                  (ctypes.HRESULT, ctypes.c_void_p), obj)
    except Exception:
        pass


def _pick_com(kind: str, multiselect: bool, title: str,
              initial_dir: str | None) -> list[str]:
    """IFileOpenDialog 实现，任何 COM 错误都转为返回空列表而非崩溃。"""
    exts = VIDEO_EXT if kind == "video" else IMAGE_EXT
    label = "视频文件" if kind == "video" else "图片文件"
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    HRESULT = ctypes.HRESULT
    LPVOID = ctypes.c_void_p

    dlg = LPVOID()
    hr = ole32.CoCreateInstance(
        ctypes.byref(CLSID_FileOpenDialog), None, CLSCTX_INPROC_SERVER,
        ctypes.byref(IID_IFileOpenDialog), ctypes.byref(dlg))
    if hr != 0 or not dlg:
        return []

    dv = _vtable(dlg)

    try:
        # SetFileTypes(index 4): (self, UINT cFileTypes, COMDLG_FILTERSPEC *)
        class FILTERSPEC(ctypes.Structure):
            _fields_ = [("pszName", wintypes.LPCWSTR), ("pszPattern", wintypes.LPCWSTR)]

        specs = [FILTERSPEC(label, ";".join("*" + e for e in exts)),
                 FILTERSPEC("所有文件", "*.*")]
        spec_arr = (FILTERSPEC * len(specs))(*specs)
        _com_call(dv, 4, (HRESULT, LPVOID, ctypes.c_uint,
                          ctypes.POINTER(FILTERSPEC)),
                  dlg, len(specs), spec_arr)

        # GetOptions(index 10) / SetOptions(index 9)
        fos = wintypes.DWORD()
        _com_call(dv, 10, (HRESULT, LPVOID, ctypes.POINTER(wintypes.DWORD)),
                  dlg, ctypes.byref(fos))
        flags = fos.value | FOS_FILEMUSTEXIST | FOS_PATHMUSTEXIST | FOS_FORCEFILESYSTEM
        if multiselect:
            flags |= FOS_ALLOWMULTISELECT
        _com_call(dv, 9, (HRESULT, LPVOID, wintypes.DWORD), dlg, flags)

        # SetTitle(index 17)
        _com_call(dv, 17, (HRESULT, LPVOID, wintypes.LPCWSTR), dlg, title)

        # SetFolder(index 12) via SHCreateItemFromParsingName
        if initial_dir and os.path.isdir(initial_dir):
            item = LPVOID()
            hr = shell32.SHCreateItemFromParsingName(
                ctypes.create_unicode_buffer(initial_dir), None,
                ctypes.byref(IID_IShellItem), ctypes.byref(item))
            if hr == 0 and item:
                _com_call(dv, 12, (HRESULT, LPVOID, LPVOID), dlg, item)
                _com_release(item)

        # Show(index 3)：模态阻塞，用户取消返回 0x800704C7
        hr = _com_call(dv, 3, (HRESULT, LPVOID, wintypes.HWND), dlg, None)
        if hr != 0:
            return []  # 取消或失败

        # GetResults(index 27, IFileOpenDialog 特有)
        arr = LPVOID()
        hr = _com_call(dv, 27, (HRESULT, LPVOID, ctypes.POINTER(LPVOID)),
                       dlg, ctypes.byref(arr))
        if hr != 0 or not arr:
            return []

        try:
            av = _vtable(arr)
            count = wintypes.DWORD()
            _com_call(av, 7, (HRESULT, LPVOID, ctypes.POINTER(wintypes.DWORD)),
                      arr, ctypes.byref(count))
            paths: list[str] = []
            for i in range(count.value):
                it = LPVOID()
                hr = _com_call(av, 8, (HRESULT, LPVOID, wintypes.DWORD,
                                       ctypes.POINTER(LPVOID)),
                               arr, i, ctypes.byref(it))
                if hr != 0 or not it:
                    continue
                try:
                    name_ptr = wintypes.LPWSTR()
                    hr = _com_call(_vtable(it), 5,
                                   (HRESULT, LPVOID, ctypes.c_uint,
                                    ctypes.POINTER(wintypes.LPWSTR)),
                                   it, SIGDN_FILESYSPATH, ctypes.byref(name_ptr))
                    if hr == 0 and name_ptr.value:
                        paths.append(name_ptr.value)
                    if name_ptr.value:
                        ole32.CoTaskMemFree(name_ptr.value)
                finally:
                    _com_release(it)
            return paths
        finally:
            _com_release(arr)
    except OSError:
        return []
    finally:
        _com_release(dlg)


def pick_files(kind: str = "video", multiselect: bool = True,
               title: str | None = None, initial_dir: str | None = None) -> list[str]:
    """弹出原生文件选择框，返回选中的绝对路径列表；用户取消返回空列表。

    主路径 GetOpenFileNameW；若该调用崩掉（如被第三方 UI 注入工具破坏），
    自动降级到 COM 版 IFileOpenDialog。
    """
    if not IS_WINDOWS:
        raise RuntimeError("原生文件选择框仅支持 Windows")
    title = title or ("选择视频（可多选）" if multiselect else "选择封面图片")
    mode = os.environ.get("BILIUP_DIALOG_MODE", "").strip().lower()

    # 串行化弹窗，避免并发调用导致的状态混乱
    with _DIALOG_LOCK:
        co = _co_init_sta()
        try:
            if mode == "com":
                return _pick_com(kind, multiselect, title, initial_dir)
            if mode == "legacy":
                return _pick_legacy(kind, multiselect, title, initial_dir)
            try:
                return _pick_legacy(kind, multiselect, title, initial_dir)
            except OSError:
                # legacy 被 hook 破坏（常见于 ExplorerPatcher 等注入工具），
                # 降级到现代 COM 对话框
                return _pick_com(kind, multiselect, title, initial_dir)
        finally:
            if co and co[1]:
                try:
                    co[0].CoUninitialize()
                except OSError:
                    pass


if __name__ == "__main__":
    print(pick_files("video", True))
