#!/bin/bash
# 我的写作台 · 双击启动
# 第一次启动会自动检测 Python、启动本地服务并打开浏览器。不要关掉这个终端窗口。

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR" || exit 1

find_python() {
  local c
  for c in "$DIR/.venv/bin/python" "/usr/bin/python3" "/opt/homebrew/bin/python3" "/usr/local/bin/python3"; do
    if [ -x "$c" ] && "$c" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      echo "$c"; return 0
    fi
  done
  c="$(command -v python3 2>/dev/null || true)"
  if [ -n "$c" ] && "$c" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    echo "$c"; return 0
  fi
  return 1
}

PY="$(find_python)"
if [ -z "$PY" ]; then
  echo ""
  echo "没有找到 Python 3。"
  echo "可以在「终端」里运行：xcode-select --install"
  echo "装好后再双击本文件。"
  echo ""
  if [ -x /usr/bin/osascript ]; then
    /usr/bin/osascript -e 'display alert "我的写作台暂时打不开" message "这台电脑上没找到 Python 3。可以在终端里运行 xcode-select --install 安装后再试。" as critical' >/dev/null 2>&1 || true
  fi
  exit 1
fi

if [ ! -f "$DIR/app.py" ]; then
  echo "找不到 app.py，请确认整个 MyNovels 文件夹是完整拷贝过来的。"
  exit 1
fi

exec "$PY" "$DIR/app.py" --open "$@"
