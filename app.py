#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MyNovels 本地写作台：零依赖 HTTP 服务。

用法：
    python3 app.py --open          # 启动并自动打开浏览器
    python3 app.py --port 8765
仅监听 127.0.0.1，只有这台电脑自己可以访问。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
sys.path.insert(0, str(BASE_DIR))
import core  # noqa: E402
import engines  # noqa: E402
import ai_config  # noqa: E402
import api_ai  # noqa: E402
import exporter  # noqa: E402
import backup  # noqa: E402
import sample  # noqa: E402
import writing_control  # noqa: E402
import self_update  # noqa: E402

APP_ID = "mynovels"
APP_NAME = "墨案"
APP_SUBTITLE = "本地 AI 长篇写作台"
APP_VERSION = "0.9.3"
MAX_BODY = 4 * 1024 * 1024
MAX_UPLOAD = 300 * 1024 * 1024

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}


# --------------------------------------------------------------------------
# 本机 AI（可选）：Codex / Claude Code / Gemini CLI / OpenCode，适配细节见 engines.py
# --------------------------------------------------------------------------

_AI_RUNS = {}
_AI_RUNS_LOCK = threading.Lock()


def _register_ai_run(run_id, cancel):
    if not run_id:
        return
    with _AI_RUNS_LOCK:
        _AI_RUNS[run_id] = cancel


def _unregister_ai_run(run_id):
    if not run_id:
        return
    with _AI_RUNS_LOCK:
        _AI_RUNS.pop(run_id, None)


def _cancel_ai_run(run_id):
    if not run_id:
        return False
    with _AI_RUNS_LOCK:
        ev = _AI_RUNS.get(run_id)
    if ev is None:
        return False
    ev.set()
    return True


TASK_LOG_PATH = BASE_DIR / ".runtime" / "ai-tasks.json"
_LAST_AUTO_BACKUP_CHECK = None   # 注意：不能用 0.0 当初始值——有的环境开机不久 monotonic() 本身就小于 3600
_LAST_AUTO_BACKUP_ERROR = ""
_AUTO_BACKUP_LOCK = threading.Lock()
_TASK_LOG_LOCK = threading.Lock()
TASK_LOG_LIMIT = 500


def _load_task_log():
    try:
        data = json.loads(TASK_LOG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_task_log(items):
    try:
        TASK_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        TASK_LOG_PATH.write_text(
            json.dumps(items[-TASK_LOG_LIMIT:], ensure_ascii=False, indent=1), encoding="utf-8"
        )
    except OSError:
        pass


def _record_task(entry):
    with _TASK_LOG_LOCK:
        items = _load_task_log()
        items.append(entry)
        _save_task_log(items)


def _mark_task(run_id, key, value=True):
    run_id = str(run_id or "").strip()
    if not run_id:
        return False
    with _TASK_LOG_LOCK:
        items = _load_task_log()
        changed = False
        for item in reversed(items):
            if item.get("id") == run_id:
                item[key] = value
                changed = True
                break
        if changed:
            _save_task_log(items)
        return changed


def _list_tasks(book=None, limit=30):
    items = _load_task_log()
    if book:
        items = [it for it in items if it.get("book") == book]
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 30
    return list(reversed(items))[:limit]


def _maybe_auto_backup():
    """每天第一次打开时自动整库备份一次（进程内每小时最多检查一次；失败不打断启动，只记下原因）。"""
    global _LAST_AUTO_BACKUP_CHECK, _LAST_AUTO_BACKUP_ERROR
    now = time.monotonic()
    if _LAST_AUTO_BACKUP_CHECK is not None and now - _LAST_AUTO_BACKUP_CHECK < 3600:
        return None
    if not _AUTO_BACKUP_LOCK.acquire(blocking=False):
        return None
    try:
        _LAST_AUTO_BACKUP_CHECK = now
        meta = backup.maybe_daily_backup()
        _LAST_AUTO_BACKUP_ERROR = ""
        return meta
    except Exception as exc:  # noqa: BLE001
        _LAST_AUTO_BACKUP_ERROR = repr(exc)[:300]
        try:
            sys.stderr.write("自动备份失败：%r\n" % (exc,))
        except Exception:  # noqa: BLE001
            pass
        return None
    finally:
        _AUTO_BACKUP_LOCK.release()


def ai_status():
    """返回本机 CLI 探测结果 + 自定义 API 的公开配置（绝不返回 API Key）。"""
    st = engines.status() or {}
    engine_list = st.get("engines") or []
    cfg = ai_config.load_config()
    api = ai_config.public_api(cfg.get("api"))
    available = {e.get("id") for e in engine_list if e.get("available")}
    saved = cfg.get("default_engine")
    selected = saved if (saved == "api" and api["configured"]) or (saved in available) else None
    default = selected or st.get("default")
    if not default and api["configured"]:
        default = "api"
    return {"engines": engine_list, "default": default, "selected": selected, "api": api,
            "api_presets": ai_config.API_PRESETS}


UPDATE_CHECK_TIMEOUT = 4


def _open_https(req, timeout=None):
    """带系统根证书的 HTTPS 请求（打包版 macOS 需要显式加载系统证书）。"""
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=api_ai.ssl_context()))
    return opener.open(req, timeout=timeout)


def _fetch_update_json(url):
    """读取更新信息 JSON（单独拆出来方便测试）。"""
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with _open_https(req, timeout=UPDATE_CHECK_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _version_tuple(v):
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))[:3]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _build_meta():
    """CI 打包时写入的 build_meta.json（含 repo: owner/name）；源码直跑没有这个文件就返回空。"""
    candidates = []
    try:
        if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
            candidates.append(Path(sys._MEIPASS) / "build_meta.json")
    except Exception:  # noqa: BLE001
        pass
    candidates.append(Path(__file__).resolve().parent / "build_meta.json")
    for path in candidates:
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:  # noqa: BLE001
            continue
    return {}


def _update_source():
    """更新源：优先 MYNOVELS_UPDATE_URL（JSON）；否则用 GitHub 仓库（打包时写入 build_meta.json）。"""
    url = (os.environ.get("MYNOVELS_UPDATE_URL") or "").strip()
    if url:
        return "json", url
    repo = (os.environ.get("MYNOVELS_UPDATE_REPO") or "").strip() or str(_build_meta().get("repo") or "").strip()
    if repo:
        return "github", repo
    return None, None


# GitHub 加速镜像前缀（把完整 URL 拼在前缀后面：https://gh-proxy.com/https://api.github.com/...）
# 直连 api.github.com 失败时会自动按顺序换这些镜像再试；可用 MYNOVELS_UPDATE_MIRROR 追加（逗号分隔的前缀或含 {url} 的模板）
GH_PROXY_PREFIXES = ("https://gh-proxy.com/",)


def _with_mirror_prefix(prefix, url):
    prefix = (prefix or "").strip()
    if not prefix:
        return ""
    if "{url}" in prefix:
        return prefix.replace("{url}", url)
    return prefix.rstrip("/") + "/" + url


def _github_release_urls(repo):
    """GitHub Releases 的候选地址：直连 api.github.com → 自定义镜像 → 内置加速镜像。"""
    api = "https://api.github.com/repos/%s/releases/latest" % repo
    urls = [api]
    extra = (os.environ.get("MYNOVELS_UPDATE_MIRROR") or "").strip()
    if extra:
        for part in extra.split(","):
            candidate = _with_mirror_prefix(part, api)
            if candidate and candidate not in urls:
                urls.append(candidate)
    for prefix in GH_PROXY_PREFIXES:
        candidate = _with_mirror_prefix(prefix, api)
        if candidate not in urls:
            urls.append(candidate)
    return urls


def _fetch_github_release(url):
    """读取 GitHub Releases 最新一版（url 可以是直连地址，也可以是加速镜像的完整地址）。"""
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "mokean-desktop",
    })
    with _open_https(req, timeout=UPDATE_CHECK_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check_update():
    """检查更新：MYNOVELS_UPDATE_URL 的 JSON，或者打包时写入的 GitHub 仓库 Releases。"""
    current = APP_VERSION
    kind, src = _update_source()
    base = {"enabled": False, "current": current}
    if not kind:
        return base
    if kind == "json":
        if not src.lower().startswith(("http://", "https://")):
            return {"enabled": False, "current": current, "error": "MYNOVELS_UPDATE_URL 格式不正确"}
        try:
            data = _fetch_update_json(src)
        except Exception as exc:  # noqa: BLE001
            return {"enabled": True, "current": current, "latest": "", "has_update": False,
                    "error": "检查更新失败：" + str(exc)[:120]}
        if not isinstance(data, dict):
            return {"enabled": True, "current": current, "latest": "", "has_update": False,
                    "error": "更新信息格式不正确"}
        latest = str(data.get("version") or "").strip()[:40]
        has_update = bool(latest) and _version_tuple(latest) > _version_tuple(current)
        return {
            "enabled": True,
            "current": current,
            "latest": latest,
            "has_update": has_update,
            "url": str(data.get("url") or "")[:500],
            "notes": str(data.get("notes") or "")[:2000],
        }
    # GitHub Releases：直连失败就自动换加速镜像再试
    rel = None
    last_err = None
    for candidate in _github_release_urls(src):
        try:
            rel = _fetch_github_release(candidate)
            if isinstance(rel, dict):
                break
            rel = None
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    if not isinstance(rel, dict):
        msg = str(last_err)[:120] if last_err is not None else "更新信息格式不正确"
        return {"enabled": True, "current": current, "latest": "", "has_update": False,
                "error": "检查更新失败：" + msg}
    latest = str(rel.get("tag_name") or "").strip().lstrip("vV")[:40]
    has_update = bool(latest) and _version_tuple(latest) > _version_tuple(current)
    page_url = str(rel.get("html_url") or "").strip()[:500]
    url = page_url
    plat = "windows" if sys.platform.startswith("win") else ("macos" if sys.platform == "darwin" else "")
    if plat:
        for asset in (rel.get("assets") or []):
            if not isinstance(asset, dict):
                continue
            if plat in str(asset.get("name") or "").lower() and asset.get("browser_download_url"):
                url = str(asset["browser_download_url"])[:500]
                break
    url_mirror = ""
    if url.startswith("https://github.com/"):
        url_mirror = _with_mirror_prefix(GH_PROXY_PREFIXES[0], url)
    return {
        "enabled": True,
        "current": current,
        "latest": latest,
        "has_update": has_update,
        "url": url,
        "url_mirror": url_mirror,
        "page_url": page_url,
        "notes": str(rel.get("body") or "")[:2000],
    }


def diagnostics():
    """本地体检：环境、目录、模板、提示词、备份和 AI 来源。不返回任何密钥。"""
    import platform

    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("Python 版本", sys.version_info >= (3, 9), "Python " + sys.version.split()[0] + "（需要 3.9 及以上）")
    try:
        core.ensure_dirs()
    except OSError as exc:
        add("数据目录", False, str(exc))
    for label, d in (("书架目录", core.LIB_DIR), ("回收站", core.TRASH_DIR),
                     ("历史备份", core.BACKUP_DIR), ("整库备份", backup.backup_dir())):
        ok, detail = False, str(d)
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            ok, detail = True, "可写：" + str(d)
        except OSError as exc:
            detail = "无法写入：" + str(exc)
        add(label + "可写", ok, detail)
    missing_tpl = [f for f, _ in core.CORE_FILES if not (core.TEMPLATE_DIR / f).is_file()]
    add("新书模板完整", not missing_tpl,
        ("缺少：" + "、".join(missing_tpl)) if missing_tpl else f"{len(core.CORE_FILES)} 个模板都在")
    prompt_files = ["00-全局规则.md", "10-任务模式.md", "20-档案字段表.md", "30-按需模块.md"]
    missing_p = [f for f in prompt_files if not (writing_control.PROMPTS_DIR / f).is_file()]
    add("创作总控提示词完整", not missing_p,
        ("缺少：" + "、".join(missing_p)) if missing_p else "四份提示词资产都在")
    try:
        books = core.list_books()
        add("书架可读取", True, f"共 {len(books)} 本作品")
    except Exception as exc:  # noqa: BLE001
        add("书架可读取", False, str(exc))
    items = backup.list_library_backups()
    add("整库备份", True, f"已有 {len(items)} 份备份" if items else "还没有整库备份，建议在书架点「备份与恢复」创建一份")
    st = ai_status()
    avail = [e.get("label") or e.get("id") for e in st.get("engines", []) if e.get("available")]
    api_ok = bool((st.get("api") or {}).get("configured"))
    add("AI 来源", True,
        "本机 CLI：" + ("、".join(avail) if avail else "未检测到")
        + ("；自定义 API 已配置" if api_ok else "；自定义 API 未配置")
        + "（不配也能复制写作包去网页 AI）")
    return {
        "ok": all(c["ok"] for c in checks),
        "app": APP_ID,
        "version": APP_VERSION,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "checks": checks,
    }


# --------------------------------------------------------------------------
# HTTP 服务
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "MyNovels/" + APP_VERSION
    protocol_version = "HTTP/1.1"

    # ---------- 基础 ----------
    def log_message(self, fmt, *args):
        if getattr(self.server, "verbose", False):
            sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost", "::1", "[::1]")

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return bool(re.match(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", origin))

    def _send(self, code, body=b"", content_type="text/plain; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _error(self, code, message):
        self._json({"error": message}, code)

    def _start_stream(self):
        """开始 NDJSON 流式响应（HTTP/1.1 chunked）。"""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self._stream_alive = True

    def _stream_event(self, obj):
        if not getattr(self, "_stream_alive", False):
            return False
        chunk = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        frame = ("%X\r\n" % len(chunk)).encode("ascii") + chunk + b"\r\n"
        try:
            self.wfile.write(frame)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            self._stream_alive = False
            return False

    def _end_stream(self):
        if not getattr(self, "_stream_alive", False):
            return
        try:
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        self._stream_alive = False

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise core.UserError("提交的内容太大了")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise core.UserError("请求格式不正确")
        if not isinstance(data, dict):
            raise core.UserError("请求格式不正确")
        return data

    def _read_raw(self, limit=MAX_UPLOAD):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        if length > limit:
            raise core.UserError("上传的文件太大了")
        return self.rfile.read(length)

    # ---------- 路由 ----------
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        if not self._host_ok():
            return self._error(403, "只允许本机访问")
        if method in ("POST", "PUT", "DELETE") and not self._origin_ok():
            return self._error(403, "请求来源不受支持")
        try:
            url = urlsplit(self.path)
            path = unquote(url.path)
            if method == "GET" and (path == "/" or path == "/index.html"):
                return self._serve_static("index.html")
            if method == "GET" and path.startswith("/static/"):
                return self._serve_static(path[len("/static/"):])
            if path == "/favicon.ico":
                return self._send(204, b"")
            if path.startswith("/api/"):
                return self._api(method, path, parse_qs(url.query))
            return self._error(404, "没有这个页面")
        except core.Conflict as exc:
            return self._error(409, str(exc))
        except core.NotFound as exc:
            return self._error(404, str(exc))
        except (core.UserError, ai_config.ConfigError, api_ai.ApiEngineError, engines.EngineError) as exc:
            return self._error(400, str(exc))
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write("内部错误：%r\n" % (exc,))
            return self._error(500, "服务出了点小问题，请再试一次。")

    def _serve_static(self, rel):
        rel = rel.replace("\\", "/").lstrip("/")
        if not rel or ".." in rel.split("/") or rel.startswith("."):
            return self._error(404, "没有这个文件")
        path = (STATIC_DIR / rel).resolve()
        if STATIC_DIR.resolve() not in path.parents or not path.is_file():
            return self._error(404, "没有这个文件")
        ctype = MIME.get(path.suffix.lower(), "application/octet-stream")
        body = path.read_bytes()
        self._send(200, body, ctype)

    def _api(self, method, path, query):
        parts = [p for p in path.split("/") if p]
        # parts[0] == "api"
        if len(parts) == 2 and parts[1] == "health" and method == "GET":
            return self._json({"ok": True, "app": APP_ID, "name": APP_NAME, "subtitle": APP_SUBTITLE, "version": APP_VERSION})
        if len(parts) == 2 and parts[1] == "bootstrap" and method == "GET":
            _maybe_auto_backup()
            books = core.list_books()
            return self._json({
                "books": books, "ai": ai_status(), "version": APP_VERSION,
                "first_run": not books, "auto_backup": backup.last_auto_backup_name(),
            })
        if len(parts) == 2 and parts[1] == "tasks" and method == "GET":
            book = (query.get("book") or [""])[0] or None
            limit = (query.get("limit") or ["30"])[0]
            return self._json({"items": _list_tasks(book, limit)})
        if len(parts) == 2 and parts[1] == "backup":
            if method == "GET":
                return self._json({
                    "items": backup.list_library_backups(),
                    "auto_daily": True, "auto_keep": backup.AUTO_KEEP,
                    "last_auto": backup.last_auto_backup_name(),
                    "auto_error": _LAST_AUTO_BACKUP_ERROR,
                })
            if method == "POST":
                data = self._read_json()
                created = backup.create_library_backup(data.get("note", ""))
                return self._json({"backup": created, "items": backup.list_library_backups()})
        if len(parts) == 3 and parts[1] == "backup" and parts[2] == "download" and method == "GET":
            name = (query.get("name") or [""])[0]
            path = backup.get_backup_path(name)
            data = path.read_bytes()
            fallback = re.sub(r'[^A-Za-z0-9._-]+', "_", path.name) or "backup.zip"
            extra = {
                "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
                    fallback, quote(path.name),
                )
            }
            return self._send(200, data, "application/zip", extra)
        if len(parts) == 3 and parts[1] == "backup" and parts[2] == "verify" and method == "POST":
            data = self._read_json()
            path = backup.get_backup_path(data.get("name", ""))
            return self._json(backup.verify_library_backup(path))
        if len(parts) == 3 and parts[1] == "backup" and parts[2] == "delete" and method == "POST":
            data = self._read_json()
            backup.delete_library_backup(data.get("name", ""))
            return self._json({"ok": True, "items": backup.list_library_backups()})
        if len(parts) == 3 and parts[1] == "backup" and parts[2] == "restore" and method == "POST":
            ctype = (self.headers.get("Content-Type") or "").lower()
            if "application/json" in ctype:
                data = self._read_json()
                result = backup.restore_library_backup(
                    data.get("name", ""), on_conflict=data.get("on_conflict", "overwrite"),
                )
            else:
                raw = self._read_raw()
                fname = unquote(self.headers.get("X-Backup-Name") or "upload.zip")
                on_conflict = (query.get("on_conflict") or ["overwrite"])[0]
                result = backup.restore_uploaded_backup(raw, fname, on_conflict=on_conflict)
            return self._json({"result": result, "books": core.list_books()})
        if len(parts) == 2 and parts[1] == "books" and method == "POST":
            data = self._read_json()
            book = core.create_book(
                title=data.get("title", ""), genre=data.get("genre", ""),
                idea=data.get("idea", ""), target_words=data.get("target_words", 3000),
            )
            return self._json({"book": book})
        if len(parts) == 3 and parts[1] == "idea" and parts[2] == "pack" and method == "POST":
            data = self._read_json()
            return self._json(core.build_idea_pack(
                data.get("kind", "inspiration"), idea=data.get("idea", ""), genre=data.get("genre", ""),
                title=data.get("title", ""), extra=data.get("extra", ""),
            ))
        if len(parts) == 3 and parts[1] == "idea" and parts[2] == "stream" and method == "POST":
            return self._stream_idea(self._read_json())
        if len(parts) == 3 and parts[1] == "books" and parts[2] == "from-plan" and method == "POST":
            data = self._read_json()
            book = core.create_book_from_plan(
                data.get("title", ""), data.get("plan", ""), genre=data.get("genre", ""),
                idea=data.get("idea", ""), target_words=data.get("target_words", 3000),
            )
            return self._json({"book": book, "books": core.list_books()})
        if len(parts) == 2 and parts[1] == "trash" and method == "GET":
            return self._json({"items": core.list_trash()})
        if len(parts) == 3 and parts[1] == "trash" and parts[2] == "restore" and method == "POST":
            data = self._read_json()
            result = core.restore_trash(data.get("name", ""))
            return self._json({"result": result, "books": core.list_books(), "items": core.list_trash()})
        if len(parts) == 3 and parts[1] == "trash" and parts[2] == "empty" and method == "POST":
            result = core.empty_trash()
            return self._json({"result": result, "items": core.list_trash()})
        if len(parts) == 2 and parts[1] == "sample" and method == "POST":
            book = sample.create_sample_book()
            return self._json({"book": book, "books": core.list_books()})
        if len(parts) == 2 and parts[1] == "diagnostics" and method == "GET":
            return self._json(diagnostics())
        if len(parts) == 2 and parts[1] == "update-check" and method == "GET":
            data = check_update()
            data["can_install"] = self_update.can_install()
            data["install_reason"] = self_update.install_block_reason()
            return self._json(data)
        if len(parts) == 2 and parts[1] == "update-install" and method == "POST":
            return self._json(self_update.start(check_update()))
        if len(parts) == 3 and parts[1] == "update-install" and parts[2] == "status" and method == "GET":
            return self._json(self_update.status())
        if len(parts) == 2 and parts[1] == "reveal" and method == "POST":
            data = self._read_json()
            target = data.get("book")
            p = core.get_book_path(target) if target else core.LIB_DIR
            core.ensure_dirs()
            reveal_path(p)
            return self._json({"ok": True})
        if len(parts) == 2 and parts[1] == "open-url" and method == "POST":
            data = self._read_json()
            target_url = str(data.get("url") or "").strip()
            if not target_url.lower().startswith(("http://", "https://")):
                raise core.UserError("链接不正确")
            try:
                import webbrowser
                webbrowser.open(target_url)
            except Exception as exc:  # noqa: BLE001
                raise core.UserError("没能打开浏览器：" + str(exc)[:80])
            return self._json({"ok": True})
        if len(parts) == 2 and parts[1] == "shutdown" and method == "POST":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        if len(parts) == 3 and parts[1] == "ai" and parts[2] == "config":
            if method == "GET":
                return self._json(ai_status())
            if method == "PUT":
                data = self._read_json()
                if any(k in data for k in ("base_url", "model", "api_key", "clear_key")):
                    cfg = ai_config.save_api_config(
                        data.get("base_url", ""),
                        data.get("model", ""),
                        data.get("api_key"),
                        clear_key=bool(data.get("clear_key")),
                    )
                else:
                    cfg = ai_config.load_config()
                if "default_engine" in data:
                    cfg = ai_config.set_default_engine(data.get("default_engine"), cfg)
                return self._json(ai_status())
            if method == "DELETE":
                ai_config.clear_api_config()
                return self._json(ai_status())
        if len(parts) == 3 and parts[1] == "ai" and parts[2] == "cancel" and method == "POST":
            data = self._read_json()
            rid = str(data.get("run_id") or "").strip()[:100]
            return self._json({"ok": True, "cancelled": _cancel_ai_run(rid)})
        if len(parts) == 3 and parts[1] == "ai" and parts[2] == "test" and method == "POST":
            data = self._read_json()
            target = ai_config.build_api_target(
                data.get("base_url", ""),
                data.get("model", ""),
                data.get("api_key"),
                clear_key=bool(data.get("clear_key")),
            )
            return self._json(api_ai.test_connection(target))

        if len(parts) >= 3 and parts[1] == "books":
            name = parts[2]
            rest = parts[3:]
            if not rest and method == "GET":
                return self._json({"book": core.get_book(name)})
            if not rest and method == "DELETE":
                return self._json(core.delete_book(name))
            if rest == ["chapters"] and method == "POST":
                data = self._read_json()
                doc = core.create_chapter(name, data.get("title", ""))
                return self._json({"doc": doc, "book": core.get_book(name)})
            if rest == ["chapters", "complete"] and method == "POST":
                data = self._read_json()
                return self._json(core.complete_chapter(name, data.get("path", "")))
            if rest == ["chapters", "rename"] and method == "POST":
                data = self._read_json()
                doc = core.rename_chapter(name, data.get("path", ""), data.get("title", ""))
                return self._json({"doc": doc, "book": core.get_book(name)})
            if rest == ["file"] and method == "GET":
                rel = (query.get("path") or [""])[0]
                return self._json({"doc": core.read_doc(name, rel)})
            if rest == ["file"] and method == "PUT":
                data = self._read_json()
                doc = core.write_doc(name, data.get("path", ""), data.get("text", ""), data.get("base_version"))
                return self._json({"doc": doc})
            if rest == ["pack"] and method == "POST":
                data = self._read_json()
                return self._json(core.build_writing_pack(
                    name, data.get("kind", "outline"), data.get("path"),
                    data.get("extra", ""), selection=data.get("selection", ""),
                    action=data.get("action", ""), volume=data.get("volume", 0),
                ))
            if rest == ["preview"] and method == "POST":
                data = self._read_json()
                if "old_text" in data or "new_text" in data:
                    return self._json({"blocks": core.paragraph_diff(
                        data.get("old_text", ""), data.get("new_text", ""),
                    )})
                return self._json(core.build_change_preview(
                    name, data.get("kind", "polish"), data.get("path"), data.get("text", ""),
                ))
            if rest == ["apply"] and method == "POST":
                data = self._read_json()
                result = core.apply_generation(
                    name, data.get("kind", "outline"), data.get("path"),
                    data.get("text", ""), target=data.get("target"), anchor=data.get("anchor"),
                )
                _mark_task(data.get("run_id"), "accepted", True)
                return self._json({"result": result, "book": core.get_book(name)})
            if rest == ["archive"] and method == "GET":
                return self._json(core.archive_overview(name))
            if rest == ["planning"] and method == "GET":
                return self._json(core.planning_overview(name))
            if rest == ["story-map"] and method == "GET":
                return self._json(core.story_map(name))
            if rest == ["stats"] and method == "GET":
                return self._json(core.writing_stats(name))
            if rest == ["candidates"] and method == "GET":
                rel = (query.get("path") or [""])[0]
                return self._json({"items": core.list_candidates(name, rel)})
            if rest == ["candidate"] and method == "GET":
                rel = (query.get("path") or [""])[0]
                cid = (query.get("id") or [""])[0]
                return self._json(core.read_candidate(name, rel, cid))
            if rest == ["candidates"] and method == "POST":
                data = self._read_json()
                rel = data.get("path", "")
                cand = core.save_candidate(
                    name, rel, data.get("text", ""), kind=data.get("kind", "polish"),
                    label=data.get("label", ""), selection=data.get("selection", ""),
                    action=data.get("action", ""),
                )
                meta = {k: v for k, v in cand.items() if k != "text"}
                return self._json({"candidate": meta, "items": core.list_candidates(name, rel)})
            if rest == ["candidates", "delete"] and method == "POST":
                data = self._read_json()
                rel = data.get("path", "")
                core.delete_candidate(name, rel, data.get("id", ""))
                return self._json({"ok": True, "items": core.list_candidates(name, rel)})
            if rest == ["table-row"] and method == "POST":
                data = self._read_json()
                doc = core.update_table_row(
                    name, data.get("path", ""), data.get("heading", ""), data.get("row"), data.get("cells", []),
                )
                return self._json({"doc": doc, "archive": core.archive_overview(name), "book": core.get_book(name)})
            if rest == ["consistency"] and method == "GET":
                return self._json(core.consistency_report(name))
            if rest == ["search"] and method == "GET":
                q = (query.get("q") or [""])[0]
                scope = (query.get("scope") or ["all"])[0]
                return self._json(core.search_book(name, q, scope=scope))
            if rest == ["replace"] and method == "POST":
                data = self._read_json()
                result = core.replace_in_book(
                    name, data.get("query", ""), data.get("replacement", ""),
                    scope=data.get("scope", "all"), paths=data.get("paths"),
                )
                return self._json({"result": result, "book": core.get_book(name)})
            if rest == ["replace-one"] and method == "POST":
                data = self._read_json()
                result = core.replace_one_in_book(
                    name, data.get("query", ""), data.get("replacement", ""),
                    data.get("path", ""), data.get("line", 0), data.get("col"),
                )
                return self._json({"result": result, "book": core.get_book(name)})
            if rest == ["export"] and method == "GET":
                fmt = (query.get("format") or ["txt"])[0]
                scope = (query.get("scope") or ["whole"])[0]
                volume = (query.get("volume") or [None])[0]
                chapters = (query.get("chapters") or [None])[0]
                auto_print = (query.get("print") or ["1"])[0] not in ("0", "false")
                out = exporter.build_export(
                    name, fmt=fmt, scope=scope, volume=volume, chapters=chapters, auto_print=auto_print,
                )
                fallback = re.sub(r'[^A-Za-z0-9._-]+', "_", out["filename"]) or "book"
                extra = {
                    "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
                        fallback, quote(out["filename"]),
                    )
                }
                return self._send(200, out["data"], out["content_type"], extra)
            if rest == ["history"] and method == "GET":
                rel = (query.get("path") or [""])[0]
                return self._json({"items": core.list_history(name, rel)})
            if rest == ["history-item"] and method == "GET":
                rel = (query.get("path") or [""])[0]
                snap = (query.get("name") or [""])[0]
                return self._json(core.read_history(name, rel, snap))
            if rest == ["history", "restore"] and method == "POST":
                data = self._read_json()
                result = core.restore_history(name, data.get("path", ""), data.get("name", ""))
                return self._json({"result": result, "book": core.get_book(name)})
            if rest == ["ai", "stream"] and method == "POST":
                return self._stream_ai(name, self._read_json())
        return self._error(404, "没有这个接口")

    def _resolve_engine(self, data):
        """校验 AI 来源并返回 (engine, engine_label)；没有可用来源时抛出 UserError。"""
        info = ai_status()
        api_info = info.get("api") or {}
        available = [e["id"] for e in info.get("engines", []) if e.get("available")]
        engine = (data.get("engine") or "").strip() or info.get("selected") or info.get("default") or ""
        if engine == "api":
            if not api_info.get("configured"):
                raise core.UserError("自定义 API 还没有配置好，请先点「AI 设置」填写地址和模型。")
            return "api", "自定义 API · " + (api_info.get("model") or "已配置")
        if not available and not api_info.get("configured"):
            raise core.UserError("本机没有检测到可用的 AI 命令行，也没有配置自定义 API。请点「AI 设置」或改用「复制写作包」。")
        if not engine:
            engine = info.get("default") or (available[0] if available else "")
        if engine == "api":
            return "api", "自定义 API · " + (api_info.get("model") or "已配置")
        if engine not in engines.ENGINE_LABELS:
            raise core.UserError("不认识的本机 AI 引擎：" + str(engine))
        if engine not in available:
            raise core.UserError("本机没有检测到 " + engines.label_of(engine) + " 命令行，请换一个引擎、配置自定义 API，或改用「复制写作包」。")
        return engine, engines.label_of(engine)

    def _run_stream(self, kind, pack, engine, engine_label, data, cwd, book_name="", rebuild=None, allow_segments=False):
        """按统一样式把一次流式生成结果推给前端（NDJSON）。"""
        segments = 1
        if allow_segments and kind == "continue":
            try:
                segments = max(1, min(int(data.get("segments") or 1), 4))
            except (TypeError, ValueError):
                segments = 1
        run_id = str(data.get("run_id") or "").strip()[:100]
        task_id = run_id or ("t%x" % int(time.time() * 1000))
        self._start_stream()
        cancel = threading.Event()
        _register_ai_run(run_id, cancel)
        started = time.monotonic()

        def on_event(ev):
            if not self._stream_event(ev):
                cancel.set()

        if not self._stream_event({
            "type": "start", "kind": kind, "engine": engine, "engine_label": engine_label,
            "sources": [s.get("label") for s in pack.get("sources", [])],
        }):
            cancel.set()

        def call_engine(prompt_text):
            if engine == "api":
                target = ai_config.get_api_target()
                return api_ai.stream_chat(target, prompt_text, on_event, timeout=engines.AI_TIMEOUT, cancel=cancel)
            return engines.stream_engine(engine, prompt_text, cwd, on_event, cancel=cancel)

        try:
            if segments > 1:
                combined_text = ""
                combined_thinking = ""
                usage_total = {}
                for i in range(segments):
                    if cancel.is_set():
                        break
                    self._stream_event({"type": "segment", "index": i + 1, "total": segments})
                    if i == 0 or rebuild is None:
                        prompt_text = pack["pack"]
                    else:
                        prompt_text = rebuild(combined_text)
                    seg_res = call_engine(prompt_text) or {}
                    seg_text = (seg_res.get("text") or "").strip()
                    combined_text = core.join_continuation(combined_text, seg_text)
                    seg_think = (seg_res.get("thinking") or "").strip()
                    if seg_think:
                        combined_thinking = (combined_thinking + "\n" + seg_think).strip()
                    for k, v in (seg_res.get("usage") or {}).items():
                        if isinstance(v, (int, float)):
                            usage_total[k] = usage_total.get(k, 0) + v
                result = {"text": combined_text, "thinking": combined_thinking, "usage": usage_total}
            else:
                result = call_engine(pack["pack"])
            if not cancel.is_set():
                duration_ms = int((time.monotonic() - started) * 1000)
                text_out = result.get("text", "")
                usage = result.get("usage") or {}
                self._stream_event({
                    "type": "done",
                    "kind": kind,
                    "engine": engine,
                    "engine_label": engine_label,
                    "text": text_out,
                    "thinking": result.get("thinking", ""),
                    "usage": usage,
                    "duration_ms": duration_ms,
                })
                try:
                    _record_task({
                        "id": task_id,
                        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "book": book_name,
                        "kind": kind,
                        "engine": engine,
                        "engine_label": engine_label,
                        "duration_ms": duration_ms,
                        "chars": len((text_out or "").strip()),
                        "usage": usage,
                        "accepted": False,
                    })
                except Exception:  # noqa: BLE001
                    pass
        except (engines.EngineError, api_ai.ApiEngineError, ai_config.ConfigError, core.UserError) as exc:
            if not cancel.is_set():
                self._stream_event({"type": "error", "message": str(exc)})
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write("AI 流式生成错误：%r\n" % (exc,))
            if not cancel.is_set():
                self._stream_event({"type": "error", "message": "AI 生成时出了点问题，请再试一次。"})
        finally:
            _unregister_ai_run(run_id)
            self._end_stream()

    def _stream_ai(self, name, data):
        """校验来源并启动流式写作；验证错误仍按普通 400 JSON 返回。"""
        kind = data.get("kind", "outline")
        engine, engine_label = self._resolve_engine(data)
        pack = core.build_writing_pack(
            name, kind, data.get("path"), data.get("extra", ""),
            selection=data.get("selection", ""), action=data.get("action", ""),
            volume=data.get("volume", 0),
        )

        def rebuild(tail):
            return core.build_writing_pack(
                name, kind, data.get("path"), data.get("extra", ""),
                selection=data.get("selection", ""), action=data.get("action", ""),
                volume=data.get("volume", 0), draft_tail=tail,
            )["pack"]

        self._run_stream(
            kind, pack, engine, engine_label, data, str(core.get_book_path(name, "")),
            book_name=name, rebuild=rebuild, allow_segments=True,
        )

    def _stream_idea(self, data):
        """灵感 / 策划模式：不依赖已有作品的流式生成。"""
        kind = data.get("kind", "inspiration")
        if kind not in ("inspiration", "planning"):
            raise core.UserError("这个接口只支持灵感和策划模式")
        engine, engine_label = self._resolve_engine(data)
        pack = core.build_idea_pack(
            kind, idea=data.get("idea", ""), genre=data.get("genre", ""),
            title=data.get("title", ""), extra=data.get("extra", ""),
        )
        self._run_stream(kind, pack, engine, engine_label, data, str(core.LIB_DIR), book_name="")


# --------------------------------------------------------------------------
# 启动
# --------------------------------------------------------------------------

# 只访问 127.0.0.1：显式禁用系统代理，避免 Windows 上的代理把本机请求带走
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe(port):
    try:
        with _LOCAL_OPENER.open(f"http://127.0.0.1:{port}/api/health", timeout=0.8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data if data.get("app") == APP_ID else None
    except Exception:  # noqa: BLE001
        return None


def open_browser(url):
    """打开默认浏览器：macOS / Windows / Linux 各自的方式。"""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", url])
        elif os.name == "nt":
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            import webbrowser
            webbrowser.open(url)
    except Exception:  # noqa: BLE001
        print("请手动在浏览器里打开：" + url)


def reveal_path(path):
    """在系统文件管理器里打开某个文件夹（三平台）。"""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        elif os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as exc:  # noqa: BLE001
        raise core.UserError("没能打开文件夹窗口：" + str(exc))


def main():
    parser = argparse.ArgumentParser(description="MyNovels 本地写作台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--no-reuse", action="store_true", help="忽略已运行的实例，另起一个")
    args = parser.parse_args()

    # Windows 控制台默认是 GBK：尽量切到 UTF-8，避免中文提示乱码或抛错
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass

    core.ensure_dirs()

    # 已经有写作台在运行：直接打开它
    if not args.no_reuse:
        for p in range(args.port, args.port + 20):
            info = probe(p)
            if info:
                url = f"http://127.0.0.1:{p}/"
                print(f"写作台已经在运行了：{url}")
                if args.open:
                    open_browser(url)
                return 0

    server = None
    for p in range(args.port, args.port + 30):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            break
        except OSError:
            continue
    if server is None:
        print("找不到可用的端口，请关掉一些程序后再试。")
        return 1
    server.daemon_threads = True
    server.verbose = args.verbose
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print("")
    print("  ┌────────────────────────────────────────────┐")
    print("  │            我的写作台 已启动               │")
    print("  └────────────────────────────────────────────┘")
    print(f"  地址：{url}")
    print("  写作时请不要关闭这个窗口；要退出请按 Control + C。")
    print("")
    if args.open:
        open_browser(url)
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n写作台已关闭，稿子都好好地存在本地。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
