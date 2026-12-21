@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 我的写作台

rem 找一个可用的 Python 3.9+
set "PY="
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto check

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto check

python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python3"
if defined PY goto check

echo.
echo 没有找到 Python 3（需要 3.9 或更高版本）。
echo 请先安装 Python：打开 https://www.python.org/downloads/windows/
echo 安装时记得勾选 "Add python.exe to PATH"，装完后再双击本文件。
echo.
pause
exit /b 1

:check
if not exist "%~dp0app.py" (
  echo 找不到 app.py，请确认整个 MyNovels 文件夹是完整拷贝过来的。
  pause
  exit /b 1
)

rem 启动本地写作台并自动打开浏览器。写小说期间不要关掉这个窗口。
%PY% "%~dp0app.py" --open
if errorlevel 1 pause
endlocal
