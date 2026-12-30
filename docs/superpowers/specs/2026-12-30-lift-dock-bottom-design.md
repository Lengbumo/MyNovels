# 提灯浮层改为稿纸列底部「案头条」设计

## 背景

现在点右栏的「写作交代 / AI 回复」输入框，会弹出一个带毛玻璃遮罩、居中 880×72vh 的大卡片（提灯），正文被整块盖住，用户没法一边看正文一边写交代。
用户要求：右栏输入框仍是入口；点它之后浮层出现在**布局内的底部**（稿纸列底部），把正文往上顶而不是盖住；浮层要紧凑，不要居中大弹窗；正文仍然可读可滚动，可对照着写。

## 开发前对齐的 3 点（用户已认可）

1. 范围：`#extraNote`（写作交代）与 `#aiReply`（AI 回复）两个框统一改。
2. 尺寸：与稿纸列同宽居中；初始约 3 行（含标题行与底部动作行，约 110–130px）；输入变多自动长高，最多约 1/3 屏（约 8 行），再多内部滚动。
3. 关闭：Esc /「收起」/ 动作按钮；**点正文不关闭**（点正文多半是为了选字对照）。

## 行为设计

- 入口不变：点击右栏 `#extraNote` / `#aiReply`（并且没有拖选文字时）展开；textarea 节点被「搬」到底部浮层里，收起后回到右栏原位。
- DOM：`#lift` 从 `<dialog>` + 全屏遮罩改为 `.desk` 内的普通在流元素，位置在 `.paper-wrap` 之后、`.statusbar` 之前；去掉 `#liftScrim`。
- 打开：
  1. 记下 `.paper-wrap` 当前 `clientHeight` 与 `scrollTop`；
  2. 把 textarea 放进 `#liftBody`、设置标题/字数/动作、`hidden=false`；
  3. `.paper-wrap` 是 `flex:1`，浮层占位后它的可视高度变小 → 正文重排并被往上顶；
  4. 算出减少的高度 `delta = 打开前高度 - 打开后高度`，`scrollTop = min(scrollTop + delta, scrollHeight - clientHeight)`，保证原本视口最底部的那一行仍然可见（“把正文内容往上顶”）。
  - 不加遮罩、不模糊、不锁正文滚动，正文照常可滚动、可选字（选区浮条照常出现）。
- 尺寸与排版：
  - 宽度：`.desk` 内左右各 22px 内边距（与稿纸外沿一致），卡片占满剩余宽度。
  - 初始高度约 110–130px：头部一行（「写作交代」小标 + 说明 + 字数 + 关闭按钮）、textarea 最小 46px（约 2 行）、底部动作行。
  - textarea 随输入自动长高（`scrollHeight` 量算），最高 `32vh`，超过后内部滚动；窗口 resize 时重新量算。
  - 保留浮层卡片样式语言：纸色底、顶部细线、圆角、投影；去掉全屏遮罩与居中大卡片；保留一条更细的朱砂红线作为品牌记号。
- 关闭：
  - Esc（焦点在浮层内；或在正文中时也由 document 级 keydown 优先收起浮层，而不是先退出专注模式）；
  - 「收起」按钮 / 关闭按钮 / 动作按钮（先收起再执行原动作：复制写作包、让 AI 直接写、用上）；
  - 点正文/点空白处**不关闭**；
  - 关闭后 textarea 回到右栏原位，恢复原高度，并保留原来的 `is-returned` 轻闪提示；
  - 切回书架（`renderShelf`）时若浮层还开着，立即收起并还原 textarea。
- 动效：打开时卡片从下方 14px 轻滑入并淡入（280ms，`--ease` 同款曲线）；关闭时 140ms 淡出下移后隐藏；`prefers-reduced-motion` 下直接显隐。删除旧的 ghost 形变补间（`animateLiftShell` / `.lift-ghost`）。
- 专注模式：`.desk` 居中 980px 时浮层同样在稿纸列底部。

## 涉及文件

- `static/index.html`：`#lift` 由 `<dialog>` 移到 `.desk` 内（`paper-wrap` 之后、`statusbar` 之前），去掉 `lift-scrim`；两个 textarea 的 title / placeholder 文案从「展开大窗」改为「在底部展开」。
- `static/styles.css`：重写 `.lift*`（`.lift` / `.lift-card` / `.lift-head` / `.lift-body` / `.lift-foot` 等）；删除 `html.lift-open`、`dialog.lift`、`.lift-scrim`、`.lift-ghost` 规则。
- `static/app.js`：`openLift` / `closeLift` 改为显隐 + 自动长高 + 底部锚定滚动；删除 `animateLiftShell`；Esc 处理挪到 lift 内 keydown + document keydown；`renderShelf` 里即时收起。

## 非目标

- 不改右栏输入框常驻样式；提交、任务联动、模板、写作包等逻辑不变。
- 不做常驻底部输入条（只有点右栏输入框才展开）。
- 不改动作集合与文案（复制写作包 / 让 AI 直接写 / 用上 / 收起）。

## 验证

- `node --check static/app.js`
- 本地起服务 + 浏览器（正常 / 专注模式 / 窄窗口）：点交代 → 浮层在底部出现、正文仍可见且被往上顶；输入长高有上限；Esc 收起回右栏；点正文不收起；选区浮条仍可用
- `python3 -m unittest discover -s tests` 回归全绿
