"""bilibili 投稿器 Web 服务（Python 标准库，无第三方依赖）。

启动：
    python app.py                 # 默认 http://127.0.0.1:8765
    python app.py --cookies ../biliup/cookies.json
    python app.py --mock          # 演示模式：不访问 B 站，不真正投稿

浏览器打开的页面会调用本服务的 /api/* 接口，由 bili.py 完成上传与投稿。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import parse

import native_dialog

from bili import (
    BiliClient,
    BiliError,
    MockBiliClient,
    cookies_valid,
    normalize_lang,
    parse_cookies,
    run_upload_job,
)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
UPLOAD_DIR = os.path.join(APP_DIR, "uploads")
SESSION_FILE = os.path.join(APP_DIR, "session_cookies.json")

LOCK = threading.Lock()
STATE: dict = {"cookies": {}, "source": "", "mock": False, "cookies_path": ""}
TOKENS: dict[str, dict] = {}
# 封面上传缓存：同一份图片（按内容哈希）只上传一次，重试保存时复用已上传的 URL，
# 避免反复调 cover/up 触发 B 站限流
COVER_CACHE: dict[str, str] = {}
COVER_CACHE_LOCK = threading.Lock()
JOBS: dict[str, dict] = {}

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def make_client() -> BiliClient:
    cls = MockBiliClient if STATE["mock"] else BiliClient
    return cls(STATE["cookies"])


def status_payload() -> dict:
    client = make_client()
    try:
        info = client.nav()
    except Exception as exc:  # noqa: BLE001
        info = {"logged_in": False, "message": "检查登录状态失败：%s" % exc}
    info.update({
        "mock": STATE["mock"],
        "has_cookies": cookies_valid(STATE["cookies"]),
        "cookie_source": STATE["source"],
        "max_upload_mb": None,
    })
    return info


def load_initial_cookies(args) -> None:
    candidates = []
    if args.cookies:
        candidates.append((args.cookies, "参数 --cookies"))
    if os.environ.get("BILI_COOKIES"):
        candidates.append((os.environ["BILI_COOKIES"], "环境变量 BILI_COOKIES"))
    candidates += [
        (SESSION_FILE, "已保存的登录凭据"),
        (os.path.join(APP_DIR, "cookies.json"), "cookies.json"),
        (os.path.join(APP_DIR, "..", "biliup", "cookies.json"), "biliup/cookies.json"),
        (os.path.join(APP_DIR, "..", "cookies.json"), "../cookies.json"),
    ]
    for path, source in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                text = fh.read()
            cookies = parse_cookies(text)
        except Exception:  # noqa: BLE001
            continue
        if cookies_valid(cookies):
            STATE["cookies"] = cookies
            STATE["source"] = "%s（%s）" % (source, os.path.basename(path))
            STATE["cookies_path"] = path
            return


def save_session_cookies() -> None:
    try:
        with open(SESSION_FILE, "w", encoding="utf-8") as fh:
            json.dump({"cookie_info": {"cookies": [
                {"name": k, "value": v} for k, v in STATE["cookies"].items()
            ]}}, fh, ensure_ascii=False, indent=1)
    except OSError:
        pass


def extract_pre_meta(raw_data: dict) -> dict:
    """从 archive/pre 响应里提取账号级的投稿限制与配置。"""
    data = raw_data.get("data") if isinstance(raw_data, dict) else None
    if not isinstance(data, dict):
        return {}
    myinfo = data.get("myinfo") or {}
    identify = myinfo.get("identify_check") or {}
    meta = {
        "type_mode": data.get("type_mode"),
        "identify_check": {
            "code": identify.get("code") or 0,
            "msg": identify.get("msg") or "",
        },
    }
    for key in ("deftime", "deftime_end", "deftime_msg"):
        if key in myinfo:
            meta[key] = myinfo[key]
    return meta


def normalize_typelist(raw_data: dict) -> list[dict]:
    data = raw_data.get("data") if isinstance(raw_data, dict) else None
    if not isinstance(data, dict):
        return []
    raw = data.get("typelist") or []
    result = []
    for parent in raw:
        if not isinstance(parent, dict):
            continue
        pid = parent.get("id", parent.get("typeid"))
        children = []
        for child in parent.get("children") or []:
            if not isinstance(child, dict):
                continue
            cid = child.get("id", child.get("tid"))
            try:
                cid = int(cid)
            except (TypeError, ValueError):
                continue
            children.append({
                "id": cid,
                "name": str(child.get("name") or ""),
                "descr": str(child.get("descr") or child.get("description") or ""),
            })
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            pid = len(result)
        result.append({
            "id": pid,
            "name": str(parent.get("name") or ""),
            "children": children,
        })
    return result


def normalize_human_types(items: list) -> list[dict]:
    """归一化 `/x/vupre/web/archive/human/type2/list` 的 type_list。"""
    result = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            result.append({"id": int(item.get("id")), "name": str(item.get("name") or "")})
        except (TypeError, ValueError):
            continue
    return result


def normalize_archive_item(item: dict) -> dict | None:
    arc = item.get("Archive") or {}
    if not isinstance(arc, dict) or not arc.get("aid"):
        return None
    stat = item.get("stat") or {}
    return {
        "aid": int(arc.get("aid") or 0),
        "bvid": arc.get("bvid") or "",
        "title": arc.get("title") or "",
        "cover": arc.get("cover") or "",
        "desc": arc.get("desc") or "",
        "tag": arc.get("tag") or "",
        "tid": arc.get("tid"),
        "typename": item.get("typename") or "",
        "parent_tname": item.get("parent_tname") or "",
        "duration": int(arc.get("duration") or 0),
        "ctime": int(arc.get("ctime") or 0),
        "state": arc.get("state"),
        "state_desc": arc.get("state_desc") or "",
        "is_only_self": int(arc.get("is_only_self") or 0),
        "copyright": int(arc.get("copyright") or 1),
        "source_global": bool(arc.get("is_from_white_version")),
        "views": int(stat.get("view") or 0),
        "likes": int(stat.get("like") or 0),
        "coin": int(stat.get("coin") or 0),
        "favorite": int(stat.get("favorite") or stat.get("fav") or 0),
        "reply": int(stat.get("reply") or 0),
        "danmaku": int(stat.get("danmaku") or 0),
        "videos_count": len(item.get("Videos") or []),
    }


def clean_edit_changes(raw: dict, lang: str | None) -> dict:
    """校验 /api/archive/edit 的 changes，只保留允许修改的字段。"""
    if not isinstance(raw, dict) or not raw:
        raise ApiError("没有需要修改的内容")
    changes: dict = {}
    if "title" in raw:
        title = str(raw["title"] or "").strip()
        if not title:
            raise ApiError("标题不能为空")
        if len(title) > 80:
            raise ApiError("标题不能超过 80 个字")
        changes["title"] = title
    if "desc" in raw:
        desc = str(raw["desc"] or "")
        if len(desc) > 2000:
            raise ApiError("简介不能超过 2000 个字")
        changes["desc"] = desc
    if "tag" in raw:
        value = raw["tag"]
        tags = [str(t).strip() for t in value if str(t).strip()] if isinstance(value, list) else \
            [t.strip() for t in str(value or "").replace("，", ",").split(",") if t.strip()]
        if not tags:
            raise ApiError("至少填写一个标签")
        if len(tags) > 12:
            raise ApiError("标签最多 12 个")
        if any(len(t) > 20 for t in tags):
            raise ApiError("单个标签不能超过 20 个字")
        changes["tag"] = ",".join(tags)
    if "copyright" in raw:
        copyright_ = int(raw.get("copyright") or 1)
        if copyright_ not in (1, 2):
            raise ApiError("版权类型只能是自制或转载")
        changes["copyright"] = copyright_
    if "source" in raw:
        changes["source"] = str(raw.get("source") or "").strip()
    if changes.get("copyright") == 2 and not changes.get("source", ""):
        raise ApiError("转载稿件必须填写转载来源")
    if changes.get("copyright") == 1:
        changes["source"] = ""
    if "dynamic" in raw:
        dynamic = str(raw.get("dynamic") or "")
        if len(dynamic) > 233:
            raise ApiError("空间动态不能超过 233 字")
        changes["dynamic"] = dynamic
    for key in ("is_only_self", "no_reprint", "no_disturbance", "dynamic_video"):
        if key in raw:
            changes[key] = 1 if raw.get(key) in (1, "1", True, "true", "on") else 0
    if "tid" in raw and raw.get("tid") not in (None, "", 0, "0"):
        changes["tid"] = int(raw["tid"])
    if "human_type2" in raw and raw.get("human_type2") not in (None, ""):
        changes["human_type2"] = int(raw["human_type2"])
    if isinstance(raw.get("creation_statement"), dict) and raw["creation_statement"].get("id") is not None:
        changes["creation_statement"] = {"id": int(raw["creation_statement"]["id"])}
    if "dolby" in raw:
        changes["dolby"] = 1 if raw.get("dolby") in (1, "1", True, "true") else 0
    if "lossless_music" in raw:
        changes["lossless_music"] = 1 if raw.get("lossless_music") in (1, "1", True, "true") else 0
    return changes


def safe_filename(name: str) -> str:
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    name = "".join(ch for ch in name if ch not in '\x00"<>|:*?')
    return name[:180] or "video.mp4"


def decode_cover(data_url: str | None) -> bytes | None:
    if not data_url:
        return None
    if "," in data_url and data_url.startswith("data:"):
        _, encoded = data_url.split(",", 1)
    else:
        encoded = data_url
    try:
        data = base64.b64decode(encoded, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise ApiError("封面图片数据无法解析：%s" % exc)
    if len(data) > 20 * 1024 * 1024:
        raise ApiError("封面图片不能超过 20MB")
    return data


def validate_submit(body: dict) -> tuple[dict, list[dict], bytes | None, int, int | None]:
    if not STATE["mock"] and not cookies_valid(STATE["cookies"]):
        raise ApiError("尚未登录：请先配置包含 SESSDATA 与 bili_jct 的 Cookie", 401)

    raw_meta = body.get("meta") or {}
    if not isinstance(raw_meta, dict):
        raise ApiError("meta 格式错误")
    meta = dict(raw_meta)
    lang = normalize_lang(meta.get("lang"))
    meta["lang"] = lang

    title = (meta.get("title") or "").strip()
    if not title:
        raise ApiError("请填写稿件标题")
    if len(title) > 80:
        raise ApiError("标题不能超过 80 个字")
    meta["title"] = title
    desc = meta.get("desc") or ""
    if len(desc) > 2000:
        raise ApiError("简介不能超过 2000 个字")

    tag_raw = meta.get("tag") or ""
    if isinstance(tag_raw, list):
        tags = [str(t).strip() for t in tag_raw if str(t).strip()]
    else:
        tags = [t.strip() for t in str(tag_raw).replace("，", ",").split(",") if t.strip()]
    if len(tags) > 12:
        raise ApiError("标签最多 12 个")
    if any(len(t) > 20 for t in tags):
        raise ApiError("单个标签不能超过 20 个字")
    meta["tag"] = ",".join(tags)
    if lang and not tags:
        raise ApiError("海外投稿区（/%s/）要求至少填写一个标签" % lang)

    try:
        tid = int(meta.get("tid") or 0)
    except (TypeError, ValueError):
        raise ApiError("分区 ID 必须是数字")
    meta["tid"] = tid

    # 新版分区（type_mode=2）：实测真实账号的 archive/pre 返回 type_mode=2，
    # 国内投稿需从 human/type2/list 选 human_type2；海外投稿不要求，默认 -1。
    try:
        type_mode = int(meta.get("type_mode") or 0)
    except (TypeError, ValueError):
        type_mode = 0
    meta["type_mode"] = type_mode
    raw_human = meta.get("human_type2")
    human_type2 = None
    if raw_human not in (None, "", 0, "0"):
        try:
            human_type2 = int(raw_human)
        except (TypeError, ValueError):
            raise ApiError("human_type2 必须是数字")
    if type_mode:
        meta["human_type2"] = human_type2 if human_type2 is not None else -1
        if not lang and (human_type2 is None or human_type2 <= 0):
            raise ApiError("请选择视频类型（新版分区 human_type2）")
        if meta["tid"] <= 0:
            meta["tid"] = 21
    else:
        meta["human_type2"] = 0
        if not lang and tid <= 0:
            raise ApiError("请选择视频分区（或改选海外投稿区）")

    for key in ("tid_v2", "mission_id"):
        value = meta.get(key)
        if value in (None, "", 0, "0"):
            meta[key] = None
        else:
            try:
                meta[key] = int(value)
            except (TypeError, ValueError):
                raise ApiError("%s 必须是数字" % key)

    copyright_ = int(meta.get("copyright") or 1)
    if copyright_ not in (1, 2):
        raise ApiError("版权类型只能是自制或转载")
    meta["copyright"] = copyright_
    if copyright_ == 2 and not (meta.get("source") or "").strip():
        raise ApiError("转载稿件必须填写转载来源")
    if copyright_ == 1:
        meta["source"] = ""

    dtime = meta.get("dtime")
    if dtime in (None, "", 0, "0"):
        meta["dtime"] = None
    else:
        try:
            dtime = int(dtime)
        except (TypeError, ValueError):
            raise ApiError("定时发布时间戳格式错误")
        now = time.time()
        # 实测账号的 archive/pre 返回 deftime_msg：距离当前时间 ≥5 分钟且 ≤15 天
        if dtime < now + 5 * 60:
            raise ApiError("定时发布时间需晚于当前时间 5 分钟以上")
        if dtime > now + 15 * 24 * 3600:
            raise ApiError("定时发布时间不能超过当前时间 15 天")
        meta["dtime"] = dtime

    extra = meta.get("extra_fields")
    if isinstance(extra, str):
        extra = extra.strip()
        if extra:
            try:
                extra = json.loads(extra)
            except json.JSONDecodeError as exc:
                raise ApiError("自定义参数不是合法 JSON：%s" % exc)
        else:
            extra = None
    if extra is not None and not isinstance(extra, dict):
        raise ApiError("自定义参数必须是 JSON 对象")
    meta["extra_fields"] = extra

    # 加入合集 / 动态视频（新建投稿可选项）
    for key in ("season_id", "section_id"):
        value = meta.get(key)
        if value in (None, "", 0, "0"):
            meta[key] = None
        else:
            try:
                meta[key] = int(value)
            except (TypeError, ValueError):
                raise ApiError("%s 必须是数字" % key)
    for key in ("no_disturbance", "dynamic_video"):
        meta[key] = 1 if meta.get(key) in (1, "1", True, "true", "on") else 0

    cover_bytes = decode_cover(meta.get("cover"))

    raw_files = body.get("files") or []
    if not raw_files:
        raise ApiError("请先选择视频文件")
    files = []
    for entry in raw_files:
        token = (entry or {}).get("token") if isinstance(entry, dict) else None
        with LOCK:
            info = TOKENS.get(token)
        if not info or not os.path.isfile(info["path"]):
            raise ApiError("视频文件已失效，请重新选择")
        name = info.get("name") or os.path.basename(info["path"])
        part_title = ((entry or {}).get("title") or "").strip()
        if not part_title:
            # 转存后的临时文件名带 token 前缀，分 P 标题必须用原始文件名，不能用临时路径的 stem
            part_title = os.path.splitext(name)[0]
        files.append({"path": info["path"], "title": part_title[:80]})

    try:
        limit = max(1, min(16, int(body.get("limit") or 3)))
    except (TypeError, ValueError):
        limit = 3
    chunk_size = body.get("chunk_size")
    if chunk_size in (None, "", 0, "0"):
        chunk_size = None
    else:
        try:
            chunk_size = int(chunk_size)
        except (TypeError, ValueError):
            raise ApiError("分片大小格式错误")
        if chunk_size < 1024 * 1024:
            raise ApiError("分片大小不能小于 1 MiB")
    return meta, files, cover_bytes, limit, chunk_size


def start_job(meta, files, cover_bytes, limit, chunk_size) -> str:
    job_id = secrets.token_hex(8)
    job = {
        "id": job_id,
        "state": "running",
        "stage": "准备上传",
        "percent": 0.0,
        "detail": "",
        "error": None,
        "result": None,
        "created": time.time(),
    }
    with LOCK:
        JOBS[job_id] = job
    cancel = threading.Event()
    job["_cancel"] = cancel
    client = make_client()

    def progress(info: dict):
        with LOCK:
            job["stage"] = info.get("stage") or job["stage"]
            job["percent"] = info.get("percent", job["percent"])
            job["detail"] = info.get("detail", "")

    def worker():
        try:
            out = run_upload_job(
                client, meta, files, limit=limit, chunk_size=chunk_size,
                cover_bytes=cover_bytes, progress=progress, cancel=cancel,
            )
            with LOCK:
                job["state"] = "done"
                job["percent"] = 100.0
                job["stage"] = "投稿完成"
                job["result"] = out.get("result")
            # 投稿成功后清理浏览器转存的临时视频（本机路径添加的不动）
            for item in files:
                path = item.get("path") or ""
                if os.path.dirname(os.path.abspath(path)) == os.path.abspath(UPLOAD_DIR):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            with LOCK:
                job["state"] = "error"
                job["error"] = getattr(exc, "message", None) or str(exc)

    threading.Thread(target=worker, daemon=True, name="upload-" + job_id).start()
    return job_id


def public_job(job: dict) -> dict:
    return {k: v for k, v in job.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------
# HTTP Handler
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "bili-uploader/1.0"

    def log_message(self, fmt, *args):  # 静默访问日志
        if args and str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            sys.stderr.write("[http] " + (fmt % args) + "\n")

    # ---- helpers ----
    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, obj, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, message: str, status: int = 400):
        self._json({"ok": False, "error": message}, status)

    def _read_json(self, limit: int = 4 * 1024 * 1024) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > limit:
            raise ApiError("请求体过大", 413)
        raw = getattr(self, "_body_cache", None)
        if raw is None:
            raw = self.rfile.read(length)
            self._body_cache = raw
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            raise ApiError("请求体不是合法 JSON")
        if not isinstance(data, dict):
            raise ApiError("请求体必须是 JSON 对象")
        return data

    def _serve_static(self, rel_path: str):
        rel_path = rel_path.lstrip("/") or "index.html"
        full = os.path.normpath(os.path.join(STATIC_DIR, rel_path))
        if not full.startswith(STATIC_DIR + os.sep) and full != STATIC_DIR:
            return self._error("Not found", 404)
        if not os.path.isfile(full):
            return self._error("Not found", 404)
        ext = os.path.splitext(full)[1].lower()
        with open(full, "rb") as fh:
            body = fh.read()
        self._send(200, body, MIME.get(ext, "application/octet-stream"))

    # ---- routing ----
    def do_GET(self):
        parsed = parse.urlparse(self.path)
        path = parsed.path
        query = parse.parse_qs(parsed.query)
        try:
            if path == "/" or path == "/index.html":
                return self._serve_static("index.html")
            if path.startswith("/static/"):
                return self._serve_static(path[len("/static/"):])
            if path == "/api/status":
                return self._json({"ok": True, **status_payload()})
            if path == "/api/login/qrcode/poll":
                key = (query.get("key") or [""])[0]
                if not key:
                    raise ApiError("缺少 qrcode_key")
                res = BiliClient({}, timeout=20).qrcode_poll(key)
                if res["status"] == "success" and not STATE["mock"]:
                    STATE["cookies"] = res["cookies"]
                    STATE["source"] = "扫码登录"
                    save_session_cookies()
                    res["status_info"] = status_payload()
                return self._json({"ok": True, **res})
            if path == "/api/pre":
                lang = (query.get("lang") or [None])[0]
                client = make_client()
                try:
                    raw = client.archive_pre(lang)
                    meta = extract_pre_meta(raw)
                    human_types = []
                    if meta.get("type_mode"):
                        try:
                            human_types = normalize_human_types(client.human_type_list(lang))
                        except Exception:  # noqa: BLE001
                            human_types = []
                    return self._json({
                        "ok": True,
                        "lang": normalize_lang(lang),
                        "typelist": normalize_typelist(raw),
                        "meta": meta,
                        "human_types": human_types,
                        "raw": raw,
                    })
                except Exception as exc:  # noqa: BLE001
                    return self._json({"ok": False, "error": str(exc),
                                       "lang": normalize_lang(lang), "typelist": [],
                                       "meta": {}, "human_types": []})
            if path == "/api/seasons":
                client = make_client()
                return self._json({"ok": True, "seasons": client.list_seasons()})
            if path == "/api/archives":
                def _q(name, default=None):
                    return (query.get(name) or [default])[0]
                try:
                    pn = max(1, int(_q("pn", "1")))
                except ValueError:
                    pn = 1
                try:
                    ps = min(50, max(1, int(_q("ps", "10"))))
                except ValueError:
                    ps = 10
                status = _q("status") or "is_pubing,pubed,not_pubed"
                raw_type = _q("client_type")
                client_type = int(raw_type) if raw_type in ("1", "2") else None
                keyword = _q("keyword") or None
                client = make_client()
                raw = client.list_archives(status=status, pn=pn, ps=ps,
                                           client_type=client_type, keyword=keyword)
                d = raw.get("data") or {}
                items = [x for x in (normalize_archive_item(i) for i in (d.get("arc_audits") or [])) if x]
                page = d.get("page") or {}
                total = int(page.get("count") or len(items))
                return self._json({"ok": True, "items": items,
                                   "page": {"pn": pn, "ps": ps, "total": total,
                                            "pages": max(1, (total + ps - 1) // ps)}})
            if path == "/api/archive/view":
                bvid = (query.get("bvid") or [""])[0]
                if not bvid:
                    raise ApiError("缺少 bvid")
                client = make_client()
                raw = client.view_archive(bvid=bvid, lang=(query.get("lang") or [None])[0])
                data = raw.get("data") or {}
                audit = {}
                try:
                    aid = int((data.get("archive") or {}).get("aid") or 0)
                    if aid:
                        audit = (client.season_state([aid]) or {}).get(str(aid)) or {}
                except Exception:  # noqa: BLE001
                    audit = {}
                return self._json({"ok": True, "data": data, "season_state": audit})
            if path.startswith("/api/job/"):
                job_id = path[len("/api/job/"):]
                with LOCK:
                    job = JOBS.get(job_id)
                    payload = dict(job) if job else None
                if not payload:
                    return self._error("任务不存在", 404)
                return self._json({"ok": True, "job": public_job(payload)})
            return self._error("Not found", 404)
        except ApiError as exc:
            return self._error(exc.message, exc.status)
        except BiliError as exc:
            return self._json({"ok": False, "error": "%s%s" % (
                exc.message, ("（code %s）" % exc.code) if exc.code else "")}, 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._error("服务器内部错误：%s" % exc, 500)

    def do_POST(self):
        parsed = parse.urlparse(self.path)
        path = parsed.path
        query = parse.parse_qs(parsed.query)
        # 统一先消费请求体，避免未读 body 残留在 keep-alive 连接中污染下一个请求行
        self._body_cache = None
        if path != "/api/upload_video":
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self._body_cache = self.rfile.read(length)
        try:
            if path == "/api/login/qrcode":
                if STATE["mock"]:
                    return self._error("演示模式无需登录")
                data = BiliClient({}, timeout=20).qrcode_generate()
                return self._json({"ok": True, "url": data["url"], "qrcode_key": data["qrcode_key"]})
            if path == "/api/cookies":
                body = self._read_json()
                text = body.get("text") or ""
                cookies = parse_cookies(text)
                if not cookies_valid(cookies):
                    return self._error("Cookie 需同时包含 SESSDATA 与 bili_jct")
                STATE["cookies"] = cookies
                STATE["source"] = "手动配置"
                check = BiliClient(cookies).nav()
                if not check.get("logged_in"):
                    STATE["cookies"] = {}
                    STATE["source"] = ""
                    return self._error("Cookie 校验未通过：%s" % check.get("message", "未登录"))
                save_session_cookies()
                return self._json({"ok": True, **status_payload()})
            if path == "/api/logout":
                STATE["cookies"] = {}
                STATE["source"] = ""
                try:
                    os.remove(SESSION_FILE)
                except OSError:
                    pass
                return self._json({"ok": True, **status_payload()})
            if path == "/api/upload_video":
                name = safe_filename((query.get("name") or ["video.mp4"])[0])
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return self._error("缺少视频内容")
                token = secrets.token_hex(8)
                dest = os.path.join(UPLOAD_DIR, "%s_%s" % (token, name))
                remaining = length
                with open(dest, "wb") as out:
                    while remaining > 0:
                        chunk = self.rfile.read(min(1024 * 1024, remaining))
                        if not chunk:
                            break
                        out.write(chunk)
                        remaining -= len(chunk)
                if remaining != 0:
                    try:
                        os.remove(dest)
                    except OSError:
                        pass
                    return self._error("视频上传中断")
                with LOCK:
                    TOKENS[token] = {"path": dest, "name": name, "size": length}
                return self._json({"ok": True, "token": token, "name": name, "size": length})
            if path == "/api/pick-files":
                # 弹出 Windows 原生文件选择框，返回本机绝对路径（不经浏览器中转）
                body = self._read_json()
                kind = body.get("kind") or "video"
                multi = bool(body.get("multi", True))
                try:
                    paths = native_dialog.pick_files(
                        kind=kind, multiselect=multi,
                        initial_dir=body.get("initial_dir") or None,
                    )
                except Exception as exc:  # noqa: BLE001
                    return self._error("原生文件选择框不可用：%s" % exc)
                files = []
                for p in paths:
                    if os.path.isfile(p):
                        files.append({"path": os.path.abspath(p),
                                      "name": os.path.basename(p),
                                      "size": os.path.getsize(p)})
                return self._json({"ok": True, "files": files, "cancelled": not files and not paths})
            if path == "/api/pick-cover":
                # 弹出原生图片选择框，服务端读取并返回 data URL（不经浏览器中转）
                try:
                    paths = native_dialog.pick_files(kind="image", multiselect=False,
                                                     title="选择封面图片")
                except Exception as exc:  # noqa: BLE001
                    return self._error("原生文件选择框不可用：%s" % exc)
                if not paths:
                    return self._json({"ok": True, "cancelled": True})
                p = paths[0]
                try:
                    data = open(p, "rb").read()
                except OSError as exc:
                    return self._error("无法读取封面：%s" % exc)
                if len(data) > 20 * 1024 * 1024:
                    return self._error("封面图片不能超过 20MB")
                ext = os.path.splitext(p)[1].lower()
                mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                        ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}.get(ext, "image/jpeg")
                data_url = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))
                return self._json({"ok": True, "name": os.path.basename(p),
                                   "size": len(data), "data_url": data_url})
            if path == "/api/local_video":
                body = self._read_json()
                raw_path = (body.get("path") or "").strip().strip('"')
                if not raw_path or not os.path.isfile(raw_path):
                    return self._error("找不到本地文件：%s" % raw_path)
                name = os.path.basename(raw_path)
                token = secrets.token_hex(8)
                with LOCK:
                    TOKENS[token] = {"path": os.path.abspath(raw_path), "name": name,
                                     "size": os.path.getsize(raw_path)}
                return self._json({"ok": True, "token": token, "name": name,
                                   "size": os.path.getsize(raw_path)})
            if path == "/api/submit":
                body = self._read_json()
                if not STATE["mock"]:
                    if not cookies_valid(STATE["cookies"]):
                        raise ApiError("尚未登录，请在右上角粘贴有效 Cookie", 401)
                    check = make_client().nav()
                    if not check.get("logged_in"):
                        raise ApiError("登录态已失效（Cookie 被 B 站作废），请在右上角重新登录", 401)
                meta, files, cover_bytes, limit, chunk_size = validate_submit(body)
                job_id = start_job(meta, files, cover_bytes, limit, chunk_size)
                return self._json({"ok": True, "job_id": job_id})
            if path == "/api/archive/edit":
                body = self._read_json()
                if not STATE["mock"] and not cookies_valid(STATE["cookies"]):
                    raise ApiError("尚未登录", 401)
                bvid = str(body.get("bvid") or "").strip()
                if not bvid:
                    raise ApiError("缺少 bvid")
                lang = normalize_lang(body.get("lang"))
                changes = clean_edit_changes(body.get("changes") or {}, lang)
                raw_sg = body.get("source_global")
                if isinstance(raw_sg, bool):
                    source_global = raw_sg
                elif raw_sg in (0, 1, "0", "1"):
                    source_global = bool(int(raw_sg))
                else:
                    source_global = None
                cover_bytes = decode_cover(body.get("cover_data"))
                client = make_client()
                if cover_bytes:
                    key = hashlib.sha256(cover_bytes).hexdigest()
                    with COVER_CACHE_LOCK:
                        cached = COVER_CACHE.get(key)
                    if cached:
                        changes["cover"] = cached
                    else:
                        changes["cover"] = client.cover_up(cover_bytes, lang)
                        with COVER_CACHE_LOCK:
                            COVER_CACHE[key] = changes["cover"]
                data = client.edit_web(bvid, changes, lang, source_global=source_global)
                return self._json({"ok": True, "data": data})
            if path == "/api/archive/season":
                body = self._read_json()
                if not STATE["mock"] and not cookies_valid(STATE["cookies"]):
                    raise ApiError("尚未登录", 401)
                bvid = str(body.get("bvid") or "").strip()
                try:
                    section_id = int(body.get("section_id") or 0)
                except (TypeError, ValueError):
                    section_id = 0
                if not bvid or section_id <= 0:
                    raise ApiError("请选择要加入的合集小节")
                client = make_client()
                view = client.view_archive(bvid=bvid)
                arc = ((view.get("data") or {}).get("archive")) or {}
                aid = int(arc.get("aid") or 0)
                if not aid:
                    raise ApiError("未找到稿件信息")
                audit = (client.season_state([aid]) or {}).get(str(aid)) or {}
                if audit.get("code") not in (0, None):
                    raise ApiError(audit.get("msg") or "该稿件暂无法加入合集")
                cid = int(audit.get("cid") or 0)
                if cid <= 0:
                    raise ApiError("未获取到稿件 cid，无法加入合集")
                data = client.add_to_season(
                    aid, cid, section_id, arc.get("title") or "",
                    int(arc.get("charging_pay") or 0), int(arc.get("charge_2_free") or 0),
                )
                return self._json({"ok": True, "data": data})
            if path.startswith("/api/job/") and path.endswith("/cancel"):
                job_id = path[len("/api/job/"):-len("/cancel")]
                with LOCK:
                    job = JOBS.get(job_id)
                if not job:
                    return self._error("任务不存在", 404)
                cancel = job.get("_cancel")
                if cancel:
                    cancel.set()
                return self._json({"ok": True})
            return self._error("Not found", 404)
        except ApiError as exc:
            return self._error(exc.message, exc.status)
        except BiliError as exc:
            return self._json({"ok": False, "error": "%s%s" % (
                exc.message, ("（code %s）" % exc.code) if exc.code else "")}, 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._error("服务器内部错误：%s" % exc, 500)

    def do_HEAD(self):
        self.do_GET()


def keepalive_loop(stop_event: threading.Event):
    """每 10 分钟访问一次 nav，维持会话活跃并检测凭据是否失效。"""
    while not stop_event.wait(600):
        if STATE["mock"] or not cookies_valid(STATE["cookies"]):
            continue
        try:
            info = BiliClient(STATE["cookies"], timeout=20).nav()
            if not info.get("logged_in"):
                with LOCK:
                    STATE["cookies"] = {}
                    STATE["source"] = ""
                try:
                    os.remove(SESSION_FILE)
                except OSError:
                    pass
                print("[keepalive] 登录态已失效，已清除旧凭据，等待扫码重新登录", flush=True)
        except Exception:  # noqa: BLE001
            pass


def main():
    parser = argparse.ArgumentParser(description="bilibili 投稿器 Web 版")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--cookies", default="", help="cookies.json 路径（biliup 生成的或含 SESSDATA/bili_jct 的 JSON）")
    parser.add_argument("--mock", action="store_true", help="演示模式：不访问 B 站，不产生真实投稿")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    os.makedirs(STATIC_DIR, exist_ok=True)
    # 启动时清理上次残留的转存临时文件
    try:
        for entry in os.listdir(UPLOAD_DIR):
            full = os.path.join(UPLOAD_DIR, entry)
            if os.path.isfile(full):
                os.remove(full)
    except OSError:
        pass
    STATE["mock"] = bool(args.mock)
    if not args.mock:
        load_initial_cookies(args)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    url = "http://%s:%d/" % (args.host, args.port)
    mode = "（演示 mock 模式）" if args.mock else ""
    print("bilibili 投稿器已启动%s：%s" % (mode, url), flush=True)
    if STATE["cookies"]:
        print("已加载登录凭据：%s" % STATE["source"], flush=True)
    elif not args.mock:
        print("尚未登录：打开页面后在右上角粘贴 Cookie 或 cookies.json 路径。", flush=True)
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    stop_keepalive = threading.Event()
    threading.Thread(target=keepalive_loop, args=(stop_keepalive,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        stop_keepalive.set()
        server.server_close()


if __name__ == "__main__":
    main()
