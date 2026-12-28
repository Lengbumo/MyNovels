# -*- coding: utf-8 -*-
"""本机 AI 多引擎适配层测试：探测、参数拼装、流事件解析、错误与超时。"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import engines  # noqa: E402


class DetectTests(unittest.TestCase):
    def test_detect_order_available_flags_and_paths(self):
        found = {"codex": "/x/codex", "claude": "/x/claude", "gemini": "", "opencode": "/x/opencode"}
        with patch.object(engines, "find_engine", side_effect=lambda eid: found[eid]):
            items = engines.detect()
        self.assertEqual([i["id"] for i in items], ["codex", "claude", "gemini", "opencode"])
        self.assertEqual([i["label"] for i in items], ["Codex", "Claude Code", "Gemini CLI", "OpenCode"])
        self.assertEqual([i["available"] for i in items], [True, True, False, True])
        self.assertEqual([i["path"] for i in items], ["/x/codex", "/x/claude", "", "/x/opencode"])

    def test_status_default_is_first_available(self):
        with patch.object(engines, "find_engine", side_effect=lambda eid: "/x/claude" if eid == "claude" else ""):
            st = engines.status()
        self.assertEqual(st["default"], "claude")
        self.assertIn("engines", st)

    def test_status_no_engine_default_none(self):
        with patch.object(engines, "find_engine", return_value=""):
            st = engines.status()
        self.assertIsNone(st["default"])

    def test_unknown_engine_rejected(self):
        with self.assertRaises(engines.EngineError):
            engines.stream_engine("nope", "hi", "/tmp", lambda e: None)

    def test_missing_engine_friendly_error(self):
        with patch.object(engines, "find_engine", return_value=""):
            with self.assertRaises(engines.EngineError) as ctx:
                engines.stream_engine("gemini", "hi", "/tmp", lambda e: None)
        self.assertIn("Gemini CLI", str(ctx.exception))

    def test_stream_engine_dispatches_and_timeout_is_friendly(self):
        seen = {}

        def fake(binary, prompt, cwd, timeout, on_event, cancel):
            seen.update(binary=binary, prompt=prompt, cwd=cwd)
            return {"text": "来自 claude", "thinking": "公开思考", "usage": {}}

        with patch.object(engines, "find_engine", return_value="/x/claude"), \
             patch.dict(engines._STREAM_RUNNERS, {"claude": fake}):
            res = engines.stream_engine("claude", "hi", "/tmp", lambda e: None)
        self.assertEqual(res["text"], "来自 claude")
        self.assertEqual(res["thinking"], "公开思考")
        self.assertEqual(seen["binary"], "/x/claude")

        def boom(*a, **k):
            raise subprocess.TimeoutExpired(cmd="codex", timeout=600)

        with patch.object(engines, "find_engine", return_value="/x/codex"), \
             patch.dict(engines._STREAM_RUNNERS, {"codex": boom}):
            with self.assertRaises(engines.EngineError) as ctx:
                engines.stream_engine("codex", "hi", "/tmp", lambda e: None)
        self.assertIn("10 分钟", str(ctx.exception))
        self.assertIn("复制写作包", str(ctx.exception))


class AdapterTests(unittest.TestCase):
    def test_cmd_for_wraps_windows_cmd_shim(self):
        with patch.object(engines.os, "name", "nt"):
            self.assertEqual(engines._cmd_for("C:\\npm\\claude.cmd", ["-p"]), ["cmd", "/c", "C:\\npm\\claude.cmd", "-p"])
            self.assertEqual(engines._cmd_for("C:\\bin\\codex.exe", ["exec"]), ["C:\\bin\\codex.exe", "exec"])
        self.assertEqual(engines._cmd_for("/usr/bin/claude", ["-p"]), ["/usr/bin/claude", "-p"])

    def test_run_process_collects_stdout_stderr_and_stdin(self):
        code = "import sys; data=sys.stdin.read(); print('out:'+data); print('err', file=sys.stderr)"
        rc, out, err = engines._run_process([sys.executable, "-c", code], tempfile.gettempdir(), 5, stdin_text="喂进去")
        self.assertEqual(rc, 0)
        self.assertIn("out:喂进去", out)
        self.assertIn("err", err)

    def test_codex_stream_command_and_events(self):
        captured = {}

        def fake_run(cmd, cwd, timeout, stdin_text=None, on_line=None, cancel=None):
            captured.update(cmd=cmd, cwd=cwd, prompt=stdin_text)
            lines = [
                {"type": "item.completed", "item": {"type": "error", "severity": "warning", "message": "忽略我"}},
                {"type": "item.completed", "item": {"type": "reasoning", "summary": [{"text": "先看"}]}},
                {"type": "item.completed", "item": {"type": "agent_message", "text": "Codex 正文"}},
                {"type": "turn.completed", "usage": {"reasoning_output_tokens": 7}},
            ]
            out = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines)
            if on_line:
                for line in out.splitlines():
                    on_line("stdout", line + "\n")
            return 0, out, ""

        events = []
        with patch.object(engines, "_run_process", side_effect=fake_run), \
             patch.object(engines, "_codex_mcp_server_names", return_value=["gitnexus", "my.server"]):
            res = engines._run_codex_stream("/x/codex", "PROMPT", "/tmp", 600, events.append, None)
        self.assertEqual(res["text"], "Codex 正文")
        self.assertEqual(res["thinking"], "先看")
        self.assertEqual(res["usage"]["reasoning_output_tokens"], 7)
        self.assertEqual(captured["prompt"], "PROMPT")
        cmd = captured["cmd"]
        for must in ("exec", "--sandbox", "read-only", "--ephemeral", "--json", "--output-last-message", "-"):
            self.assertIn(must, cmd)
        self.assertIn("features.plugins=false", cmd)
        self.assertIn('approval_policy="never"', cmd)
        self.assertIn("mcp_servers.gitnexus.enabled=false", cmd)
        self.assertIn('mcp_servers.\"my.server\".enabled=false', cmd)
        self.assertEqual(cmd[-1], "-")
        self.assertIn({"type": "status", "target": "output", "message": "Codex 会在生成结束后一次返回成稿…"}, events)
        self.assertIn({"type": "thinking", "delta": "先看"}, events)
        self.assertIn({"type": "output", "delta": "Codex 正文"}, events)

    def test_codex_reads_output_file_when_json_has_no_message(self):
        with tempfile.TemporaryDirectory() as td:
            def fake_run(cmd, cwd, timeout, stdin_text=None, on_line=None, cancel=None):
                out_file = Path(cmd[cmd.index("--output-last-message") + 1])
                out_file.write_text("文件里的正文", encoding="utf-8")
                return 0, "", ""

            events = []
            with patch.object(engines, "_run_process", side_effect=fake_run):
                res = engines._run_codex_stream("/x/codex", "PROMPT", td, 600, events.append, None)
            self.assertEqual(res["text"], "文件里的正文")
            self.assertIn({"type": "output", "delta": "文件里的正文"}, events)

    def test_codex_parser_raises_on_real_error(self):
        handler = engines._codex_line_handler(engines._new_state(), lambda e: None)
        line = json.dumps({"type": "item.completed", "item": {"type": "error", "severity": "error", "message": "boom"}})
        with self.assertRaises(engines.EngineError) as ctx:
            handler("stdout", line + "\n")
        self.assertIn("boom", str(ctx.exception))

    def test_codex_mcp_names_are_read_from_config_home(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "config.toml").write_text(
                '[mcp_servers.gitnexus]\ncommand = "x"\n'
                '[mcp_servers."my.server"]\ncommand = "y"\n'
                '[mcp_servers.gitnexus.env]\nA = "1"\n',
                encoding="utf-8",
            )
            with patch.dict(engines.os.environ, {"CODEX_HOME": td}):
                names = engines._codex_mcp_server_names()
        self.assertEqual(names, ["gitnexus", "my.server"])

    def test_claude_stream_command_and_deltas(self):
        captured = {}

        def fake_run(cmd, cwd, timeout, stdin_text=None, on_line=None, cancel=None):
            captured.update(cmd=cmd, prompt=stdin_text)
            lines = [
                {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "先想"}}},
                {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "一下"}}},
                {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Claude 正文"}}},
                {"type": "result", "subtype": "success", "is_error": False, "usage": {"output_tokens": 5}},
            ]
            out = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines)
            if on_line:
                for line in out.splitlines():
                    on_line("stdout", line + "\n")
            return 0, out, ""

        events = []
        with patch.object(engines, "_run_process", side_effect=fake_run):
            res = engines._run_claude_stream("/x/claude", "PROMPT", "/tmp", 600, events.append, None)
        self.assertEqual(res["thinking"], "先想一下")
        self.assertEqual(res["text"], "Claude 正文")
        self.assertEqual(captured["prompt"], "PROMPT")
        cmd = captured["cmd"]
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "stream-json")
        self.assertIn("--include-partial-messages", cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--safe-mode", cmd)
        self.assertIn("--no-session-persistence", cmd)
        self.assertIn("--verbose", cmd)
        self.assertIn({"type": "thinking", "delta": "先想"}, events)
        self.assertIn({"type": "thinking", "delta": "一下"}, events)

    def test_claude_parser_falls_back_to_assistant_blocks(self):
        handler = engines._claude_line_handler(engines._new_state(), lambda e: None)
        events = []
        handler = engines._claude_line_handler(engines._new_state(), events.append)
        line = json.dumps({
            "type": "assistant",
            "message": {"content": [
                {"type": "thinking", "thinking": "完整思考"},
                {"type": "text", "text": "完整正文"},
            ]},
        }, ensure_ascii=False)
        handler("stdout", line + "\n")
        self.assertIn({"type": "thinking", "delta": "完整思考"}, events)
        self.assertIn({"type": "output", "delta": "完整正文"}, events)

    def test_claude_error_result_is_surfaced(self):
        events = []
        handler = engines._claude_line_handler(engines._new_state(), events.append)
        line = json.dumps({"type": "result", "is_error": True, "result": "API Error: 400 没有订阅"}, ensure_ascii=False)
        with self.assertRaises(engines.EngineError) as ctx:
            handler("stdout", line + "\n")
        self.assertIn("Claude Code", str(ctx.exception))
        self.assertIn("没有订阅", str(ctx.exception))

    def test_gemini_uses_plan_readonly_and_parses_json(self):
        captured = {}

        def fake_run(cmd, cwd, timeout, stdin_text=None, on_line=None, cancel=None):
            captured.update(cmd=cmd, stdin_text=stdin_text)
            return 0, json.dumps({"response": "Gemini 正文", "thoughts": "简短思考"}, ensure_ascii=False), ""

        events = []
        with patch.object(engines, "_run_process", side_effect=fake_run):
            res = engines._run_gemini_stream("/x/gemini", "PROMPT", "/tmp", 600, events.append, None)
        self.assertEqual(res["text"], "Gemini 正文")
        self.assertEqual(res["thinking"], "简短思考")
        self.assertIsNone(captured["stdin_text"])
        cmd = captured["cmd"]
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("-p") + 1], "PROMPT")
        self.assertEqual(cmd[cmd.index("--approval-mode") + 1], "plan")
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertIn({"type": "output", "delta": "Gemini 正文"}, events)

    def test_gemini_error_object_is_surfaced(self):
        fake = (0, json.dumps({"error": {"message": "quota exceeded"}}), "")
        with patch.object(engines, "_run_process", return_value=fake):
            with self.assertRaises(engines.EngineError) as ctx:
                engines._run_gemini_stream("/x/gemini", "PROMPT", "/tmp", 600, lambda e: None, None)
        self.assertIn("quota exceeded", str(ctx.exception))

    def test_opencode_uses_plan_agent_and_stdin_prompt(self):
        captured = {}

        def fake_run(cmd, cwd, timeout, stdin_text=None, on_line=None, cancel=None):
            captured.update(cmd=cmd, stdin_text=stdin_text)
            return 0, "OpenCode 正文\n", ""

        events = []
        with patch.object(engines, "_run_process", side_effect=fake_run):
            res = engines._run_opencode_stream("/x/opencode", "PROMPT", "/tmp", 600, events.append, None)
        self.assertEqual(res["text"], "OpenCode 正文")
        self.assertEqual(captured["stdin_text"], "PROMPT")
        self.assertEqual(captured["cmd"], ["/x/opencode", "run", "--agent", "plan", "--format", "default"])
        self.assertIn({"type": "output", "delta": "OpenCode 正文"}, events)


if __name__ == "__main__":
    unittest.main()
