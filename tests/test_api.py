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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = base / "我的书架"
        core.TRASH_DIR = base / "回收站"
        core.BACKUP_DIR = base / ".历史备份"
        core.ensure_dirs()
        self.server = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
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

    def make_book(self, title="接口测试书"):
        code, data = self.request("POST", "/api/books", {"title": title, "genre": "悬疑", "idea": "一个接口测试故事"})
        self.assertEqual(code, 200, data)
        return data["book"]["name"]

    # ---------- tests ----------
    def test_static_pages_served(self):
        code, html = self.request("GET", "/", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("我的写作台", html)
        code, js = self.request("GET", "/static/app.js", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("我的写作台", js)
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
        name = self.make_book()
        code, data = self.request("GET", "/api/bootstrap")
        self.assertEqual([b["name"] for b in data["books"]], [name])

    def test_book_detail_file_roundtrip_and_conflict(self):
        name = self.make_book()
        q = urllib.parse.quote(name)
        code, data = self.request("GET", f"/api/books/{q}")
        self.assertEqual(code, 200)
        book = data["book"]
        self.assertEqual(len(book["core"]), 5)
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
            {"id": "codex", "label": "Codex", "available": True},
            {"id": "claude", "label": "Claude Code", "available": True},
            {"id": "gemini", "label": "Gemini CLI", "available": False},
            {"id": "opencode", "label": "OpenCode", "available": False},
        ],
        "default": "codex",
    }

    def test_ai_endpoint_assembles_pack_and_returns_reply(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "run_engine", return_value="AI 的回复") as mocked:
            code, data = self.request("POST", f"/api/books/{q}/ai", {"kind": "outline", "path": None, "extra": "节奏轻一点", "engine": "codex"})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["text"], "AI 的回复")
        self.assertEqual(data["engine"], "codex")
        self.assertEqual(mocked.call_args[0][0], "codex")
        prompt = mocked.call_args[0][1]
        self.assertIn("节奏轻一点", prompt)
        self.assertIn("总纲与世界观", prompt)

    def test_ai_endpoint_honours_selected_engine(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "run_engine", return_value="Claude 的回复") as mocked:
            code, data = self.request("POST", f"/api/books/{q}/ai", {"kind": "outline", "path": None, "engine": "claude"})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["engine"], "claude")
        self.assertEqual(data["engine_label"], "Claude Code")
        self.assertEqual(mocked.call_args[0][0], "claude")
        self.assertEqual(data["text"], "Claude 的回复")

    def test_ai_endpoint_rejects_unavailable_engine(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE):
            code, data = self.request("POST", f"/api/books/{q}/ai", {"kind": "outline", "path": None, "engine": "gemini"})
        self.assertEqual(code, 400)
        self.assertIn("Gemini CLI", data["error"])

    def test_ai_endpoint_without_any_engine_returns_friendly_400(self):
        from unittest.mock import patch
        name = self.make_book()
        q = urllib.parse.quote(name)
        fake = {"engines": [{"id": "codex", "label": "Codex", "available": False}], "default": None}
        with patch.object(appmod.engines, "status", return_value=fake):
            code, data = self.request("POST", f"/api/books/{q}/ai", {"kind": "outline", "path": None})
        self.assertEqual(code, 400)
        self.assertIn("复制写作包", data["error"])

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
