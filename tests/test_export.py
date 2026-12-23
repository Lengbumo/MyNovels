# -*- coding: utf-8 -*-
"""M5 成品导出测试：TXT / Markdown / DOCX / EPUB / 打印 HTML 与分卷、选章范围。"""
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as appmod  # noqa: E402
import core  # noqa: E402
import exporter  # noqa: E402


class ExportTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = self.base / "我的书架"
        core.TRASH_DIR = self.base / "回收站"
        core.BACKUP_DIR = self.base / ".历史备份"
        core.ensure_dirs()
        self.book = "导出之书"
        core.create_book(title=self.book, genre="奇幻", idea="测试导出", target_words=2000)
        for i, (title, body) in enumerate([
            ("雾起西市", "**第一段**正文。\n\n第二段正文，有*强调*。"),
            ("夜访旧宅", "旧宅里很安静。\n\n## 小节\n\n- 列表项一\n- 列表项二"),
            ("最后的信", "信上只有一句话。"),
        ], 1):
            doc = core.create_chapter(self.book, title)
            core.write_doc(self.book, doc["path"], doc["text"].rstrip() + "\n\n" + body + "\n")

    def tearDown(self):
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        self._tmp.cleanup()


class ExportRangeTests(ExportTestBase):
    def test_collect_whole_book_in_chapter_order(self):
        data = exporter.collect_export(self.book, scope="whole")
        self.assertEqual(data["title"], self.book)
        self.assertEqual([it["title"] for it in data["items"]], ["雾起西市", "夜访旧宅", "最后的信"])
        self.assertEqual(data["items"][0]["heading"], "第 1 章 雾起西市")
        self.assertGreater(data["word_count"], 0)

    def test_collect_selected_chapters(self):
        data = exporter.collect_export(self.book, scope="chapters", chapters="3,1")
        self.assertEqual([it["num"] for it in data["items"]], [1, 3])

    def test_selected_chapters_rejects_unknown(self):
        with self.assertRaises(core.UserError):
            exporter.collect_export(self.book, scope="chapters", chapters="99")

    def test_collect_volume_scope(self):
        plan = (
            "---\ntype: novel-plan\n---\n\n# 卷章规划\n\n## 分卷规划\n\n"
            "| 卷 | 卷名 | 核心目标 | 章节范围 | 阶段冲突 | 状态 |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
            "| 第 1 卷 | 起雾 | 开场 | 第 1 章 ~ 第 2 章 | 冲突 | 规划中 |\n"
            "| 第 2 卷 | 来信 | 收尾 | 第 3 章 ~ 第 3 章 | 冲突 | 规划中 |\n"
        )
        core.write_doc(self.book, "07-卷章规划.md", plan)
        data = exporter.collect_export(self.book, scope="volume", volume="2")
        self.assertEqual([it["num"] for it in data["items"]], [3])
        self.assertIn("第 2 卷", data["scope_label"])
        with self.assertRaises(core.UserError):
            exporter.collect_export(self.book, scope="volume", volume="9")

    def test_empty_book_cannot_export(self):
        core.create_book(title="空书", genre="", idea="", target_words=2000)
        with self.assertRaises(core.UserError):
            exporter.collect_export("空书", scope="whole")


class ExportFormatTests(ExportTestBase):
    def test_txt_strips_markdown_marks(self):
        out = exporter.build_export(self.book, fmt="txt")
        text = out["data"].decode("utf-8")
        self.assertIn("《导出之书》", text)
        self.assertIn("第 1 章 雾起西市", text)
        self.assertIn("第一段正文。", text)
        self.assertNotIn("**", text)
        self.assertTrue(out["filename"].endswith(".txt"))

    def test_markdown_keeps_body(self):
        out = exporter.build_export(self.book, fmt="md")
        text = out["data"].decode("utf-8")
        self.assertIn("# 《导出之书》", text)
        self.assertIn("## 第 1 章 雾起西市", text)
        self.assertIn("**第一段**正文。", text)

    def test_html_for_print(self):
        out = exporter.build_export(self.book, fmt="html")
        text = out["data"].decode("utf-8")
        self.assertIn("window.print()", text)
        self.assertIn("第 2 章 夜访旧宅", text)
        self.assertIn("<h2>小节</h2>", text)

    def test_docx_is_valid_ooxml_zip(self):
        out = exporter.build_export(self.book, fmt="docx")
        self.assertEqual(out["content_type"], exporter.FORMATS["docx"][0])
        with zipfile.ZipFile(io.BytesIO(out["data"])) as zf:
            names = zf.namelist()
            for need in ("[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml"):
                self.assertIn(need, names)
            doc = zf.read("word/document.xml").decode("utf-8")
            self.assertIn("第 1 章 雾起西市", doc)
            self.assertIn("第一段正文。", doc)
            self.assertNotIn("**", doc)
            self.assertIn("Heading1", doc)

    def test_epub_has_required_structure(self):
        out = exporter.build_export(self.book, fmt="epub")
        self.assertEqual(out["content_type"], "application/epub+zip")
        with zipfile.ZipFile(io.BytesIO(out["data"])) as zf:
            infos = zf.infolist()
            self.assertEqual(infos[0].filename, "mimetype")
            self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
            self.assertEqual(zf.read("mimetype"), b"application/epub+zip")
            names = zf.namelist()
            for need in ("META-INF/container.xml", "OEBPS/content.opf", "OEBPS/nav.xhtml", "OEBPS/toc.ncx"):
                self.assertIn(need, names)
            opf = zf.read("OEBPS/content.opf").decode("utf-8")
            self.assertIn("ch001.xhtml", opf)
            self.assertIn("ch003.xhtml", opf)
            ch2 = zf.read("OEBPS/ch002.xhtml").decode("utf-8")
            self.assertIn("第 2 章 夜访旧宅", ch2)
            self.assertIn("<h2>小节</h2>", ch2)

    def test_unknown_format_rejected(self):
        with self.assertRaises(core.UserError):
            exporter.build_export(self.book, fmt="pdf")


class ExportApiTests(unittest.TestCase):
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
        self.book = "接口导出"
        core.create_book(title=self.book, genre="悬疑", idea="导出接口测试", target_words=2000)
        doc = core.create_chapter(self.book, "开场")
        core.write_doc(self.book, doc["path"], doc["text"].rstrip() + "\n\n雨夜，旧宅的门开了。\n")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        appmod.ai_config.CONFIG_PATH = self._ai_orig
        appmod.TASK_LOG_PATH = self._task_orig
        self._tmp.cleanup()

    def _get(self, path):
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_export_docx_download_headers(self):
        q = urllib.parse.quote(self.book)
        code, headers, body = self._get(f"/api/books/{q}/export?format=docx&scope=whole")
        self.assertEqual(code, 200)
        self.assertIn("wordprocessingml", headers.get("Content-Type", ""))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertTrue(body[:2] == b"PK")

    def test_export_epub_and_selected_chapters(self):
        q = urllib.parse.quote(self.book)
        code, headers, body = self._get(f"/api/books/{q}/export?format=epub&scope=chapters&chapters=1")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Content-Type"), "application/epub+zip")
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            self.assertIn("OEBPS/ch001.xhtml", zf.namelist())

    def test_export_unknown_chapter_returns_400_json(self):
        q = urllib.parse.quote(self.book)
        try:
            self._get(f"/api/books/{q}/export?format=txt&scope=chapters&chapters=99")
            self.fail("应该报错")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            data = json.loads(exc.read().decode("utf-8"))
            self.assertIn("error", data)


if __name__ == "__main__":
    unittest.main()
