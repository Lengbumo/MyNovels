# -*- coding: utf-8 -*-
"""自定义 OpenAI 兼容 API 客户端测试：SSE 思考/正文解析、鉴权、错误脱敏。"""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import api_ai  # noqa: E402


class MockApiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen = []

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).seen.append({
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "body": body,
        })
        model = body.get("model")
        if model == "bad-key":
            raw = json.dumps({"error": {"message": "invalid key sk-secret"}}).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if model == "retry-max-tokens" and "max_tokens" in body:
            raw = json.dumps({"error": {"message": "Unknown parameter: max_tokens"}}).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if body.get("stream"):
            chunks = [
                {"choices": [{"delta": {"reasoning_content": "先看"}}]},
                {"choices": [{"delta": {"reasoning_content": "伏笔。"}}]},
                {"choices": [{"delta": {"content": "雨"}}]},
                {"choices": [{"delta": {"content": "夜"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"reasoning_tokens": 2}},
            ]
            frames = [f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode("utf-8") for c in chunks]
            frames.append(b"data: [DONE]\n\n")
            raw = b"".join(frames)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        raw = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": "OK"}}],
            "usage": {"total_tokens": 3},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class ApiAiTests(unittest.TestCase):
    def setUp(self):
        MockApiHandler.seen = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockApiHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def target(self, model="demo", key="sk-secret"):
        return {"base_url": f"http://127.0.0.1:{self.port}/v1", "model": model, "api_key": key}

    def test_url_normalization(self):
        self.assertEqual(api_ai.chat_completions_url("https://x.test/v1/"), "https://x.test/v1/chat/completions")
        self.assertEqual(api_ai.chat_completions_url("https://x.test/v1/chat/completions"), "https://x.test/v1/chat/completions")

    def test_stream_chat_parses_thinking_and_output_and_auth(self):
        events = []
        res = api_ai.stream_chat(self.target(), "写一段", events.append, timeout=5)
        self.assertEqual(res["text"], "雨夜")
        self.assertEqual(res["thinking"], "先看伏笔。")
        self.assertEqual(res["usage"].get("reasoning_tokens"), 2)
        types = [e["type"] for e in events]
        self.assertIn("status", types)
        self.assertEqual([e["delta"] for e in events if e["type"] == "thinking"], ["先看", "伏笔。"])
        self.assertEqual([e["delta"] for e in events if e["type"] == "output"], ["雨", "夜"])
        req = MockApiHandler.seen[-1]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["authorization"], "Bearer sk-secret")
        self.assertEqual(req["body"]["model"], "demo")
        self.assertTrue(req["body"]["stream"])
        self.assertEqual(req["body"]["messages"][0]["content"], "写一段")

    def test_stream_chat_redacts_key_in_http_error(self):
        with self.assertRaises(api_ai.ApiEngineError) as ctx:
            api_ai.stream_chat(self.target(model="bad-key"), "hi", lambda e: None, timeout=5)
        msg = str(ctx.exception)
        self.assertIn("HTTP 401", msg)
        self.assertIn("invalid key", msg)
        self.assertNotIn("sk-secret", msg)

    def test_stream_chat_cancel_stops_cleanly(self):
        class Cancel:
            def is_set(self):
                return True

        with self.assertRaises(api_ai.ApiEngineError) as ctx:
            api_ai.stream_chat(self.target(), "hi", lambda e: None, timeout=5, cancel=Cancel())
        self.assertIn("停止", str(ctx.exception))

    def test_test_connection_and_max_tokens_fallback(self):
        res = api_ai.test_connection(self.target(), timeout=5)
        self.assertTrue(res["ok"])
        self.assertIn("连接成功", res["message"])
        res2 = api_ai.test_connection(self.target(model="retry-max-tokens"), timeout=5)
        self.assertTrue(res2["ok"])
        self.assertEqual(sum(1 for r in MockApiHandler.seen if r["body"].get("model") == "retry-max-tokens"), 2)

    def test_ssl_context_loads_macos_system_roots_when_frozen_paths_missing(self):
        from unittest.mock import MagicMock, patch

        fake_ctx = MagicMock()
        with patch.object(api_ai.sys, "platform", "darwin"), \
             patch.object(api_ai.ssl, "create_default_context", return_value=fake_ctx), \
             patch.object(api_ai.os.path, "isfile", side_effect=lambda p: p == "/etc/ssl/cert.pem"):
            got = api_ai.ssl_context()
        self.assertIs(got, fake_ctx)
        fake_ctx.load_verify_locations.assert_called_once_with(cafile="/etc/ssl/cert.pem")


if __name__ == "__main__":
    unittest.main()
