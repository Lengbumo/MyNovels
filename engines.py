#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机 AI 命令行适配层：Codex / Claude Code / Gemini CLI / OpenCode。

每个引擎只做四件事：找可执行文件、拼非交互命令、喂入写作包、把结果解析成
thinking / output 事件。写作台只传一段与引擎无关的「写作包」，CLI 一律按只读方式调用。
"""
from __future__ import annotations

import glob
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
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
        binary = find_engine(eid)
        out.append({
            "id": eid,
            "label": ENGINE_LABELS[eid],
            "available": bool(binary),
            "path": binary or "",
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
# 子进程与文本工具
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


def _stop_process(proc):
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


def _run_process(cmd, cwd, timeout, stdin_text=None, on_line=None, cancel=None):
    """运行子进程并逐行读取 stdout/stderr，支持超时与外部取消。"""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd),
        env=child_env(),
        bufsize=1,
    )

    if stdin_text is not None:
        def feed():
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass

        threading.Thread(target=feed, daemon=True).start()

    lines_q = queue.Queue()
    streams = {"stdout": proc.stdout, "stderr": proc.stderr}
    closed = {"stdout": False, "stderr": False}
    output = {"stdout": [], "stderr": []}

    def pump(tag, stream):
        try:
            for line in iter(stream.readline, ""):
                lines_q.put((tag, line))
        except Exception:  # noqa: BLE001
            pass
        finally:
            lines_q.put((tag, None))

    for tag, stream in streams.items():
        threading.Thread(target=pump, args=(tag, stream), daemon=True).start()

    deadline = time.monotonic() + timeout
    try:
        while not (closed["stdout"] and closed["stderr"]):
            if cancel is not None and cancel.is_set():
                _stop_process(proc)
                raise EngineError("已停止生成。")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _stop_process(proc)
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)
            try:
                tag, line = lines_q.get(timeout=min(0.12, max(0.01, remaining)))
            except queue.Empty:
                continue
            if line is None:
                closed[tag] = True
                continue
            output[tag].append(line)
            if on_line:
                on_line(tag, line)

        try:
            returncode = proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            _stop_process(proc)
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout)
        if cancel is not None and cancel.is_set():
            raise EngineError("已停止生成。")
        return returncode, "".join(output["stdout"]), "".join(output["stderr"])
    finally:
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass

def _text_of(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_text_of(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "content", "thinking", "reasoning", "summary"):
            if key in value:
                return _text_of(value[key])
    return ""


def _emit_delta(state, on_event, kind, delta):
    if not delta:
        return
    state[kind] += delta
    on_event({"type": kind, "delta": delta})


def _emit_cumulative(state, on_event, kind, text):
    if not text:
        return
    prev = state[kind]
    if text == prev:
        return
    if prev and text.startswith(prev):
        delta = text[len(prev):]
    else:
        delta = text
    _emit_delta(state, on_event, kind, delta)


def _emit_usage(state, on_event, usage):
    if isinstance(usage, dict) and usage:
        state["usage"] = usage
        on_event({"type": "usage", "usage": usage})


def _new_state():
    return {"thinking": "", "output": "", "usage": None}


# --------------------------------------------------------------------------
# Codex
# --------------------------------------------------------------------------

def _codex_line_handler(state, on_event):
    def handle(tag, line):
        if tag != "stdout":
            return
        raw = (line or "").strip()
        if not raw:
            return
        try:
            obj = json.loads(raw)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        typ = obj.get("type")
        if typ in ("item.completed", "item.updated", "item.started"):
            item = obj.get("item")
            if not isinstance(item, dict):
                return
            it = item.get("type")
            if it in ("reasoning", "thinking"):
                text = _text_of(item.get("summary") or item.get("text") or item.get("content"))
                _emit_cumulative(state, on_event, "thinking", text)
            elif it == "agent_message":
                text = _text_of(item.get("text") or item.get("content"))
                _emit_cumulative(state, on_event, "output", text)
            elif it == "error":
                if item.get("severity") == "warning":
                    return
                msg = item.get("message") or "执行失败"
                raise EngineError("Codex 这次没有生成成功：" + str(msg))
        elif typ == "turn.failed":
            err = obj.get("error")
            msg = err.get("message") if isinstance(err, dict) else err
            raise EngineError("Codex 这次没有生成成功：" + str(msg or "执行失败"))
        elif typ == "error":
            msg = obj.get("message") or "执行失败"
            raise EngineError("Codex 这次没有生成成功：" + str(msg))
        elif typ == "turn.completed":
            _emit_usage(state, on_event, obj.get("usage"))

    return handle


def _codex_mcp_server_names():
    """读取用户 Codex 配置里定义的 MCP 服务名，仅用于本次命令临时禁用。"""
    home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    path = home / "config.toml"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        import tomllib  # Python 3.11+
        data = tomllib.loads(raw)
        servers = data.get("mcp_servers")
        if isinstance(servers, dict):
            return sorted(str(k) for k in servers.keys())
    except Exception:  # noqa: BLE001
        pass
    names = []
    for quoted, plain in re.findall(r'(?m)^\s*\[mcp_servers\.(?:"([^"]+)"|([A-Za-z0-9_-]+))\]\s*$', raw):
        names.append(quoted or plain)
    return sorted(set(names))


def _toml_key(name):
    if re.match(r"^[A-Za-z0-9_-]+$", name or ""):
        return name
    return json.dumps(str(name), ensure_ascii=False)


def _codex_base_args():
    """保留登录与模型配置，同时跳过插件与本机 MCP 服务、关闭审批提示。"""
    args = ["exec", "-c", "features.plugins=false"]
    for name in _codex_mcp_server_names():
        args += ["-c", "mcp_servers.%s.enabled=false" % _toml_key(name)]
    args += ["-c", 'approval_policy="never"']
    return args


def _run_codex_stream(binary, prompt, cwd, timeout, on_event, cancel):
    out_dir = Path(tempfile.mkdtemp(prefix="mynovels-ai-"))
    out_file = out_dir / "reply.md"
    # 保留用户的登录与模型配置，但跳过插件与本机 MCP 服务、关闭审批提示：
    # 写作台只要一段纯文本，避免无关 MCP 启动拖慢或卡住生成。
    args = _codex_base_args() + [
        "--skip-git-repo-check",
        "--sandbox", "read-only",
        "--ephemeral",
        "--color", "never",
        "--json",
        "--output-last-message", str(out_file),
        "-",
    ]
    state = _new_state()
    try:
        on_event({"type": "status", "target": "thinking", "message": "Codex 正在读写作包、组织内容…"})
        on_event({"type": "status", "target": "output", "message": "Codex 会在生成结束后一次返回成稿…"})
        rc, stdout, stderr = _run_process(
            _cmd_for(binary, args), cwd, timeout, stdin_text=prompt,
            on_line=_codex_line_handler(state, on_event), cancel=cancel,
        )
        if rc != 0:
            raise EngineError("Codex 这次没有生成成功：" + (_tail(stderr) or _tail(stdout) or "没有详细报错"))
        if not state["output"].strip() and out_file.is_file():
            text = out_file.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                _emit_cumulative(state, on_event, "output", text)
        text = state["output"].strip()
        if not text:
            raise EngineError("Codex 没有返回内容，请再试一次，或改用「复制写作包」。")
        return {"text": text, "thinking": state["thinking"].strip(), "usage": state["usage"] or {}}
    finally:
        shutil.rmtree(str(out_dir), ignore_errors=True)


# --------------------------------------------------------------------------
# Claude Code
# --------------------------------------------------------------------------

def _claude_line_handler(state, on_event):
    def handle(tag, line):
        if tag != "stdout":
            return
        raw = (line or "").strip()
        if not raw:
            return
        try:
            obj = json.loads(raw)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        typ = obj.get("type")
        if typ == "stream_event":
            ev = obj.get("event")
            if isinstance(ev, dict) and ev.get("type") == "content_block_delta":
                delta = ev.get("delta") if isinstance(ev.get("delta"), dict) else {}
                dtype = delta.get("type")
                if dtype == "thinking_delta":
                    state["saw_thinking_delta"] = True
                    _emit_delta(state, on_event, "thinking", _text_of(delta.get("thinking") or delta.get("text")))
                elif dtype == "text_delta":
                    state["saw_text_delta"] = True
                    _emit_delta(state, on_event, "output", _text_of(delta.get("text")))
        elif typ == "assistant":
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            content = msg.get("content")
            if not isinstance(content, list):
                return
            for block in content:
                if not isinstance(block, dict):
                    continue
                bt = block.get("type")
                if bt == "thinking" and not state.get("saw_thinking_delta"):
                    text = _text_of(block.get("thinking") or block.get("text"))
                    _emit_cumulative(state, on_event, "thinking", text)
                elif bt == "text" and not state.get("saw_text_delta"):
                    text = _text_of(block.get("text"))
                    _emit_cumulative(state, on_event, "output", text)
        elif typ == "result":
            if obj.get("is_error") or str(obj.get("subtype") or "").startswith("error"):
                msg = obj.get("result") or obj.get("error") or "执行失败"
                if isinstance(msg, dict):
                    msg = msg.get("message") or msg
                raise EngineError("Claude Code 这次没有生成成功：" + str(msg))
            if not state["output"].strip():
                _emit_cumulative(state, on_event, "output", _text_of(obj.get("result")))
            _emit_usage(state, on_event, obj.get("usage"))

    return handle


def _run_claude_stream(binary, prompt, cwd, timeout, on_event, cancel):
    args = [
        "-p",
        "--output-format", "stream-json",
        "--include-partial-messages",
        "--verbose",
        "--tools", "",
        "--no-session-persistence",
        "--safe-mode",
    ]
    state = _new_state()
    state.update({"saw_thinking_delta": False, "saw_text_delta": False})
    rc, stdout, stderr = _run_process(
        _cmd_for(binary, args), cwd, timeout, stdin_text=prompt,
        on_line=_claude_line_handler(state, on_event), cancel=cancel,
    )
    if rc != 0 or not state["output"].strip():
        raise EngineError("Claude Code 这次没有生成成功：" + (_tail(stderr) or _tail(stdout) or "没有详细报错"))
    return {"text": state["output"].strip(), "thinking": state["thinking"].strip(), "usage": state["usage"] or {}}


# --------------------------------------------------------------------------
# Gemini CLI / OpenCode（保持只读参数，解析最终结果）
# --------------------------------------------------------------------------

def _run_gemini_stream(binary, prompt, cwd, timeout, on_event, cancel):
    on_event({"type": "status", "message": "等待 Gemini CLI 返回完整结果…"})
    args = ["-p", prompt, "--approval-mode", "plan", "--output-format", "json"]
    state = _new_state()
    rc, stdout, stderr = _run_process(_cmd_for(binary, args), cwd, timeout, cancel=cancel)
    raw = (stdout or "").strip()
    text = ""
    err = ""
    data = None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        text = str(data.get("response") or "").strip()
        e = data.get("error")
        if e:
            err = e.get("message") if isinstance(e, dict) else str(e)
            err = str(err or "")[:400]
        extra = data.get("thinking") or data.get("reasoning") or data.get("thoughts")
        if extra:
            _emit_cumulative(state, on_event, "thinking", _text_of(extra))
    if rc != 0 or not text:
        raise EngineError("Gemini CLI 这次没有生成成功：" + (err or _tail(stderr) or _tail(stdout) or "没有详细报错"))
    _emit_cumulative(state, on_event, "output", text)
    return {"text": state["output"].strip(), "thinking": state["thinking"].strip(), "usage": state["usage"] or {}}


def _run_opencode_stream(binary, prompt, cwd, timeout, on_event, cancel):
    on_event({"type": "status", "message": "等待 OpenCode 返回成稿…"})
    args = ["run", "--agent", "plan", "--format", "default"]
    state = _new_state()
    rc, stdout, stderr = _run_process(
        _cmd_for(binary, args), cwd, timeout, stdin_text=prompt, cancel=cancel,
    )
    text = (stdout or "").strip()
    if rc != 0 or not text:
        raise EngineError("OpenCode 这次没有生成成功：" + (_tail(stderr) or _tail(stdout) or "没有详细报错"))
    _emit_cumulative(state, on_event, "output", text)
    return {"text": state["output"].strip(), "thinking": state["thinking"].strip(), "usage": state["usage"] or {}}


_STREAM_RUNNERS = {
    "codex": _run_codex_stream,
    "claude": _run_claude_stream,
    "gemini": _run_gemini_stream,
    "opencode": _run_opencode_stream,
}


def stream_engine(engine_id, prompt, cwd, on_event, timeout=AI_TIMEOUT, cancel=None):
    """流式调用一个本机 AI 引擎，返回 {text, thinking, usage}。"""
    if engine_id not in ENGINE_LABELS:
        raise EngineError("不认识的本机 AI 引擎：" + str(engine_id))
    label = ENGINE_LABELS[engine_id]
    binary = find_engine(engine_id)
    if not binary:
        raise EngineError(f"本机没有检测到 {label} 命令行。请换一个引擎，或改用「复制写作包」。")
    try:
        return _STREAM_RUNNERS[engine_id](binary, prompt, cwd, timeout, on_event, cancel)
    except subprocess.TimeoutExpired:
        raise EngineError(f"{label} 想了太久（超过 {max(1, timeout // 60)} 分钟）已经停下来了。可以改用「复制写作包」去网页 AI 里写。")
    except EngineError:
        raise
    except OSError as exc:
        raise EngineError(f"没能启动 {label}：{exc}")
