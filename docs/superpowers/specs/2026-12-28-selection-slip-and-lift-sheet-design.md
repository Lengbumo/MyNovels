# 选区浮条（朱批小笺）与放大浮层（提灯）设计

- 日期：2026-12-28
- 状态：已确认（用户口头批准「开始」）

## 1. 背景

用户反馈两件事：

1. 选中正文/档案里的文字后，希望能就地出现「改写」「去 AI 腔」「发到助手」这类操作，而不是去右栏顶部找按钮。
2. 右栏的输入框（`#extraNote`）与粘贴框（`#aiReply`）太小，希望点击后在屏幕中间展开一个大浮层编辑/查看，点外面又收回到右栏。

## 2. 方案

### 2.1 朱批小笺（选区浮条 `#selSlip`）

- 触发：在章节 `#editor`（textarea）或档案 `#richEditor`（contenteditable）里选中文字后，选区上方 12px 浮出；上方空间不够翻到下方，横向夹在视口内 12px。
- 结构：朱砂「批」印章 + 别名操作：`改写`（主操作，墨绿）｜`去 AI 腔`｜`发到助手 →`｜`⋯`（展开：扩写 / 压缩）；点「改写」原地展开第二行输入框「想让这段怎么改？」。
- 「发到助手」：把选区登记为待改写上下文（`state.rewrite`），打开右栏并聚焦交代框；此后「复制写作包 / 让 AI 直接写」都按 rewrite 任务打包。
- 改写结果的写回：
  - 章节：提交字符偏移 `anchor{start,end}`，后端校验 `body[start:end]` 与选区文本一致才替换；不一致则要求重选，不再按“全文第一次出现”替换。
  - 档案（richEditor）：由前端按保存的 Range 在 contenteditable 内就地替换（复用 `insertRichText`），`richInput()` 触发保存；撤销复用 `undoLastApply`。
- 动效：入场 `opacity 0→1 + translateY(6px)→0 + scale(.96)→1`，`cubic-bezier(.16,1,.3,1)` 180ms；收起 120ms；`prefers-reduced-motion` 直接落终态。
- 细节：点击浮条按钮 `mousedown preventDefault` 保住选区；在输入框中操作时不重新计算选区；滚动/窗口缩放/选区塌陷时收起。

### 2.2 提灯（放大浮层 `#lift`）

- 触发：单击 `#extraNote` / `#aiReply` 文本域（若当时存在非折叠选区，视为拖选文字，不打开）。
- 形态：`<dialog id="lift">`，自带顶层；`html.lift-open` 锁滚动。
  - 遮罩：`rgba(20,15,8,.38)` + `backdrop-filter: blur(6px)`。
  - 卡片：`min(880px, 100vw-96px) × min(72vh, 720px)`、圆角 18px、`color-mix(in srgb, var(--paper) 88%, transparent)` + `blur(22px)`、左侧 1px 朱砂装订线。
  - 头部：小标「写作交代 / AI 回复」+ 字数 + 「收起」；底部：`Esc 收起 · ⌘↵ 主操作` 与主按钮（交代：复制写作包/让 AI 直接写；回复：用上）。
- 动效（手动 FLIP，两平台一致；WKWebView 不支持 View Transitions）：
  - 开：量原框矩形 `r0` 与卡片最终矩形 `r1`，在 dialog 内放一张 `.lift-ghost` 纸片，从 `r0` 以 `transform: translate+scaleX/Y` 长到 `r1`（400ms，`cubic-bezier(.16,1,.3,1)`），末段淡出；卡片内容 200ms 后淡入 220ms；遮罩 220ms 淡入。
  - 关：先把 textarea 还回右侧原父节点（量回收点 `r0'`），内容 130ms 淡出；ghost 从卡片矩形缩回 `r0'`（280ms，`cubic-bezier(.2,0,0,1)`）；关 dialog；textarea 聚焦并在末位落光标，闪一圈 `accent-soft` 环 1.2s。
  - `prefers-reduced-motion`：不做 ghost 形变，仅 140ms opacity。
- 行为：移动的是同一个 textarea 节点，光标、选区、输入法状态天然保留；确认写入 / 拿候选 / AI 完成后「收下并回到书桌」都改为打开提灯。

### 2.3 应用后定位

- 章节：`performApply` 成功后按回复文本在 textarea 里定位并 `setSelectionRange`、滚动到视口 35% 处，1.6s 后收起选区。
- 续写：定位到追加段；找不到则滚到底。
- 档案：richEditor 就地替换后滚到当前光标处。

## 3. 后端改动

- `REWRITE_ACTIONS` 增加 `custom: 按要求修改`。
- `build_writing_pack(kind="rewrite")` 放开到任意文档：章节取正文，档案取文档 body；提示语区分 `custom`（按作者补充要求改）。
- `apply_generation(..., anchor=None)`：rewrite 分支优先按 anchor 校验替换；无 anchor 时若同一段出现多次则报错要求多选几句。
- `app.py /apply` 透传 `anchor`。

## 4. 不做 / 边界

- 不改书稿 Markdown 格式，无迁移，直接替换。
- 不改现有三大主题 token（仅新增 `--ease-enter`）。
- 本轮不做“复制写作包后自动聚焦回复框 / 任务类型联动 / 上一章下一章”等其它动线项。

## 5. 验收

- 章节与档案里选中文字都出现浮条；三个动作都通；改写在原文重复时也能改对地方；档案改写后能保存、能撤销。
- 单击右栏两个文本域都能展开提灯；点遮罩/Esc/收起都收回原处并聚焦；⌘↵ 可完成主操作；`prefers-reduced-motion` 下无位移动画。
- 现有 161 个 Python 用例全过；`node --check static/app.js` 通过；新增 anchor / 非章节 rewrite 用例通过。

## 6. 追加（2026-12-28）：定点改一节并入既有「交代」输入框

- 初版在助手面板最上方另加了「一句话改一节」输入框 —— 与既有的「这次想特别交代的（可不填）」`#extraNote` 重复，也破坏了面板层级，已移除。
- 改为复用 `#extraNote`：其中一句话如果命中了某份书稿档案的小节标题（如「世界观与底层规则」），框下方只多出一行可隐藏的提示「将改：《总纲与世界观》› 世界观与底层规则（N 字）· 换一节…」；点「复制写作包 / 让 AI 直接写」时按定点改写处理（只把这一节交给 AI、只按锚点写回这一节）。
- 没有命中时行为与原来完全一致。手动挑节的入口放在既有的模板链接行（`常用指令模板… / 我的任务模板… / 改某一节…`），打开「改哪一节？」选择器。
- 原则：不再新增重复的输入框或卡片，新能力挂到已有控件与已有流程上。
