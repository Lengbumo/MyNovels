#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机 AI 命令行适配层：Codex / Claude Code / Gemini CLI / OpenCode。

每个引擎只做四件事：找可执行文件、拼非交互命令、喂入写作包、取出纯文本结果。
统一的超时（10 分钟）、错误摘要与只读/最小权限参数；写作台只传一段与引擎无关的「写作包」。
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

AI_TIMEOUT = 600

ENGINE_ORDER = ["codex", "claude", "gemini", "opencode"]
ENGINE_LABELS = {
    "codex": "Codex",
    "claude": "Claude Code",
    "gemini": "Gemini CLI",
    "opencode": "OpenCode",
}
ENGINE_BINARIES = {
    "codex": ["codex"],
    "claude": ["claude"],
    "gemini": ["gemini"],
    "opencode": ["opencode"],
}


class EngineError(Exception):
    """可以直接展示给用户的错误。"""


# --------------------------------------------------------------------------
# 可执行文件探测
# --------------------------------------------------------------------------

def child_env():
    """子进程环境：补全 Finder/资源管理器启动时很短的 PATH。"""
    env = os.environ.copy()
    home = Path.home()
    if os.name == "nt":
        appdata = env.get("APPDATA") or str(home / "AppData" / "Roaming")
        local = env.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        extra = [
            str(Path(appdata) / "npm"),
            str(Path(local) / "Programs" / "codex"),
            str(Path(local) / "Microsoft" / "WindowsApps"),
            str(home / ".local" / "bin"),
        ]
    else:
        extra = [
            str(home / ".local" / "bin"),
            str(home / ".opencode" / "bin"),   # OpenCode 官方安装脚本目录
            str(home / ".claude" / "local"),   # Claude Code 本地安装目录
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
        ]
        # nvm / volta / bun 等 npm 全局命令目录（.app 启动时 PATH 里通常没有）
        for pattern in (
            str(home / ".nvm" / "versions" / "node" / "*" / "bin"),
            str(home / ".volta" / "bin"),
            str(home / ".bun" / "bin"),
            str(home / ".npm-global" / "bin"),
        ):
            for hit in sorted(glob.glob(pattern), reverse=True):
                extra.append(hit)
    parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    for p in extra:
        if p not in parts:
            parts.append(p)
    env["PATH"] = os.pathsep.join(parts)
    return env


def find_engine(engine_id):
    """返回某个引擎的可执行文件路径；找不到返回空字符串。"""
    names = ENGINE_BINARIES.get(engine_id)
    if not names:
        return ""
    path = child_env().get("PATH")
    for name in names:
        hit = shutil.which(name, path=path)
        if hit:
            return hit
    return ""


def detect():
    """探测四个引擎，顺序固定（codex / claude / gemini / opencode）。"""
    out = []
    for eid in ENGINE_ORDER:
        out.append({
            "id": eid,
            "label": ENGINE_LABELS[eid],
            "available": bool(find_engine(eid)),
        })
    return out


def status():
    """给前端用来渲染下拉框的状态。"""
    items = detect()
    default = next((i["id"] for i in items if i["available"]), None)
    return {"engines": items, "default": default}


def label_of(engine_id):
    return ENGINE_LABELS.get(engine_id, str(engine_id))


# --------------------------------------------------------------------------
# 调用
# --------------------------------------------------------------------------

def _tail(text, limit=600):
    s = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text or "")
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    return "\n".join(lines[-8:])[-limit:]


def _cmd_for(binary, args):
    """Windows 下 npm 安装的 .cmd / .bat 需要经 cmd /c 调用。"""
    if os.name == "nt" and binary.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", binary] + list(args)
    return [binary] + list(args)


def _run_piped(cmd, prompt, cwd, timeout):
    """prompt 从 stdin 喂进去（Codex / Claude Code / OpenCode 都支持）。"""
    return subprocess.run(
        cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(cwd), env=child_env(), timeout=timeout,
    )


def _run_no_input(cmd, cwd, timeout):
    """prompt 已放在命令行参数里（Gemini CLI 的 -p），stdin 直接关闭。"""
    return subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(cwd), env=child_env(), timeout=timeout,
    )


def _detail(proc):
    return _tail(proc.stderr) or _tail(proc.stdout) or "没有详细报错"


def _run_codex(binary, prompt, cwd, timeout):
    # Codex 把最终回复写到 --output-last-message 指定的文件里，比解析 stdout 干净
    out_dir = Path(tempfile.mkdtemp(prefix="mynovels-ai-"))
    out_file = out_dir / "reply.md"
    args = [
        "exec",
        "--skip-git-repo-check",
        "--sandbox", "read-only",      # 只读沙箱，不能改稿子或其它文件
        "--ephemeral",                 # 不保留会话文件
        "--color", "never",
        "--output-last-message", str(out_file),
        "-",                           # prompt 从 stdin 读
    ]
    try:
        proc = _run_piped(_cmd_for(binary, args), prompt, cwd, timeout)
        if proc.returncode != 0:
            raise EngineError("Codex 这次没有生成成功：" + _detail(proc))
        text = out_file.read_text(encoding="utf-8", errors="replace").strip() if out_file.is_file() else ""
        if not text:
            text = (proc.stdout or "").strip()
        if not text:
            raise EngineError("Codex 没有返回内容，请再试一次，或改用「复制写作包」。")
        return text
    finally:
        shutil.rmtree(str(out_dir), ignore_errors=True)


def _run_claude(binary, prompt, cwd, timeout):
    # --tools "" 禁用全部工具；--safe-mode 不加载 CLAUDE.md / skills / MCP / hooks；不落会话文件
    args = [
        "-p",
        "--output-format", "text",
        "--tools", "",
        "--no-session-persistence",
        "--safe-mode",
    ]
    proc = _run_piped(_cmd_for(binary, args), prompt, cwd, timeout)
    text = (proc.stdout or "").strip()
    if proc.returncode != 0 or not text:
        raise EngineError("Claude Code 这次没有生成成功：" + _detail(proc))
    return text


def _run_gemini(binary, prompt, cwd, timeout):
    # --approval-mode plan 是官方定义的 strict read-only 模式；json 输出里 response 字段是纯文本结果
    args = ["-p", prompt, "--approval-mode", "plan", "--output-format", "json"]
    proc = _run_no_input(_cmd_for(binary, args), cwd, timeout)
    raw = (proc.stdout or "").strip()
    text = ""
    err = ""
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            text = str(data.get("response") or "").strip()
            e = data.get("error")
            if e:
                err = json.dumps(e, ensure_ascii=False)[:400] if not isinstance(e, str) else e[:400]
    except (ValueError, TypeError):
        pass
    if proc.returncode != 0 or not text:
        detail = err or _detail(proc)
        raise EngineError("Gemini CLI 这次没有生成成功：" + detail)
    return text


def _run_opencode(binary, prompt, cwd, timeout):
    # OpenCode 的 plan 代理：探索与规划，不改项目文件；prompt 从 stdin 传入（无 message 参数时读取 stdin）
    args = ["run", "--agent", "plan", "--format", "default"]
    proc = _run_piped(_cmd_for(binary, args), prompt, cwd, timeout)
    text = (proc.stdout or "").strip()
    if proc.returncode != 0 or not text:
        raise EngineError("OpenCode 这次没有生成成功：" + _detail(proc))
    return text


_RUNNERS = {
    "codex": _run_codex,
    "claude": _run_claude,
    "gemini": _run_gemini,
    "opencode": _run_opencode,
}


def run_engine(engine_id, prompt, cwd, timeout=AI_TIMEOUT):
    """调用一个本机 AI 引擎，成功返回纯文本，失败抛 EngineError。"""
    if engine_id not in ENGINE_LABELS:
        raise EngineError("不认识的本机 AI 引擎：" + str(engine_id))
    label = ENGINE_LABELS[engine_id]
    binary = find_engine(engine_id)
    if not binary:
        raise EngineError(f"本机没有检测到 {label} 命令行。请换一个引擎，或改用「复制写作包」。")
    try:
        return _RUNNERS[engine_id](binary, prompt, cwd, timeout)
    except subprocess.TimeoutExpired:
        raise EngineError(f"{label} 想了太久（超过 {max(1, timeout // 60)} 分钟）已经停下来了。可以改用「复制写作包」去网页 AI 里写。")
    except EngineError:
        raise
    except OSError as exc:
        raise EngineError(f"没能启动 {label}：{exc}")
