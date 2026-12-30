# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for 罐头 · 3D MCP Hub (Windows, windowed, --onedir).
# Build:  .venv\Scripts\python.exe -m PyInstaller --noconfirm --clean Cans-3D-MCP-Hub.spec
# Output: dist\Cans-3D-MCP-Hub\Cans-3D-MCP-Hub.exe

from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [
    ("ui", "ui"),
    ("cans-mcp.ico", "."),
    ("swarm_bridge.py", "."),
    ("swarm_view.py", "."),
]
binaries = []
hiddenimports = [
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.mshtml",
    "pystray._win32",
    "PIL._tkinter_finder",
    "psutil",
    "updater",
    "mcp_detect",
    "inno_diagnostics",
    "clr",
    "clr_loader",
    "pythonnet",
]

for pkg in ("webview", "clr_loader", "pythonnet"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

try:
    hiddenimports += collect_submodules("pystray")
except Exception:
    pass

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "PyQt5", "PyQt6", "PySide2", "PySide6"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Cans-3D-MCP-Hub",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon="cans-mcp.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Cans-3D-MCP-Hub",
)
