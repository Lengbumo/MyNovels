#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自定义 OpenAI 兼容 API 的最小流式客户端，只用 Python 标准库。

- 支持 SSE（text/event-stream）与普通 JSON 响应
- 解析常见的 reasoning_content / reasoning / content 字段
- 不记录、不回显 API Key；错误信息会先做脱敏
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

DEFAULT_TIMEOUT = 600
TEST_TIMEOUT = 30


class ApiEngineError(Exception):
    """可以直接展示给用户的 API 调用错误。"""


def chat_completions_url(base_url):
    url = str(base_url or "").strip().rstrip("/")
    if not url:
        raise ApiEngineError("API 地址为空")
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def ssl_context():
    """HTTPS 证书校验上下文。

    macOS 打包版（PyInstaller）里 OpenSSL 的默认证书目录还停在构建机路径，
    用户机器上找不到 cert.pem，所有 HTTPS 都会报：
    [SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate。
    这里显式补上 macOS 自带的系统根证书；Windows 的 ssl 默认会读系统证书库。
    """
    ctx = ssl.create_default_context()
    if sys.platform == "darwin":
        for ca_file in ("/etc/ssl/cert.pem",):
            if not os.path.isfile(ca_file):
                continue
            try:
                ctx.load_verify_locations(cafile=ca_file)
                break
            except (ssl.SSLError, OSError):
                continue
    return ctx


def _opener_for(url):
    host = (urlsplit(url).hostname or "").lower()
    handlers = [urllib.request.HTTPSHandler(context=ssl_context())]
    if host in ("localhost", "127.0.0.1", "::1"):
        handlers.insert(0, urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _redact(text, api_key):
    s = str(text or "")
    if api_key:
        s = s.replace(str(api_key), "***")
    return s


def _json_error_text(raw):
    text = str(raw or "").strip()
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return text[:300]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or err
            return str(msg)[:300]
        if err:
            return str(err)[:300]
        msg = data.get("message") or data.get("detail")
        if msg:
            return str(msg)[:300]
    return text[:300]


def _http_error(exc, api_key):
    try:
        raw = exc.read(65536).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        raw = ""
    detail = _json_error_text(raw)
    msg = f"API 返回 HTTP {exc.code}" + (f"：{detail}" if detail else "")
    return ApiEngineError(_redact(msg, api_key))


def _open_request(url, payload, api_key, accept, timeout):
    headers = {
        "Content-Type": "application/json",
        "Accept": accept,
        "User-Agent": "MyNovels/0.1",
    }
    if api_key:
        headers["Authorization"] = "Bearer " + str(api_key)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        return _opener_for(url).open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise _http_error(exc, api_key)
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise ApiEngineError("API 响应超时，请检查网络或换一个地址试试。")
        raise ApiEngineError(_redact(f"连接 API 失败：{reason}", api_key))
    except (socket.timeout, TimeoutError):
        raise ApiEngineError("API 响应超时，请检查网络或换一个地址试试。")


def _text_value(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_text_value(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "content", "thinking", "reasoning", "summary"):
            if key in value:
                return _text_value(value.get(key))
    return ""


def _extract_parts(obj):
    if not isinstance(obj, dict):
        return "", "", None
    if obj.get("error"):
        err = obj.get("error")
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise ApiEngineError("API 返回错误：" + str(msg or "未知错误"))
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else None
    choices = obj.get("choices")
    if not isinstance(choices, list) or not choices:
        return "", "", usage
    choice = choices[0] if isinstance(choices[0], dict) else {}
    part = choice.get("delta")
    if not isinstance(part, dict):
        part = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    thinking = ""
    for key in ("reasoning_content", "reasoning", "thinking"):
        if part.get(key):
            thinking += _text_value(part.get(key))
    if not thinking and part.get("reasoning_details"):
        thinking = _text_value(part.get("reasoning_details"))
    content = _text_value(part.get("content"))
    if not content:
        content = _text_value(choice.get("text"))
    return thinking, content, usage


def _add_event(state, on_event, kind, delta):
    if not delta:
        return
    state[kind] += delta
    state["has_" + kind] = True
    on_event({"type": kind, "delta": delta})


def _consume_json_chunk(obj, state, on_event):
    thinking, content, usage = _extract_parts(obj)
    if usage:
        state["usage"] = usage
        on_event({"type": "usage", "usage": usage})
    _add_event(state, on_event, "thinking", thinking)
    _add_event(state, on_event, "output", content)


def _consume_sse_text(raw_text, state, on_event, cancel=None):
    for raw_line in str(raw_text or "").splitlines():
        if cancel is not None and cancel.is_set():
            raise ApiEngineError("已停止生成。")
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        if payload == "[DONE]":
            break
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        _consume_json_chunk(obj, state, on_event)


def stream_chat(target, prompt, on_event, timeout=DEFAULT_TIMEOUT, cancel=None):
    """调用自定义 API 并逐段回调 thinking / output 事件。"""
    base_url = str((target or {}).get("base_url") or "").strip()
    model = str((target or {}).get("model") or "").strip()
    api_key = str((target or {}).get("api_key") or "").strip()
    if not base_url or not model:
        raise ApiEngineError("自定义 API 还没有配置完整")
    url = chat_completions_url(base_url)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
    }
    state = {"thinking": "", "output": "", "usage": None, "has_thinking": False, "has_output": False}
    on_event({"type": "status", "message": "已连接自定义 API，等待模型响应…"})
    try:
        with _open_request(url, payload, api_key, "text/event-stream", timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" in ctype or "ndjson" in ctype:
                for raw_line in resp:
                    if cancel is not None and cancel.is_set():
                        raise ApiEngineError("已停止生成。")
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data:
                        continue
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    _consume_json_chunk(obj, state, on_event)
            else:
                raw = resp.read().decode("utf-8", errors="replace")
                stripped = raw.strip()
                if not stripped:
                    raise ApiEngineError("API 没有返回内容。")
                if stripped.startswith("data:"):
                    _consume_sse_text(stripped, state, on_event, cancel)
                else:
                    try:
                        obj = json.loads(stripped)
                    except ValueError:
                        raise ApiEngineError("API 返回的内容无法解析。")
                    _consume_json_chunk(obj, state, on_event)
    except ApiEngineError:
        raise
    except (socket.timeout, TimeoutError):
        raise ApiEngineError("API 响应超时，请检查网络或换一个地址试试。")
    except OSError as exc:
        raise ApiEngineError(_redact(f"读取 API 响应失败：{exc}", api_key))

    text = state["output"].strip()
    if not text:
        raise ApiEngineError("API 没有返回正文内容，请检查模型名称或服务商是否支持流式对话。")
    return {"text": text, "thinking": state["thinking"].strip(), "usage": state["usage"] or {}}


def _read_json_response(url, payload, api_key, timeout):
    with _open_request(url, payload, api_key, "application/json", timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except ValueError:
        raise ApiEngineError("API 返回的内容无法解析。")
    return data


def test_connection(target, timeout=TEST_TIMEOUT):
    """发送一次很短的测试请求；返回模型是否成功响应。"""
    base_url = str((target or {}).get("base_url") or "").strip()
    model = str((target or {}).get("model") or "").strip()
    api_key = str((target or {}).get("api_key") or "").strip()
    if not base_url or not model:
        raise ApiEngineError("请填写 API 地址和模型名称")
    url = chat_completions_url(base_url)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "只回复 OK"}],
        "stream": False,
        "max_tokens": 16,
    }
    started = time.monotonic()
    try:
        data = _read_json_response(url, payload, api_key, timeout)
    except ApiEngineError as exc:
        # 个别新模型不接受 max_tokens；仅在这种明确报错时去掉长度限制重试一次。
        if "max_tokens" not in str(exc).lower():
            raise
        payload.pop("max_tokens", None)
        data = _read_json_response(url, payload, api_key, timeout)
    if not isinstance(data, dict):
        raise ApiEngineError("API 返回格式不正确")
    if data.get("error"):
        err = data.get("error")
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise ApiEngineError(_redact("API 返回错误：" + str(msg or "未知错误"), api_key))
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ApiEngineError("API 已连接，但响应里没有 choices")
    reply = ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    msg = first.get("message") if isinstance(first.get("message"), dict) else {}
    reply = _text_value(msg.get("content")).strip()
    latency = int((time.monotonic() - started) * 1000)
    message = "连接成功，模型已经响应"
    if reply:
        message += f"：{reply[:24]}"
    return {"ok": True, "model": model, "latency_ms": latency, "message": _redact(message, api_key)}
