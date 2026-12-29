# -*- coding: utf-8 -*-
"""M5 全文搜索 / 替换 与 100 章性能测试。"""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402
import exporter  # noqa: E402


class SearchTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = self.base / "我的书架"
        core.TRASH_DIR = self.base / "回收站"
        core.BACKUP_DIR = self.base / ".历史备份"
        core.ensure_dirs()
        self.book = "搜索之书"
        core.create_book(title=self.book, genre="悬疑", idea="搜索测试", target_words=2000)
        self.doc1 = core.create_chapter(self.book, "雾起西市")
        core.write_doc(self.book, self.doc1["path"],
                       self.doc1["text"].rstrip() + "\n\n雨夜，老宅的灯还亮着。\n\nTAVERN 的门开着，tavern 里没人。\n")
        self.doc2 = core.create_chapter(self.book, "夜访旧宅")
        core.write_doc(self.book, self.doc2["path"],
                       self.doc2["text"].rstrip() + "\n\n旧宅的门吱呀一声开了，里面没有人。\n")
        # 档案里也放一处
        core.write_doc(self.book, "03-当前进度.md", "# 当前进度\n\n## 当前进度\n\n- 老宅线索待查。\n")

    def tearDown(self):
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        self._tmp.cleanup()


class SearchCoreTests(SearchTestBase):
    def test_search_finds_chapter_and_doc_matches(self):
        res = core.search_book(self.book, "老宅")
        self.assertEqual(res["total"], 2)
        paths = {m["path"] for m in res["matches"]}
        self.assertIn(self.doc1["path"], paths)
        self.assertIn("03-当前进度.md", paths)
        for m in res["matches"]:
            self.assertIn("老宅", m["snippet"])
            self.assertGreaterEqual(m["line"], 1)

    def test_search_scope_chapters_only(self):
        res = core.search_book(self.book, "老宅", scope="chapters")
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["matches"][0]["path"], self.doc1["path"])

    def test_search_is_case_insensitive(self):
        res = core.search_book(self.book, "tavern")
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["matches"][0]["count"], 2)

    def test_search_empty_query_rejected(self):
        with self.assertRaises(core.UserError):
            core.search_book(self.book, "  ")

    def test_replace_in_body_not_frontmatter(self):
        core.write_doc(self.book, "00-总纲与世界观.md",
                       "---\ntype: novel-bible\nbook: \"搜索之书\"\n---\n\n# 总纲与世界观\n\n旧宅在城西。\n")
        res = core.replace_in_book(self.book, "旧宅", "老屋")
        self.assertTrue(res["ok"])
        # 第 2 章的标题「夜访旧宅」和正文各一处，加上总纲一处
        self.assertEqual(res["replaced"], 3)
        self.assertEqual(sorted(f["path"] for f in res["files"]), sorted([self.doc2["path"], "00-总纲与世界观.md"]))
        chapter = core.read_doc(self.book, self.doc2["path"])["text"]
        self.assertIn("老屋的门吱呀一声开了", chapter)
        self.assertNotIn("旧宅", chapter)
        bible = (core.LIB_DIR / self.book / "00-总纲与世界观.md").read_text(encoding="utf-8")
        self.assertIn('book: "搜索之书"', bible)
        # 留了历史快照，可回退
        hist = core.list_history(self.book, self.doc2["path"])
        self.assertTrue(hist)

    def test_replace_specific_paths(self):
        res = core.replace_in_book(self.book, "老宅", "古宅", paths=[self.doc1["path"]])
        self.assertEqual(res["replaced"], 1)
        self.assertIn("古宅", core.read_doc(self.book, self.doc1["path"])["text"])
        self.assertIn("老宅", (core.LIB_DIR / self.book / "03-当前进度.md").read_text(encoding="utf-8"))

    def test_replace_empty_query_rejected(self):
        with self.assertRaises(core.UserError):
            core.replace_in_book(self.book, "", "x")

    def test_search_match_has_col(self):
        res = core.search_book(self.book, "老宅", scope="chapters")
        m = res["matches"][0]
        doc = core.read_doc(self.book, m["path"])
        line_text = core.strip_frontmatter(doc["text"])[1].splitlines()[m["line"] - 1]
        self.assertIn("col", m)
        self.assertEqual(line_text[m["col"]:m["col"] + len("老宅")], "老宅")

    def test_replace_one_replaces_only_selected_occurrence(self):
        res = core.search_book(self.book, "tavern", scope="chapters")
        m = next(x for x in res["matches"] if x["count"] == 2)
        out = core.replace_one_in_book(self.book, "tavern", "BAR", m["path"], m["line"], m["col"])
        self.assertEqual(out["replaced"], 1)
        self.assertEqual(out["col"], 0)
        body = core.strip_frontmatter(core.read_doc(self.book, m["path"])["text"])[1]
        target_line = body.splitlines()[m["line"] - 1]
        self.assertTrue(target_line.startswith("BAR"))
        self.assertIn("tavern", target_line)
        self.assertIn("TAVERN", out["prev_text"])
        # 行号/列对不上时明确报错，不误改
        with self.assertRaises(core.UserError):
            core.replace_one_in_book(self.book, "tavern", "BAR", m["path"], m["line"] + 100, 0)


class SearchApiTests(SearchTestBase):
    def setUp(self):
        super().setUp()
        self._ai_orig = appmod.ai_config.CONFIG_PATH
        appmod.ai_config.CONFIG_PATH = self.base / "ai-config.json"
        self._task_orig = appmod.TASK_LOG_PATH
        appmod.TASK_LOG_PATH = self.base / "ai-tasks.json"
        self.server = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        appmod.ai_config.CONFIG_PATH = self._ai_orig
        appmod.TASK_LOG_PATH = self._task_orig
        super().tearDown()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_replace_one_api(self):
        res = core.search_book(self.book, "tavern", scope="chapters")
        m = next(x for x in res["matches"] if x["count"] == 2)
        q = urllib.parse.quote(self.book)
        req = urllib.request.Request(
            self.url(f"/api/books/{q}/replace-one"),
            data=json.dumps({
                "query": "tavern", "replacement": "BAR",
                "path": m["path"], "line": m["line"], "col": m["col"],
            }).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(data["result"]["replaced"], 1)
        self.assertIn("BAR", core.read_doc(self.book, m["path"])["text"])

    def test_search_and_replace_api(self):
        q = urllib.parse.quote(self.book)
        query = urllib.parse.quote("旧宅")
        with urllib.request.urlopen(self.url(f"/api/books/{q}/search?q={query}&scope=chapters"), timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        # 第 2 章标题 + 正文各一处
        self.assertEqual(data["total"], 2)
        req = urllib.request.Request(
            self.url(f"/api/books/{q}/replace"),
            data=json.dumps({"query": "旧宅", "replacement": "老屋", "scope": "chapters"}).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(res["result"]["replaced"], 2)
        self.assertIn("老屋", core.read_doc(self.book, self.doc2["path"])["text"])
        # 档案里的「老宅」不受影响
        self.assertIn("老宅", (core.LIB_DIR / self.book / "03-当前进度.md").read_text(encoding="utf-8"))


class PerformanceTests(unittest.TestCase):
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

    def test_hundred_chapters_operations_are_fast(self):
        name = "百章大书"
        core.create_book(title=name, genre="玄幻", idea="百章性能测试", target_words=2000)
        bdir = core.LIB_DIR / name
        chapter_dir = bdir / "04-正文"
        body = "他走进江湖客栈，要了一壶酒。\n\n" * 60
        for i in range(1, 101):
            raw = (
                f'---\ntype: novel-chapter\nbook: "{name}"\nchapter: {i}\nstatus: 草稿\n---\n\n'
                f"# 第 {i} 章 第{i}回\n\n{body}"
            )
            (chapter_dir / f"第{i:02d}章-第{i}回.md").write_text(raw, encoding="utf-8")
        t0 = time.perf_counter()
        book = core.get_book(name)
        dt_book = time.perf_counter() - t0
        self.assertEqual(book["chapter_count"], 100)

        t0 = time.perf_counter()
        res = core.search_book(name, "江湖", scope="chapters")
        dt_search = time.perf_counter() - t0
        self.assertEqual(res["total"], 6000)

        t0 = time.perf_counter()
        plan = core.planning_overview(name)
        dt_plan = time.perf_counter() - t0
        self.assertEqual(plan["stats"]["chapter_count"], 100)

        t0 = time.perf_counter()
        out = exporter.build_export(name, fmt="txt")
        dt_export = time.perf_counter() - t0
        self.assertGreater(out["meta"]["chapters"], 0)
        self.assertEqual(out["meta"]["chapters"], 100)

        # 宽松阈值：只用于拦住明显的 O(n^2) 退化
        self.assertLess(dt_book, 2.0, f"get_book 100 章过慢：{dt_book:.2f}s")
        self.assertLess(dt_search, 2.0, f"搜索 100 章过慢：{dt_search:.2f}s")
        self.assertLess(dt_plan, 2.0, f"卷章看板 100 章过慢：{dt_plan:.2f}s")
        self.assertLess(dt_export, 3.0, f"导出 100 章过慢：{dt_export:.2f}s")


if __name__ == "__main__":
    unittest.main()
