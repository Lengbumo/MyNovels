# 选区浮条与提灯浮层实施计划

> **For agentic workers:** 按任务逐项执行，每步完成后勾选。验证命令：`python3 -m unittest discover -s tests`、`node --check static/app.js`。

**Goal:** 选区后就地出浮条（朱批小笺）发起改写/去 AI 腔/发到助手；右栏两个文本域点击后在屏幕中间展开提灯浮层，点外收回。

**Architecture:** 前端新增 `#selSlip` 浮条与 `<dialog id="lift">` 浮层，复用同一个 textarea 节点；后端 `apply_generation` 增加 anchor 校验、`build_writing_pack` 放开非章节 rewrite。

**Tech Stack:** 原生 JS/CSS/HTML；Python 标准库。

## Global Constraints

- 仅改动 `static/index.html`、`static/styles.css`、`static/app.js`、`core.py`、`app.py`、`tests/test_core.py`。
- 不改书稿 Markdown 结构，无迁移。
- 新动效只用 `--ease`（现有）与新增 `--ease-enter: cubic-bezier(.16,1,.3,1)`；尊重 `prefers-reduced-motion`。
- 中文文案与注释。

## Task 1 后端：anchor 定位与档案文档 rewrite

- [x] `core.py`：`REWRITE_ACTIONS` 加 `custom`；`build_writing_pack` rewrite 支持非章节文档与 `custom` 提示。
- [x] `core.py`：`apply_generation(..., anchor=None)`，rewrite 按 anchor 校验替换，重复出现且无 anchor 时报错。
- [x] `app.py`：`/apply` 透传 `anchor`。
- [x] `tests/test_core.py`：新增 4 个用例（anchor 命中重复段、无 anchor 重复段拒绝、档案文档 rewrite 包、custom 动作）。
- [x] 跑 `python3 -m unittest discover -s tests`。

## Task 2 前端：朱批小笺选区浮条

- [x] `index.html`：新增 `#i-more` 图标与 `#selSlip` 骨架；移除旧 `#selectionBar`。
- [x] `styles.css`：`.sel-slip` 与子元素、`--ease-enter`、`prefers-reduced-motion`。
- [x] `app.js`：`readSelectionSnapshot()`、`selectionRectInTextarea()`（mirror div）、`selectionRectInRich()`、`showSelectionSlip()/hideSelectionSlip()`、`queueSlipUpdate()`。
- [x] `app.js`：动作处理（改写展开输入、去 AI 腔、扩写/压缩、发到助手），`startSlipRewrite()` 存 `state.rewrite{path,text,action,kind,anchor,range}`。
- [x] `app.js`：`onCopyPack` / `onRunLocalAI` / `updateAssistantState` 识别待改写上下文。
- [x] `app.js`：`onApplyReply` 确认弹窗传 anchor；`performApply` 传 anchor；档案改写走 `applyRichRewrite()`。

## Task 3 前端：提灯浮层

- [x] `index.html`：`<dialog id="lift">` 结构（scrim / card / head / body / foot）。
- [x] `styles.css`：`.lift`、`.lift-card`、`.lift-scrim`、`.lift-ghost`、`.lift-textarea`、`.is-returned`。
- [x] `app.js`：`openLift(id)` / `closeLift()` / ghost 形变 / 键盘 ⌘↵ 与 Esc / 遮罩点击。
- [x] `app.js`：绑定 `#extraNote`、`#aiReply` 点击（有选区时不触发）；AI 手记「收下并回到书桌」改为打开提灯。
- [x] 文本域 placeholder/title 改为可读的“点击放大”提示。

## Task 4 应用后定位与回归

- [x] `app.js`：`performApply` 成功后 `revealAfterApply()`（章节定位选区、续写滚末尾）。
- [x] `node --check static/app.js`；`python3 -m unittest discover -s tests`。
- [x] `CHANGELOG.md` 记一条 v1.0 开发中。
