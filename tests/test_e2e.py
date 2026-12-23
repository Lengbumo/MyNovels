# -*- coding: utf-8 -*-
"""M5 端到端测试：建书 → 写作 → 搜索替换 → 导出 → 备份 → 删除 → 恢复 → 再导出。"""
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402


class EndToEndTests(unittest.TestCase):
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

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def req(self, method, path, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(self.url(path), data=data, method=method, headers=headers)
        with urllib.request.urlopen(r, timeout=15) as resp:
            raw = resp.read()
            try:
                return resp.status, json.loads(raw.decode("utf-8"))
            except ValueError:
                return resp.status, raw

    def test_full_author_journey(self):
        # 1. 新建作品 + 两章正文
        code, created = self.req("POST", "/api/books", {"title": "端到端之书", "genre": "科幻", "idea": "一整条链路", "target_words": 2000})
        self.assertEqual(code, 200)
        name = created["book"]["name"]
        q = urllib.parse.quote(name)
        paths = []
        for i, (title, body) in enumerate([
            ("起航", "飞船离开了港口。\n\n船上只有一个人，和一封没有写收件人的信。\n\n远处的星星像一盏盏没有点亮的灯。"),
            ("失联", "信号在三小时后中断。"),
        ], 1):
            code, ch = self.req("POST", f"/api/books/{q}/chapters", {"title": title})
            doc = ch["doc"]
            raw = doc["prefix"] + doc["heading"] + "\n\n" + body + "\n"
            code, saved = self.req("PUT", f"/api/books/{q}/file", {"path": doc["path"], "text": raw, "base_version": doc["version"]})
            self.assertEqual(code, 200)
            paths.append(doc["path"])
        # 2. 搜索「飞船」，替换为「星舰」
        code, found = self.req("GET", f"/api/books/{q}/search?q=" + urllib.parse.quote("飞船") + "&scope=chapters")
        self.assertEqual(code, 200)
        self.assertEqual(found["total"], 1)
        code, rep = self.req("POST", f"/api/books/{q}/replace", {"query": "飞船", "replacement": "星舰", "scope": "chapters"})
        self.assertEqual(code, 200)
        self.assertEqual(rep["result"]["replaced"], 1)
        # 3. 完成的章节标记定稿 + 历史版本可回退
        code, done = self.req("POST", f"/api/books/{q}/chapters/complete", {"path": paths[0]})
        self.assertEqual(code, 200)
        code, hist = self.req("GET", f"/api/books/{q}/history?path=" + urllib.parse.quote(paths[0]))
        self.assertGreaterEqual(len(hist["items"]), 1)
        # 4. 导出：TXT / DOCX / EPUB
        code, txt = self.req("GET", f"/api/books/{q}/export?format=txt&scope=whole")
        self.assertIn("星舰离开了港口", txt.decode("utf-8"))
        for fmt in ("docx", "epub"):
            req = urllib.request.Request(self.url(f"/api/books/{q}/export?format={fmt}&scope=whole"))
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = resp.read()
            with zipfile.ZipFile(io.BytesIO(payload)) as zf:
                self.assertFalse(zf.testzip())
                self.assertTrue(any("content.opf" in n or "document.xml" in n for n in zf.namelist()))
        # 5. 整库备份
        code, bk = self.req("POST", "/api/backup", {"note": "端到端"})
        self.assertEqual(code, 200)
        backup_name = bk["backup"]["name"]
        backup_zip = (Path(core.BACKUP_DIR).parent / "整库备份" / backup_name).read_bytes()
        # 6. 删除作品（进回收站）
        code, deleted = self.req("DELETE", f"/api/books/{q}")
        self.assertEqual(code, 200)
        code, bootstrap = self.req("GET", "/api/bootstrap")
        self.assertEqual(bootstrap["books"], [])
        # 7. 模拟新电脑：清空书架与回收站，再上传备份恢复
        import shutil
        shutil.rmtree(core.LIB_DIR)
        shutil.rmtree(core.TRASH_DIR)
        core.ensure_dirs()
        req = urllib.request.Request(
            self.url("/api/backup/restore"), data=backup_zip, method="POST",
            headers={"Content-Type": "application/zip"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            restored = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(restored["result"]["ok"])
        self.assertIn(name, restored["result"]["restored"])
        # 8. 恢复后能继续读、继续写、继续导出
        code, book = self.req("GET", f"/api/books/{q}")
        self.assertEqual(book["book"]["chapter_count"], 2)
        code, doc = self.req("GET", f"/api/books/{q}/file?path=" + urllib.parse.quote(paths[1]))
        self.assertIn("信号在三小时后中断", doc["doc"]["text"])
        self.req("PUT", f"/api/books/{q}/file", {"path": paths[1], "text": doc["doc"]["text"] + "\n续写：远处亮起一盏灯。\n"})
        code, txt2 = self.req("GET", f"/api/books/{q}/export?format=txt&scope=chapters&chapters=2")
        self.assertIn("远处亮起一盏灯", txt2.decode("utf-8"))
        # 9. 诊断正常
        with patch.object(appmod.engines, "status", return_value={"engines": [], "default": None}):
            code, diag = self.req("GET", "/api/diagnostics")
        self.assertTrue(diag["ok"], diag["checks"])


if __name__ == "__main__":
    unittest.main()
