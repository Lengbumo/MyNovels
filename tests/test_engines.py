# -*- coding: utf-8 -*-
"""本机 AI 多引擎适配层测试：命令拼装、纯文本提取、错误与超时处理。"""
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import engines  # noqa: E402


def proc(rc=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


class DetectTests(unittest.TestCase):
    def test_detect_order_and_available_flags(self):
        found = {"codex": "/x/codex", "claude": "/x/claude", "gemini": "", "opencode": "/x/opencode"}
        with patch.object(engines, "find_engine", side_effect=lambda eid: found[eid]):
            items = engines.detect()
        self.assertEqual([i["id"] for i in items], ["codex", "claude", "gemini", "opencode"])
        self.assertEqual([i["label"] for i in items], ["Codex", "Claude Code", "Gemini CLI", "OpenCode"])
        self.assertEqual([i["available"] for i in items], [True, True, False, True])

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
            engines.run_engine("nope", "hi", "/tmp")

    def test_missing_engine_friendly_error(self):
        with patch.object(engines, "find_engine", return_value=""):
            with self.assertRaises(engines.EngineError) as ctx:
                engines.run_engine("gemini", "hi", "/tmp")
        self.assertIn("Gemini CLI", str(ctx.exception))


class AdapterTests(unittest.TestCase):
    def test_cmd_for_wraps_windows_cmd_shim(self):
        with patch.object(engines.os, "name", "nt"):
            self.assertEqual(engines._cmd_for("C:\\npm\\claude.cmd", ["-p"]), ["cmd", "/c", "C:\\npm\\claude.cmd", "-p"])
            self.assertEqual(engines._cmd_for("C:\\bin\\codex.exe", ["exec"]), ["C:\\bin\\codex.exe", "exec"])
        self.assertEqual(engines._cmd_for("/usr/bin/claude", ["-p"]), ["/usr/bin/claude", "-p"])

    def test_codex_reads_output_file(self):
        # 用临时目录验证 --output-last-message 的读回逻辑
        captured = {}

        def fake_run(cmd, prompt, cwd, timeout):
            captured["cmd"] = cmd
            captured["prompt"] = prompt
            i = cmd.index("--output-last-message")
            Path(cmd[i + 1]).write_text("Codex 正文", encoding="utf-8")
            return proc(0)

        with patch.object(engines, "_run_piped", side_effect=fake_run):
            text = engines._run_codex("/x/codex", "PROMPT", "/tmp", 600)
        self.assertEqual(text, "Codex 正文")
        self.assertEqual(captured["prompt"], "PROMPT")
        for must in ("exec", "--sandbox", "read-only", "--ephemeral", "-"):
            self.assertIn(must, captured["cmd"])
        self.assertEqual(captured["cmd"][-1], "-")

    def test_claude_uses_print_no_tools_and_no_session(self):
        captured = {}

        def fake_run(cmd, prompt, cwd, timeout):
            captured["cmd"], captured["prompt"] = cmd, prompt
            return proc(0, stdout="Claude 正文\n")

        with patch.object(engines, "_run_piped", side_effect=fake_run):
            text = engines._run_claude("/x/claude", "PROMPT", "/tmp", 600)
        self.assertEqual(text, "Claude 正文")
        self.assertEqual(captured["prompt"], "PROMPT")
        cmd = captured["cmd"]
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertIn("--output-format", cmd)
        self.assertIn("--no-session-persistence", cmd)
        self.assertIn("--safe-mode", cmd)

    def test_claude_error_text_surfaced_from_stdout(self):
        fake = proc(1, stdout="API Error: 400 Your account does not have a valid subscription")
        with patch.object(engines, "_run_piped", return_value=fake):
            with self.assertRaises(engines.EngineError) as ctx:
                engines._run_claude("/x/claude", "PROMPT", "/tmp", 600)
        self.assertIn("Claude Code", str(ctx.exception))
        self.assertIn("valid subscription", str(ctx.exception))

    def test_gemini_uses_plan_readonly_and_parses_json_response(self):
        captured = {}

        def fake_run(cmd, cwd, timeout):
            captured["cmd"] = cmd
            return proc(0, stdout='{"response": "Gemini 正文", "stats": {}}')

        with patch.object(engines, "_run_no_input", side_effect=fake_run):
            text = engines._run_gemini("/x/gemini", "PROMPT", "/tmp", 600)
        self.assertEqual(text, "Gemini 正文")
        cmd = captured["cmd"]
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("-p") + 1], "PROMPT")
        self.assertEqual(cmd[cmd.index("--approval-mode") + 1], "plan")
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")

    def test_gemini_error_object_is_surfaced(self):
        fake = proc(0, stdout='{"error": {"message": "quota exceeded"}}')
        with patch.object(engines, "_run_no_input", return_value=fake):
            with self.assertRaises(engines.EngineError) as ctx:
                engines._run_gemini("/x/gemini", "PROMPT", "/tmp", 600)
        self.assertIn("quota exceeded", str(ctx.exception))

    def test_opencode_uses_plan_agent_and_stdin_prompt(self):
        captured = {}

        def fake_run(cmd, prompt, cwd, timeout):
            captured["cmd"], captured["prompt"] = cmd, prompt
            return proc(0, stdout="OpenCode 正文\n")

        with patch.object(engines, "_run_piped", side_effect=fake_run):
            text = engines._run_opencode("/x/opencode", "PROMPT", "/tmp", 600)
        self.assertEqual(text, "OpenCode 正文")
        self.assertEqual(captured["prompt"], "PROMPT")
        self.assertEqual(captured["cmd"], ["/x/opencode", "run", "--agent", "plan", "--format", "default"])

    def test_timeout_is_friendly(self):
        def boom(*a, **k):
            raise subprocess.TimeoutExpired(cmd="codex", timeout=600)

        with patch.object(engines, "find_engine", return_value="/x/codex"), \
             patch.dict(engines._RUNNERS, {"codex": boom}):
            with self.assertRaises(engines.EngineError) as ctx:
                engines.run_engine("codex", "hi", "/tmp")
        self.assertIn("10 分钟", str(ctx.exception))
        self.assertIn("复制写作包", str(ctx.exception))

    def test_run_engine_dispatches_to_selected_engine(self):
        with patch.object(engines, "find_engine", return_value="/x/any"), \
             patch.dict(engines._RUNNERS, {"claude": lambda b, p, c, t: "来自 claude"}), \
             patch.object(engines, "find_engine", return_value="/x/claude"):
            self.assertEqual(engines.run_engine("claude", "hi", "/tmp"), "来自 claude")


if __name__ == "__main__":
    unittest.main()
