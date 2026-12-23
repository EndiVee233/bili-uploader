"""Bilibili Web 投稿协议客户端（纯标准库）。

请求链路与 biliup 的 Web 投稿一致：
    preupload(选线 + 申请上传) -> UPOS 分片 PUT -> 封面 cover/up -> add/v3 提交

并实现了 B 站 `/en/` 等海外投稿区的约定（见 overseas 相关函数）：
    x-bili-locale-json / x-bili-device-req-json / web_location / archive/pre?lang=en

只依赖 Python 标准库，便于直接运行。
"""

from __future__ import annotations

import base64
import json
import math
import os
import ssl
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib import error, parse, request

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
)

API_BASE = "https://api.bilibili.com"
MEMBER_BASE = "https://member.bilibili.com"

# 与前端 isOverseasByPath 认可的语言前缀一致
OVERSEAS_LANGS = [
    "en", "th", "vi", "id", "ja", "zh-Hant", "zh-Hans",
    "ar", "pt", "es", "tr", "ru", "ms",
]
UPLOAD_SPMID = "333.1024"
UPOS_PROFILE = "ugcupos/bup"
DEFAULT_LINE_QUERY = "zone=cs&upcdn=bldsa&probe_version=20221109"


class BiliError(Exception):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


def _mock_base() -> str:
    return os.environ.get("BILI_MOCK_BASE", "").rstrip("/")


def _url(base: str, path: str) -> str:
    mb = _mock_base()
    return (mb + path) if mb else (base + path)


def _with_query(url: str, params) -> str:
    if not params:
        return url
    if isinstance(params, str):
        raw = params.strip().lstrip("?")
        if not raw:
            return url
        return url + ("&" if "?" in url else "?") + raw
    pairs = params.items() if isinstance(params, dict) else params
    query = parse.urlencode([(k, v) for k, v in pairs if v is not None])
    if not query:
        return url
    return url + ("&" if "?" in url else "?") + query


# ---------------------------------------------------------------------------
# 海外 / 多语言投稿区参数（与 biliup crates/biliup/src/uploader/overseas.rs 对齐）
# ---------------------------------------------------------------------------

def normalize_lang(lang: str | None) -> str | None:
    """en / en-US -> en；空值、zh-CN / zh / ch / cn 等国内写法 -> None。"""
    if not lang:
        return None
    raw = str(lang).strip()
    if not raw:
        return None
    lower = raw.lower()
    for item in OVERSEAS_LANGS:
        if item.lower() == lower:
            return item
    base = lower.replace("_", "-").split("-")[0]
    if base == "zh":
        return None
    for item in OVERSEAS_LANGS:
        if item.lower() == base:
            return item
    return None


def pre_lang(lang: str) -> str:
    base = lang.lower().replace("_", "-").split("-")[0]
    if base in ("zh", "ch", "cn"):
        return "ch"
    if base in ("ja", "jp"):
        return "jp"
    return "en"


def locale_json(lang: str) -> str:
    return json.dumps(
        {"c_locale": {"language": lang}, "always_translate": lang.lower() != "zh-hans"},
        separators=(",", ":"),
    )


def device_req_json(mobi_app: str = "web_i", spmid: str = UPLOAD_SPMID) -> str:
    return json.dumps(
        {
            "platform": "web",
            "device": "pc",
            "mobi_app": mobi_app,
            "spmid": spmid,
        },
        separators=(",", ":"),
    )


def locale_query(lang: str) -> list[tuple[str, str]]:
    return [
        ("x-bili-locale-json", locale_json(lang)),
        ("x-bili-device-req-json", device_req_json()),
    ]


def submit_query(lang: str | None, ts_ms: int, csrf: str) -> list[tuple[str, str]]:
    query: list[tuple[str, str]] = []
    if lang:
        query.append(("web_location", UPLOAD_SPMID))
        query.extend(locale_query(lang))
    query.append(("t", str(ts_ms)))
    query.append(("csrf", csrf))
    return query


def edit_query(lang: str | None, ts_ms: int, csrf: str,
               mobi_app: str = "web_cn", spmid: str = "0.0") -> list[tuple[str, str]]:
    """编辑请求的客户端标识：国内稿件用 web_cn，Global 稿件用 web_i。"""
    query: list[tuple[str, str]] = [
        ("x-bili-locale-json", locale_json(lang or "zh-Hans")),
        ("x-bili-device-req-json", device_req_json(mobi_app, spmid)),
        ("t", str(ts_ms)),
        ("csrf", csrf),
    ]
    return query


def cover_query(lang: str | None, ts_ms: int, csrf: str) -> list[tuple[str, str]]:
    if not lang:
        return []
    return locale_query(lang) + [("t", str(ts_ms)), ("csrf", csrf)]


# ---------------------------------------------------------------------------
# Cookie 解析
# ---------------------------------------------------------------------------

def parse_cookie_header(text: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            cookies[name] = value.strip()
    return cookies


def cookies_from_json(data) -> dict[str, str]:
    """兼容 biliup 的 cookies.json（LoginInfo）与普通 {name: value} 对象。"""
    if isinstance(data, dict):
        info = data.get("cookie_info")
        if isinstance(info, dict) and isinstance(info.get("cookies"), list):
            return {
                str(c["name"]): str(c["value"])
                for c in info["cookies"]
                if isinstance(c, dict) and c.get("name") and c.get("value") is not None
            }
        return {
            str(k): str(v)
            for k, v in data.items()
            if isinstance(v, (str, int)) and not isinstance(v, bool)
        }
    if isinstance(data, list):
        return {
            str(c["name"]): str(c["value"])
            for c in data
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None
        }
    return {}


def parse_cookies(text: str) -> dict[str, str]:
    """接受 Cookie 头字符串、biliup cookies.json 内容、JSON 对象或文件路径。"""
    text = (text or "").strip()
    if not text:
        return {}
    if len(text) < 1024 and os.path.isfile(text):
        with open(text, "r", encoding="utf-8") as f:
            return cookies_from_json(json.load(f))
    if text.startswith("{") or text.startswith("["):
        try:
            return cookies_from_json(json.loads(text))
        except json.JSONDecodeError:
            pass
    return parse_cookie_header(text)


def cookies_valid(cookies: dict[str, str]) -> bool:
    return bool(cookies.get("SESSDATA") and cookies.get("bili_jct"))


# ---------------------------------------------------------------------------
# 请求构造（纯函数，便于测试）
# ---------------------------------------------------------------------------

def build_submit_payload(meta: dict, videos: list[dict]) -> dict:
    """按 biliup Studio 的字段拼出 add/v3 的 JSON 体（并兼容实测账号的 type_mode=2 新版分区）。"""
    copyright_ = int(meta.get("copyright") or 1)
    try:
        type_mode = int(meta.get("type_mode") or 0)
    except (TypeError, ValueError):
        type_mode = 0
    tid = int(meta.get("tid") or 0)
    human_type2 = 0
    if type_mode:
        # type_mode=2 的账号（实测两个真实账号都是）：前端隐藏旧两级分区，分区用 human_type2；
        # 未选旧 tid 时默认 21（生活→日常），不传 desc_format_id；未选类型时传 -1。
        if tid <= 0:
            tid = 21
        raw_human = meta.get("human_type2")
        try:
            human_type2 = int(raw_human) if raw_human not in (None, "") else -1
        except (TypeError, ValueError):
            human_type2 = -1
        if human_type2 == 0:
            human_type2 = -1
    payload = {
        "copyright": copyright_,
        "source": (meta.get("source") or "") if copyright_ == 2 else "",
        "tid": tid,
        "cover": meta.get("cover") or "",
        "title": (meta.get("title") or "").strip(),
        "desc": meta.get("desc") or "",
        "dynamic": meta.get("dynamic") or "",
        "subtitle": {"open": 0, "lan": ""},
        "tag": meta.get("tag") or "",
        "videos": videos,
        "open_subtitle": False,
        "interactive": int(meta.get("interactive") or 0),
        "dolby": int(meta.get("dolby") or 0),
        "lossless_music": int(meta.get("lossless_music") or 0),
        "no_reprint": int(meta.get("no_reprint") or 0),
        "charging_pay": int(meta.get("charging_pay") or 0),
        "up_selection_reply": bool(meta.get("up_selection_reply")),
        "up_close_reply": bool(meta.get("up_close_reply")),
        "up_close_danmu": bool(meta.get("up_close_danmu")),
        "human_type2": human_type2,
    }
    if not type_mode:
        payload["desc_format_id"] = 0
    tid_v2 = meta.get("tid_v2")
    if tid_v2 not in (None, "", 0, "0"):
        payload["tid_v2"] = int(tid_v2)
    dtime = meta.get("dtime")
    if dtime not in (None, "", 0, "0"):
        payload["dtime"] = int(dtime)
    mission_id = meta.get("mission_id")
    if mission_id not in (None, "", 0, "0"):
        payload["mission_id"] = int(mission_id)
    is_only_self = meta.get("is_only_self")
    if is_only_self not in (None, "", 0, "0", False):
        payload["is_only_self"] = int(is_only_self)
    extra = meta.get("extra_fields")
    if isinstance(extra, dict):
        payload.update(extra)
    # 加入合集（新建投稿时）：no_disturbance=1 表示「不生成更新推送」；提交成功后再调用合集接口入库
    try:
        section_id = int(meta.get("section_id") or 0)
    except (TypeError, ValueError):
        section_id = 0
    if section_id:
        payload["no_disturbance"] = 1 if meta.get("no_disturbance") else 0
    if str(meta.get("dynamic_video") or "").lower() in ("1", "true"):
        payload["dynamic_video"] = 1
    return payload


def _sniff_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def build_cover_form(data: bytes, csrf: str) -> bytes:
    uri = "data:%s;base64,%s" % (
        _sniff_mime(data),
        base64.b64encode(data).decode("ascii"),
    )
    return parse.urlencode({"cover": uri, "csrf": csrf}).encode("utf-8")


EDIT_SIMPLE_FIELDS = (
    "title", "desc", "tag", "copyright", "source", "tid", "human_type2", "dynamic",
    "is_only_self", "no_reprint", "dolby", "lossless_music", "interactive",
    "mission_id", "no_disturbance", "dynamic_video",
)


def build_edit_payload(view: dict, changes: dict | None = None) -> dict:
    """按真实编辑页捕获的 /x/vu/web/edit 请求体，从 archive/view 的返回值构造编辑载荷。

    `view` 是完整响应；`changes` 只放需要修改的字段（见 EDIT_SIMPLE_FIELDS、cover、
    creation_statement）。`no_disturbance=1` 表示「此稿件不生成更新推送」；
    `dynamic_video=1` 表示「设置为动态视频」。
    """
    d = view.get("data") or {}
    arc = d.get("archive") or {}
    videos = d.get("videos") or []
    cs = arc.get("creation_statement") or {}
    h2 = arc.get("human_type2") or {}
    rec = arc.get("recreate") or {}
    wm = d.get("watermark") or {}
    payload = {
        "cover": arc.get("cover") or "",
        "cover43": arc.get("cover43") or "",
        "ai_cover": int(arc.get("ai_cover") or 0),
        "is_ab_cover": int(arc.get("is_ab_cover") or 0),
        "ab_cover_info": arc.get("ab_cover_info"),
        "title": arc.get("title") or "",
        "copyright": int(arc.get("copyright") or 1),
        "source": arc.get("source") or "",
        "creation_statement": {
            "id": int(cs["id"]) if isinstance(cs, dict) and cs.get("id") is not None else -2
        },
        "human_type2": int(h2.get("id", -1)) if isinstance(h2, dict) and h2.get("id") is not None else -1,
        "tid": int(arc.get("tid") or 0),
        "tag": arc.get("tag") or "",
        "desc": arc.get("desc") or "",
        "dynamic": arc.get("dynamic") or "",
        "recreate": int(rec["switch"]) if isinstance(rec, dict) and rec.get("switch") is not None else -1,
        "interactive": int(arc.get("interactive") or 0),
        "videos": [
            {
                "filename": v.get("filename") or "",
                "title": v.get("title") or "",
                "desc": v.get("desc") or "",
                "cid": int(v.get("cid") or 0),
            }
            for v in videos if isinstance(v, dict)
        ],
        "aid": int(arc.get("aid") or 0),
        "new_web_edit": 1,
        "handle_staff": False,
        "topic_grey": 1,
        "mission_id": int(arc.get("mission_id") or 0),
        "is_only_self": int(arc.get("is_only_self") or 0),
        "space_hidden": int(d["space_hidden"]) if d.get("space_hidden") is not None else 2,
        "watermark": {"state": int(wm.get("state") or 0) if isinstance(wm, dict) else 0},
        "subtitle": {"open": 0, "lan": ""},
        "no_reprint": int(arc.get("no_reprint") or 0),
        "is_360": int(arc["is_360"]) if arc.get("is_360") is not None else -1,
        "dolby": int(arc.get("is_dolby") or 0),
        "lossless_music": int(arc.get("lossless_music") or 0),
        "web_os": 1,
    }
    changes = changes or {}
    if changes.get("cover"):
        # 换封面时 16:9 / 4:3 都指向新上传的封面
        payload["cover"] = changes["cover"]
        payload["cover43"] = changes["cover"]
    for key in EDIT_SIMPLE_FIELDS:
        if key in changes and changes[key] is not None:
            value = changes[key]
            if isinstance(value, bool):
                value = int(value)
            payload[key] = value
    stmt = changes.get("creation_statement")
    if isinstance(stmt, dict) and stmt.get("id") is not None:
        payload["creation_statement"] = {"id": int(stmt["id"])}
    if payload.get("copyright") == 1:
        payload["source"] = ""
    return payload


def resolve_endpoint(endpoint: str, upos_uri: str) -> str:
    """把 preupload 返回的 endpoint / upos_uri 拼成实际的上传地址。"""
    endpoint = (endpoint or "").rstrip("/")
    if endpoint.startswith("http://") or endpoint.startswith("https://"):
        base = endpoint
    elif endpoint.startswith("//"):
        base = ("http:" if _mock_base() else "https:") + endpoint
    else:
        base = ("http://" if _mock_base() else "https://") + endpoint
    return base + "/" + upos_uri.lstrip("/")


def chunk_timeout(chunk_size: int) -> float:
    """与 biliup 一致：10 MiB 以内 240s，更大的分片按比例放宽。"""
    return max(240.0, chunk_size * 240.0 / (10 * 1024 * 1024))


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------

class BiliClient:
    def __init__(self, cookies: dict[str, str], timeout: float = 30.0):
        self.cookies = dict(cookies or {})
        self.csrf = self.cookies.get("bili_jct", "")
        self.timeout = timeout
        self._ssl = ssl.create_default_context()

    # ---- 基础 HTTP ----
    def _cookie_header(self) -> str:
        return "; ".join("%s=%s" % (k, v) for k, v in self.cookies.items())

    def request(
        self,
        method: str,
        url: str,
        *,
        body=None,
        headers: dict | None = None,
        timeout: float | None = None,
        with_cookie: bool = True,
    ) -> tuple[int, bytes]:
        status, content, _ = self.request_full(
            method, url, body=body, headers=headers, timeout=timeout, with_cookie=with_cookie
        )
        return status, content

    def request_full(
        self,
        method: str,
        url: str,
        *,
        body=None,
        headers: dict | None = None,
        timeout: float | None = None,
        with_cookie: bool = True,
    ) -> tuple[int, bytes, object]:
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            elif isinstance(body, str):
                data = body.encode("utf-8")
            else:
                data = json.dumps(body).encode("utf-8")
        req = request.Request(url, data=data, method=method)
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Referer", "https://member.bilibili.com/")
        if with_cookie and self.cookies:
            req.add_header("Cookie", self._cookie_header())
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        ctx = self._ssl if url.startswith("https://") else None
        try:
            with request.urlopen(req, timeout=timeout or self.timeout, context=ctx) as resp:
                return resp.status, resp.read(), resp.headers
        except error.HTTPError as exc:
            try:
                content = exc.read()
            except Exception:
                content = b""
            return exc.code, content, exc.headers

    def _json(self, method: str, url: str, **kwargs):
        status, content = self.request(method, url, **kwargs)
        text = content.decode("utf-8", "replace")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            if status == 403 and "<html" in text.lower():
                raise BiliError(
                    "B 站返回 403 拦截页：登录态已失效或触发风控，请在右上角重新粘贴有效 Cookie 后重试",
                    403,
                )
            raise BiliError("接口返回非 JSON（HTTP %s）：%s" % (status, content[:120]))
        if status >= 400:
            raise BiliError("接口 HTTP %s" % status)
        return data

    # ---- 扫码登录 ----
    def qrcode_generate(self) -> dict:
        """向 B 站申请登录二维码，返回 {"url": ..., "qrcode_key": ...}。"""
        data = self._json("GET", "https://passport.bilibili.com/x/passport-login/web/qrcode/generate")
        if data.get("code") != 0 or not (data.get("data") or {}).get("qrcode_key"):
            raise BiliError("获取登录二维码失败：%s" % (data.get("message") or data))
        return data["data"]

    def qrcode_poll(self, qrcode_key: str) -> dict:
        """轮询扫码状态。成功时从 Set-Cookie 提取新凭据写入 cookies。

        返回 {"status": "wait"|"scanned"|"expired"|"success", "message": ..., "cookies": {...}}
        """
        url = _with_query("https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
                          {"qrcode_key": qrcode_key})
        status, content, headers = self.request_full("GET", url, with_cookie=False)
        try:
            data = json.loads(content.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            raise BiliError("扫码轮询返回非 JSON（HTTP %s）" % status)
        item = data.get("data") or {}
        code = item.get("code")
        if code == 86101:
            return {"status": "wait", "message": "请使用哔哩哔哩 App 扫码"}
        if code == 86090:
            return {"status": "scanned", "message": "已扫码，请在手机上确认登录"}
        if code == 86038:
            return {"status": "expired", "message": "二维码已过期，请刷新"}
        if code != 0:
            return {"status": "wait", "message": item.get("message") or "等待扫码"}

        # 登录成功：从 Set-Cookie 提取 SESSDATA / bili_jct / DedeUserID 等
        got: dict[str, str] = {}
        raw_cookies = []
        if headers is not None:
            raw_cookies = headers.get_all("Set-Cookie") or []
        for raw in raw_cookies:
            pair = raw.split(";", 1)[0].strip()
            if "=" in pair:
                k, v = pair.split("=", 1)
                got[k.strip()] = v.strip()
        if not got.get("SESSDATA") or not got.get("bili_jct"):
            raise BiliError("扫码成功但未获取到完整 Cookie，请稍后重试")
        # 合并设备指纹等非登录 cookie，沿用旧值有助于降低风控
        merged = {**self.cookies, **got}
        self.cookies = merged
        self.csrf = got.get("bili_jct", "")
        return {"status": "success", "message": "登录成功", "cookies": merged,
                "redirect": item.get("url") or ""}

    # ---- 账号 / 分区 ----
    def nav(self) -> dict:
        url = _with_query(_url(API_BASE, "/x/web-interface/nav"), {"t": int(time.time() * 1000)})
        data = self._json("GET", url)
        d = data.get("data") or {}
        if data.get("code") == 0 and d.get("isLogin"):
            return {
                "logged_in": True,
                "uname": d.get("uname") or "",
                "mid": d.get("mid"),
                "face": d.get("face") or "",
            }
        return {"logged_in": False, "message": data.get("message") or "未登录"}

    def archive_pre(self, lang: str | None = None) -> dict:
        lang = normalize_lang(lang)
        url = _url(MEMBER_BASE, "/x/vupre/web/archive/pre")
        if lang:
            query = [("lang", pre_lang(lang))]
            query.extend(locale_query(lang))
            query.append(("t", str(int(time.time() * 1000))))
            url = _with_query(url, query)
        return self._json("GET", url)

    def human_type_list(self, lang: str | None = None) -> list[dict]:
        """新版分类（type_mode=2）的可选类型列表：`/x/vupre/web/archive/human/type2/list`。"""
        lang = normalize_lang(lang)
        url = _url(MEMBER_BASE, "/x/vupre/web/archive/human/type2/list")
        if lang:
            query = [("lang", pre_lang(lang))]
            query.extend(locale_query(lang))
            query.append(("t", str(int(time.time() * 1000))))
            url = _with_query(url, query)
        resp = self._json("GET", url)
        if resp.get("code") != 0:
            raise BiliError(resp.get("message") or "获取新版分区失败", resp.get("code"))
        data = resp.get("data") or {}
        result = []
        for item in data.get("type_list") or []:
            if not isinstance(item, dict):
                continue
            try:
                result.append({"id": int(item.get("id")), "name": str(item.get("name") or "")})
            except (TypeError, ValueError):
                continue
        return result

    # ---- 上传线路 ----
    def probe_line(self) -> dict:
        """调用 preupload?r=probe 并并发测速，返回最快线路的 query。"""
        try:
            data = self._json("GET", _url(MEMBER_BASE, "/preupload?r=probe"), timeout=15)
            lines = data.get("lines") or []
            probe = data.get("probe") or {}
            best = None
            if lines:
                def ping(line):
                    probe_url = line.get("probe_url") or ""
                    if probe_url.startswith("//"):
                        probe_url = ("http:" if _mock_base() else "https:") + probe_url
                    if not probe_url:
                        return None
                    started = time.time()
                    try:
                        if probe.get("get") is None:
                            mb = float(probe.get("post") or 0.1)
                            status, _ = self.request(
                                "POST", probe_url,
                                body=b"\0" * max(1, int(mb * 1024 * 1024)),
                                timeout=4.0, with_cookie=False,
                            )
                        else:
                            status, _ = self.request("GET", probe_url, timeout=4.0, with_cookie=False)
                        if status < 400:
                            return line, time.time() - started
                    except Exception:
                        return None
                    return None

                with ThreadPoolExecutor(max_workers=min(8, len(lines))) as pool:
                    futures = [pool.submit(ping, line) for line in lines]
                    for fut in as_completed(futures):
                        result = fut.result()
                        if result and (best is None or result[1] < best[1]):
                            best = result
            if best:
                return {"query": best[0].get("query") or DEFAULT_LINE_QUERY,
                        "cost": best[1], "probed": True}
        except Exception:
            pass
        return {"query": DEFAULT_LINE_QUERY, "cost": None, "probed": False}

    def preupload(self, line_query: str, filename: str, size: int) -> dict:
        params = {
            "name": filename,
            "r": "upos",
            "profile": UPOS_PROFILE,
            "ssl": 0,
            "version": "2.14.0",
            "build": 2140000,
            "size": size,
        }
        url = _with_query(_url(MEMBER_BASE, "/preupload"), line_query)
        url = _with_query(url, params)
        data = self._json("GET", url, timeout=30)
        if not data.get("OK") or not data.get("upos_uri"):
            raise BiliError("申请上传失败：%s" % (data.get("message") or data))
        return data

    def upload_video(
        self,
        file_path: str,
        line_query: str = DEFAULT_LINE_QUERY,
        *,
        limit: int = 3,
        chunk_size: int | None = None,
        progress=None,
        cancel: threading.Event | None = None,
    ) -> dict:
        """上传单个视频文件，返回 add/v3 的 videos 条目。"""
        size = os.path.getsize(file_path)
        filename = os.path.basename(file_path)
        bucket = self.preupload(line_query, filename, size)
        chunk = int(chunk_size or bucket.get("chunk_size") or 10 * 1024 * 1024)
        if chunk <= 0:
            raise BiliError("分片大小必须大于 0")
        upos_uri = str(bucket.get("upos_uri", "")).replace("upos://", "")
        upload_url = resolve_endpoint(bucket.get("endpoint", ""), upos_uri)
        auth = str(bucket.get("auth", ""))
        biz_id = bucket.get("biz_id") or 0
        headers = {"X-Upos-Auth": auth}

        boot = self._json("POST", upload_url + "?uploads&output=json", body=b"",
                          headers=headers, timeout=60)
        upload_id = boot.get("upload_id")
        if not upload_id:
            raise BiliError("获取 upload_id 失败：%s" % boot)

        chunks = max(1, math.ceil(size / chunk))
        done = {"bytes": 0}
        lock = threading.Lock()

        def send_part(index: int) -> dict:
            if cancel is not None and cancel.is_set():
                raise BiliError("上传已取消")
            with open(file_path, "rb") as fh:
                fh.seek(index * chunk)
                data = fh.read(chunk)
            start = index * chunk
            query = {
                "uploadId": upload_id,
                "chunks": chunks,
                "total": size,
                "chunk": index,
                "size": len(data),
                "partNumber": index + 1,
                "start": start,
                "end": start + len(data),
            }
            last_error: Exception | None = None
            for attempt in range(3):
                if cancel is not None and cancel.is_set():
                    raise BiliError("上传已取消")
                try:
                    status, content = self.request(
                        "PUT", _with_query(upload_url, query), body=data,
                        headers={**headers, "Content-Length": str(len(data))},
                        timeout=chunk_timeout(chunk),
                    )
                    if status >= 400:
                        raise BiliError("分片 %d 上传失败 HTTP %s：%s"
                                        % (index + 1, status, content[:120]))
                    with lock:
                        done["bytes"] += len(data)
                        if progress:
                            progress(done["bytes"])
                    return {"partNumber": index + 1, "eTag": "etag"}
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    time.sleep(1.0 * (attempt + 1))
            raise BiliError("分片 %d 上传失败：%s" % (index + 1, last_error))

        parts: list[dict] = []
        with ThreadPoolExecutor(max_workers=max(1, int(limit or 1))) as pool:
            futures = [pool.submit(send_part, i) for i in range(chunks)]
            try:
                for fut in as_completed(futures):
                    parts.append(fut.result())
            except Exception:
                for fut in futures:
                    fut.cancel()
                raise
        parts.sort(key=lambda p: p["partNumber"])

        complete_url = _with_query(upload_url, {
            "name": filename,
            "uploadId": upload_id,
            "biz_id": biz_id,
            "output": "json",
            "profile": UPOS_PROFILE,
        })
        ret = self._json("POST", complete_url, body={"parts": parts},
                         headers={**headers, "Content-Type": "application/json"}, timeout=60)
        if ret.get("OK") != 1:
            raise BiliError("合并分片失败：%s" % ret)
        stem = os.path.splitext(os.path.basename(upos_uri))[0]
        if not stem:
            raise BiliError("UPOS 响应缺少文件名：%s" % upos_uri)
        return {"filename": stem, "title": None, "desc": ""}

    # ---- 封面 / 提交 ----
    def cover_up(self, data: bytes, lang: str | None = None) -> str:
        lang = normalize_lang(lang)
        csrf = self.csrf or self.cookies.get("bili_jct", "")
        if not csrf:
            raise BiliError("缺少 bili_jct（csrf）Cookie")
        url = _with_query(
            _url(MEMBER_BASE, "/x/vu/web/cover/up"),
            cover_query(lang, int(time.time() * 1000), csrf),
        )
        resp = self._json(
            "POST", url, body=build_cover_form(data, csrf),
            headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=120,
        )
        if resp.get("code") != 0 or not (resp.get("data") or {}).get("url"):
            raise BiliError("封面上传失败：%s" % (resp.get("message") or resp))
        return resp["data"]["url"]

    # 兼容旧调用名
    cover_up_for = cover_up

    def submit_web(self, meta: dict, videos: list[dict]) -> dict:
        lang = normalize_lang(meta.get("lang"))
        csrf = self.csrf or self.cookies.get("bili_jct", "")
        if not csrf:
            raise BiliError("缺少 bili_jct（csrf）Cookie")
        ts = int(time.time() * 1000)
        url = _with_query(_url(MEMBER_BASE, "/x/vu/web/add/v3"), submit_query(lang, ts, csrf))
        payload = build_submit_payload(meta, videos)
        if lang:
            payload["csrf"] = csrf
        resp = self._json(
            "POST", url, body=payload,
            headers={"Content-Type": "application/json"}, timeout=60,
        )
        if resp.get("code") != 0:
            raise BiliError(resp.get("message") or "投稿失败", resp.get("code"))
        return resp.get("data") or {}

    # ---- 稿件管理 / 编辑 / 合集 ----
    def view_archive(self, bvid: str | None = None, aid: int | None = None,
                     lang: str | None = None) -> dict:
        params: list[tuple[str, str]] = [("topic_grey", "1")]
        if bvid:
            params.append(("bvid", bvid))
        elif aid:
            params.append(("aid", str(aid)))
        lang = normalize_lang(lang)
        if lang:
            params.append(("lang", pre_lang(lang)))
            params.extend(locale_query(lang))
        params.append(("t", str(int(time.time() * 1000))))
        url = _with_query(_url(MEMBER_BASE, "/x/vupre/web/archive/view"), params)
        resp = self._json("GET", url)
        if resp.get("code") != 0:
            raise BiliError(resp.get("message") or "获取稿件信息失败", resp.get("code"))
        return resp

    def list_archives(self, status: str = "is_pubing,pubed,not_pubed", pn: int = 1,
                      ps: int = 10, client_type: int | None = None,
                      keyword: str | None = None, order: str | None = None) -> dict:
        # 视频管理页（article 路由）用的 interactive=1；interactive=2 是图文，会返回 0 条
        params: list[tuple[str, str]] = [("status", status), ("pn", str(pn)), ("ps", str(ps)),
                                         ("coop", "1"), ("interactive", "1")]
        if client_type in (1, 2):
            params.append(("client_type", str(client_type)))
        if keyword:
            params.append(("keyword", keyword))
        if order:
            params.append(("order", order))
        params.extend(locale_query("zh-Hans"))
        params.append(("t", str(int(time.time() * 1000))))
        url = _with_query(_url(MEMBER_BASE, "/x/web/archives"), params)
        resp = self._json("GET", url)
        if resp.get("code") != 0:
            raise BiliError(resp.get("message") or "获取稿件列表失败", resp.get("code"))
        return resp

    def edit_web(self, bvid: str, changes: dict, lang: str | None = None,
                 source_global: bool | None = None) -> dict:
        """编辑已有稿件：先查 archive/view，按真实编辑页的字段构造请求并提交。

        按稿件来源选择客户端标识（可由调用方传入 source_global 提示，避免先发
        一个必 266008 的错误组合被计入限流）：国内稿件 web_cn、Global 稿件 web_i。
        一种组合报 266008（版本不支持）时才换另一种组合重试。
        """
        view = self.view_archive(bvid=bvid, lang=lang)
        payload = build_edit_payload(view, changes)
        csrf = self.csrf or self.cookies.get("bili_jct", "")
        if not csrf:
            raise BiliError("缺少 bili_jct（csrf）Cookie")
        archive = (view.get("data") or {}).get("archive") or {}
        if source_global is None:
            source_global = bool(archive.get("is_from_white_version"))
        if source_global:
            combos = [("en", "web_i", UPLOAD_SPMID), ("zh-Hans", "web_cn", "0.0")]
        else:
            combos = [("zh-Hans", "web_cn", "0.0"), ("en", "web_i", UPLOAD_SPMID)]
        explicit = normalize_lang(lang)
        if explicit:
            combos = [(explicit, combos[0][1], combos[0][2])] + \
                     [c for c in combos if c[1] != combos[0][1]]
        last_err: BiliError | None = None
        for use_lang, mobi_app, spmid in combos:
            ts = int(time.time() * 1000)
            query = edit_query(use_lang, ts, csrf, mobi_app=mobi_app, spmid=spmid)
            url = _with_query(_url(MEMBER_BASE, "/x/vu/web/edit"), query)
            resp = self._json(
                "POST", url, body=payload,
                headers={
                    "Content-Type": "application/json",
                    "Origin": "https://member.bilibili.com",
                    "Referer": "https://member.bilibili.com/platform/upload/video/frame",
                },
                timeout=60,
            )
            if resp.get("code") == 0:
                return resp.get("data") or {}
            last_err = BiliError(resp.get("message") or "稿件编辑失败", resp.get("code"))
            if resp.get("code") != 266008:
                break
        if last_err and last_err.code == 21540:
            raise BiliError("保存过于频繁（B 站限流 21540），请等 1~2 分钟后再试，不要连续点击保存", 21540)
        if last_err and last_err.code == 266008:
            msg = "当前版本不支持编辑该稿件（code 266008），请确认稿件来源与投稿区版本"
            raise BiliError(msg, 266008)
        raise last_err if last_err else BiliError("稿件编辑失败")

    def list_seasons(self, pn: int = 1, ps: int = 50) -> list[dict]:
        url = _with_query(_url(MEMBER_BASE, "/x2/creative/web/seasons"), {
            "pn": pn, "ps": ps, "order": "desc", "sort": "mtime", "filter": 1,
            "t": int(time.time() * 1000),
        })
        resp = self._json("GET", url)
        if resp.get("code") != 0:
            raise BiliError(resp.get("message") or "获取合集列表失败", resp.get("code"))
        result = []
        for entry in (resp.get("data") or {}).get("seasons") or []:
            sea = entry.get("season") or {}
            sections = []
            for sec in ((entry.get("sections") or {}).get("sections") or []):
                sections.append({
                    "id": int(sec.get("id") or 0),
                    "title": sec.get("title") or "正片",
                    "ep_count": int(sec.get("epCount") or 0),
                })
            result.append({
                "id": int(sea.get("id") or 0),
                "title": sea.get("title") or "",
                "desc": sea.get("desc") or "",
                "cover": sea.get("cover") or "",
                "is_pay": bool(sea.get("is_pay")),
                "ep_count": sum(int(s["ep_count"]) for s in sections) or int(sea.get("ep_num") or 0),
                "mtime": int(sea.get("mtime") or 0),
                "sections": sections,
            })
        return result

    def season_state(self, aids: list[int]) -> dict:
        """查询稿件能否加入合集；ep_audits[aid].code==0 时给出可用的 cid。"""
        url = _with_query(_url(MEMBER_BASE, "/x2/creative/web/season/section/episode/verify/batch"), {
            "aids": ",".join(str(a) for a in aids),
            "t": int(time.time() * 1000),
        })
        resp = self._json("GET", url)
        if resp.get("code") != 0:
            raise BiliError(resp.get("message") or "查询合集状态失败", resp.get("code"))
        return (resp.get("data") or {}).get("ep_audits") or {}

    def add_to_season(self, aid: int, cid: int, section_id: int, title: str,
                      charging_pay: int = 0, member_first: int = 0) -> dict:
        csrf = self.csrf or self.cookies.get("bili_jct", "")
        if not csrf:
            raise BiliError("缺少 bili_jct（csrf）Cookie")
        url = _with_query(_url(MEMBER_BASE, "/x2/creative/web/season/section/episodes/add"), {
            "csrf": csrf, "t": int(time.time() * 1000),
        })
        body = {
            "sectionId": int(section_id),
            "episodes": [{
                "title": title,
                "aid": int(aid),
                "cid": int(cid),
                "charging_pay": int(charging_pay),
                "member_first": int(member_first),
            }],
        }
        resp = self._json("POST", url, body=body, headers={"Content-Type": "application/json"}, timeout=30)
        if resp.get("code") != 0:
            raise BiliError(resp.get("message") or "加入合集失败", resp.get("code"))
        return resp.get("data") or {}


# ---------------------------------------------------------------------------
# 投稿任务（供 Web API 后台线程调用）
# ---------------------------------------------------------------------------

def run_upload_job(
    client: BiliClient,
    meta: dict,
    files: list[dict],
    *,
    limit: int = 3,
    chunk_size: int | None = None,
    cover_bytes: bytes | None = None,
    progress=None,
    cancel: threading.Event | None = None,
) -> dict:
    """files: [{"path": ..., "title": ...}]；meta 见 build_submit_payload。

    progress(info: dict) 会被多次调用：
        {"stage": str, "percent": 0-100, "detail": str}
    """
    if not files:
        raise BiliError("请先选择要上传的视频文件")

    def emit(stage: str, percent: float, detail: str = ""):
        if progress:
            progress({"stage": stage, "percent": round(max(0.0, min(100.0, percent)), 1),
                      "detail": detail})

    emit("准备上传", 0, "正在检测最快上传线路…")
    line = client.probe_line()
    line_query = line["query"]
    line_note = ("最快线路 %.0f ms" % (line["cost"] * 1000)) if line.get("cost") is not None else "默认线路"

    sizes = [os.path.getsize(f["path"]) for f in files]
    total_bytes = sum(sizes) or 1
    uploaded_before = 0
    videos: list[dict] = []
    for idx, item in enumerate(files):
        name = os.path.basename(item["path"])
        emit("上传视频 %d/%d" % (idx + 1, len(files)), 2 + 86 * uploaded_before / total_bytes,
             "%s · %s" % (name, line_note))
        base_bytes = uploaded_before

        def on_bytes(done_bytes: int, base=base_bytes):
            emit("上传视频 %d/%d" % (idx + 1, len(files)),
                 2 + 86 * (base + done_bytes) / total_bytes, name)

        video = client.upload_video(
            item["path"], line_query, limit=limit, chunk_size=chunk_size,
            progress=on_bytes, cancel=cancel,
        )
        uploaded_before += sizes[idx]
        title = (item.get("title") or "").strip()
        if not title:
            title = os.path.splitext(name)[0]
        video["title"] = title[:80]
        videos.append(video)
        emit("上传视频 %d/%d" % (idx + 1, len(files)),
             2 + 86 * uploaded_before / total_bytes, name + " 完成")

    if cover_bytes:
        emit("上传封面", 90, "")
        cover_url = client.cover_up(cover_bytes, meta.get("lang"))
        meta = {**meta, "cover": cover_url}

    emit("提交稿件", 95, "")
    result = client.submit_web(meta, videos)
    # 新建投稿时选择了合集：提交成功后用独立接口把稿件加入对应小节
    try:
        section_id = int(meta.get("section_id") or 0)
    except (TypeError, ValueError):
        section_id = 0
    if section_id and result.get("aid"):
        emit("加入合集", 98, "")
        try:
            aid = int(result["aid"])
            audit = (client.season_state([aid]) or {}).get(str(aid)) or {}
            if audit.get("code") not in (0, None):
                raise BiliError(audit.get("msg") or "加入合集失败", audit.get("code"))
            client.add_to_season(
                aid, int(audit.get("cid") or 0), section_id,
                meta.get("title") or "", int(meta.get("charging_pay") or 0),
                0,
            )
        except Exception as exc:  # noqa: BLE001
            # 稿件本身已经提交成功，合集失败只作为附注返回
            result = {**result, "season_error": getattr(exc, "message", None) or str(exc)}
    emit("投稿完成", 100, result.get("bvid") or "")
    return {"result": result, "videos": videos}


class MockBiliClient(BiliClient):
    """`--mock` 演示模式：不访问 B 站，供 UI 预览与前端自动化测试。"""

    MOCK_TYPES = [
        {"id": 1, "name": "动画", "children": [
            {"id": 24, "name": "MAD·AMV", "descr": "具有一定创作度的动音混合视频"},
            {"id": 25, "name": "MMD·3D", "descr": "使用MMD技术或其他3D技术制作的作品"},
            {"id": 47, "name": "短片·手书·配音", "descr": ""},
        ]},
        {"id": 4, "name": "游戏", "children": [
            {"id": 17, "name": "单机游戏", "descr": ""},
            {"id": 171, "name": "电子竞技", "descr": ""},
            {"id": 172, "name": "手机游戏", "descr": ""},
        ]},
        {"id": 36, "name": "知识", "children": [
            {"id": 201, "name": "科学科普", "descr": ""},
            {"id": 124, "name": "社科·法律·心理", "descr": ""},
            {"id": 228, "name": "人文历史", "descr": ""},
        ]},
        {"id": 188, "name": "科技", "children": [
            {"id": 95, "name": "数码", "descr": "手机、电脑、相机等数码产品"},
            {"id": 230, "name": "软件应用", "descr": ""},
            {"id": 231, "name": "计算机技术", "descr": ""},
        ]},
        {"id": 160, "name": "生活", "children": [
            {"id": 21, "name": "日常", "descr": ""},
            {"id": 161, "name": "手工", "descr": ""},
            {"id": 162, "name": "绘画", "descr": ""},
        ]},
        {"id": 211, "name": "美食", "children": [
            {"id": 76, "name": "美食制作", "descr": ""},
            {"id": 212, "name": "美食侦探", "descr": ""},
        ]},
    ]

    def nav(self) -> dict:
        return {"logged_in": True, "uname": "示例UP主", "mid": 10086,
                "face": "", "mock": True}

    def archive_pre(self, lang: str | None = None) -> dict:
        time.sleep(0.25)
        return {"code": 0, "message": "0",
                "data": {"typelist": self.MOCK_TYPES, "mock": True}}

    def probe_line(self) -> dict:
        return {"query": DEFAULT_LINE_QUERY, "cost": 0.018, "probed": True}

    def upload_video(self, file_path, line_query=DEFAULT_LINE_QUERY, *, limit=3,
                     chunk_size=None, progress=None, cancel=None) -> dict:
        size = os.path.getsize(file_path) or 1
        steps = 24
        for i in range(1, steps + 1):
            if cancel is not None and cancel.is_set():
                raise BiliError("上传已取消")
            time.sleep(0.05)
            if progress:
                progress(int(size * i / steps))
        stem = os.path.splitext(os.path.basename(file_path))[0]
        return {"filename": stem, "title": None, "desc": ""}

    def cover_up(self, data: bytes, lang: str | None = None) -> str:
        time.sleep(0.25)
        return "https://i0.hdslb.com/bfs/archive/mock_cover_%s.jpg" % uuid.uuid4().hex[:8]

    def submit_web(self, meta: dict, videos: list[dict]) -> dict:
        time.sleep(0.5)
        return {"aid": 113000000000000 + int(time.time()) % 100000,
                "bvid": "BV1Mock" + uuid.uuid4().hex[:6].upper(), "mock": True}

    # ---- 演示模式：稿件管理 / 合集 ----
    MOCK_SEASONS = [
        {"id": 9490026, "title": "Frosted", "desc": "演示合集 · Frosted",
         "cover": "", "is_pay": False, "ep_count": 2, "mtime": 1797609604,
         "sections": [{"id": 10630330, "title": "正片", "ep_count": 2}]},
        {"id": 8976413, "title": "HeartlessHorizon", "desc": "演示合集 · 多小节",
         "cover": "", "is_pay": False, "ep_count": 3, "mtime": 1797500000,
         "sections": [{"id": 10014487, "title": "正片", "ep_count": 2},
                      {"id": 10014488, "title": "花絮", "ep_count": 1}]},
    ]

    _mock_state = None

    def _mock_archives(self):
        if MockBiliClient._mock_state is None:
            MockBiliClient._mock_state = [
            {"aid": 117812764870506, "bvid": "BV1MockGlobal", "title": "【示例】57分钟带你了解 Unstable SMP 的完整故事",
             "cover": "", "desc": "演示模式：投稿来自 bilibili Global 的稿件，可体验预览、编辑与加入合集。",
             "tag": "Minecraft,UnstableSMP", "tid": 21, "human_type2": {"id": -1, "name": ""},
             "state": -50, "state_desc": "稿件仅自己可见", "duration": 6858, "ctime": 1797680234,
             "is_only_self": 1, "copyright": 2, "source": "https://www.youtube.com/watch?v=demo",
             "no_reprint": 0, "dynamic_video": 0, "dynamic": "", "no_disturbance": 0,
             "is_from_white_version": True, "charging_pay": 0, "mission_id": 0,
             "creation_statement": {"id": -2, "content": "内容为转载"},
             "videos": [{"filename": "mock_v1", "title": "机翻双语", "desc": "", "cid": 44587418791},
                        {"filename": "mock_v2", "title": "生肉", "desc": "", "cid": 44587614815}],
             "stat": {"view": 0, "like": 0, "coin": 0, "favorite": 0, "reply": 0, "danmaku": 0, "share": 0},
             "typename": "日常", "parent_tname": "生活", "in_season": False},
            {"aid": 117806423082201, "bvid": "BV1MockDomestic1", "title": "【示例】我假装是 ParrotX2 骗过了一个 Minecraft",
             "cover": "", "desc": "演示模式：投稿来自哔哩哔哩的稿件。",
             "tag": "双语,短片,我的世界", "tid": 17, "human_type2": {"id": 1008, "name": "游戏"},
             "state": 0, "state_desc": "开放浏览", "duration": 3800, "ctime": 1797583577,
             "is_only_self": 0, "copyright": 2, "source": "https://www.youtube.com/watch?v=demo2",
             "no_reprint": 0, "dynamic_video": 0, "dynamic": "", "no_disturbance": 0,
             "is_from_white_version": False, "charging_pay": 0, "mission_id": 0,
             "creation_statement": {"id": -2, "content": "内容为转载"},
             "videos": [{"filename": "mock_v3", "title": "P1", "desc": "", "cid": 44553799857}],
             "stat": {"view": 2450, "like": 97, "coin": 21, "favorite": 11, "reply": 79, "danmaku": 5, "share": 3},
             "typename": "单机游戏", "parent_tname": "游戏", "in_season": True},
            {"aid": 117806054047811, "bvid": "BV1MockDomestic2", "title": "【示例】永远不要邀请陷阱师到你的 Minecraft 服务器",
             "cover": "", "desc": "演示模式：投稿来自哔哩哔哩的稿件。",
             "tag": "双语,我的世界", "tid": 17, "human_type2": {"id": 1008, "name": "游戏"},
             "state": 0, "state_desc": "开放浏览", "duration": 28798, "ctime": 1797577795,
             "is_only_self": 0, "copyright": 2, "source": "https://www.youtube.com/watch?v=demo3",
             "no_reprint": 0, "dynamic_video": 0, "dynamic": "", "no_disturbance": 0,
             "is_from_white_version": False, "charging_pay": 0, "mission_id": 0,
             "creation_statement": {"id": -2, "content": "内容为转载"},
             "videos": [{"filename": "mock_v4", "title": "P1", "desc": "", "cid": 44500000001}],
             "stat": {"view": 2679, "like": 216, "coin": 24, "favorite": 29, "reply": 242, "danmaku": 12, "share": 14},
             "typename": "单机游戏", "parent_tname": "游戏", "in_season": True},
            ]
        return MockBiliClient._mock_state

    def list_archives(self, status="is_pubing,pubed,not_pubed", pn=1, ps=10,
                      client_type=None, keyword=None, order=None) -> dict:
        time.sleep(0.2)
        wanted = set(status.split(","))

        def bucket(state: int) -> str:
            if state in (-60, -6, -30):
                return "is_pubing"
            if state in (0, -50, 1):
                return "pubed"
            return "not_pubed"

        items = []
        for arc in self._mock_archives():
            if client_type in (1, 2):
                if (client_type == 2) != bool(arc["is_from_white_version"]):
                    continue
            if bucket(int(arc["state"])) not in wanted:
                continue
            if keyword and keyword.lower() not in arc["title"].lower():
                continue
            items.append({"Archive": dict(arc), "stat": dict(arc["stat"]),
                          "typename": arc["typename"], "parent_tname": arc["parent_tname"]})
        total = len(items)
        start = (max(1, pn) - 1) * ps
        page_items = items[start:start + ps]
        return {"code": 0, "data": {"arc_audits": page_items,
                                    "page": {"pn": pn, "ps": ps, "count": total}}}

    def view_archive(self, bvid=None, aid=None, lang=None) -> dict:
        time.sleep(0.2)
        for arc in self._mock_archives():
            if (bvid and arc["bvid"] == bvid) or (aid and arc["aid"] == int(aid)):
                data = {
                    "archive": dict(arc),
                    "videos": [dict(v) for v in arc["videos"]],
                    "no_disturbance": arc.get("no_disturbance", 0),
                    "in_season": bool(arc.get("in_season")),
                    "add_season": 1,
                    "space_hidden": 2,
                    "show_space_hidden": True,
                    "watermark": {"state": 0},
                    "can_edit_delay": False,
                }
                return {"code": 0, "data": data}
        raise BiliError("稿件不存在", -404)

    def edit_web(self, bvid: str, changes: dict, lang=None, source_global=None) -> dict:
        time.sleep(0.5)
        for arc in self._mock_archives():
            if arc["bvid"] == bvid:
                for key in ("title", "desc", "tag", "copyright", "source", "dynamic",
                            "is_only_self", "no_reprint", "dynamic_video", "no_disturbance",
                            "tid", "human_type2"):
                    if key in changes and changes[key] is not None:
                        arc[key] = changes[key]
                if changes.get("cover"):
                    arc["cover"] = changes["cover"]
                return {"aid": arc["aid"], "bvid": bvid, "mock": True}
        raise BiliError("稿件不存在", -404)

    def list_seasons(self, pn=1, ps=50) -> list[dict]:
        time.sleep(0.2)
        return [dict(s) for s in self.MOCK_SEASONS]

    def season_state(self, aids: list[int]) -> dict:
        out = {}
        for aid in aids:
            out[str(aid)] = {"aid": int(aid), "cid": 44587418791, "code": 0, "msg": ""}
        return out

    def add_to_season(self, aid, cid, section_id, title, charging_pay=0, member_first=0) -> dict:
        time.sleep(0.4)
        for arc in self._mock_archives():
            if int(arc["aid"]) == int(aid):
                arc["in_season"] = True
        return {"mock": True}
