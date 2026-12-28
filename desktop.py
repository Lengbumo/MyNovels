#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""墨案 · 本地 AI 长篇写作台 —— 桌面窗口入口（打包版用）。

做的事：在后台线程启动本地服务（只监听 127.0.0.1，自动选空闲端口），再用系统原生窗口
（pywebview：macOS 用 WKWebView，Windows 用 WebView2）加载页面；关窗后自动停服务。
源码直跑仍然用 `python3 app.py --open`（浏览器方式），两条路互不影响。
"""
from __future__ import annotations

import argparse
import sys
import threading
import time


def _configure(data_dir, res_dir):
    """把数据目录、资源目录写入各模块的全局路径（必须在 import app 之后设置）。"""
    from pathlib import Path
    import core
    import writing_control
    import ai_config
    import app as appmod

    res = Path(res_dir)
    data = Path(data_dir)
    if res.resolve() != Path(__file__).resolve().parent.resolve():
        core.TEMPLATE_DIR = res / "templates"
        writing_control.PROMPTS_DIR = res / "prompts"
        appmod.STATIC_DIR = res / "static"
    appmod.BASE_DIR = data
    core.LIB_DIR = data / "我的书架"
    core.TRASH_DIR = data / "回收站"
    core.BACKUP_DIR = data / ".历史备份"
    core.ensure_dirs()
    appmod.TASK_LOG_PATH = data / ".runtime" / "ai-tasks.json"
    ai_config.CONFIG_PATH = data / ".runtime" / "ai-config.json"
    ai_config.BASE_DIR = data
    return appmod


def main(argv=None):
    parser = argparse.ArgumentParser(description="墨案 · 桌面窗口入口")
    parser.add_argument("--no-window", action="store_true", help="不开窗口，只起本地服务（调试用）")
    parser.add_argument("--port", type=int, default=0, help="指定端口（默认自动选空闲端口）")
    args = parser.parse_args(argv)

    import app_paths

    data_dir = app_paths.resolve_data_dir()
    res_dir = app_paths.resource_dir()
    # 打包环境首次运行：如果别处有旧书稿，复制一份到用户数据目录
    if app_paths.is_frozen() and not (data_dir / "我的书架").exists():
        for legacy in app_paths.legacy_candidates():
            if (legacy / "我的书架").is_dir() and legacy.resolve() != data_dir.resolve():
                try:
                    app_paths.migrate_legacy(data_dir, legacy)
                except OSError:
                    pass
                break

    appmod = _configure(data_dir, res_dir)
    server = appmod.ThreadingHTTPServer(("127.0.0.1", args.port), appmod.Handler)
    server.daemon_threads = True
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    thread.start()
    print(f"墨案 {appmod.APP_VERSION} 已启动：{url}", flush=True)

    try:
        if args.no_window:
            _wait_forever()
        else:
            try:
                import webview  # pywebview（只有打包版 / 手动安装才需要）
            except ImportError:
                # 没装 pywebview：退回系统默认浏览器
                import webbrowser
                webbrowser.open(url)
                _wait_forever()
            else:
                webview.create_window(
                    "墨案 · 本地 AI 长篇写作台", url,
                    width=1280, height=860, min_size=(960, 640),
                    text_select=True,  # 允许选中文字：报错信息、成稿、AI 回复都能复制
                )
                webview.start()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return 0


def _wait_forever():
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
