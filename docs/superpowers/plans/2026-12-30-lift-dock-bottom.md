# 提灯浮层改底部「案头条」实施计划

> **For agentic workers:** 按任务逐项执行，每步完成后勾选。验证命令：`node --check static/app.js`、`python3 -m unittest discover -s tests`。

**Goal:** 点右栏交代/回复框后，浮层出现在稿纸列底部并把正文往上顶，不再居中遮住正文。

**Architecture:** 把 `#lift` 从 `<dialog>` 移进 `.desk`（`paper-wrap` 之后、`statusbar` 之前）成为在流元素；`paper-wrap` 是 `flex:1` 自然让位；JS 负责显隐、自动长高、打开时把 scrollTop 往下补 delta 保持底行可见。

**Tech Stack:** 原生 JS/CSS/HTML（无第三方依赖）。

## 约束

- 只改 `static/index.html`、`static/styles.css`、`static/app.js`、`CHANGELOG.md`、`app.py`（版本号）。
- 只用现有设计 token；中文注释；尊重 `prefers-reduced-motion`。
- 无迁移，直接替换。

## Task 1 — HTML 结构

- [x] `index.html`：`#lift` 从页面底部移到 `.desk` 内 `.paper-wrap` 之后；`<dialog>` → `<section hidden>`，去掉 `#liftScrim`。
- [x] 两个 textarea 的 title/placeholder 文案改为「在底部展开」。

## Task 2 — CSS

- [x] 删除 `html.lift-open`、`dialog.lift*`、`.lift-scrim`、`.lift-ghost`。
- [x] 新增 `.lift`（flex:none，左右 22px 内边距）、`.lift-card`、头部/底部紧凑排版、细朱砂线、textarea `min-height:46px; max-height:32vh`。
- [x] 窄屏适配（`@media (max-width: 720px)` 调整内边距）。
- [x] 检查专注模式（`.desk` 980px 居中）下表现。

## Task 3 — JS

- [x] `openLift`：记录 `paperWrap` 高度与 scrollTop → `hidden=false` 占位 → 补 delta 保持底行可见 → 自动长高 → 焦点移到末尾 → 轻滑入动画（reduced-motion 跳过）。
- [x] `closeLift(opts)`：支持 `{immediate:true}`；淡出后还原 textarea 到右栏原位、恢复高度、`is-returned` 轻闪、焦点归位。
- [x] `growLiftTextarea()`：按 `scrollHeight` 在 46px 与 32vh 间自适应；input / resize / 打开时调用。
- [x] 删除 `animateLiftShell` 与 ghost 引用；lift 内 keydown 处理 Esc 与 ⌘↵；document keydown 的 Esc 优先收起浮层（先于退出专注）。
- [x] `renderShelf()` 里若 `liftState` 存在先 `closeLift({immediate:true})`。
- [x] `node --check static/app.js`。

## Task 4 — 验证与收尾

- [x] 本地起服务，浏览器里验证：点交代 → 底部浮层、正文可见、上顶锚定、长高上限、Esc 收起回右栏、点正文不收起、选区浮条可用、专注模式可用、窄窗口可用。
- [x] `python3 -m unittest discover -s tests` 回归。
- [x] 版本 `0.9.4`，`CHANGELOG.md` 顶部新增 `## v0.9.4`；更新 CHANGELOG；提交（不自动 push）。
