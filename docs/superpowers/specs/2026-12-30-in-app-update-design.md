# 应用内一键更新 + Release 说明取自 CHANGELOG 设计

## 背景

目前「检查更新」只做提示：点「下载新版本」用系统浏览器打开 GitHub Release 页面，用户还要自己找 zip、解压、替换应用。
另外 GitHub Release 的正文由 `gh release create --generate-notes` 自动生成，只有一行
`**Full Changelog**: https://github.com/.../compare/...`，看不到本版本具体改了什么；仓库里写好的
`CHANGELOG.md` 没被用上。

## 目标

1. 打包版（macOS `.app` / Windows onedir）检查到新版本后，可以在应用内点一次完成：
   下载更新包 → 解压校验 → 退出旧进程 → 替换安装文件 → 自动重启新版本；替换失败回滚旧版本并重新打开。
2. 更新弹窗直接展示当前版本的更新条目（来自 Release 正文，正文由 `CHANGELOG.md` 对应版本段落生成）。
3. 源码直跑 / 浏览器模式不能替换自身：保持现状（打开网页下载），并明确说明原因。

## 非目标

- 不做增量更新、断点续传、后台静默更新、灰度发布。
- 不做代码签名 / 公证（沿用现有 D1 决定）。
- 不引入第三方更新框架，仅用 Python 标准库。

## 交互设计

- 打包版 `GET /api/update-check` 返回新增字段 `can_install: true`（不能自动安装时 `false`，并带 `install_reason`）。
- 有新版且 `can_install` 为真时，弹窗主按钮为「立即更新」；次按钮为「复制下载地址」「关闭」。
- 点击「立即更新」：先 `saveNow()` 落盘当前稿件，再 `POST /api/update-install`。
- 弹窗切换为进度视图：一条墨绿色进度条 + 阶段文案（下载中带百分比与 MB 数 → 解压校验 → 即将重启）。
  更新过程中弹窗不可被 Esc / 点遮罩关闭（后台会继续并重启，避免误以为取消）。
- 失败时显示「更新没有完成」弹窗：原因 + 旧版本未被替换 + 「重试」「去网页下载」「关闭」。
- 更新说明渲染：Release 正文里的 `- 条目` 渲染为无序列表，反引号渲染为 `<code>`，其余按段落显示。
- 视觉沿用现有「安静书桌」体系：只用现有 token（`--accent`、`--surface`、`--line`、`--ink-*`、`--font-*`、`--ease`），
  不引入新颜色；进度条尊重 `prefers-reduced-motion`。

## 后端

新增 `self_update.py`（只依赖标准库 + `api_ai.ssl_context()`）：

- `can_install()`：仅 `sys.frozen` 且平台为 macOS / Windows 时为真。
- `install_block_reason()`：未打包、平台不支持、App Translocation 隔离路径、安装目录不可写时给出中文原因。
- `start(info)`：校验（有新版、url 是 zip 资源地址、不在更新中）后启动后台线程，立即返回 `{ok, started}` 或 `{ok:false, reason}`。
- `status()`：返回状态快照 `{state, percent, received, total, message, error, version}`，
  状态机 `idle → downloading → extracting → applying → (进程退出)`，任何一步出错进入 `error`。
- `download_zip(urls, dest, on_progress)`：依次尝试直连与 `url_mirror`，校验 `Content-Length` 与实际字节数，失败清理半成品换下一个地址。
- `prepare_zip(zip_path, staging, kind, expected_version)`：`testzip()` 校验、解压、定位 `墨案.app` / `墨案.exe` 所在目录；
  macOS 校验 `Contents/Info.plist` 的 `CFBundleShortVersionString` 与目标版本一致；Windows 校验可执行文件存在。
- `build_posix_helper(...)`：macOS helper 脚本（`/bin/sh`）：
  等旧 PID 退出（最多 60 秒）→ `mv target target.old` → `mv staged target` → 清理 `old` 与临时目录 → `open target`；
  换包失败则把 `old` 移回 `target` 并重新打开旧版。
- `build_windows_helper(...)` + `windows_encoded_command(...)`：PowerShell 脚本经 UTF-16LE base64 用
  `powershell -NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand` 以 `DETACHED_PROCESS` 启动：
  `Wait-Process` 等旧 PID → `Move-Item` 换目录 → 成功清理旧目录与临时目录、`Start-Process` 新 exe；失败回滚并启动旧 exe。
- helper 就绪后状态置 `applying`，延迟约 1.2 秒调用 `os._exit(0)` 让旧进程退出。

HTTP 接口（app.py）：

- `GET /api/update-check`：在 `check_update()` 结果上追加 `can_install`、`install_reason`。
- `POST /api/update-install`：内部重新 `check_update()` 取候选地址后 `self_update.start(info)`，不接受客户端传入 URL。
- `GET /api/update-install/status`：返回 `self_update.status()`。

## 发版流程

- 新增 `packaging/release_notes.py`：从 `CHANGELOG.md` 提取 `## vX.Y.Z` 段落（到下一个 `## ` 为止），支持 `v` 前缀。
- `.github/workflows/build.yml` 的 release job：先用该脚本生成 `release-notes.md`；
  新建 Release 时 `--notes-file`（为空则回退 `--generate-notes`），已存在 Release 时 `gh release edit --notes-file` 更新正文。
- 已发布的 `v0.9.2` 正文用 `gh release edit v0.9.2 --notes-file ...` 补写为 CHANGELOG 对应段落。
- 本次改动版本升至 `0.9.3`，在 `CHANGELOG.md` 顶部新增 `## v0.9.3`。

## 测试

- `tests/test_self_update.py`：版本/结构校验、损坏 zip 拒绝、下载失败回退镜像、进度回调、
  macOS helper 真实执行换包成功与失败回滚、Windows helper 文本与编码、非打包环境 `start` 拒绝。
- `tests/test_release_notes.py`：提取指定版本段落、不串到下一版本、当前 `APP_VERSION` 必须有对应段落。
- `node --check static/app.js`。

## 风险与限制

- Windows 替换逻辑无法在本机（macOS）真实执行，只做脚本文本与编码断言；首次发版后需在 Windows 上冒烟。
- macOS 如果应用在 App Translocation 隔离路径下运行，会直接拒绝并提示先拖进「应用程序」。
- 本功能从 `0.9.3` 起生效：`0.9.2` 及更早版本仍需手动下载一次 `0.9.3` 安装包。
