# -*- coding: utf-8 -*-
"""AI 来源配置单元测试：校验、密钥不回显、默认引擎与清除。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ai_config  # noqa: E402


class AiConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = ai_config.CONFIG_PATH
        ai_config.CONFIG_PATH = Path(self._tmp.name) / ".runtime" / "ai-config.json"

    def tearDown(self):
        ai_config.CONFIG_PATH = self._orig
        self._tmp.cleanup()

    def test_save_normalizes_url_and_never_returns_key(self):
        cfg = ai_config.save_api_config(" https://example.com/v1/ ", " model-x ", " sk-secret ", clear_key=False)
        self.assertEqual(cfg["api"]["base_url"], "https://example.com/v1")
        self.assertEqual(cfg["api"]["model"], "model-x")
        self.assertEqual(cfg["api"]["api_key"], "sk-secret")
        public = ai_config.public_api()
        self.assertTrue(public["configured"])
        self.assertTrue(public["has_key"])
        self.assertNotIn("api_key", public)
        self.assertNotIn("sk-secret", str(public))
        if os.name != "nt":
            self.assertEqual(os.stat(ai_config.CONFIG_PATH).st_mode & 0o777, 0o600)

    def test_blank_key_keeps_saved_key_and_clear_key_removes_it(self):
        ai_config.save_api_config("https://example.com/v1", "m1", "sk-one")
        ai_config.save_api_config("https://example.com/v2", "m2", "")
        target = ai_config.get_api_target()
        self.assertEqual(target["api_key"], "sk-one")
        self.assertEqual(target["model"], "m2")
        ai_config.save_api_config("https://example.com/v2", "m2", "", clear_key=True)
        self.assertEqual(ai_config.get_api_target()["api_key"], "")

    def test_local_service_can_save_without_key(self):
        cfg = ai_config.save_api_config("http://127.0.0.1:11434/v1", "qwen2.5")
        self.assertEqual(cfg["api"]["api_key"], "")
        public = ai_config.public_api()
        self.assertTrue(public["configured"])
        self.assertFalse(public["has_key"])

    def test_invalid_addresses_are_rejected(self):
        for bad in (
            "",
            "file:///etc/passwd",
            "ftp://example.com/v1",
            "https://user:pass@example.com/v1",
            "https://example.com/v1?x=1",
            "https://example.com/v1#frag",
            "https://example.com/v1\nnext",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ai_config.ConfigError):
                    ai_config.normalize_base_url(bad)

    def test_model_and_key_validation(self):
        with self.assertRaises(ai_config.ConfigError):
            ai_config.normalize_model("")
        with self.assertRaises(ai_config.ConfigError):
            ai_config.normalize_model("a\nb")
        with self.assertRaises(ai_config.ConfigError):
            ai_config.normalize_api_key("sk\nbad")

    def test_default_engine_api_requires_saved_api(self):
        with self.assertRaises(ai_config.ConfigError):
            ai_config.set_default_engine("api")
        ai_config.save_api_config("https://example.com/v1", "m1", "k")
        cfg = ai_config.set_default_engine("api")
        self.assertEqual(cfg["default_engine"], "api")
        cleared = ai_config.clear_api_config()
        self.assertEqual(cleared["api"]["base_url"], "")
        self.assertIsNone(cleared["default_engine"])

    def test_build_target_uses_saved_key_when_blank(self):
        ai_config.save_api_config("https://example.com/v1", "m1", "saved-key")
        target = ai_config.build_api_target("https://other.example/v1", "m2", "")
        self.assertEqual(target["api_key"], "saved-key")
        self.assertEqual(target["base_url"], "https://other.example/v1")
        cleared = ai_config.build_api_target("http://127.0.0.1:11434/v1", "m2", "", clear_key=True)
        self.assertEqual(cleared["api_key"], "")


if __name__ == "__main__":
    unittest.main()


class ApiPresetTests(unittest.TestCase):
    def test_presets_have_required_fields(self):
        import ai_config as ac
        self.assertGreaterEqual(len(ac.API_PRESETS), 4)
        ids = set()
        for p in ac.API_PRESETS:
            for key in ("id", "name", "base_url", "model", "doc_url", "note"):
                self.assertIn(key, p, p)
            self.assertTrue(p["base_url"].startswith("https://"), p)
            self.assertTrue(p["model"], p)
            self.assertNotIn(p["id"], ids)
            ids.add(p["id"])
            # 预设要能通过现有的地址校验
            self.assertEqual(ac.normalize_base_url(p["base_url"]), p["base_url"].rstrip("/"))

    def test_ai_status_exposes_presets(self):
        import app as appmod
        st = appmod.ai_status()
        self.assertTrue(st.get("api_presets"))
        self.assertTrue(all("id" in p for p in st["api_presets"]))
        # 绝不泄露 Key 字段
        self.assertNotIn("api_key", str(st["api_presets"]))
