#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""墨案 · 应用内自动更新：下载 → 解压校验 → 退出后替换 → 自动重启。

只在打包版（PyInstaller frozen）里可用；源码直跑或浏览器模式返回不支持。
后台线程负责下载与准备，替换动作交给退出后仍存活的 helper 脚本：

- macOS：helper 等旧进程退出后，把旧「墨案.app」改名备用 → 移入解压好的新「墨案.app」
  → 清理旧包与临时目录 → 用 /usr/bin/open 重新打开；换包失败则把旧包移回并重新打开旧版。
- Windows：helper 用 PowerShell 等旧进程退出 → Move-Item 换目录 → 启动新 exe；失败回滚并启动旧 exe。

状态机：idle → downloading → extracting → applying →（旧进程 os._exit 退出）。
任何一步出错进入 error，旧版本保持原样。
"""
from __future__ import annotations

import base64
import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

APP_EXE = "墨案.exe"
DOWNLOAD_TIMEOUT = 30
CHUNK = 64 * 1024
EXIT_DELAY = 1.2  # 让前端把「正在重启」画出来再退出

_lock = threading.Lock()
_IDLE = {
    "state": "idle",
    "percent": 0,
    "received": 0,
    "total": 0,
    "message": "",
    "error": "",
    "version": "",
}
_state = dict(_IDLE)


def _set(**kw):
    with _lock:
        _state.update(kw)


def reset_state():
    """测试用：把更新状态复位为 idle。"""
    with _lock:
        _state.clear()
        _state.update(_IDLE)


def status():
    with _lock:
        return dict(_state)


# --------------------------------------------------------------------------
# 平台与安装目标
# --------------------------------------------------------------------------

def platform_kind():
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    return ""


def current_target():
    """当前正在运行的安装对象：macOS 是「墨案.app」目录，Windows 是「墨案.exe」所在目录。

    源码直跑（非 frozen）返回 None。
    """
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable)
    if sys.platform == "darwin":
        for parent in exe.parents:
            if parent.suffix == ".app":
                return parent
        return None
    return exe.parent


def install_block_reason():
    """不能应用内安装时的中文原因；可以安装返回空字符串。"""
    kind = platform_kind()
    if not kind:
        return "当前系统暂不支持应用内更新，请到发布页手动下载"
    target = current_target()
    if target is None:
        return "当前是源码运行，不能自动替换自身；请复制下载地址手动安装"
    if kind == "macos" and "AppTranslocation" in str(target):
        return "应用正在系统临时隔离位置运行，请先把「墨案」拖到「应用程序」文件夹再更新"
    parent = target.parent
    if not os.access(str(parent), os.W_OK) or not os.access(str(target), os.W_OK):
        return "当前安装目录没有写入权限，请把「墨案」拖到「应用程序」后再更新"
    return ""


def can_install():
    return install_block_reason() == ""


# --------------------------------------------------------------------------
# 下载
# --------------------------------------------------------------------------

def _open_url(url, timeout=DOWNLOAD_TIMEOUT):
    """带系统根证书的 HTTPS 请求（打包版 macOS 复用 api_ai.ssl_context）。"""
    import api_ai  # 延迟导入，避免与 app.py 循环依赖
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=api_ai.ssl_context()))
    req = urllib.request.Request(url, headers={"User-Agent": "mokean-desktop"})
    return opener.open(req, timeout=timeout)


def download_zip(urls, dest, on_progress=None, open_url=None):
    """按顺序尝试候选地址把更新包下到 dest；返回成功的地址。全部失败抛 RuntimeError。"""
    open_url = open_url or _open_url
    errors = []
    for url in urls:
        try:
            with open_url(url) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                got = 0
                if on_progress:
                    on_progress(0, total)
                with open(dest, "wb") as fh:
                    while True:
                        chunk = resp.read(CHUNK)
                        if not chunk:
                            break
                        fh.write(chunk)
                        got += len(chunk)
                        if on_progress:
                            on_progress(got, total)
            if got <= 0:
                raise OSError("下载到的是空文件")
            if total and got != total:
                raise OSError("下载不完整（%d/%d 字节）" % (got, total))
            return url
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc)[:80] or exc.__class__.__name__)
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
    raise RuntimeError("下载更新包失败：" + ("；".join(errors[-2:]) if errors else "没有可用地址"))


# --------------------------------------------------------------------------
# 解压与校验
# --------------------------------------------------------------------------

def _bad_part(path):
    return any(part == "__MACOSX" for part in Path(path).parts)


def _member_name(info):
    """zip 条目文件名：没打 UTF-8 标记时按 UTF-8 校正（macOS 的 zip 存中文名不设 bit 11）。"""
    name = info.filename
    if not (info.flag_bits & 0x800):
        try:
            fixed = name.encode("cp437").decode("utf-8")
            if fixed:
                name = fixed
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name.replace("\\", "/")


def extract_zip(zip_path, staging):
    """解压到 staging，保留符号链接与可执行权限。

    PyInstaller 的 .app 里有十多个符号链接（Frameworks/static → ../Resources/static 等），
    zipfile.extractall 会把它们写成普通文本文件，更新完的应用会起不来，所以逐条解。
    """
    staging = Path(staging)
    staging.mkdir(parents=True, exist_ok=True)
    base = staging.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValueError("更新包已损坏（%s）" % bad)
        for info in zf.infolist():
            name = _member_name(info)
            parts = Path(name).parts
            if not name or name.startswith("/") or ".." in parts:
                raise ValueError("更新包包含非法路径")
            dest = staging / name
            resolved = dest.resolve()
            if resolved != base and base not in resolved.parents:
                raise ValueError("更新包包含非法路径")
            unix_mode = info.external_attr >> 16
            perms = unix_mode & 0o777
            if info.is_dir() or name.endswith("/"):
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            if stat.S_ISLNK(unix_mode & 0o170000):
                if dest.is_symlink() or dest.exists():
                    dest.unlink()
                os.symlink(zf.read(info).decode("utf-8"), dest)
                continue
            with zf.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            if perms:
                try:
                    os.chmod(dest, perms)
                except OSError:
                    pass


def find_staged_target(staging, kind):
    """在解压目录里找到可安装的程序：macOS 返回 .app 目录，Windows 返回含 墨案.exe 的目录。"""
    staging = Path(staging)
    if kind == "macos":
        candidates = [
            p for p in staging.rglob("*.app")
            if p.is_dir() and not _bad_part(p) and (p / "Contents" / "MacOS").is_dir()
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda p: len(p.parts))
        return candidates[0]
    exes = [p for p in staging.rglob(APP_EXE) if p.is_file() and not _bad_part(p)]
    if not exes:
        return None
    exes.sort(key=lambda p: len(p.parts))
    return exes[0].parent


def staged_version(staged):
    """读取 .app 里 Info.plist 的版本号；读不到返回空字符串。"""
    plist = Path(staged) / "Contents" / "Info.plist"
    if not plist.is_file():
        return ""
    try:
        with open(plist, "rb") as fh:
            data = plistlib.load(fh)
    except Exception:  # noqa: BLE001
        return ""
    return str(data.get("CFBundleShortVersionString") or "")


def _valid_executable(staged, kind):
    if kind == "macos":
        macos_dir = Path(staged) / "Contents" / "MacOS"
        return macos_dir.is_dir() and any(p.is_file() for p in macos_dir.iterdir())
    return (Path(staged) / APP_EXE).is_file()


def prepare_zip(zip_path, staging, kind, expected_version=""):
    """解压更新包并校验结构（macOS 还校验版本号），返回解压好的安装对象路径。"""
    try:
        extract_zip(zip_path, staging)
    except zipfile.BadZipFile as exc:
        raise ValueError("下载的更新包不是有效的 zip 文件") from exc
    staged = find_staged_target(staging, kind)
    if staged is None:
        raise ValueError("更新包里没有找到可安装的程序")
    if not _valid_executable(staged, kind):
        raise ValueError("更新包结构不完整，缺少可执行文件")
    if kind == "macos":
        for exe in (Path(staged) / "Contents" / "MacOS").iterdir():
            if exe.is_file() and not exe.is_symlink() and not os.access(str(exe), os.X_OK):
                try:
                    os.chmod(exe, 0o755)
                except OSError:
                    pass
        want = str(expected_version).strip().lstrip("vV")
        ver = staged_version(staged).strip().lstrip("vV")
        if want and ver and ver != want:
            raise ValueError("更新包版本不一致（包里是 %s，应为 %s）" % (ver, want))
    return staged


# --------------------------------------------------------------------------
# 替换 helper（旧进程退出后执行）
# --------------------------------------------------------------------------

def build_posix_helper(target, staged, tmp_dir, pid, open_cmd="/usr/bin/open"):
    """macOS 换包脚本：等旧 PID 退出 → 换上新 .app；失败回滚并重新打开旧版。"""
    q = shlex.quote
    return (
        "#!/bin/sh\n"
        "# 墨案自动更新：等旧进程退出 → 换上解压好的新版本；失败就换回旧版并重新打开。\n"
        "APP_PID=%d\n" % int(pid)
        + "TARGET=%s\n" % q(str(target))
        + "STAGED=%s\n" % q(str(staged))
        + "TMP_DIR=%s\n" % q(str(tmp_dir))
        + "OPEN_CMD=%s\n" % q(str(open_cmd))
        + 'i=0\n'
        "while kill -0 \"$APP_PID\" 2>/dev/null; do\n"
        "  i=$((i + 1))\n"
        "  if [ \"$i\" -gt 300 ]; then break; fi\n"
        "  sleep 0.2\n"
        "done\n"
        "rm -rf \"$TARGET.old\"\n"
        "if mv \"$TARGET\" \"$TARGET.old\" 2>/dev/null && mv \"$STAGED\" \"$TARGET\" 2>/dev/null; then\n"
        "  rm -rf \"$TARGET.old\" \"$TMP_DIR\"\n"
        "  \"$OPEN_CMD\" \"$TARGET\" >/dev/null 2>&1\n"
        "  exit 0\n"
        "fi\n"
        "if [ -d \"$TARGET.old\" ] && [ ! -d \"$TARGET\" ]; then\n"
        "  mv \"$TARGET.old\" \"$TARGET\" 2>/dev/null\n"
        "fi\n"
        "rm -rf \"$TMP_DIR\"\n"
        "if [ -d \"$TARGET\" ]; then\n"
        "  \"$OPEN_CMD\" \"$TARGET\" >/dev/null 2>&1\n"
        "fi\n"
        "exit 1\n"
    )


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def build_windows_helper(target, staged, tmp_dir, pid):
    """Windows 换目录脚本（PowerShell）：等旧进程退出 → 目录对调 → 启动新 exe；失败回滚。"""
    return (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        "$appPid = %d\n" % int(pid)
        + "$target = %s\n" % _ps_quote(target)
        + "$staged = %s\n" % _ps_quote(staged)
        + "$tmpDir = %s\n" % _ps_quote(tmp_dir)
        + "$old = \"$target.old\"\n"
        "$exe = Join-Path $target '墨案.exe'\n"
        "try { Wait-Process -Id $appPid -Timeout 60 } catch {}\n"
        "Start-Sleep -Milliseconds 800\n"
        "$swapped = $false\n"
        "try {\n"
        "  if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Recurse -Force }\n"
        "  Move-Item -LiteralPath $target -Destination $old -Force -ErrorAction Stop\n"
        "  Move-Item -LiteralPath $staged -Destination $target -Force -ErrorAction Stop\n"
        "  $swapped = $true\n"
        "} catch {}\n"
        "if ($swapped) {\n"
        "  Remove-Item -LiteralPath $old -Recurse -Force\n"
        "} else {\n"
        "  if ((Test-Path -LiteralPath $old) -and -not (Test-Path -LiteralPath $target)) {\n"
        "    Move-Item -LiteralPath $old -Destination $target -Force\n"
        "  }\n"
        "}\n"
        "Remove-Item -LiteralPath $tmpDir -Recurse -Force\n"
        "if (Test-Path -LiteralPath $exe) { Start-Process -FilePath $exe }\n"
    )


def windows_encoded_command(script):
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def windows_helper_argv(target, staged, tmp_dir, pid):
    script = build_windows_helper(target, staged, tmp_dir, pid)
    return [
        "powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
        "-EncodedCommand", windows_encoded_command(script),
    ]


def _spawn_detached(argv):
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)


def launch_helper(target, staged, tmp_dir, kind, pid, open_cmd="/usr/bin/open"):
    """启动脱离当前进程的替换脚本。"""
    if kind == "macos":
        script = Path(tmp_dir) / "mokean-update.sh"
        script.write_text(
            build_posix_helper(target, staged, tmp_dir, pid, open_cmd=open_cmd), encoding="utf-8",
        )
        script.chmod(0o700)
        return _spawn_detached(["/bin/sh", str(script)])
    return _spawn_detached(windows_helper_argv(target, staged, tmp_dir, pid))


# --------------------------------------------------------------------------
# 后台安装流程
# --------------------------------------------------------------------------

def _worker(urls, version, *, open_url=None, spawn_fn=None, exit_fn=None, exit_delay=None):
    exit_fn = exit_fn or (lambda: os._exit(0))
    delay = EXIT_DELAY if exit_delay is None else exit_delay
    tmp_dir = ""
    try:
        _set(version=str(version))
        tmp_dir = tempfile.mkdtemp(prefix="mokean-update-")
        zip_path = os.path.join(tmp_dir, "update.zip")

        def on_progress(got, total):
            percent = int(got * 100 / total) if total else 0
            _set(percent=percent, received=got, total=total)

        download_zip(urls, zip_path, on_progress=on_progress, open_url=open_url)
        _set(state="extracting", percent=100, message="正在解压并校验更新包…")
        staged = prepare_zip(zip_path, Path(tmp_dir) / "staged", platform_kind(), version)
        target = current_target()
        if target is None:
            raise RuntimeError("找不到正在运行的安装目录")
        _set(state="applying", percent=100, message="更新已就绪，正在重启…")
        if spawn_fn is not None:
            spawn_fn(target, staged, Path(tmp_dir))
        else:
            launch_helper(target, staged, tmp_dir, platform_kind(), os.getpid())
        time.sleep(delay)
        exit_fn()
    except Exception as exc:  # noqa: BLE001
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        _set(state="error", error=str(exc) or "更新失败，请稍后再试", message="")


def start(info):
    """开始应用内更新。返回 {ok: true, started: true} 或 {ok: false, reason}。"""
    if not info or not info.get("has_update") or not info.get("latest"):
        return {"ok": False, "reason": "当前已经是最新版本"}
    reason = install_block_reason()
    if reason:
        return {"ok": False, "reason": reason}
    url = str(info.get("url") or "").strip()
    if not url or url == info.get("page_url") or not url.lower().split("?")[0].endswith(".zip"):
        return {"ok": False, "reason": "更新包地址不可用，请到发布页手动下载"}
    urls = [url]
    mirror = str(info.get("url_mirror") or "").strip()
    if mirror and mirror != url:
        urls.append(mirror)
    with _lock:
        if _state["state"] in ("downloading", "extracting", "applying"):
            return {"ok": False, "reason": "正在更新中，请稍候"}
        _state.update(
            state="downloading", percent=0, received=0, total=0,
            message="", error="", version=str(info["latest"]),
        )
    thread = threading.Thread(
        target=_worker, args=(urls, str(info["latest"])), daemon=True, name="mokean-update",
    )
    thread.start()
    return {"ok": True, "started": True}
