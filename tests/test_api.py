# -*- coding: utf-8 -*-
"""HTTP 接口冒烟测试：python3 -m unittest discover -s tests -v"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402
import ai_config  # noqa: E402


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = base / "我的书架"
        core.TRASH_DIR = base / "回收站"
        core.BACKUP_DIR = base / ".历史备份"
        core.ensure_dirs()
        self._ai_orig = appmod.ai_config.CONFIG_PATH
        appmod.ai_config.CONFIG_PATH = base / "ai-config.json"
        self._task_orig = appmod.TASK_LOG_PATH
        appmod.TASK_LOG_PATH = base / "ai-tasks.json"
        self.server = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        appmod.ai_config.CONFIG_PATH = self._ai_orig
        appmod.TASK_LOG_PATH = self._task_orig
        self._tmp.cleanup()

    # ---------- helpers ----------
    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def request(self, method, path, body=None, raw=False):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url(path), data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                content = resp.read()
                return resp.status, (content.decode("utf-8") if raw else json.loads(content.decode("utf-8")))
        except urllib.error.HTTPError as exc:
            content = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, json.loads(content)
            except Exception:
                return exc.code, content

    def stream_request(self, path, body):
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.url(path), data=data, method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8")
                events = [json.loads(line) for line in raw.splitlines() if line.strip()]
                return resp.status, events
        except urllib.error.HTTPError as exc:
            content = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, json.loads(content)
            except Exception:
                return exc.code, content

    def make_book(self, title="接口测试书"):
        code, data = self.request("POST", "/api/books", {"title": title, "genre": "悬疑", "idea": "一个接口测试故事"})
        self.assertEqual(code, 200, data)
        return data["book"]["name"]

    # ---------- tests ----------
    def test_static_pages_served(self):
        code, html = self.request("GET", "/", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("墨案", html)
        code, js = self.request("GET", "/static/app.js", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("墨案", js)
        code, css = self.request("GET", "/static/styles.css", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("--paper", css)
        code, _ = self.request("GET", "/static/../app.py", raw=True)
        self.assertEqual(code, 404)
        code, data = self.request("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertEqual(data["app"], "mynovels")

    def test_bootstrap_empty_then_books(self):
        code, data = self.request("GET", "/api/bootstrap")
        self.assertEqual(code, 200)
        self.assertEqual(data["books"], [])
        self.assertIn("engines", data["ai"])
        self.assertEqual([e["id"] for e in data["ai"]["engines"]], ["codex", "claude", "gemini", "opencode"])
        self.assertIn("api", data["ai"])
        self.assertFalse(data["ai"]["api"]["configured"])
        self.assertNotIn("api_key", json.dumps(data["ai"]))
        name = self.make_book()
        code, data = self.request("GET", "/api/bootstrap")
        self.assertEqual([b["name"] for b in data["books"]], [name])

    def test_book_detail_file_roundtrip_and_conflict(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("GET", f"/api/books/{q}")
        self.assertEqual(code, 200)
        book = data["book"]
        self.assertEqual(len(book["core"]), 7)
        path = "00-总纲与世界观.md"
        code, data = self.request("GET", f"/api/books/{q}/file?path=" + urllib.parse.quote(path))
        self.assertEqual(code, 200)
        doc = data["doc"]
        text = doc["text"].replace("筹备中", "连载中")
        code, saved = self.request("PUT", f"/api/books/{q}/file", {"path": path, "text": text, "base_version": doc["version"]})
        self.assertEqual(code, 200)
        new_version = saved["doc"]["version"]
        self.assertNotEqual(new_version, doc["version"])
        # 用旧版本覆盖 → 409
        code, err = self.request("PUT", f"/api/books/{q}/file", {"path": path, "text": text, "base_version": doc["version"]})
        self.assertEqual(code, 409)
        self.assertIn("别处", err["error"])
        # 不带版本（强制覆盖）可以成功
        code, saved2 = self.request("PUT", f"/api/books/{q}/file", {"path": path, "text": text})
        self.assertEqual(code, 200)
        self.assertIn("连载中", saved2["doc"]["text"])

    def test_path_traversal_blocked_over_http(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        for bad in ("../x.md", "..%2F..%2Fetc%2Fpasswd.md", "%2Fetc%2Fx.md"):
            code, data = self.request("GET", f"/api/books/{q}/file?path={bad}")
            self.assertIn(code, (400, 404), (bad, data))
        code, data = self.request("GET", "/api/books/..%2F..%2Fetc/file?path=a.md")
        self.assertIn(code, (400, 404))

    def test_chapter_flow_and_apply(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("POST", f"/api/books/{q}/chapters", {"title": "雾起西市"})
        self.assertEqual(code, 200, data)
        doc = data["doc"]
        self.assertEqual(doc["heading"], "# 第 1 章 雾起西市")
        new_raw = doc["prefix"] + doc["heading"] + "\n\n" + "暮鼓响过三声，雾从坊墙根涨上来。" * 6 + "\n"
        code, saved = self.request("PUT", f"/api/books/{q}/file", {"path": doc["path"], "text": new_raw, "base_version": doc["version"]})
        self.assertEqual(code, 200)
        # 续写
        code, data = self.request("POST", f"/api/books/{q}/apply", {"kind": "continue", "path": doc["path"], "text": "AI 续写的一段。"})
        self.assertEqual(code, 200, data)
        self.assertIn("AI 续写的一段", data["result"]["body"])
        self.assertEqual(data["book"]["chapters"][0]["words"] > 20, True)
        # 润色
        polished = "雾从坊墙根漫上来，比昨夜更浓。" * 4
        code, data = self.request("POST", f"/api/books/{q}/apply", {"kind": "polish", "path": doc["path"], "text": polished})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["result"]["body"].strip(), polished)
        # 出细纲
        code, data = self.request("POST", f"/api/books/{q}/apply", {"kind": "outline", "path": doc["path"], "text": "第 2 章细纲：让主角追查灯芯。"})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["result"]["path"], "03-当前进度.md")
        # 完成本章
        code, data = self.request("POST", f"/api/books/{q}/chapters/complete", {"path": doc["path"]})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["book"]["latest_chapter"], 1)
        self.assertEqual(data["book"]["next_chapter"], 2)
        self.assertEqual(data["chapter"]["prefix"].count("status: 定稿"), 1)

    def test_pack_endpoint(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("POST", f"/api/books/{q}/pack", {"kind": "outline", "path": None, "extra": "节奏快一点"})
        self.assertEqual(code, 200, data)
        self.assertIn("节奏快一点", data["pack"])
        self.assertIn("总纲与世界观", [s["label"] for s in data["sources"]])
        # 续写没有章节 → 400
        code, err = self.request("POST", f"/api/books/{q}/pack", {"kind": "continue", "path": None})
        self.assertEqual(code, 400)

    def test_delete_book_over_http(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("DELETE", f"/api/books/{q}")
        self.assertEqual(code, 200, data)
        code, data = self.request("GET", f"/api/books/{q}")
        self.assertEqual(code, 404)

    AI_FAKE = {
        "engines": [
            {"id": "codex", "label": "Codex", "available": True, "path": "/x/codex"},
            {"id": "claude", "label": "Claude Code", "available": True, "path": "/x/claude"},
            {"id": "gemini", "label": "Gemini CLI", "available": False, "path": ""},
            {"id": "opencode", "label": "OpenCode", "available": False, "path": ""},
        ],
        "default": "codex",
    }

    def test_ai_stream_assembles_pack_and_emits_events(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        calls = {}

        def fake_stream(engine, prompt, cwd, on_event, timeout=600, cancel=None):
            calls.update(engine=engine, prompt=prompt, cwd=cwd)
            on_event({"type": "thinking", "delta": "先看伏笔"})
            on_event({"type": "output", "delta": "AI 的回复"})
            return {"text": "AI 的回复", "thinking": "先看伏笔", "usage": {"reasoning_output_tokens": 4}}

        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "stream_engine", side_effect=fake_stream) as mocked:
            code, events = self.stream_request(
                f"/api/books/{q}/ai/stream",
                {"kind": "outline", "path": None, "extra": "节奏轻一点", "engine": "codex"},
            )
        self.assertEqual(code, 200, events)
        self.assertEqual(mocked.call_args[0][0], "codex")
        self.assertEqual([e["type"] for e in events[:4]], ["start", "thinking", "output", "done"])
        self.assertEqual(events[3]["text"], "AI 的回复")
        self.assertEqual(events[3]["thinking"], "先看伏笔")
        self.assertEqual(events[3]["usage"]["reasoning_output_tokens"], 4)
        self.assertEqual(calls["engine"], "codex")
        self.assertIn("节奏轻一点", calls["prompt"])
        self.assertIn("总纲与世界观", calls["prompt"])
        self.assertEqual(Path(calls["cwd"]).name, name)

    def test_ai_stream_honours_selected_engine(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)

        def fake_stream(engine, prompt, cwd, on_event, timeout=600, cancel=None):
            on_event({"type": "output", "delta": "Claude 的回复"})
            return {"text": "Claude 的回复", "thinking": "", "usage": {}}

        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "stream_engine", side_effect=fake_stream) as mocked:
            code, events = self.stream_request(
                f"/api/books/{q}/ai/stream",
                {"kind": "outline", "path": None, "engine": "claude"},
            )
        self.assertEqual(code, 200, events)
        self.assertEqual(events[0]["engine"], "claude")
        self.assertEqual(events[0]["engine_label"], "Claude Code")
        self.assertEqual(events[-1]["text"], "Claude 的回复")
        self.assertEqual(mocked.call_args[0][0], "claude")

    def test_ai_stream_rejects_unavailable_engine(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE):
            code, data = self.request(
                "POST", f"/api/books/{q}/ai/stream",
                {"kind": "outline", "path": None, "engine": "gemini"},
            )
        self.assertEqual(code, 400)
        self.assertIn("Gemini CLI", data["error"])

    def test_ai_stream_without_any_engine_returns_friendly_400(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        fake = {"engines": [{"id": "codex", "label": "Codex", "available": False}], "default": None}
        with patch.object(appmod.engines, "status", return_value=fake):
            code, data = self.request("POST", f"/api/books/{q}/ai/stream", {"kind": "outline", "path": None})
        self.assertEqual(code, 400)
        self.assertIn("复制写作包", data["error"])
        self.assertIn("AI 设置", data["error"])

    def test_ai_stream_uses_custom_api_when_configured(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, saved = self.request("PUT", "/api/ai/config", {
            "base_url": "https://api.example.com/v1/",
            "model": "demo-model",
            "api_key": "sk-test-123",
            "default_engine": "api",
        })
        self.assertEqual(code, 200, saved)
        fake_no_cli = {"engines": [{"id": "codex", "label": "Codex", "available": False}], "default": None}
        captured = {}

        def fake_api(target, prompt, on_event, timeout=600, cancel=None):
            captured.update(target=target, prompt=prompt)
            on_event({"type": "thinking", "delta": "API 思考"})
            on_event({"type": "output", "delta": "API 正文"})
            return {"text": "API 正文", "thinking": "API 思考", "usage": {}}

        with patch.object(appmod.engines, "status", return_value=fake_no_cli), \
             patch.object(appmod.api_ai, "stream_chat", side_effect=fake_api):
            code, events = self.stream_request(
                f"/api/books/{q}/ai/stream",
                {"kind": "outline", "path": None},
            )
        self.assertEqual(code, 200, events)
        self.assertEqual(events[0]["engine"], "api")
        self.assertIn("demo-model", events[0]["engine_label"])
        self.assertEqual(events[-1]["text"], "API 正文")
        self.assertEqual(captured["target"]["api_key"], "sk-test-123")
        self.assertEqual(captured["target"]["base_url"], "https://api.example.com/v1")
        self.assertIn("总纲与世界观", captured["prompt"])

    def test_ai_config_set_default_engine_only(self):
        from unittest.mock import patch
        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE):
            code, data = self.request("PUT", "/api/ai/config", {"default_engine": "claude"})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["selected"], "claude")
        self.assertEqual(data["default"], "claude")

    def test_ai_stream_cancel_sets_server_cancel_event(self):
        from unittest.mock import patch
        started = threading.Event()
        cancelled = threading.Event()
        result = []
        name = self.make_book()
        q = urllib.parse.quote(name)

        def fake_stream(engine, prompt, cwd, on_event, timeout=600, cancel=None):
            started.set()
            for _ in range(60):
                if cancel is not None and cancel.is_set():
                    cancelled.set()
                    return {"text": "", "thinking": "", "usage": {}}
                threading.Event().wait(0.05)
            return {"text": "too late", "thinking": "", "usage": {}}

        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "stream_engine", side_effect=fake_stream):
            t = threading.Thread(target=lambda: result.append(self.stream_request(
                f"/api/books/{q}/ai/stream",
                {"kind": "outline", "path": None, "engine": "codex", "run_id": "run-cancel-1"},
            )))
            t.start()
            self.assertTrue(started.wait(2), "流式任务没有启动")
            code, data = self.request("POST", "/api/ai/cancel", {"run_id": "run-cancel-1"})
            t.join(timeout=5)
        self.assertEqual(code, 200, data)
        self.assertTrue(data["cancelled"])
        self.assertTrue(cancelled.is_set())
        self.assertFalse(t.is_alive())
        self.assertEqual(result[0][0], 200)
        self.assertNotIn("done", [e["type"] for e in result[0][1]])

    def test_ai_config_save_get_and_no_key_leak(self):
        code, data = self.request("PUT", "/api/ai/config", {
            "base_url": " https://api.example.com/v1/ ",
            "model": " demo-model ",
            "api_key": " sk-top-secret ",
            "default_engine": "api",
        })
        self.assertEqual(code, 200, data)
        self.assertEqual(data["api"]["base_url"], "https://api.example.com/v1")
        self.assertEqual(data["api"]["model"], "demo-model")
        self.assertTrue(data["api"]["configured"])
        self.assertTrue(data["api"]["has_key"])
        self.assertEqual(data["selected"], "api")
        self.assertNotIn("sk-top-secret", json.dumps(data))
        self.assertNotIn("api_key", data["api"])

        code, got = self.request("GET", "/api/ai/config")
        self.assertEqual(code, 200, got)
        self.assertEqual(got["selected"], "api")
        self.assertNotIn("sk-top-secret", json.dumps(got))
        saved = ai_config.load_config()
        self.assertEqual(saved["api"]["api_key"], "sk-top-secret")
        self.assertEqual(saved["default_engine"], "api")

    def test_ai_config_blank_key_keeps_saved_and_delete_clears(self):
        code, _ = self.request("PUT", "/api/ai/config", {
            "base_url": "https://api.example.com/v1",
            "model": "m1",
            "api_key": "sk-keep",
            "default_engine": "api",
        })
        self.assertEqual(code, 200)
        code, data = self.request("PUT", "/api/ai/config", {
            "base_url": "https://api.example.com/v1",
            "model": "m2",
            "api_key": "",
        })
        self.assertEqual(code, 200, data)
        self.assertTrue(data["api"]["has_key"])
        self.assertEqual(ai_config.load_config()["api"]["api_key"], "sk-keep")
        code, data = self.request("DELETE", "/api/ai/config")
        self.assertEqual(code, 200, data)
        self.assertFalse(data["api"]["configured"])
        self.assertNotEqual(data.get("selected"), "api")

    def test_ai_config_rejects_bad_url(self):
        code, data = self.request("PUT", "/api/ai/config", {
            "base_url": "file:///etc/passwd",
            "model": "m",
            "api_key": "k",
        })
        self.assertEqual(code, 400)
        self.assertIn("http://", data["error"])

    def test_ai_test_endpoint_uses_saved_key_when_blank(self):
        from unittest.mock import patch
        self.request("PUT", "/api/ai/config", {
            "base_url": "https://api.example.com/v1",
            "model": "m1",
            "api_key": "sk-saved",
        })
        seen = {}

        def fake_test(target, timeout=30):
            seen.update(target)
            return {"ok": True, "model": target["model"], "latency_ms": 12, "message": "连接成功"}

        with patch.object(appmod.api_ai, "test_connection", side_effect=fake_test):
            code, data = self.request("POST", "/api/ai/test", {
                "base_url": "https://api.example.com/v1",
                "model": "m1",
                "api_key": "",
            })
        self.assertEqual(code, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(seen["api_key"], "sk-saved")

    def test_probe_finds_running_server_without_proxy(self):
        info = appmod.probe(self.port)
        self.assertEqual(info.get("app"), "mynovels")

    def test_reveal_path_windows_uses_startfile(self):
        from unittest.mock import patch, MagicMock
        fake = MagicMock()
        with patch.object(appmod.os, "name", "nt"), patch.object(appmod.sys, "platform", "win32"), patch.object(appmod.os, "startfile", fake, create=True):
            appmod.reveal_path("C:\\novels")
        fake.assert_called_once_with("C:\\novels")

    def test_open_browser_windows_uses_startfile(self):
        from unittest.mock import patch, MagicMock
        fake = MagicMock()
        with patch.object(appmod.os, "name", "nt"), patch.object(appmod.sys, "platform", "win32"), patch.object(appmod.os, "startfile", fake, create=True):
            appmod.open_browser("http://127.0.0.1:8765/")
        fake.assert_called_once_with("http://127.0.0.1:8765/")

    def test_preview_history_and_rewrite_over_http(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("POST", f"/api/books/{q}/chapters", {"title": "雾起西市"})
        doc = data["doc"]
        raw = doc["prefix"] + doc["heading"] + "\n\n第一段原文。\n\n第二段原文。\n"
        code, saved = self.request("PUT", f"/api/books/{q}/file", {"path": doc["path"], "text": raw, "base_version": doc["version"]})
        self.assertEqual(code, 200)
        code, prev = self.request("POST", f"/api/books/{q}/preview", {
            "kind": "polish", "path": doc["path"], "text": "第一段原文。\n\n第二段改过了。",
        })
        self.assertEqual(code, 200, prev)
        self.assertGreaterEqual(prev["stats"]["changed"], 1)
        code, generic = self.request("POST", f"/api/books/{q}/preview", {
            "old_text": "甲。\n\n乙。", "new_text": "甲。\n\n丙。",
        })
        self.assertEqual(code, 200, generic)
        self.assertEqual(generic["blocks"][1]["op"], "change")
        code, res = self.request("POST", f"/api/books/{q}/apply", {
            "kind": "rewrite", "path": doc["path"], "text": "改写后的第二段。", "target": "第二段原文。",
        })
        self.assertEqual(code, 200, res)
        self.assertIn("改写后的第二段。", res["result"]["body"])
        self.assertIn("第一段原文。", res["result"]["body"])
        code, his = self.request("GET", f"/api/books/{q}/history?path=" + urllib.parse.quote(doc["path"]))
        self.assertEqual(code, 200, his)
        self.assertGreaterEqual(len(his["items"]), 2)
        snap = his["items"][0]["name"]
        code, item = self.request(
            "GET",
            f"/api/books/{q}/history-item?path=" + urllib.parse.quote(doc["path"]) + "&name=" + urllib.parse.quote(snap),
        )
        self.assertEqual(code, 200, item)
        self.assertIn("text", item)
        code, rest = self.request("POST", f"/api/books/{q}/history/restore", {"path": doc["path"], "name": snap})
        self.assertEqual(code, 200, rest)
        self.assertIn("prev_text", rest["result"])

    def test_review_endpoint_saves_to_progress(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("POST", f"/api/books/{q}/chapters", {"title": "雾起西市"})
        doc = data["doc"]
        raw = doc["prefix"] + doc["heading"] + "\n\n第一节写好的正文。\n"
        self.request("PUT", f"/api/books/{q}/file", {"path": doc["path"], "text": raw, "base_version": doc["version"]})
        code, data = self.request("POST", f"/api/books/{q}/apply", {
            "kind": "review", "path": doc["path"], "text": "P1 节奏：第二段可以更紧。",
        })
        self.assertEqual(code, 200, data)
        self.assertEqual(data["result"]["path"], "03-当前进度.md")
        self.assertIn("AI 审稿意见（第 1 章）", data["result"]["body"])

    def test_tasks_endpoint_records_and_marks_accepted(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)

        def fake_stream(engine, prompt, cwd, on_event, timeout=600, cancel=None):
            on_event({"type": "output", "delta": "一段细纲"})
            return {"text": "一段细纲", "thinking": "", "usage": {"total_tokens": 12}}

        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "stream_engine", side_effect=fake_stream):
            code, events = self.stream_request(
                f"/api/books/{q}/ai/stream",
                {"kind": "outline", "path": None, "engine": "codex", "run_id": "run-task-1"},
            )
        self.assertEqual(code, 200, events)
        code, data = self.request("GET", f"/api/tasks?book={q}")
        self.assertEqual(code, 200, data)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["id"], "run-task-1")
        self.assertFalse(data["items"][0]["accepted"])
        self.assertEqual(data["items"][0]["chars"], 4)
        code, _ = self.request("POST", f"/api/books/{q}/apply", {
            "kind": "outline", "path": None, "text": "细纲", "run_id": "run-task-1",
        })
        self.assertEqual(code, 200)
        code, data = self.request("GET", f"/api/tasks?book={q}")
        self.assertTrue(data["items"][0]["accepted"])

    def test_m3_archive_table_consistency_and_summary_over_http(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, arch = self.request("GET", f"/api/books/{q}/archive")
        self.assertEqual(code, 200, arch)
        headings = [t["heading"] for s in arch["sources"] for t in s["tables"]]
        self.assertIn("关键地点", headings)
        self.assertIn("人物关系", headings)
        code, res = self.request("POST", f"/api/books/{q}/table-row", {
            "path": "01-人物状态卡.md", "heading": "人物关系", "row": None,
            "cells": ["林砚", "沈灯", "旧识", "信任", "同查灯会案", "第 1 章"],
        })
        self.assertEqual(code, 200, res)
        self.assertIn("林砚", res["doc"]["body"])
        tables = [t for s in res["archive"]["sources"] for t in s["tables"] if t["heading"] == "人物关系"]
        self.assertTrue(any("林砚" in row for row in tables[0]["rows"]))
        code, data = self.request("POST", f"/api/books/{q}/chapters", {"title": "雾起西市"})
        doc = data["doc"]
        raw = doc["prefix"] + doc["heading"] + "\n\n正文内容。\n"
        self.request("PUT", f"/api/books/{q}/file", {"path": doc["path"], "text": raw, "base_version": doc["version"]})
        code, data = self.request("POST", f"/api/books/{q}/apply", {
            "kind": "summary", "path": doc["path"], "text": "核心事件：雾起。",
        })
        self.assertEqual(code, 200, data)
        self.assertEqual(data["result"]["path"], "06-章节摘要.md")
        self.assertIn("第 1 章 雾起西市", data["result"]["body"])
        code, cons = self.request("GET", f"/api/books/{q}/consistency")
        self.assertEqual(code, 200, cons)
        self.assertIn("issues", cons)
        self.assertEqual(cons["issues"][0]["kind"], "ok")

    def test_m4_planning_stats_and_candidates_over_http(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("GET", f"/api/books/{q}/planning")
        self.assertEqual(code, 200, data)
        self.assertIn("volumes", data)
        code, data = self.request("GET", f"/api/books/{q}/stats")
        self.assertEqual(code, 200, data)
        self.assertEqual(data["chapter_count"], 0)
        code, data = self.request("POST", f"/api/books/{q}/chapters", {"title": "雾起西市"})
        doc = data["doc"]
        raw = doc["prefix"] + doc["heading"] + "\n\n正文一段内容。\n"
        self.request("PUT", f"/api/books/{q}/file", {"path": doc["path"], "text": raw, "base_version": doc["version"]})
        code, cand = self.request("POST", f"/api/books/{q}/candidates", {
            "path": doc["path"], "text": "候选稿内容", "kind": "polish", "label": "润色候选",
        })
        self.assertEqual(code, 200, cand)
        cid = cand["candidate"]["id"]
        code, lst = self.request("GET", f"/api/books/{q}/candidates?path=" + urllib.parse.quote(doc["path"]))
        self.assertEqual(code, 200, lst)
        self.assertEqual(len(lst["items"]), 1)
        code, one = self.request(
            "GET",
            f"/api/books/{q}/candidate?path=" + urllib.parse.quote(doc["path"]) + "&id=" + cid,
        )
        self.assertEqual(code, 200, one)
        self.assertEqual(one["text"], "候选稿内容")
        code, res = self.request("POST", f"/api/books/{q}/candidates/delete", {"path": doc["path"], "id": cid})
        self.assertEqual(code, 200, res)
        self.assertEqual(res["items"], [])
        # 卷纲
        code, res = self.request("POST", f"/api/books/{q}/apply", {"kind": "volume", "text": "第一卷卷纲：查清灯会案。"})
        self.assertEqual(code, 200, res)
        self.assertEqual(res["result"]["path"], "07-卷章规划.md")
        self.assertIn("第 1 卷 卷纲", res["result"]["body"])

    def test_ai_stream_multi_segment_continue(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("POST", f"/api/books/{q}/chapters", {"title": "雾起西市"})
        doc = data["doc"]
        raw = doc["prefix"] + doc["heading"] + "\n\n" + "开头一段内容。" * 3 + "\n"
        self.request("PUT", f"/api/books/{q}/file", {"path": doc["path"], "text": raw, "base_version": doc["version"]})
        calls = []

        def fake_stream(engine, prompt, cwd, on_event, timeout=600, cancel=None):
            calls.append(prompt)
            if len(calls) == 1:
                return {"text": "第一段续写结尾在这里。", "thinking": "", "usage": {"total_tokens": 5}}
            return {"text": "第一段续写结尾在这里。\n\n第二段续写开始。", "thinking": "", "usage": {"total_tokens": 7}}

        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "stream_engine", side_effect=fake_stream):
            code, events = self.stream_request(
                f"/api/books/{q}/ai/stream",
                {"kind": "continue", "path": doc["path"], "engine": "codex", "segments": 2},
            )
        self.assertEqual(code, 200, events)
        self.assertEqual(len(calls), 2)
        self.assertIn("第一段续写结尾在这里。", calls[1])
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(events[-1]["text"].count("第一段续写结尾在这里。"), 1)
        self.assertIn("第二段续写开始。", events[-1]["text"])
        self.assertEqual(events[-1]["usage"].get("total_tokens"), 12)
        self.assertTrue(any(e.get("type") == "segment" for e in events))

    def test_update_endpoints_expose_install_fields(self):
        code, st = self.request("GET", "/api/update-install/status")
        self.assertEqual(code, 200)
        self.assertEqual(st["state"], "idle")
        fake = {"enabled": True, "current": "0.0.1", "latest": "9.9.9", "has_update": True,
                "url": "https://example.com/a.zip", "page_url": "https://example.com/page"}
        with patch.object(appmod, "check_update", return_value=dict(fake)), \
             patch.object(appmod.self_update, "can_install", return_value=True), \
             patch.object(appmod.self_update, "install_block_reason", return_value=""):
            code, data = self.request("GET", "/api/update-check")
        self.assertEqual(code, 200)
        self.assertTrue(data["can_install"])
        self.assertEqual(data["install_reason"], "")
        self.assertEqual(data["latest"], "9.9.9")

    def test_unknown_book_404_and_bad_json_400(self):
        code, data = self.request("GET", "/api/books/" + urllib.parse.quote("不存在的书"))
        self.assertEqual(code, 404)
        req = urllib.request.Request(self.url("/api/books"), data=b"{not json", method="POST", headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("应该报错")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)


if __name__ == "__main__":
    unittest.main()
