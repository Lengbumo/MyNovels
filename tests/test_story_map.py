# -*- coding: utf-8 -*-
"""M6 人物关系图 / 故事时间线数据测试。"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402
import sample  # noqa: E402


class StoryMapTests(unittest.TestCase):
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

    def test_sample_book_story_map(self):
        sample.create_sample_book()
        data = core.story_map("示例·雾港来信")
        self.assertEqual(data["counts"]["characters"], 2)
        self.assertEqual(data["counts"]["relations"], 3)
        self.assertEqual(data["counts"]["timeline"], 4)
        names = [c["name"] for c in data["characters"]]
        self.assertEqual(names, ["林晚", "老周"])
        self.assertEqual(data["characters"][0]["role"], "主角")
        rel = data["relations"][0]
        self.assertEqual((rel["a"], rel["b"], rel["type"]), ("林晚", "老周", "师徒"))
        self.assertEqual(rel["chapter_num"], 2)
        self.assertIn("旧钟楼", [t["place"] for t in data["timeline"]])

    def test_empty_book_returns_empty_lists(self):
        core.create_book(title="空书", genre="", idea="", target_words=2000)
        data = core.story_map("空书")
        self.assertEqual(data["characters"], [])
        self.assertEqual(data["relations"], [])
        self.assertEqual(data["timeline"], [])
        self.assertEqual(data["counts"], {"characters": 0, "relations": 0, "timeline": 0})

    def test_timeline_sorted_by_chapter(self):
        core.create_book(title="乱序时间线", genre="", idea="", target_words=2000)
        ledger = (
            "---\ntype: novel-ledger\n---\n\n# 伏笔与时间线\n\n## 故事时间线\n\n"
            "| 故事时间 | 对应章节 | 地点 | 关键事件 | 影响的人物 |\n"
            "| :--- | :--- | :--- | :--- | :--- |\n"
            "| 第三天 | 第 3 章 | 码头 | 送信 | 甲 |\n"
            "| 第一天 | 第 1 章 | 邮局 | 收信 | 乙 |\n"
        )
        core.write_doc("乱序时间线", "02-伏笔与时间线.md", ledger)
        data = core.story_map("乱序时间线")
        self.assertEqual([t["chapter_num"] for t in data["timeline"]], [1, 3])


class StoryMapApiTests(unittest.TestCase):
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

    def test_story_map_api(self):
        sample.create_sample_book()
        q = urllib.parse.quote("示例·雾港来信")
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/books/{q}/story-map", timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(data["counts"]["relations"], 3)
        self.assertEqual(data["counts"]["timeline"], 4)


if __name__ == "__main__":
    unittest.main()
