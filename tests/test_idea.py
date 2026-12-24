# -*- coding: utf-8 -*-
"""M6 灵感模式 / 策划模式测试：无书写作包、流式接口、策划案写入新书模板。"""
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


class IdeaCoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._orig = (core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR)
        core.LIB_DIR = self.base / "我的书架"
        core.TRASH_DIR = self.base / "回收站"
        core.BACKUP_DIR = self.base / ".历史备份"
        core.ensure_dirs()
        core.create_book(title="已有之书", genre="悬疑", idea="已有书的灵感", target_words=2000)

    def tearDown(self):
        core.LIB_DIR, core.TRASH_DIR, core.BACKUP_DIR = self._orig
        self._tmp.cleanup()

    def test_idea_pack_for_inspiration_and_planning(self):
        ins = core.build_idea_pack("inspiration", idea="一个能听见旧信声音的邮差", genre="悬疑", title="旧信")
        self.assertIn("灵感模式", ins["pack"])
        self.assertIn("创作总控·全局规则", [s["label"] for s in ins["sources"]])
        self.assertIn("一个能听见旧信声音的邮差", ins["pack"])
        self.assertIn("旧信", ins["pack"])
        plan = core.build_idea_pack("planning", idea="雾港旧邮差收到十年后的信", genre="悬疑")
        self.assertIn("策划模式", plan["pack"])
        self.assertIn("题材适配", "".join(s["label"] for s in plan["sources"]))
        with self.assertRaises(core.UserError):
            core.build_idea_pack("inspiration", idea="  ")
        with self.assertRaises(core.UserError):
            core.build_idea_pack("outline", idea="x")

    def test_book_scoped_inspiration_and_planning_pack(self):
        pack = core.build_writing_pack("已有之书", "inspiration", None, "想加一个对手")
        self.assertIn("本次任务：生成灵感方向", pack["pack"])
        self.assertIn("想加一个对手", pack["pack"])
        pack2 = core.build_writing_pack("已有之书", "planning", None, "确认方向写策划案")
        self.assertIn("本次任务：生成策划案", pack2["pack"])

    def test_create_book_from_plan_fills_templates(self):
        book = core.create_book_from_plan("策划成书", "## 世界观\n\n雾港常年多雾。\n\n## 主角\n\n林晚。", genre="悬疑", idea="旧信")
        self.assertEqual(book["title"], "策划成书")
        self.assertEqual(book["chapter_count"], 0)
        bible = core.read_doc("策划成书", "00-总纲与世界观.md")["text"]
        self.assertIn("## AI 策划案", bible)
        self.assertIn("基本信息", bible)          # 保留 00 的模板结构
        self.assertIn("旧信", bible)
        self.assertIn("雾港常年多雾", bible)
        self.assertNotIn("策划案（AI 生成，待确认）", bible)
        progress = core.read_doc("策划成书", "03-当前进度.md")["text"]
        self.assertIn("起步备忘", progress)
        # 其余模板文件仍在
        for fname in ("01-人物状态卡.md", "02-伏笔与时间线.md", "05-写作规则.md", "06-章节摘要.md", "07-卷章规划.md"):
            self.assertTrue((core.LIB_DIR / "策划成书" / fname).is_file(), fname)
        with self.assertRaises(core.UserError):
            core.create_book_from_plan("策划成书", "重复书名")
        with self.assertRaises(core.UserError):
            core.create_book_from_plan("空策划", "   ")
        with self.assertRaises(core.UserError):
            core.create_book_from_plan("", "没有书名")

    def test_planning_prompt_requests_archive_tables(self):
        pack = core.build_idea_pack("planning", idea="无限流想法")
        for word in ("## 人物档案", "## 人物关系", "## 伏笔账本", "## 故事时间线", "## 分卷规划", "F01"):
            self.assertIn(word, pack["pack"])
        book_pack = core.build_writing_pack("已有之书", "planning", None, "补充")
        self.assertIn("## 人物档案", book_pack["pack"])

    def test_create_book_from_plan_fills_tables_when_present(self):
        plan = (
            "## 世界观\n\n无限流。\n\n"
            "## 人物关系\n\n| 人物 A | 人物 B | 关系类型 | 信任 / 利益 | 当前状态 | 最近变化章节 |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- |\n| 甲 | 乙 | 搭档 | 信任 | 同行 | 第 1 章 |\n\n"
            "## 分卷规划\n\n| 卷 | 卷名 | 核心目标 | 章节范围 | 阶段冲突 | 状态 |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- |\n| 第 1 卷 | 入局 | 活下来 | 第 1 章 ~ 第 10 章 | 规则不明 | 规划中 |\n"
        )
        book = core.create_book_from_plan("带表策划书", plan, genre="无限流", idea="想法")
        data = core.story_map(book["name"])
        self.assertEqual(data["counts"]["relations"], 1)
        self.assertIn("入局", core.read_doc(book["name"], "07-卷章规划.md")["text"])
        # 已拆出去落库的表格不再重复留在总纲里
        bible = core.read_doc(book["name"], "00-总纲与世界观.md")["text"]
        self.assertNotIn("## 人物关系", bible)
        self.assertNotIn("## 分卷规划", bible)

    def test_planning_apply_replaces_legacy_plan_section(self):
        core.create_book(title="旧策划书", genre="无限流", idea="想法", target_words=3000)
        legacy = ("# 总纲与世界观\n\n## 一句话故事\n\n想法\n\n"
                  "## 策划案（AI 生成，待确认）\n\n## 世界观\n\n老策划案内容\n\n## 一、小节\n\n老内容\n")
        core.write_doc("旧策划书", "00-总纲与世界观.md", legacy)
        res = core.apply_generation("旧策划书", "planning", None, "## 新策划\n\n新策划案内容")
        self.assertEqual(res["applied"], "planning")
        bible = core.read_doc("旧策划书", "00-总纲与世界观.md")["text"]
        self.assertIn("## AI 策划案", bible)
        self.assertIn("新策划案内容", bible)
        self.assertNotIn("老策划案内容", bible)
        self.assertNotIn("策划案（AI 生成，待确认）", bible)
        self.assertIn("## 一句话故事", bible)

    def test_planning_apply_fills_character_card_and_normalizes_tables(self):
        core.create_book(title="人物档案书", genre="无限流", idea="想法", target_words=3000)
        plan = """# 《人物档案书》策划案

## 世界观

两个嵌套的世界。

## 人物档案

| 姓名 | 定位 | 身份 | 欲望 / 目标 | 性格底色 | 致命弱点 | OOC 红线 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 乔渡 | 主角 | 财产险核赔员 | 算清自己的账 | 谨慎、嘴硬 | 不肯求人 | 不会替人白签字 |
| 段灼 | 重要角色 | 跨副本追债人 | 替搭档讨回一条命 | 冷硬、守诺 | 太护短 | 不伤无辜 |

## 人物关系

| 人物 A | 人物 B | 关系类型 | 信任 / 利益 | 当前状态 | 最近变化章节 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 乔渡 | 段灼 | 负债人与债主 | 互相提防 | 追索中 | 第 1 章 |

## 伏笔账本

| 编号 | 伏笔内容 | 埋设章节 | 计划回收窗口 | 状态 | 关联 / 回收说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| F-01 | 借入凭证的来源是另一名玩家 | 第 1 章 | 第 5 章 | 待回收 | 指向账源 |
| F_02 | 裂纹多一道 | 第 1 章 | 第 3 章 | 待回收 | 留痕 |

## 故事时间线

| 故事时间 | 对应章节 | 地点 | 关键事件 | 影响的人物 |
| :--- | :--- | :--- | :--- | :--- |
| 第一天 夜 | 第 1 章 | 电梯副本 | 第一次动用额度 | 乔渡 |

## 分卷规划

| 卷 | 卷名 | 核心目标 | 章节范围 | 阶段冲突 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 第 1 卷 | 新手好运包 | 建立规则认知 | 第 1 章 ~ 第 20 章 | 追索与立约 | 规划中 |
| 第 2 卷 | （建议/待确认） | （建议/待确认） | （建议/待确认） | （建议/待确认） | 规划中 |
"""
        res = core.apply_generation("人物档案书", "planning", None, plan)
        self.assertEqual(res["applied"], "planning")
        chars = core.read_doc("人物档案书", "01-人物状态卡.md")["text"]
        self.assertIn("**姓名与身份**：乔渡，财产险核保员", chars.replace("核赔", "核保"))
        self.assertIn("段灼", chars)
        self.assertIn("- **OOC 红线**：不伤无辜", chars)
        self.assertNotIn("- **姓名与身份**：\n", chars)
        data = core.story_map("人物档案书")
        self.assertGreaterEqual(data["counts"]["characters"], 2)
        self.assertEqual(data["counts"]["relations"], 1)
        # 伏笔 F-01 / F_02 可被解析并归一化为 F01 / F02
        ledger = core.read_doc("人物档案书", "02-伏笔与时间线.md")["text"]
        rows = core.parse_foreshadows(ledger)
        self.assertEqual([r["id"] for r in rows], ["F01", "F02"])
        # 占位卷被过滤
        plan_doc = core.read_doc("人物档案书", "07-卷章规划.md")["text"]
        self.assertIn("新手好运包", plan_doc)
        self.assertNotIn("（建议/待确认）", plan_doc)
        # 00 里策划案去掉了自带一级标题，也不重复带表
        bible = core.read_doc("人物档案书", "00-总纲与世界观.md")["text"]
        self.assertIn("## AI 策划案", bible)
        self.assertNotIn("# 《人物档案书》策划案", bible)
        self.assertNotIn("## 伏笔账本", bible)
        self.assertIn("两个嵌套的世界", bible)

    def test_archive_prompt_is_concise(self):
        core.create_book(title="档案提示词书", genre="无限流", idea="想法", target_words=3000)
        doc = core.create_chapter("档案提示词书", "第一章")
        pack = core.build_writing_pack("档案提示词书", "archive", doc["path"])
        self.assertIn("最多 12 条", pack["pack"])

    def test_planning_apply_fills_archive_tables(self):
        core.create_book(title="档案之书", genre="无限流", idea="一个想法", target_words=3000)
        # 模拟旧版模板：01 里没有人物关系表
        raw01 = core.read_doc("档案之书", "01-人物状态卡.md")["text"]
        core.write_doc("档案之书", "01-人物状态卡.md", raw01.split("## 人物关系")[0].rstrip() + "\n")
        plan = """## 世界观

无限流副本，规则不明。

## 人物关系

| 人物 A | 人物 B | 关系类型 | 信任 / 利益 | 当前状态 | 最近变化章节 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 陈默 | 林夏 | 搭档 | 信任 | 一起闯关 | 第 1 章 |

## 伏笔账本

| 编号 | 伏笔内容 | 埋设章节 | 计划回收窗口 | 状态 | 关联 / 回收说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| F01 | 门牌号会变 | 第 1 章 | 第 5 章 | 待回收 | 与主线有关 |

## 故事时间线

| 故事时间 | 对应章节 | 地点 | 关键事件 | 影响的人物 |
| :--- | :--- | :--- | :--- | :--- |
| 第一夜 | 第 1 章 | 地铁站 | 第一次进入副本 | 陈默、林夏 |

## 分卷规划

| 卷 | 卷名 | 核心目标 | 章节范围 | 阶段冲突 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 第 1 卷 | 入局 | 活下来 | 第 1 章 ~ 第 10 章 | 规则不明 | 规划中 |
"""
        res = core.apply_generation("档案之书", "planning", None, plan)
        self.assertEqual(res["applied"], "planning")
        filled_paths = [f["path"] for f in res["filled"]]
        self.assertEqual(filled_paths, ["01-人物状态卡.md", "02-伏笔与时间线.md", "02-伏笔与时间线.md", "07-卷章规划.md"])
        chars = core.read_doc("档案之书", "01-人物状态卡.md")["text"]
        self.assertIn("## 人物关系", chars)
        self.assertIn("| 陈默 | 林夏 | 搭档 |", chars)
        ledger = core.read_doc("档案之书", "02-伏笔与时间线.md")["text"]
        self.assertIn("F01", ledger)
        self.assertIn("第一次进入副本", ledger)
        plan_doc = core.read_doc("档案之书", "07-卷章规划.md")["text"]
        self.assertIn("入局", plan_doc)
        bible = core.read_doc("档案之书", "00-总纲与世界观.md")["text"]
        self.assertIn("## AI 策划案", bible)
        story = core.story_map("档案之书")
        self.assertEqual(story["counts"]["relations"], 1)
        self.assertEqual(story["counts"]["timeline"], 1)
        # 已落库的表格不会重复留在《总纲》里
        self.assertNotIn("## 伏笔账本", bible)
        self.assertNotIn("## 分卷规划", bible)
        # 全部写表前都留了历史快照，可回退
        for rel in ("01-人物状态卡.md", "02-伏笔与时间线.md", "07-卷章规划.md"):
            self.assertTrue(core.list_history("档案之书", rel), rel)

    def test_apply_generation_for_inspiration_and_planning(self):
        res = core.apply_generation("已有之书", "inspiration", None, "## 方向\n\n一个邮差的故事。")
        self.assertEqual(res["applied"], "inspiration")
        progress = core.read_doc("已有之书", "03-当前进度.md")["text"]
        self.assertIn("## AI 灵感方向", progress)
        self.assertIn("一个邮差的故事", progress)
        # 再次生成只替换同类段落
        core.apply_generation("已有之书", "inspiration", None, "## 方向\n\n第二个方向。")
        progress = core.read_doc("已有之书", "03-当前进度.md")["text"]
        self.assertNotIn("一个邮差的故事", progress)
        self.assertIn("第二个方向", progress)
        res2 = core.apply_generation("已有之书", "planning", None, "## 策划案正文\n\n世界设定。")
        self.assertEqual(res2["applied"], "planning")
        bible = core.read_doc("已有之书", "00-总纲与世界观.md")["text"]
        self.assertIn("## AI 策划案", bible)
        self.assertIn("世界设定", bible)
        # 带 target 时写入新书
        res3 = core.apply_generation("已有之书", "planning", None, "## 新书策划\n\n完整设定。", target="新策划书")
        self.assertEqual(res3["applied"], "planning")
        self.assertEqual(res3["created"]["title"], "新策划书")
        self.assertIn("完整设定", core.read_doc("新策划书", "00-总纲与世界观.md")["text"])


class IdeaApiTests(unittest.TestCase):
    AI_FAKE = {"engines": [{"id": "codex", "label": "Codex", "available": True, "path": "/x/codex"}], "default": "codex"}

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

    def post(self, path, body):
        req = urllib.request.Request(
            self.url(path), data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_idea_pack_api(self):
        code, data = self.post("/api/idea/pack", {"kind": "inspiration", "idea": "会说话的猫侦探", "genre": "轻悬疑"})
        self.assertEqual(code, 200)
        self.assertIn("会说话的猫侦探", data["pack"])
        self.assertTrue(data["sources"])

    def test_idea_stream_and_from_plan_api(self):
        calls = []

        def fake_stream(engine, prompt, cwd, on_event, timeout=600, cancel=None):
            calls.append(prompt)
            return {"text": "## 策划案\n\n- 世界观：雾港\n- 主角：林晚", "thinking": "", "usage": {"total_tokens": 9}}

        with patch.object(appmod.engines, "status", return_value=self.AI_FAKE), \
             patch.object(appmod.engines, "stream_engine", side_effect=fake_stream):
            req = urllib.request.Request(
                self.url("/api/idea/stream"), method="POST",
                data=json.dumps({"kind": "planning", "idea": "雾港旧邮差", "title": "雾港来信", "genre": "悬疑"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                events = [json.loads(line) for line in resp.read().decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(events[0]["type"], "start")
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(events[-1]["kind"], "planning")
        self.assertIn("雾港旧邮差", calls[0])
        self.assertIn("策划模式", calls[0])
        code, created = self.post("/api/books/from-plan", {
            "title": "雾港来信", "genre": "悬疑", "idea": "雾港旧邮差",
            "plan": events[-1]["text"],
        })
        self.assertEqual(code, 200)
        self.assertEqual(created["book"]["title"], "雾港来信")
        self.assertIn("世界观：雾港", core.read_doc("雾港来信", "00-总纲与世界观.md")["text"])
        self.assertEqual([b["name"] for b in created["books"]], ["雾港来信"])


if __name__ == "__main__":
    unittest.main()
