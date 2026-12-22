# -*- mode: python ; coding: utf-8 -*-
"""FistAlarm 打包配置。

Windows:打成单文件(onefile)、无控制台窗口(windowed,托盘程序不该弹黑框)。
         产物 dist/FistAlarm.exe
macOS:  打成 .app 包(单文件可执行文件 + Info.plist),LSUIElement=1 只占菜单栏、
         不占 Dock。产物 dist/FistAlarm.app
资源(HTML、拳头 PNG)按 fistalarm/ui 的相对结构收进包,运行时经 paths.resource() 定位。

打包:
    python -m PyInstaller FistAlarm.spec --noconfirm
"""
import sys
from pathlib import Path

ROOT = Path(SPECPATH)
_version_ns: dict = {}
exec((ROOT / "fistalarm" / "__init__.py").read_text(encoding="utf-8"), _version_ns)
VERSION = _version_ns["__version__"]

sys.path.insert(0, str(ROOT))
from fistalarm.signing import codesign_identity, entitlements_file  # noqa: E402

# CI 里通过环境变量传入自签名证书名;本地不设时为 None,PyInstaller 走 ad-hoc 签名。
CODESIGN_IDENTITY = codesign_identity()
ENTITLEMENTS_FILE = entitlements_file(CODESIGN_IDENTITY)

IS_MAC = sys.platform == "darwin"

datas = [
    ("fistalarm/ui/strike.html", "fistalarm/ui"),
    ("fistalarm/ui/manager.html", "fistalarm/ui"),
    ("fistalarm/ui/assets/fist.png", "fistalarm/ui/assets"),
]

# pywebview / pystray 的后端有时不被静态分析发现,显式声明以防漏收
if IS_MAC:
    hiddenimports = [
        "webview.platforms.cocoa",
        "pystray._darwin",
        "objc",
        "AppKit",
        "WebKit",
        "Quartz",
        "Foundation",
        "PyObjCTools",
    ]
else:
    hiddenimports = [
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
        "pystray._win32",
        "clr_loader",
    ]

a = Analysis(
    ["run_fistalarm.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PyInstaller"],
    noarchive=False,
)

pyz = PYZ(a.pure)

if IS_MAC:
    # macOS 用 onedir:onefile 与 .app bundle 搭配会在 PyInstaller v7 变成错误,
    # 也不符合 macOS 应用的标准结构。
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="FistAlarm",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=CODESIGN_IDENTITY,
        entitlements_file=ENTITLEMENTS_FILE,
    )
    coll = COLLECT(exe, a.binaries, a.datas, name="FistAlarm")
    app = BUNDLE(
        coll,
        name="FistAlarm.app",
        icon=str(ROOT / "fistalarm" / "ui" / "assets" / "FistAlarm.icns"),
        bundle_identifier="com.hk37.fistalarm",
        info_plist={
            "CFBundleName": "FistAlarm",
            "CFBundleDisplayName": "拳头闹钟",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "13.0",
            "LSUIElement": True,           # 菜单栏应用,不占 Dock
            "NSHighResolutionCapable": True,
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="FistAlarm",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,          # 托盘程序:不弹控制台窗口
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
