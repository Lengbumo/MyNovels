# -*- coding: utf-8 -*-
"""MyNovels 业务核心回归测试：python3 -m unittest discover -s tests -v"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import core  # noqa: E402
import writing_control  # noqa: E402


class CoreTestBase(unittest.TestCase):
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

    def make_book(self, title="测试之书"):
        return core.create_book(title=title, genre="悬疑", idea="一个测试用的故事", target_words=2000)


class BookTests(CoreTestBase):
    def test_create_book_scaffolds_core_files(self):
        book = self.make_book()
        self.assertEqual(book["title"], "测试之书")
        self.assertEqual(book["genre"], "悬疑")
        self.assertEqual(book["target_words"], 2000)
        bdir = core.LIB_DIR / "测试之书"
        for fname in ("00-总纲与世界观.md", "01-人物状态卡.md", "02-伏笔与时间线.md", "03-当前进度.md", "05-写作规则.md"):
            self.assertTrue((bdir / fname).is_file(), fname)
        self.assertTrue((bdir / "04-正文").is_dir())
        content = (bdir / "00-总纲与世界观.md").read_text(encoding="utf-8")
        self.assertIn("测试之书", content)
        self.assertIn("一个测试用的故事", content)
        self.assertNotIn("{{", content)

    def test_duplicate_title_rejected(self):
        self.make_book()
        with self.assertRaises(core.UserError):
            self.make_book()
        with self.assertRaises(core.UserError):
            core.create_book(title="坏/名字")

    def test_windows_unfriendly_names_are_handled(self):
        with self.assertRaises(core.UserError):
            core.create_book(title="CON")
        # 结尾的小圆点/空格在 Windows 上会被自动去掉，这里统一处理
        book = core.create_book(title="雨夜来信. ")
        self.assertEqual(book["name"], "雨夜来信")
        with self.assertRaises(core.UserError):
            core.create_book(title="雨夜来信")

    def test_new_book_templates_include_extended_archive_fields(self):
        self.make_book()
        bdir = core.LIB_DIR / "测试之书"
        bible = (bdir / "00-总纲与世界观.md").read_text(encoding="utf-8")
        chars = (bdir / "01-人物状态卡.md").read_text(encoding="utf-8")
        rules = (bdir / "05-写作规则.md").read_text(encoding="utf-8")
        for needle in ("## 地点与势力", "### 关键地点", "### 主要势力", "## 关键物品与能力"):
            self.assertIn(needle, bible)
        for needle in ("核心优势", "致命弱点", "独立目标 / 利益", "## 人物关系"):
            self.assertIn(needle, chars)
        self.assertIn("全局创作原则", rules)

    def test_list_books_and_detail(self):
        self.make_book()
        books = core.list_books()
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]["name"], "测试之书")
        self.assertEqual(books[0]["chapter_count"], 0)
        detail = core.get_book("测试之书")
        self.assertEqual([c["label"] for c in detail["core"]][0], "总纲与世界观")
        self.assertTrue(any(c["label"] == "写作规则" for c in detail["core"]))

    def test_delete_moves_to_trash(self):
        self.make_book()
        core.delete_book("测试之书")
        self.assertFalse((core.LIB_DIR / "测试之书").exists())
        trashed = list(core.TRASH_DIR.iterdir())
        self.assertEqual(len(trashed), 1)
        self.assertTrue(trashed[0].is_dir())


class DocTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch = core.create_chapter("测试之书", "雾起西市")
        self.path = self.ch["path"]

    def test_chapter_payload_hides_frontmatter_and_heading(self):
        self.assertTrue(self.ch["is_chapter"])
        self.assertEqual(self.ch["heading"], "# 第 1 章 雾起西市")
        self.assertEqual(self.ch["body"].strip(), "")
        self.assertTrue(self.ch["prefix"].startswith("---\n"))

    def test_write_and_read_roundtrip(self):
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n" + "暮鼓响过三声，雾从坊墙根涨上来。\n"
        saved = core.write_doc("测试之书", self.path, raw, base_version=self.ch["version"])
        self.assertGreater(saved["words"], 10)
        read = core.read_doc("测试之书", self.path)
        self.assertIn("暮鼓响过三声", read["body"])
        self.assertNotIn("---", read["body"])
        self.assertEqual(read["version"], saved["version"])

    def test_conflict_detected_with_stale_version(self):
        raw1 = self.ch["prefix"] + self.ch["heading"] + "\n\n版本一\n"
        s1 = core.write_doc("测试之书", self.path, raw1, base_version=self.ch["version"])
        raw2 = self.ch["prefix"] + self.ch["heading"] + "\n\n版本二\n"
        with self.assertRaises(core.Conflict):
            core.write_doc("测试之书", self.path, raw2, base_version=self.ch["version"])
        s2 = core.write_doc("测试之书", self.path, raw2, base_version=s1["version"])
        self.assertIn("版本二", core.read_doc("测试之书", self.path)["body"])
        self.assertEqual(s2["version"], core.read_doc("测试之书", self.path)["version"])

    def test_path_traversal_rejected(self):
        for bad in ("../evil.md", "/etc/passwd.md", "04-正文/../../x.md", ".hidden.md", "04-正文/a.txt"):
            with self.assertRaises(core.UserError):
                core.read_doc("测试之书", bad)
        with self.assertRaises(core.UserError):
            core.write_doc("测试之书", "../evil.md", "x")

    def test_backup_kept_after_overwrite(self):
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n第一稿\n"
        core.write_doc("测试之书", self.path, raw, base_version=self.ch["version"])
        raw2 = self.ch["prefix"] + self.ch["heading"] + "\n\n第二稿\n"
        core.write_doc("测试之书", self.path, raw2)
        backups = list((core.BACKUP_DIR / "测试之书").iterdir())
        self.assertTrue(backups)
        files = list(backups[0].glob("*.md"))
        self.assertTrue(any("第一稿" in f.read_text(encoding="utf-8") for f in files))

    def test_complete_chapter_updates_status_and_progress(self):
        body = "暮鼓响过三声，雾从坊墙根涨上来。" * 5
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n" + body + "\n"
        core.write_doc("测试之书", self.path, raw, base_version=self.ch["version"])
        res = core.complete_chapter("测试之书", self.path)
        self.assertEqual(res["chapter"]["prefix"].count("status: 定稿"), 1)
        book = res["book"]
        self.assertEqual(book["chapters"][0]["status"], "定稿")
        self.assertEqual(book["latest_chapter"], 1)
        self.assertEqual(book["next_chapter"], 2)
        prog = (core.LIB_DIR / "测试之书" / "03-当前进度.md").read_text(encoding="utf-8")
        self.assertIn("latest_chapter: 1", prog)
        self.assertIn("next_chapter: 2", prog)
        self.assertIn("第 1 章 测试之书" if False else "第 1 章 雾起西市", prog)
        self.assertIn("结尾摘录", prog)
        self.assertNotIn("🏆", prog)

    def test_complete_empty_chapter_rejected(self):
        with self.assertRaises(core.UserError):
            core.complete_chapter("测试之书", self.path)

    def test_create_chapter_numbers_increment_and_rename(self):
        ch2 = core.create_chapter("测试之书", "第二夜")
        self.assertEqual(ch2["heading"], "# 第 2 章 第二夜")
        self.assertTrue(ch2["path"].endswith("第02章-第二夜.md"))
        renamed = core.rename_chapter("测试之书", ch2["path"], "雨夜来客")
        self.assertEqual(renamed["heading"], "# 第 2 章 雨夜来客")
        self.assertIn("第02章-雨夜来客.md", renamed["path"])
        self.assertFalse((core.LIB_DIR / "测试之书" / "04-正文" / "第02章-第二夜.md").exists())
        # 编号不同不会撞名，这里验证空标题被拒绝
        with self.assertRaises(core.UserError):
            core.rename_chapter("测试之书", renamed["path"], "   ")


class ForeshadowTests(CoreTestBase):
    def test_parse_table_like_changan_wuye(self):
        text = """# 伏笔与时间线

## 伏笔账本

| 编号 | 伏笔内容 | 埋设章节 | 计划回收窗口 | 状态 | 回收说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| F01 | 听气螺能听见低语 | 第 1 章 | 第 2 卷 | 待回收 | 与地枢有关 |
| F02 | 雾中灯 | 第 1~2 章 | 第一卷末 | 已回收 | 已揭晓 |
| F03 | 19 齿齿轮 | 第 1 章 | 第 5~8 章 | 待回收 | 第十九层 |

## 故事时间线

| 故事时间 | 对应章节 | 地点 | 关键事件 | 影响的人物 |
| :--- | :--- | :--- | :--- | :--- | |
"""
        rows = core.parse_foreshadows(text)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["id"], "F01")
        pending = core.pending_foreshadows(rows)
        self.assertEqual([r["id"] for r in pending], ["F01", "F03"])


class WritingPackTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch = core.create_chapter("测试之书", "雾起西市")
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n" + "雨下了一整夜，钟楼的指针停在子时。" * 12 + "\n"
        self.saved = core.write_doc("测试之书", self.ch["path"], raw, base_version=self.ch["version"])

    def test_outline_pack_contains_all_sources_and_instruction(self):
        pack = core.build_writing_pack("测试之书", "outline")
        text = pack["pack"]
        for needle in ("总纲与世界观", "人物状态卡", "待回收伏笔", "当前进度", "写作规则", "雾起西市", "第 2 章"):
            self.assertIn(needle, text)
        labels = [s["label"] for s in pack["sources"]]
        self.assertIn("总纲与世界观", labels)
        self.assertIn("写作规则", labels)
        self.assertNotIn("```", text)

    def test_outline_target_does_not_skip_blank_placeholder_chapter(self):
        # 第 1 章已有正文，第 2 章只是「新章节」占位（无正文）。
        # 下一章细纲应落在第 2 章，而不是误跳到第 3 章。
        core.create_chapter("测试之书", "占位章")
        pack = core.build_writing_pack("测试之书", "outline")
        self.assertIn("策划「第 2 章」的细纲", pack["pack"])
        self.assertNotIn("策划「第 3 章」的细纲", pack["pack"])
        bdir = core.get_book_path("测试之书", "")
        target, prev = core._next_outline_target(core._list_chapters(bdir), core._book_summary(bdir))
        self.assertEqual(target, 2)
        self.assertEqual(prev["num"], 1)

    def test_outline_target_skips_written_chapter_and_uses_latest_written_prev(self):
        # 第 2 章写正文后，目标才跳到第 3 章；若第 3 章也是空白占位，应停在第 3 章。
        chapter2 = core.create_chapter("测试之书", "第二站")
        chapter2_raw = chapter2["prefix"] + chapter2["heading"] + "\n\n" + "第二段正文。" * 5
        core.write_doc("测试之书", chapter2["path"], chapter2_raw, base_version=chapter2["version"])
        core.create_chapter("测试之书", "占位章")
        bdir = core.get_book_path("测试之书", "")
        target, prev = core._next_outline_target(core._list_chapters(bdir), core._book_summary(bdir))
        self.assertEqual(target, 3)
        self.assertEqual(prev["num"], 2)
        pack = core.build_writing_pack("测试之书", "outline")
        self.assertIn("策划「第 3 章」的细纲", pack["pack"])

    def test_writing_pack_auto_injects_control_rules_and_mode_modules(self):
        outline = core.build_writing_pack("测试之书", "outline")
        text = outline["pack"]
        for needle in (
            "【创作总控 · 全局规则】",
            "五项核心原则",
            "【创作总控 · 当前任务模式】",
            "## 3. 大纲模式",
            "## B. 爽点与节奏模块",
            "## C. 连续性校验模块",
        ):
            self.assertIn(needle, text)
        labels = [s["label"] for s in outline["sources"]]
        for label in (
            "创作总控·全局规则",
            "创作总控·大纲模式",
            "创作总控·爽点与节奏",
            "创作总控·连续性校验",
        ):
            self.assertIn(label, labels)

        cont = core.build_writing_pack("测试之书", "continue", path=self.ch["path"])
        self.assertIn("## 4. 正文模式", cont["pack"])
        self.assertIn("## C. 连续性校验模块", cont["pack"])
        self.assertIn("创作总控·正文模式", [s["label"] for s in cont["sources"]])

        polish = core.build_writing_pack("测试之书", "polish", path=self.ch["path"])
        self.assertIn("## 7. 修改模式", polish["pack"])
        polish_labels = [s["label"] for s in polish["sources"]]
        self.assertIn("创作总控·修改模式", polish_labels)
        self.assertNotIn("创作总控·审稿", polish_labels)

    def test_control_guidance_gracefully_skips_missing_prompt_files(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            with patch.object(writing_control, "PROMPTS_DIR", Path(td) / "missing"):
                guide = writing_control.build_control_guidance("outline")
        self.assertEqual(guide["text"], "")
        self.assertEqual(guide["sources"], [])

    def test_continue_pack_contains_current_body_and_instructions(self):
        pack = core.build_writing_pack("测试之书", "continue", path=self.ch["path"], extra="让男主发现门锁是新的")
        self.assertIn("雨下了一整夜", pack["pack"])
        self.assertIn("让男主发现门锁是新的", pack["pack"])
        self.assertIn("继续写", pack["pack"])

    def test_continue_first_chapter_without_body_asks_for_opening(self):
        # 新建另一个空章节场景：把已有章节内容清空，验证第一章开篇提示
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n"
        core.write_doc("测试之书", self.ch["path"], raw, base_version=self.saved["version"])
        pack = core.build_writing_pack("测试之书", "continue", path=self.ch["path"])
        self.assertIn("是故事的开篇", pack["pack"])
        self.assertIn("写出本章正文的开头", pack["pack"])

    def test_continue_requires_chapter(self):
        with self.assertRaises(core.UserError):
            core.build_writing_pack("测试之书", "continue", path="00-总纲与世界观.md")

    def test_polish_pack_contains_style_section(self):
        pack = core.build_writing_pack("测试之书", "polish", path=self.ch["path"])
        self.assertIn("文风与避雷", pack["pack"])
        self.assertIn("雨下了一整夜", pack["pack"])


class ApplyTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch = core.create_chapter("测试之书", "雾起西市")
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n" + "第一段已经写好的正文。" * 4 + "\n"
        self.cur = core.write_doc("测试之书", self.ch["path"], raw, base_version=self.ch["version"])

    def test_continue_appends_and_prev_text_kept(self):
        res = core.apply_generation("测试之书", "continue", self.ch["path"], "这是 AI 续写的下一段。")
        self.assertIn("第一段已经写好的正文", res["body"])
        self.assertIn("这是 AI 续写的下一段。", res["body"])
        self.assertIn("第一段已经写好的正文", res["prev_text"])

    def test_polish_replaces_body_and_strips_heading_and_fence(self):
        reply = "```markdown\n# 第 1 章 雾起西市\n\n润色后的正文。\n```"
        res = core.apply_generation("测试之书", "polish", self.ch["path"], reply)
        self.assertEqual(res["body"].strip(), "润色后的正文。")
        self.assertEqual(res["heading"], "# 第 1 章 雾起西市")
        self.assertNotIn("第一段已经写好的正文", res["body"])
        self.assertIn("第一段已经写好的正文", res["prev_text"])

    def test_outline_saved_to_progress_and_upserted(self):
        res1 = core.apply_generation("测试之书", "outline", None, "细纲第一版")
        self.assertEqual(res1["path"], "03-当前进度.md")
        self.assertIn("AI 细纲草稿", res1["body"])
        self.assertIn("细纲第一版", res1["body"])
        res2 = core.apply_generation("测试之书", "outline", None, "细纲第二版")
        self.assertIn("细纲第二版", res2["body"])
        self.assertNotIn("细纲第一版", res2["body"])
        self.assertEqual(res2["body"].count("AI 细纲草稿"), 1)

    def test_outline_with_inner_headings_is_replaced_cleanly(self):
        draft1 = "## 第 1 章 细纲\n\n### 节拍一\n- 内容是旧版草稿"
        res1 = core.apply_generation("测试之书", "outline", None, draft1)
        self.assertIn("## 第 1 章 细纲", res1["body"])
        draft2 = "## 第 2 章 细纲\n\n### 节拍一\n- 内容是新版草稿"
        res2 = core.apply_generation("测试之书", "outline", None, draft2)
        body = res2["body"]
        self.assertIn("## 第 2 章 细纲", body)
        self.assertIn("内容是新版草稿", body)
        self.assertNotIn("第 1 章 细纲", body)
        self.assertNotIn("旧版草稿", body)
        self.assertEqual(body.count("AI 细纲草稿"), 1)

    def test_apply_continue_rejects_core_doc(self):
        with self.assertRaises(core.UserError):
            core.apply_generation("测试之书", "continue", "00-总纲与世界观.md", "不该写进去")

    def test_outline_roundtrip_does_not_touch_chapter(self):
        before = core.read_doc("测试之书", self.ch["path"])["text"]
        core.apply_generation("测试之书", "outline", self.ch["path"], "新细纲")
        after = core.read_doc("测试之书", self.ch["path"])["text"]
        self.assertEqual(before, after)


class PreviewTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch = core.create_chapter("测试之书", "雾起西市")
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n第一段原文。\n\n第二段原文。\n"
        self.cur = core.write_doc("测试之书", self.ch["path"], raw, base_version=self.ch["version"])

    def test_paragraph_diff_marks_changed_block(self):
        blocks = core.paragraph_diff("第一段。\n\n第二段原文。", "第一段。\n\n第二段改过了。")
        self.assertEqual(blocks[0], {"op": "equal", "text": "第一段。"})
        self.assertEqual(blocks[1]["op"], "change")
        self.assertEqual(blocks[1]["old"], ["第二段原文。"])
        self.assertEqual(blocks[1]["new"], ["第二段改过了。"])

    def test_polish_preview_returns_change_blocks_and_stats(self):
        reply = "第一段原文。\n\n第二段改过了，节奏更快。"
        prev = core.build_change_preview("测试之书", "polish", self.ch["path"], reply)
        self.assertEqual(prev["kind"], "polish")
        self.assertGreaterEqual(prev["stats"]["changed"], 1)
        ops = [b["op"] for b in prev["blocks"]]
        self.assertIn("change", ops)
        self.assertIn("第二段改过了", prev["new_body"])

    def test_continue_preview_splits_new_paragraphs(self):
        prev = core.build_change_preview("测试之书", "continue", self.ch["path"], "新增一。\n\n新增二。")
        inserts = [b for b in prev["blocks"] if b["op"] == "insert"]
        self.assertEqual([b["text"] for b in inserts], ["新增一。", "新增二。"])
        self.assertEqual(prev["blocks"][0]["op"], "equal")
        self.assertIn("新增二", prev["new_body"])

    def test_preview_rejects_empty_and_non_chapter(self):
        with self.assertRaises(core.UserError):
            core.build_change_preview("测试之书", "polish", self.ch["path"], "  ")
        with self.assertRaises(core.UserError):
            core.build_change_preview("测试之书", "polish", "00-总纲与世界观.md", "x")


class RewriteAndReviewTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch = core.create_chapter("测试之书", "雾起西市")
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n第一段原文。\n\n第二段原文。\n"
        self.cur = core.write_doc("测试之书", self.ch["path"], raw, base_version=self.ch["version"])

    def test_rewrite_pack_contains_selection_and_action(self):
        pack = core.build_writing_pack(
            "测试之书", "rewrite", path=self.ch["path"], selection="第一段原文。", action="expand"
        )
        self.assertIn("改写选中片段", pack["pack"])
        self.assertIn("扩写", pack["pack"])
        self.assertIn("第一段原文。", pack["pack"])
        labels = [s["label"] for s in pack["sources"]]
        self.assertIn("创作总控·修改模式", labels)

    def test_rewrite_apply_replaces_target_only(self):
        res = core.apply_generation(
            "测试之书", "rewrite", self.ch["path"], "改写后的第一段。", target="第一段原文。"
        )
        self.assertIn("改写后的第一段。", res["body"])
        self.assertNotIn("第一段原文。", res["body"])
        self.assertIn("第二段原文。", res["body"])

    def test_rewrite_apply_missing_target_rejected(self):
        with self.assertRaises(core.UserError):
            core.apply_generation("测试之书", "rewrite", self.ch["path"], "x", target="不存在的原文")

    def test_rewrite_anchor_targets_second_occurrence(self):
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n重复的句子。\n\n中间一段。\n\n重复的句子。\n"
        cur = core.write_doc("测试之书", self.ch["path"], raw, base_version=self.cur["version"])
        body = cur["body"]
        first = body.find("重复的句子。")
        second = body.find("重复的句子。", first + 1)
        self.assertGreater(second, first)
        res = core.apply_generation(
            "测试之书", "rewrite", self.ch["path"], "改写后的句子。",
            target="重复的句子。", anchor={"start": second, "end": second + len("重复的句子。")},
        )
        self.assertEqual(res["body"].count("重复的句子。"), 1)
        self.assertIn("重复的句子。\n\n中间一段。\n\n改写后的句子。", res["body"])

    def test_rewrite_duplicate_without_anchor_rejected(self):
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n重复的句子。\n\n重复的句子。\n"
        core.write_doc("测试之书", self.ch["path"], raw, base_version=self.cur["version"])
        with self.assertRaises(core.UserError):
            core.apply_generation("测试之书", "rewrite", self.ch["path"], "x", target="重复的句子。")

    def test_rewrite_apply_on_archive_doc_with_anchor(self):
        raw = core._read_book_doc(core._book_dir("测试之书"), "00-总纲与世界观.md")
        _, body = core.strip_frontmatter(raw)
        head = "## 世界观与底层规则"
        hi = body.index(head)
        start = body.index("\n", hi) + 1
        end = body.index("\n## ", start)
        seg = body[start:end]
        anchor = {"start": start, "end": end}
        res = core.apply_generation(
            "测试之书", "rewrite", "00-总纲与世界观.md", "改写后的世界观规则。",
            target=seg.strip(), anchor=anchor,
        )
        self.assertEqual(res["path"], "00-总纲与世界观.md")
        self.assertIn("改写后的世界观规则。", res["body"])
        # 其它小节原样保留
        self.assertIn("## 文风与避雷", res["body"])
        self.assertIn("## 基本信息", res["body"])
        self.assertNotIn(seg.strip()[:20], res["body"])

    def test_docedit_pack_preview_and_apply(self):
        pack = core.build_writing_pack("测试之书", "docedit", path="00-总纲与世界观.md", extra="只改世界观与底层规则，其他不要动")
        self.assertIn("要修改的完整档案（总纲与世界观）", pack["pack"])
        self.assertIn("只改作者明确要求涉及的那部分", pack["pack"])
        raw = core._read_book_doc(core._book_dir("测试之书"), "00-总纲与世界观.md")
        _, old_body = core.strip_frontmatter(raw)
        new_body = old_body.replace("世界观与底层规则", "世界观与底层规则（已改）", 1)
        prev = core.build_change_preview("测试之书", "docedit", "00-总纲与世界观.md", new_body)
        self.assertEqual(prev["kind"], "docedit")
        self.assertFalse(prev["stats"]["identical"])
        self.assertTrue(any(b["op"] == "change" for b in prev["blocks"]))
        res = core.apply_generation("测试之书", "docedit", "00-总纲与世界观.md", new_body)
        self.assertEqual(res["applied"], "docedit")
        self.assertIn("（已改）", res["body"])
        self.assertIn("## 文风与避雷", res["body"])

    def test_rewrite_pack_allows_archive_doc_and_custom_action(self):
        pack = core.build_writing_pack(
            "测试之书", "rewrite", path="00-总纲与世界观.md",
            selection="示例选中文字。", action="custom", extra="更克制一点",
        )
        self.assertIn("当前文档（总纲与世界观）", pack["pack"])
        self.assertIn("作者本次的补充要求", pack["pack"])
        self.assertIn("更克制一点", pack["pack"])
        self.assertIn("请按下面「作者本次的补充要求」", pack["pack"])
        self.assertIn("示例选中文字。", pack["pack"])

    def test_review_pack_uses_review_modules_and_chapter_body(self):
        pack = core.build_writing_pack("测试之书", "review", path=self.ch["path"])
        self.assertIn("## 6. 复盘模式", pack["pack"])
        self.assertIn("## A. 审稿模块", pack["pack"])
        self.assertIn("第一段原文。", pack["pack"])
        labels = [s["label"] for s in pack["sources"]]
        self.assertIn("创作总控·审稿", labels)

    def test_review_apply_saves_to_progress_and_keeps_outline(self):
        core.apply_generation("测试之书", "outline", None, "细纲第一版")
        res = core.apply_generation("测试之书", "review", self.ch["path"], "P1 问题：节奏偏慢")
        self.assertEqual(res["path"], "03-当前进度.md")
        self.assertIn("AI 审稿意见（第 1 章）", res["body"])
        self.assertIn("细纲第一版", res["body"])
        res2 = core.apply_generation("测试之书", "review", self.ch["path"], "第二版审稿意见")
        self.assertIn("第二版审稿意见", res2["body"])
        self.assertNotIn("节奏偏慢", res2["body"])
        self.assertIn("细纲第一版", res2["body"])


class HistoryTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch = core.create_chapter("测试之书", "雾起西市")
        base = self.ch["prefix"] + self.ch["heading"] + "\n\n"
        self.v1 = core.write_doc("测试之书", self.ch["path"], base + "第一版正文。\n", base_version=self.ch["version"])
        self.v2 = core.write_doc("测试之书", self.ch["path"], base + "第二版正文。\n", base_version=self.v1["version"])
        self.v3 = core.write_doc("测试之书", self.ch["path"], base + "第三版正文。\n", base_version=self.v2["version"])

    def test_list_read_and_restore_history(self):
        items = core.list_history("测试之书", self.ch["path"])
        self.assertEqual(len(items), 3)
        self.assertTrue(items[0]["time"].startswith("20"))
        latest = core.read_history("测试之书", self.ch["path"], items[0]["name"])
        self.assertIn("第二版正文", latest["text"])
        first_edit = core.read_history("测试之书", self.ch["path"], items[1]["name"])
        self.assertIn("第一版正文", first_edit["text"])
        res = core.restore_history("测试之书", self.ch["path"], items[1]["name"])
        self.assertIn("第一版正文", res["body"])
        self.assertIn("第三版正文", res["prev_text"])

    def test_history_rejects_bad_name_and_missing(self):
        with self.assertRaises(core.UserError):
            core.read_history("测试之书", self.ch["path"], "../x.md")
        with self.assertRaises(core.NotFound):
            core.read_history("测试之书", self.ch["path"], "nostamp.md")

    def test_history_empty_for_new_doc(self):
        self.make_book("另一本书")
        self.assertEqual(core.list_history("另一本书", "00-总纲与世界观.md"), [])


class SummaryAndModeTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch1 = core.create_chapter("测试之书", "雾起西市")
        raw1 = self.ch1["prefix"] + self.ch1["heading"] + "\n\n第一章正文：雾从坊墙根涨上来。\n"
        core.write_doc("测试之书", self.ch1["path"], raw1, base_version=self.ch1["version"])
        self.ch2 = core.create_chapter("测试之书", "灯下问信")
        raw2 = self.ch2["prefix"] + self.ch2["heading"] + "\n\n第二章正文：灯芯在风里晃。\n"
        core.write_doc("测试之书", self.ch2["path"], raw2, base_version=self.ch2["version"])

    def test_summary_pack_and_upsert_by_chapter(self):
        res1 = core.apply_generation("测试之书", "summary", self.ch1["path"], "核心事件：雾起。\n人物变化：主角出场。")
        self.assertEqual(res1["path"], "06-章节摘要.md")
        self.assertIn("## 第 1 章 雾起西市", res1["body"])
        res2 = core.apply_generation("测试之书", "summary", self.ch2["path"], "核心事件：灯下问信。")
        self.assertIn("## 第 1 章 雾起西市", res2["body"])
        self.assertIn("## 第 2 章 灯下问信", res2["body"])
        self.assertLess(res2["body"].index("第 1 章"), res2["body"].index("第 2 章"))
        res3 = core.apply_generation("测试之书", "summary", self.ch1["path"], "核心事件：重写第一章摘要。")
        self.assertIn("重写第一章摘要", res3["body"])
        self.assertNotIn("人物出场", res3["body"])
        self.assertEqual(res3["body"].count("## 第 1 章"), 1)
        # 写作包带上近期章节摘要
        pack = core.build_writing_pack("测试之书", "continue", path=self.ch2["path"])
        self.assertIn("近期章节摘要", pack["pack"])
        self.assertIn("重写第一章摘要", pack["pack"])
        self.assertIn("章节摘要", [s["label"] for s in pack["sources"]])

    def test_archive_and_resume_pack_and_apply(self):
        pack_a = core.build_writing_pack("测试之书", "archive", path=self.ch1["path"])
        self.assertIn("## 5. 档案模式", pack_a["pack"])
        self.assertIn("变更候选", pack_a["pack"])
        self.assertIn("第一章正文", pack_a["pack"])
        res_a = core.apply_generation("测试之书", "archive", self.ch1["path"], "人物/字段：主角所在地；建议值：西市")
        self.assertEqual(res_a["path"], "03-当前进度.md")
        self.assertIn("AI 档案变更候选（第 1 章）", res_a["body"])

        pack_r = core.build_writing_pack("测试之书", "resume")
        self.assertIn("## 8. 续写恢复模式", pack_r["pack"])
        self.assertIn("续写恢复包", pack_r["pack"])
        res_r = core.apply_generation("测试之书", "resume", None, "1. 小说名称：测试之书")
        self.assertEqual(res_r["path"], "03-当前进度.md")
        self.assertIn("## AI 续写恢复包", res_r["body"])
        self.assertIn("AI 档案变更候选（第 1 章）", res_r["body"])

        # 重新生成档案候选不会冲掉细纲 / 审稿
        core.apply_generation("测试之书", "outline", None, "细纲第一版")
        core.apply_generation("测试之书", "review", self.ch1["path"], "审稿意见一")
        res_a2 = core.apply_generation("测试之书", "archive", self.ch1["path"], "新的候选")
        self.assertIn("细纲第一版", res_a2["body"])
        self.assertIn("审稿意见一", res_a2["body"])
        self.assertIn("新的候选", res_a2["body"])
        self.assertNotIn("建议值：西市", res_a2["body"])

    def test_pack_budget_trims_large_archive(self):
        bdir = core.LIB_DIR / "测试之书"
        big = (bdir / "00-总纲与世界观.md").read_text(encoding="utf-8")
        big += "\n\n## 人物小传\n\n" + ("这是一段很长的人物背景设定。" * 1200)
        (bdir / "00-总纲与世界观.md").write_text(big, encoding="utf-8")
        chars = (bdir / "01-人物状态卡.md").read_text(encoding="utf-8")
        chars += "\n\n" + ("补一段很长的人物状态记录。" * 800)
        (bdir / "01-人物状态卡.md").write_text(chars, encoding="utf-8")
        pack = core.build_writing_pack("测试之书", "outline")
        self.assertLessEqual(len(pack["pack"]), core.PACK_BUDGET_CHARS)
        self.assertTrue(pack["budget"]["trimmed"])
        self.assertEqual(pack["budget"]["limit"], core.PACK_BUDGET_CHARS)


class ArchiveTableTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()

    def test_archive_overview_parses_tables(self):
        data = core.archive_overview("测试之书")
        self.assertEqual(len(data["sources"]), 4)
        headings = [t["heading"] for s in data["sources"] for t in s["tables"]]
        for name in ("关键地点", "主要势力", "关键物品与能力", "人物关系", "伏笔账本", "故事时间线"):
            self.assertIn(name, headings)

    def test_update_and_append_table_rows(self):
        # 修改已有占位行
        res = core.update_table_row("测试之书", "01-人物状态卡.md", "人物关系", 0, [
            "林砚", "沈灯", "旧识", "信任", "同查灯会案", "第 1 章",
        ])
        self.assertIn("林砚", res["body"])
        # 新增一行
        res = core.update_table_row("测试之书", "01-人物状态卡.md", "人物关系", None, [
            "林砚", "周掌柜", "雇佣", "戒备", "互相试探", "第 2 章",
        ])
        rows = [t for t in core.parse_markdown_tables(res["body"]) if t["heading"] == "人物关系"][0]["rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "周掌柜")
        # 伏笔表空表也能直接新增
        res = core.update_table_row("测试之书", "02-伏笔与时间线.md", "伏笔账本", None, [
            "F01", "谁放的信", "第 1 章", "第 3 章", "待回收", "",
        ])
        fores = core.parse_foreshadows(res["text"])
        self.assertEqual(fores[0]["id"], "F01")

    def test_update_table_row_rejects_unknown_table_or_row(self):
        with self.assertRaises(core.NotFound):
            core.update_table_row("测试之书", "00-总纲与世界观.md", "不存在的表", 0, ["a"])
        with self.assertRaises(core.NotFound):
            core.update_table_row("测试之书", "00-总纲与世界观.md", "关键地点", 99, ["a"])

    def test_archive_overview_exposes_row_text_and_anchor(self):
        core.update_table_row("测试之书", "01-人物状态卡.md", "人物关系", 0, [
            "林砚", "沈灯", "旧识", "信任", "同查灯会案", "第 1 章",
        ])
        data = core.archive_overview("测试之书")
        src = next(s for s in data["sources"] if s["path"] == "01-人物状态卡.md")
        table = next(t for t in src["tables"] if t["heading"] == "人物关系")
        row_text = table["row_texts"][0]
        anchor = table["row_anchors"][0]
        self.assertIn("林砚", row_text)
        raw = core.read_doc("测试之书", "01-人物状态卡.md")["text"]
        _, body = core.strip_frontmatter(raw)
        self.assertEqual(body[anchor["start"]:anchor["end"]], row_text)

    def test_table_row_rewrite_pack_and_apply(self):
        core.update_table_row("测试之书", "01-人物状态卡.md", "人物关系", 0, [
            "林砚", "沈灯", "旧识", "信任", "同查灯会案", "第 1 章",
        ])
        data = core.archive_overview("测试之书")
        src = next(s for s in data["sources"] if s["path"] == "01-人物状态卡.md")
        table = next(t for t in src["tables"] if t["heading"] == "人物关系")
        row_text = table["row_texts"][0]
        anchor = table["row_anchors"][0]
        pack = core.build_writing_pack(
            "测试之书", "rewrite", "01-人物状态卡.md",
            extra="关系更新为决裂", selection=row_text, action="row",
        )
        self.assertIn("选中的表格行", pack["pack"])
        self.assertIn("只输出一行 Markdown 表格行", pack["pack"])
        self.assertIn("关系更新为决裂", pack["pack"])
        out = "```markdown\n| 林砚 | 沈灯 | 旧识 | 决裂 | 灯会案后分道 | 第 9 章 |\n```"
        res = core.apply_generation(
            "测试之书", "rewrite", "01-人物状态卡.md", out, target=row_text, anchor=anchor,
        )
        rows = [t for t in core.parse_markdown_tables(res["body"]) if t["heading"] == "人物关系"][0]["rows"]
        self.assertEqual(rows[0][3], "决裂")
        self.assertEqual(rows[0][5], "第 9 章")
        self.assertNotIn("```", res["text"])
        with self.assertRaises(core.UserError):
            core.apply_generation(
                "测试之书", "rewrite", "01-人物状态卡.md", "| 只有 | 两列 |",
                target=rows[0] and row_text, anchor=anchor,
            )


class ConsistencyTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch = core.create_chapter("测试之书", "雾起西市")
        raw = self.ch["prefix"] + self.ch["heading"] + "\n\n正文内容，雾起西市，暮鼓响过三声，雾从坊墙根慢慢涨上来。\n"
        core.write_doc("测试之书", self.ch["path"], raw, base_version=self.ch["version"])

    def test_foreshadow_window_with_volume_number_is_not_overdue(self):
        core.update_table_row("测试之书", "02-伏笔与时间线.md", "伏笔账本", None, [
            "F09", "卷号不算章号", "第 1 卷", "第 1 卷中段（段灼追索时揭出）", "待回收", "",
        ])
        core.complete_chapter("测试之书", self.ch["path"])
        kinds = {i["kind"] for i in core.consistency_report("测试之书")["issues"]}
        self.assertNotIn("foreshadow_overdue", kinds)

    def test_report_reports_overdue_foreshadow_and_missing_summary(self):
        core.update_table_row("测试之书", "02-伏笔与时间线.md", "伏笔账本", None, [
            "F01", "谁放的信", "第 1 章", "第 1 章", "待回收", "",
        ])
        core.complete_chapter("测试之书", self.ch["path"])
        report = core.consistency_report("测试之书")
        kinds = {i["kind"] for i in report["issues"]}
        self.assertIn("foreshadow_overdue", kinds)
        self.assertIn("summary_missing", kinds)
        self.assertIn("characters_stale", kinds)
        self.assertGreaterEqual(report["count"], 2)
        core.apply_generation("测试之书", "summary", self.ch["path"], "核心事件：雾起。")
        kinds2 = {i["kind"] for i in core.consistency_report("测试之书")["issues"]}
        self.assertNotIn("summary_missing", kinds2)

    def test_clean_book_reports_ok(self):
        report = core.consistency_report("测试之书")
        self.assertEqual(report["issues"][0]["kind"], "ok")
        self.assertEqual(report["count"], 0)


class PlanningTests(CoreTestBase):
    def setUp(self):
        super().setUp()
        self.make_book()
        self.ch1 = core.create_chapter("测试之书", "雾起西市")
        raw = self.ch1["prefix"] + self.ch1["heading"] + "\n\n第一卷正文：雾从坊墙根慢慢涨上来。\n"
        core.write_doc("测试之书", self.ch1["path"], raw, base_version=self.ch1["version"])

    def test_volume_pack_and_apply(self):
        pack = core.build_writing_pack("测试之书", "volume")
        self.assertIn("卷纲", pack["pack"])
        self.assertIn("第 1 卷", pack["pack"])
        self.assertIn("## 3. 大纲模式", pack["pack"])
        res = core.apply_generation("测试之书", "volume", None, "本卷目标：查清灯会案。")
        self.assertEqual(res["path"], "07-卷章规划.md")
        self.assertIn("## 第 1 卷 卷纲", res["body"])
        res2 = core.apply_generation("测试之书", "volume", None, "第二卷目标：入京。")
        self.assertIn("第 1 卷 卷纲", res2["body"])
        self.assertIn("第 2 卷 卷纲", res2["body"])

    def test_planning_overview_maps_chapters_and_beats(self):
        core.update_table_row("测试之书", "07-卷章规划.md", "分卷规划", 0, [
            "第 1 卷", "灯会案", "查清灯会案", "第 1 章 ~ 第 3 章", "主角被卷入", "进行中",
        ])
        core.update_table_row("测试之书", "07-卷章规划.md", "章节节拍", None, [
            "第 1 章", "雾起西市", "1. 雾起；2. 遇人；3. 灯灭", "1500", "灯芯将灭", "草稿",
        ])
        data = core.planning_overview("测试之书")
        self.assertEqual(len(data["volumes"]), 1)
        self.assertEqual(data["volumes"][0]["title"], "灯会案")
        self.assertEqual(len(data["volumes"][0]["chapters"]), 1)
        ch = data["chapters"][0]
        self.assertEqual(ch["volume"], "第 1 卷")
        self.assertIn("灯芯将灭", ch["hook"])
        self.assertIn("stats", data)

    def test_writing_stats_counts_today(self):
        core.write_doc("测试之书", self.ch1["path"], self.ch1["prefix"] + self.ch1["heading"] + "\n\n" + "今天新写的正文。" * 5 + "\n", base_version=None)
        stats = core.writing_stats("测试之书")
        self.assertEqual(stats["chapter_count"], 1)
        self.assertGreater(stats["today_words"], 0)
        self.assertEqual(stats["streak_days"], 1)
        self.assertTrue(stats["daily"])

    def test_join_continuation_removes_overlap(self):
        a = "第一段废话。\n\n窗口外传来三声更鼓。"
        b = "窗口外传来三声更鼓。\n\n紧接着灯灭了。"
        joined = core.join_continuation(a, b)
        self.assertEqual(joined.count("窗口外传来三声更鼓。"), 1)
        self.assertIn("紧接着灯灭了。", joined)

    def test_candidates_crud(self):
        item = core.save_candidate("测试之书", self.ch1["path"], "候选一", kind="polish")
        self.assertEqual(item["kind"], "polish")
        lst = core.list_candidates("测试之书", self.ch1["path"])
        self.assertEqual(len(lst), 1)
        self.assertNotIn("text", lst[0])
        got = core.read_candidate("测试之书", self.ch1["path"], item["id"])
        self.assertEqual(got["text"], "候选一")
        core.delete_candidate("测试之书", self.ch1["path"], item["id"])
        self.assertEqual(core.list_candidates("测试之书", self.ch1["path"]), [])


class ChapterTitleTests(CoreTestBase):
    def test_create_chapter_requires_title(self):
        self.make_book()
        for bad in ("", "   "):
            with self.assertRaises(core.UserError):
                core.create_chapter("测试之书", bad)

    def test_rename_chapter_syncs_summary_progress_and_beat_table(self):
        self.make_book()
        ch = core.create_chapter("测试之书", "未命名旧题")
        raw = ch["prefix"] + ch["heading"] + "\n\n" + "正文内容，雾起西市，暮鼓响过三声，雾从坊墙根慢慢涨上来。" * 2 + "\n"
        core.write_doc("测试之书", ch["path"], raw, base_version=ch["version"])
        core.complete_chapter("测试之书", ch["path"])
        core.apply_generation("测试之书", "summary", ch["path"], "核心事件：雾起。")
        # 在卷章规划节拍表里放一行这一章
        core.write_doc("测试之书", "07-卷章规划.md",
                       "---\ntype: novel-plan\n---\n\n# 卷章规划\n\n## 章节节拍\n\n"
                       "| 章 | 标题 | 场景节拍 | 目标字数 | 章末钩子 | 状态 |\n"
                       "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
                       "| 第 1 章 | 未命名旧题 | 开场 | 3000 | 钩子 | 草稿 |\n")
        self.assertIn("## 第 1 章 未命名旧题", core.read_doc("测试之书", "06-章节摘要.md")["text"])
        self.assertIn("第 1 章 未命名旧题", core.read_doc("测试之书", "03-当前进度.md")["text"])
        res = core.rename_chapter("测试之书", ch["path"], "雾起西市")
        self.assertIn("06-章节摘要.md", res["synced"])
        self.assertIn("03-当前进度.md", res["synced"])
        self.assertIn("07-卷章规划.md", res["synced"])
        summary = core.read_doc("测试之书", "06-章节摘要.md")["text"]
        self.assertIn("## 第 1 章 雾起西市", summary)
        self.assertNotIn("未命名旧题", summary)
        progress = core.read_doc("测试之书", "03-当前进度.md")["text"]
        self.assertNotIn("未命名旧题", progress)
        self.assertIn("第 1 章 雾起西市", progress)
        plan = core.read_doc("测试之书", "07-卷章规划.md")["text"]
        self.assertIn("| 第 1 章 | 雾起西市 |", plan)
        self.assertNotIn("未命名旧题", plan)


if __name__ == "__main__":
    unittest.main()
