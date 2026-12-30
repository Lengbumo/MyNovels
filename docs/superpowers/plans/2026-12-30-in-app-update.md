# 应用内一键更新实施计划

> **For agentic workers:** 按任务逐项执行，每步完成后勾选。验证命令：`python3 -m unittest discover -s tests`、`node --check static/app.js`。

**Goal:** 打包版检查更新后可在应用内一键下载、校验、替换并自动重启；更新弹窗显示 CHANGELOG 里的具体更新条目。

**Architecture:** 新增 `self_update.py` 后台线程负责下载/解压/校验/派生 helper 并退出；`app.py` 暴露三个接口；`static/app.js` 渲染更新说明与进度弹窗；CI 用 `packaging/release_notes.py` 从 CHANGELOG 生成 Release 正文。

**Tech Stack:** Python 标准库（urllib/zipfile/plistlib/subprocess/threading）、原生 JS/CSS、GitHub Actions + gh CLI。

## Global Constraints

- 仅改动 `self_update.py`、`app.py`、`static/app.js`、`static/styles.css`、`packaging/release_notes.py`、`.github/workflows/build.yml`、`CHANGELOG.md`、`docs/打包发布.md`、`tests/test_self_update.py`、`tests/test_release_notes.py`、`tests/test_update.py`。
- 不引入第三方依赖、不新增签名/公证、不改数据目录与书稿格式（无迁移，直接替换）。
- 前端只用现有设计 token，尊重 `prefers-reduced-motion`。
- 中文文案与注释。

## Task 1 — self_update 模块

- [x] `self_update.py`：平台/安装目标识别、`can_install`、`install_block_reason`。
- [x] `download_zip`（镜像回退、进度回调、字节数校验）。
- [x] `prepare_zip` + `find_staged_target` + `staged_version`。
- [x] `build_posix_helper` / `build_windows_helper` / `windows_encoded_command`。
- [x] `launch_helper`、`start`、`status`、`_worker`。
- [x] `tests/test_self_update.py` 全绿。

## Task 2 — app.py 接口

- [x] 导入 `self_update`；`GET /api/update-check` 追加 `can_install`/`install_reason`。
- [x] `POST /api/update-install`、`GET /api/update-install/status`。
- [x] `tests/test_update.py` 增加接口/能力断言。

## Task 3 — 前端更新弹窗

- [x] `renderUpdateNotes`：列表/行内代码/段落渲染。
- [x] 有 `can_install` 时主按钮改为「立即更新」，点击先 `saveNow()` 再 `POST /api/update-install`。
- [x] 进度弹窗（下载 %/MB → 解压校验 → 即将重启），更新中禁止关闭；失败弹窗可重试或去网页下载。
- [x] `styles.css`：`.update-notes` 列表样式、`.update-bar`/`.update-step`/`.update-meta`、reduced-motion。
- [x] `node --check static/app.js`。

## Task 4 — 发版说明

- [x] `packaging/release_notes.py` + `tests/test_release_notes.py`。
- [x] `build.yml` release job 使用 notes 文件并在已存在 Release 时更新正文。
- [x] `docs/打包发布.md` 补充说明。
- [x] 用 `gh release edit v0.9.2` 回填本次已发布版本的具体更新内容。

## Task 5 — 版本与收尾

- [x] `APP_VERSION` → `0.9.3`，`CHANGELOG.md` 顶部新增 `## v0.9.3`。
- [x] `python3 -m unittest discover -s tests`、`node --check static/app.js` 全过。
- [x] 提交（不自动 push）。
