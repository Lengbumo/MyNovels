# -*- coding: utf-8 -*-
"""M5 示例项目、首次启动与诊断工具测试。"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402
import sample  # noqa: E402


class SampleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = self.base / "我的书架"
        core.TRASH_DIR = self.base / "回收站"
        core.BACKUP_DIR = self.base / ".历史备份"
        core.ensure_dirs()

    def tearDown(self):
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        self._tmp.cleanup()

    def test_sample_book_is_playable(self):
        book = sample.create_sample_book()
        self.assertEqual(book["title"], "示例·雾港来信")
        self.assertEqual(book["chapter_count"], 2)
        self.assertGreater(book["total_words"], 500)
        self.assertTrue(all(c["status"] == "定稿" for c in book["chapters"]))
        plan = core.planning_overview(book["name"])
        self.assertEqual(len(plan["volumes"]), 2)
        self.assertEqual(len(plan["volumes"][0]["chapters"]), 2)
        archive = core.archive_overview(book["name"])
        self.assertTrue(archive["sources"])
        # 人物关系表里有数据，供后续关系图使用
        names = [c["label"] for c in archive["sources"]]
        self.assertIn("人物状态卡", names)
        # 示例书有伏笔
        self.assertGreater(book["pending_foreshadows"], 0)

    def test_sample_duplicate_rejected(self):
        sample.create_sample_book()
        with self.assertRaises(core.UserError):
            sample.create_sample_book()


class OnboardingApiTests(unittest.TestCase):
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
        self._base = base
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

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def _post(self, path, body=None):
        data = json.dumps(body or {}).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_first_run_flag_and_sample_api(self):
        with patch.object(appmod.engines, "status", return_value={"engines": [], "default": None}):
            code, data = self._get("/api/bootstrap")
            self.assertEqual(code, 200)
            self.assertTrue(data["first_run"])
            code, created = self._post("/api/sample")
            self.assertEqual(code, 200)
            self.assertEqual(created["book"]["title"], "示例·雾港来信")
            code, data = self._get("/api/bootstrap")
            self.assertFalse(data["first_run"])
            self.assertEqual(len(data["books"]), 1)

    def test_diagnostics_api(self):
        with patch.object(appmod.engines, "status", return_value={"engines": [], "default": None}):
            code, data = self._get("/api/diagnostics")
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"], data["checks"])
        names = [c["name"] for c in data["checks"]]
        self.assertIn("Python 版本", names)
        self.assertIn("新书模板完整", names)
        self.assertIn("创作总控提示词完整", names)
        self.assertIn("整库备份", names)
        self.assertIn("AI 来源", names)
        for c in data["checks"]:
            self.assertNotIn("api_key", c["detail"].lower())
            self.assertNotIn("sk-", c["detail"])


if __name__ == "__main__":
    unittest.main()
