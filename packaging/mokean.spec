# -*- mode: python ; coding: utf-8 -*-
# 墨案 · 打包配置（PyInstaller onedir）。用法见 docs/打包发布.md。
# 注意：不做代码签名（D1）；以后要签名，在 EXE/BUNDLE 之后加签名步骤即可。
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent          # 仓库根目录
APP_NAME = "墨案"

datas = [
    (str(ROOT / "static"), "static"),
    (str(ROOT / "templates"), "templates"),
    (str(ROOT / "prompts"), "prompts"),
]

# CI 打包时会写入 build_meta.json（含 GitHub 仓库名，用于「检查更新」）；本地没有就不带
_meta = ROOT / "build_meta.json"
if _meta.is_file():
    datas.append((str(_meta), "."))

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=["webview"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "tests"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    strip=False,
    upx=False,
    console=False,       # 双击不弹黑框
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=APP_NAME)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=None,
        bundle_identifier="com.mokean.desktop",
        info_plist={
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": "0.9.0",
            "NSHighResolutionCapable": True,
        },
    )
