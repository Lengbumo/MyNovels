# -*- coding: utf-8 -*-
"""回收站测试：列出、恢复、重名冲突、清空与接口。"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402


class TrashCoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = self.base / "我的书架"
        core.TRASH_DIR = self.base / "回收站"
        core.BACKUP_DIR = self.base / ".历史备份"
        core.ensure_dirs()
        core.create_book(title="误删之书", genre="悬疑", idea="回收站测试", target_words=2000)
        doc = core.create_chapter("误删之书", "第一章")
        core.write_doc("误删之书", doc["path"], doc["text"].rstrip() + "\n\n正文内容若干。\n")

    def tearDown(self):
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        self._tmp.cleanup()

    def test_delete_then_list_and_restore(self):
        self.assertEqual(core.list_trash(), [])
        deleted = core.delete_book("误删之书")
        items = core.list_trash()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "误删之书")
        self.assertEqual(items[0]["name"], deleted["moved_to"])
        self.assertEqual(items[0]["chapter_count"], 1)
        res = core.restore_trash(items[0]["name"])
        self.assertEqual(res["book"], "误删之书")
        self.assertEqual(core.list_trash(), [])
        book = core.get_book("误删之书")
        self.assertEqual(book["chapter_count"], 1)
        self.assertIn("正文内容若干", core.read_doc("误删之书", book["chapters"][0]["path"])["text"])

    def test_restore_conflict_when_same_name_exists(self):
        core.delete_book("误删之书")
        item = core.list_trash()[0]
        core.create_book(title="误删之书", genre="", idea="", target_words=2000)
        with self.assertRaises(core.UserError):
            core.restore_trash(item["name"])
        # 原回收站条目还在
        self.assertEqual(len(core.list_trash()), 1)

    def test_restore_rejects_bad_name(self):
        with self.assertRaises(core.UserError):
            core.restore_trash("../evil")
        with self.assertRaises(core.NotFound):
            core.restore_trash("不存在-20260101-000000")

    def test_empty_trash(self):
        core.delete_book("误删之书")
        res = core.empty_trash()
        self.assertTrue(res["ok"])
        self.assertEqual(res["removed"], 1)
        self.assertEqual(core.list_trash(), [])


class TrashApiTests(unittest.TestCase):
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
        core.create_book(title="接口回收", genre="", idea="", target_words=2000)
        core.delete_book("接口回收")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        appmod.ai_config.CONFIG_PATH = self._ai_orig
        appmod.TASK_LOG_PATH = self._task_orig
        self._tmp.cleanup()

    def _call(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_trash_api_flow(self):
        data = self._call("GET", "/api/trash")
        self.assertEqual(len(data["items"]), 1)
        name = data["items"][0]["name"]
        res = self._call("POST", "/api/trash/restore", {"name": name})
        self.assertEqual(res["result"]["book"], "接口回收")
        self.assertEqual([b["name"] for b in res["books"]], ["接口回收"])
        self.assertEqual(res["items"], [])
        core.delete_book("接口回收")
        res2 = self._call("POST", "/api/trash/empty", {})
        self.assertTrue(res2["result"]["ok"])
        self.assertEqual(res2["items"], [])


if __name__ == "__main__":
    unittest.main()
