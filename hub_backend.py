#!/usr/bin/env python3
"""
3D MCP Hub Backend — Windows Registry + Glob 3D software scanner,
Live 3D process & MCP bridge prober, true One-Click Async MCP Auto-Installer,
and safe section-preserving Codex config.toml manager.
"""
from __future__ import annotations

import base64
import ctypes
import datetime
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

try:
    import psutil
except ImportError:
    psutil = None

from inno_diagnostics import explain_inno_failure, extract_legacy_plugin_path, read_inno_log
from mcp_detect import detect_mcp_installed

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    import winreg
else:
    winreg = None

USER_HOME = Path(os.environ.get("USERPROFILE") or os.path.expanduser("~"))
LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA") or (USER_HOME / "AppData" / "Local"))
APPDATA = Path(os.environ.get("APPDATA") or (USER_HOME / "AppData" / "Roaming"))
PROGRAM_DATA = Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")

HUB_DATA_DIR = LOCAL_APPDATA / "3D-MCP-Hub"
CODEX_CONFIG_PATH = USER_HOME / ".codex" / "config.toml"
CODEX_BACKUP_DIR = USER_HOME / ".codex" / "backups"
MAX_PLUGIN_XML = PROGRAM_DATA / "Autodesk" / "ApplicationPlugins" / "3dsmax-mcp" / "PackageContents.xml"
MAX_INSTANCES_DIR = LOCAL_APPDATA / "3dsmax-mcp" / "instances"
MAX_RUNTIME = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or
                   r"C:\Program Files") / "3dsmax-mcp" / "runtime"
UV_BIN_DIR = USER_HOME / ".local" / "bin"


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0


def _uv_cmd() -> str:
    uv = shutil.which("uv")
    if uv:
        return uv
    cand = UV_BIN_DIR / "uv.exe"
    return str(cand) if cand.exists() else "uv"


def _uvx_cmd() -> str:
    uvx = shutil.which("uvx")
    if uvx:
        return uvx
    cand = UV_BIN_DIR / "uvx.exe"
    return str(cand) if cand.exists() else "uvx"


def _npx_cmd() -> str:
    npx = shutil.which("npx")
    if npx:
        return npx
    cand = Path(r"C:\Program Files\nodejs\npx.cmd")
    return str(cand) if cand.exists() else "npx"


def _git_cmd() -> str:
    return shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"


def _find_3dsmax_mcp_command() -> tuple[str, list[str]]:
    # Same entry point as the official installer. uvx can resolve a different release.
    python = MAX_RUNTIME / "python.exe"
    site = MAX_RUNTIME / "Lib" / "site-packages"
    if (python.is_file() and (site / "maxmcp" / "server.py").is_file()
            and (site / "3dsmax_mcp-2.2.0.dist-info" / "METADATA").is_file()):
        return str(python), ["-m", "maxmcp.server"]
    candidates = [
        LOCAL_APPDATA / "3dsmax-mcp" / "3dsmax-mcp.exe",
        LOCAL_APPDATA / "Programs" / "3dsmax-mcp" / "3dsmax-mcp.exe",
        UV_BIN_DIR / "3dsmax-mcp.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c), []
    return _uvx_cmd(), ["3dsmax-mcp"]


CATALOG: list[dict[str, Any]] = [
    {
        "id": "3dsmax",
        "name": "3ds Max",
        "cn_name": "3ds Max",
        "vendor": "Autodesk",
        "badge_color": "#FC7C08",
        "mcp_key": "3dsmax-mcp",
        "repo": "https://github.com/cl0nazepamm/3dsmax-mcp",
        "repo_label": "cl0nazepamm/3dsmax-mcp",
        "license": "MIT",
        "bridge_type": "named_pipe",
        "default_port": None,
        "process_names": ["3dsmax.exe", "3dsmax"],
        "exe_rel_candidates": ["3dsmax.exe"],
        "reg_keywords": ["3ds max"],
        "install_globs": [
            r"C:\Program Files\Autodesk\3ds Max*\3dsmax.exe",
            r"D:\Program Files\Autodesk\3ds Max*\3dsmax.exe",
        ],
        "summary": "原生 C++ GUP 桥接 + Python mx SDK，支持 2023–2027 与参考图叠线建模 (mx.overlay)",
        "auto_install_mode": "full",
        "setup_cmd": "3dsmax-mcp-2.2.0-Setup.exe /VERYSILENT /NORESTART",
        "setup_steps": [
            "点击「一键安装 MCP」将自动下载并静默安装 3dsmax-mcp v2.2.0（覆盖 2023–2027）",
            r"原生 GUP 插件部署到 C:\ProgramData\Autodesk\ApplicationPlugins\3dsmax-mcp",
            "自动写入 Codex config.toml 并备份原配置",
            "重启 Codex 后打开任意版本 3ds Max 即可自动连接",
        ],
    },
    {
        "id": "blender",
        "name": "Blender",
        "cn_name": "Blender",
        "vendor": "Blender Foundation",
        "badge_color": "#EA7600",
        "mcp_key": "blender",
        "repo": "https://github.com/ahujasid/mcp-for-blender",
        "repo_label": "ahujasid/mcp-for-blender",
        "license": "GPL-3.0",
        "bridge_type": "tcp",
        "default_port": 9876,
        "process_names": ["blender.exe", "blender"],
        "exe_rel_candidates": ["blender.exe"],
        "reg_keywords": ["blender"],
        "install_globs": [
            r"C:\Program Files\Blender Foundation\Blender*\blender.exe",
            r"D:\Program Files\Blender Foundation\Blender*\blender.exe",
        ],
        "summary": "官方原 blender-mcp（现 mcp-for-blender），支持场景建模、材质与资产库联动",
        "auto_install_mode": "full",
        "setup_cmd": "uvx mcp-for-blender install-addon",
        "setup_steps": [
            "点击「一键安装 MCP」自动安装 mcp-for-blender 插件并写入 Codex 配置",
            "在 Blender 中确认 Edit -> Preferences -> Add-ons 启用 MCP for Blender",
            "按 N 打开右侧栏 MCP for Blender 点击 Start MCP Server (:9876)",
        ],
    },
    {
        "id": "c4d",
        "name": "Cinema 4D",
        "cn_name": "Cinema 4D",
        "vendor": "Maxon",
        "badge_color": "#089CFC",
        "mcp_key": "cinema4d",
        "repo": "https://github.com/kumoproductions/mcp-cinema4d",
        "repo_label": "kumoproductions/mcp-cinema4d",
        "license": "MIT",
        "bridge_type": "tcp",
        "default_port": 18710,
        "process_names": ["Cinema 4D.exe", "Cinema 4D"],
        "exe_rel_candidates": ["Cinema 4D.exe"],
        "reg_keywords": ["cinema 4d"],
        "install_globs": [
            r"C:\Program Files\Maxon Cinema 4D*\Cinema 4D.exe",
            r"D:\Program Files\Maxon Cinema 4D*\Cinema 4D.exe",
        ],
        "summary": "TypeScript MCP 桥接，支持层级 CRUD、节点材质与 Undo 分组（C4D 2026.4+ 另内置官方 MCP）",
        "auto_install_mode": "partial",
        "setup_cmd": "npx -y @kumoproductions/mcp-cinema4d",
        "setup_steps": [
            "点击「一键安装 MCP」自动预拉取 npm 包、下载 C4D 插件源码并写入 Codex 配置",
            "将下载目录中的插件文件夹放入 Cinema 4D 的 plugins 目录并在 C4D 中启动 MCP Bridge (:18710)",
            "该社区插件主要面向 Cinema 4D 2026；2026.4+ 另内置官方 MCP，请勿同时启用两套服务",
        ],
    },
    {
        "id": "houdini",
        "name": "Houdini",
        "cn_name": "Houdini",
        "vendor": "SideFX",
        "badge_color": "#FF4713",
        "mcp_key": "houdini",
        "repo": "https://github.com/JTCHE/houdini-mcp",
        "repo_label": "JTCHE/houdini-mcp",
        "license": "MIT",
        "bridge_type": "tcp",
        "default_port": 9877,
        "process_names": ["houdini.exe", "houdinifx.exe", "houdinicore.exe", "hindie.exe"],
        "exe_rel_candidates": [r"bin\houdinifx.exe", r"bin\houdini.exe", r"bin\hindie.exe"],
        "reg_keywords": ["houdini"],
        "install_globs": [
            r"C:\Program Files\Side Effects Software\Houdini *\bin\houdinifx.exe",
            r"C:\Program Files\Side Effects Software\Houdini *\bin\houdini.exe",
            r"C:\Program Files\Side Effects Software\Houdini *\bin\hindie.exe",
        ],
        "summary": "支持 Houdini 节点图操作、完整文档查询与视口截图反馈（原生支持 Codex）",
        "auto_install_mode": "full",
        "setup_cmd": "uv tool install houdini-mcp-server --force && houdinimcp-install --yes",
        "setup_steps": [
            "点击「一键安装 MCP」自动安装 houdini-mcp-server、运行 houdinimcp-install --yes 并写入 Codex 配置",
            "重启 Houdini 与 Codex 即可自动连接（默认 :9877 与 Maya 共用，避免同时监听）",
        ],
    },
    {
        "id": "rhino",
        "name": "Rhino 3D",
        "cn_name": "Rhino 8",
        "vendor": "McNeel",
        "badge_color": "#111111",
        "mcp_key": "rhino",
        "repo": "https://github.com/jingcheng-chen/rhinomcp",
        "repo_label": "jingcheng-chen/rhinomcp",
        "license": "MIT",
        "bridge_type": "tcp",
        "default_port": 1999,
        "process_names": ["Rhino.exe", "Rhino"],
        "exe_rel_candidates": [r"System\Rhino.exe", "Rhino.exe"],
        "reg_keywords": ["rhino 7", "rhino 8", "rhino 9", "rhinoceros"],
        "install_globs": [
            r"C:\Program Files\Rhino *\System\Rhino.exe",
            r"D:\Program Files\Rhino *\System\Rhino.exe",
        ],
        "summary": "支持 Rhino 8 NURBS 几何建模与 Grasshopper 定义生成",
        "auto_install_mode": "partial",
        "setup_cmd": "uv tool install rhinomcp --force",
        "setup_steps": [
            "点击「一键安装 MCP」自动安装 rhinomcp 服务端并写入 Codex 配置",
            "在 Rhino 8 命令行运行 PackageManager 搜索安装 RhinoMCP 插件",
            "在 Rhino 中运行 mcpstart 启动本地监听 (:1999)，重启 Codex 生效",
        ],
    },
    {
        "id": "unreal",
        "name": "Unreal Engine",
        "cn_name": "Unreal Engine",
        "vendor": "Epic Games",
        "badge_color": "#0E1128",
        "mcp_key": "unreal",
        "repo": "https://github.com/chongdashu/unreal-mcp",
        "repo_label": "chongdashu/unreal-mcp",
        "license": "未声明",
        "bridge_type": "tcp",
        "default_port": 55557,
        "process_names": ["UnrealEditor.exe", "UE4Editor.exe"],
        "exe_rel_candidates": [r"Engine\Binaries\Win64\UnrealEditor.exe"],
        "reg_keywords": ["unreal engine"],
        "install_globs": [
            r"C:\Program Files\Epic Games\UE_*\Engine\Binaries\Win64\UnrealEditor.exe",
            r"D:\Program Files\Epic Games\UE_*\Engine\Binaries\Win64\UnrealEditor.exe",
        ],
        "summary": "通过 TCP :55557 控制 UE5 场景 Actor、蓝图、材质与灯光",
        "auto_install_mode": "partial",
        "setup_cmd": "git clone https://github.com/chongdashu/unreal-mcp.git",
        "setup_steps": [
            "点击「一键安装 MCP」自动克隆 unreal-mcp、配置 Python 依赖并写入 Codex 配置",
            "将下载目录中的 MCPGameProject\\Plugins\\UnrealMCP 复制到你的 UE 工程 Plugins 目录",
            "打开 Unreal Editor 启用 UnrealMCP 插件 (:55557)，重启 Codex 生效",
        ],
    },
    {
        "id": "sketchup",
        "name": "SketchUp",
        "cn_name": "SketchUp",
        "vendor": "Trimble",
        "badge_color": "#E72B2D",
        "mcp_key": "sketchup",
        "repo": "https://github.com/mhyrr/sketchup-mcp",
        "repo_label": "mhyrr/sketchup-mcp",
        "license": "MIT",
        "bridge_type": "tcp",
        "default_port": 9876,
        "process_names": ["SketchUp.exe", "SketchUp"],
        "exe_rel_candidates": [r"SketchUp\SketchUp.exe", "SketchUp.exe"],
        "reg_keywords": ["sketchup"],
        "install_globs": [
            r"C:\Program Files\SketchUp\SketchUp *\SketchUp\SketchUp.exe",
            r"C:\Program Files\SketchUp\SketchUp *\SketchUp.exe",
            r"D:\Program Files\SketchUp\SketchUp *\SketchUp\SketchUp.exe",
        ],
        "summary": "Ruby 扩展 + Python MCP 双向桥接，支持组件建模、材质、场景读取与 Ruby 脚本执行",
        "auto_install_mode": "full",
        "setup_cmd": "uv tool install sketchup-mcp --force",
        "setup_steps": [
            "点击「一键安装 MCP」自动安装 sketchup-mcp 服务端、下载 Ruby 扩展并部署到 SketchUp Plugins 目录，同时写入 Codex 配置",
            "重启 SketchUp，在菜单栏点击 Extensions -> SketchupMCP -> Start Server (:9876)",
            "重启 Codex 即可连接（注意默认端口 :9876 与 Blender 相同，避免同时监听）",
        ],
    },
    {
        "id": "maya",
        "name": "Maya",
        "cn_name": "Maya",
        "vendor": "Autodesk",
        "badge_color": "#0696D7",
        "mcp_key": "maya",
        "repo": "https://github.com/science-animated/maya-mcp",
        "repo_label": "science-animated/maya-mcp",
        "license": "MIT",
        "bridge_type": "tcp",
        "default_port": 9877,
        "process_names": ["maya.exe", "maya"],
        "exe_rel_candidates": [r"bin\maya.exe", "maya.exe"],
        "reg_keywords": ["autodesk maya", "maya 20"],
        "install_globs": [
            r"C:\Program Files\Autodesk\Maya*\bin\maya.exe",
            r"D:\Program Files\Autodesk\Maya*\bin\maya.exe",
        ],
        "summary": "直连 Maya 内置 commandPort (:9877)，无需额外安装插件",
        "auto_install_mode": "full",
        "setup_cmd": "uv tool install git+https://github.com/science-animated/maya-mcp --force",
        "setup_steps": [
            "点击「一键安装 MCP」自动安装 maya-mcp、拉取并部署 maya_mcp_handlers.py 与延迟自启 userSetup.py（如存在 Maya 目录），同时注册到 Codex",
            "启动 Maya 自动通过 executeDeferred 开启 :9877（注意与 Houdini 默认端口相同，避免同时监听）",
            "重启 Codex 即可连上",
        ],
    },
]


# ---------------------------------------------------------------------------
# Windows Registry + Glob 3D Software Scanner (any drive C:/D:/E:/F:/custom)
# ---------------------------------------------------------------------------

_REG_CACHE: dict[str, Any] = {"ts": 0.0, "by_app": {}}


def _clean_reg_path(raw: str) -> str:
    if not raw:
        return ""
    s = raw.strip()
    if s.startswith('"'):
        end = s.find('"', 1)
        if end != -1:
            s = s[1:end]
    else:
        # Strip trailing ",0" icon index or CLI flags
        s = re.split(r",\s*-?\d+$", s)[0].strip()
        if ".exe " in s.lower():
            idx = s.lower().find(".exe ")
            s = s[: idx + 4]
    return s.strip().strip('"')


def _resolve_exe_from_dir_or_file(item: dict[str, Any], candidate: str) -> str | None:
    c = _clean_reg_path(candidate)
    if not c or "installshield" in c.lower() or "installer\\" in c.lower():
        return None
    p = Path(c)
    proc_lowers = {pn.lower() for pn in item["process_names"]}
    if p.is_file() and p.name.lower() in proc_lowers:
        return str(p)
    base_dir = p.parent if p.is_file() else p
    if base_dir.is_dir():
        for rel in item.get("exe_rel_candidates", []):
            exe = base_dir / rel
            if exe.is_file():
                return str(exe)
    return None


def _scan_windows_registry(force: bool = False) -> dict[str, list[str]]:
    """Fast, safe winreg scan across Uninstall & App Paths hives for all 8 3D apps."""
    now = time.time()
    if not force and (now - _REG_CACHE["ts"] < 30.0) and _REG_CACHE["by_app"]:
        return _REG_CACHE["by_app"]

    found: dict[str, list[str]] = {item["id"]: [] for item in CATALOG}
    if not IS_WINDOWS or winreg is None:
        return found

    def add_path(app_id: str, exe_path: str) -> None:
        norm = os.path.normcase(os.path.normpath(exe_path))
        existing = {os.path.normcase(os.path.normpath(x)) for x in found[app_id]}
        if norm not in existing:
            found[app_id].append(os.path.normpath(exe_path))

    uninstall_roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]

    for hive, subkey in uninstall_roots:
        try:
            root_key = winreg.OpenKey(hive, subkey)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(root_key)[0]
            for i in range(count):
                try:
                    name = winreg.EnumKey(root_key, i)
                    with winreg.OpenKey(root_key, name) as sk:
                        def qval(vname: str) -> str:
                            try:
                                val, _ = winreg.QueryValueEx(sk, vname)
                                return str(val) if val else ""
                            except OSError:
                                return ""

                        disp = qval("DisplayName")
                        if not disp:
                            continue
                        disp_l = disp.lower()
                        for item in CATALOG:
                            if any(kw in disp_l for kw in item.get("reg_keywords", [])):
                                for field in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                    val = qval(field)
                                    exe = _resolve_exe_from_dir_or_file(item, val)
                                    if exe:
                                        add_path(item["id"], exe)
                                        break
                except OSError:
                    continue
        finally:
            winreg.CloseKey(root_key)

    # Also check HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths
    try:
        ap_root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
        try:
            for item in CATALOG:
                for pn in item["process_names"]:
                    if not pn.lower().endswith(".exe"):
                        continue
                    try:
                        with winreg.OpenKey(ap_root, pn) as sk:
                            val, _ = winreg.QueryValueEx(sk, "")
                            exe = _resolve_exe_from_dir_or_file(item, str(val))
                            if exe:
                                add_path(item["id"], exe)
                    except OSError:
                        continue
        finally:
            winreg.CloseKey(ap_root)
    except OSError:
        pass

    _REG_CACHE["ts"] = now
    _REG_CACHE["by_app"] = found
    return found


def _extract_version_label(app_id: str, exe_path: str) -> str:
    p = exe_path.replace("/", "\\")
    if app_id == "3dsmax":
        m = re.search(r"3ds Max\s*(\d{4})", p, re.I)
        return f"3ds Max {m.group(1)}" if m else "3ds Max"
    if app_id == "blender":
        m = re.search(r"Blender\s*([\d.]+)", p, re.I)
        return f"Blender {m.group(1)}" if m else "Blender"
    if app_id == "c4d":
        m = re.search(r"Cinema 4D\s*([\d.]+)", p, re.I)
        return f"Cinema 4D {m.group(1)}" if m else "Cinema 4D"
    if app_id == "houdini":
        m = re.search(r"Houdini\s*([\d.]+)", p, re.I)
        return f"Houdini {m.group(1)}" if m else "Houdini"
    if app_id == "rhino":
        m = re.search(r"Rhino\s*([\d.]+)", p, re.I)
        return f"Rhino {m.group(1)}" if m else "Rhino"
    if app_id == "unreal":
        m = re.search(r"UE_([\d.]+)", p, re.I)
        return f"UE {m.group(1)}" if m else "Unreal Engine"
    if app_id == "sketchup":
        m = re.search(r"SketchUp\s*(\d{4})", p, re.I)
        return f"SketchUp {m.group(1)}" if m else "SketchUp"
    if app_id == "maya":
        m = re.search(r"Maya\s*(\d{4})", p, re.I)
        return f"Maya {m.group(1)}" if m else "Maya"
    return app_id


def _scan_installed(item: dict[str, Any], reg_paths: list[str]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    seen_norm: set[str] = set()
    seen_dirs: set[str] = set()
    seen_labels: set[str] = set()

    candidates: list[tuple[str, str]] = []
    for p in reg_paths:
        candidates.append((p, "registry"))
    for pattern in item["install_globs"]:
        for match in sorted(glob.glob(pattern)):
            candidates.append((match, "disk"))

    for path_str, source in candidates:
        if not os.path.isfile(path_str) or "installshield" in path_str.lower():
            continue
        norm = os.path.normcase(os.path.normpath(path_str))
        parent_norm = os.path.normcase(os.path.dirname(norm))
        if norm in seen_norm or parent_norm in seen_dirs:
            continue
        seen_norm.add(norm)
        seen_dirs.add(parent_norm)
        label = _extract_version_label(item["id"], path_str)
        if label in seen_labels:
            drive = os.path.splitdrive(path_str)[0]
            label = f"{label} ({drive})" if drive else label
        seen_labels.add(label)
        found.append({"label": label, "path": os.path.normpath(path_str), "source": source})

    found.sort(key=lambda x: x["label"])
    return found


# ---------------------------------------------------------------------------
# Process, Pipe & MCP Installed Detectors
# ---------------------------------------------------------------------------

def _get_window_titles_by_pid() -> dict[int, str]:
    titles: dict[int, str] = {}
    if not IS_WINDOWS:
        return titles
    try:
        user32 = ctypes.windll.user32
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            text = buf.value.strip()
            if not text:
                return True
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in titles or len(text) > len(titles[pid.value]):
                titles[pid.value] = text
            return True

        user32.EnumWindows(EnumWindowsProc(callback), 0)
    except Exception:
        pass
    return titles


def _probe_tcp(port: int, host: str = "127.0.0.1", timeout: float = 0.16) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_named_pipe(pipe_name: str) -> bool:
    if not IS_WINDOWS or not pipe_name:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        ok = kernel32.WaitNamedPipeW(ctypes.c_wchar_p(pipe_name), 1)
        if ok:
            return True
        return kernel32.GetLastError() == 121
    except Exception:
        return False


def _read_max_plugin_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "installed": False,
        "version": None,
        "series_min": None,
        "series_max": None,
        "gup_versions": [],
        "path": str(MAX_PLUGIN_XML),
    }
    if not MAX_PLUGIN_XML.exists():
        return info
    try:
        tree = ET.parse(MAX_PLUGIN_XML)
        root = tree.getroot()
        info["installed"] = True
        info["version"] = root.attrib.get("AppVersion") or root.attrib.get("FriendlyVersion")
        mins, maxs = [], []
        for req in root.findall(".//RuntimeRequirements"):
            smin = req.attrib.get("SeriesMin")
            smax = req.attrib.get("SeriesMax")
            if smin and smin.isdigit():
                mins.append(int(smin))
            if smax and smax.isdigit():
                maxs.append(int(smax))
        if mins:
            info["series_min"] = str(min(mins))
        if maxs:
            info["series_max"] = str(max(maxs))
        bin_dir = MAX_PLUGIN_XML.parent / "Contents" / "bin"
        if bin_dir.exists():
            for g in sorted(bin_dir.glob("mcp_bridge_*.gup")):
                m = re.search(r"(\d{4})", g.name)
                if m:
                    info["gup_versions"].append(m.group(1))
    except Exception as e:
        info["error"] = str(e)
    return info



def _find_legacy_max_mcp_plugins(extra_roots: list[Path] | None = None) -> list[Path]:
    """Scan installed 3ds Max directories for legacy manual mcp_bridge.gup copies."""
    candidate_roots: list[Path] = []
    if extra_roots:
        candidate_roots.extend(Path(r) for r in extra_roots)
    else:
        max_item = next((c for c in CATALOG if c["id"] == "3dsmax"), None)
        if max_item:
            reg_paths = _scan_windows_registry().get("3dsmax", [])
            for entry in _scan_installed(max_item, reg_paths):
                candidate_roots.append(Path(entry["path"]).parent)
        prog_roots = [
            Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"),
            Path(r"C:\Program Files"),
        ]
        for pr in prog_roots:
            autodesk = pr / "Autodesk"
            if autodesk.is_dir():
                for d in sorted(autodesk.glob("3ds Max *")):
                    if d.is_dir():
                        candidate_roots.append(d)

    seen_roots: set[str] = set()
    found: list[Path] = []
    seen_files: set[str] = set()
    for root in candidate_roots:
        norm_root = os.path.normcase(os.path.normpath(str(root)))
        if norm_root in seen_roots:
            continue
        seen_roots.add(norm_root)
        for sub in ("plugins", "stdplugs"):
            cand = root / sub / "mcp_bridge.gup"
            if cand.is_file():
                norm_f = os.path.normcase(os.path.normpath(str(cand)))
                if norm_f not in seen_files:
                    seen_files.add(norm_f)
                    found.append(cand)
    found.sort(key=lambda p: str(p).lower())
    return found


def _elevated_backup_and_remove_windows(src: Path, dst: Path) -> bool:
    """Use an elevated PowerShell process on Windows to back up and remove a protected file."""
    if not IS_WINDOWS:
        return False
    src_s = str(src).replace("'", "''")
    dst_s = str(dst).replace("'", "''")
    dst_dir_s = str(dst.parent).replace("'", "''")
    ps_script = (
        f"$ErrorActionPreference='Stop';"
        f"New-Item -ItemType Directory -Force -Path '{dst_dir_s}' | Out-Null;"
        f"if (-not (Test-Path -LiteralPath '{dst_s}')) {{ Copy-Item -LiteralPath '{src_s}' -Destination '{dst_s}' -Force }};"
        f"Remove-Item -LiteralPath '{src_s}' -Force"
    )
    encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
    wrapper = (
        "Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -WindowStyle Hidden "
        f"-ArgumentList '-NoProfile','-WindowStyle','Hidden','-EncodedCommand','{encoded}'"
    )
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", wrapper],
            capture_output=True,
            timeout=90,
            creationflags=_no_window_flags(),
        )
    except Exception:
        pass
    return not src.exists()


def _cleanup_legacy_max_mcp_plugins(
    log_fn: Callable[[str], None] | None = None,
    backup_base: Path | None = None,
    extra_roots: list[Path] | None = None,
    timestamp: str | None = None,
) -> list[dict[str, str]]:
    """Back up and remove legacy manual mcp_bridge.gup copies that block v2.2.0 Setup.exe."""
    legacy_files = _find_legacy_max_mcp_plugins(extra_roots=extra_roots)
    if not legacy_files:
        return []

    base = backup_base or (HUB_DATA_DIR / "backups" / "legacy-mcp-bridge")
    ts = timestamp or datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    cleaned: list[dict[str, str]] = []

    for old_file in legacy_files:
        max_dir_name = re.sub(r'[<>:"/\\|?*]+', "_", old_file.parent.parent.name).strip() or "3dsMax"
        sub_name = old_file.parent.name.lower()
        folder_name = f"{max_dir_name}-{ts}" if sub_name == "plugins" else f"{max_dir_name}-{sub_name}-{ts}"
        dst_dir = base / folder_name
        dst = dst_dir / "mcp_bridge.gup"

        if log_fn:
            log_fn(f"检测到旧版手动安装的 3ds Max 插件残留：{old_file}")

        try:
            dst_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old_file, dst)
        except OSError as e:
            raise RuntimeError(
                f"检测到旧版手动安装的插件残留：{old_file}，但备份至 {dst} 失败（{e}）。请手动备份并删除该文件后重试。"
            ) from e

        try:
            old_file.unlink()
        except PermissionError:
            if log_fn:
                log_fn(f"清理 {old_file} 需要管理员权限，正在请求提权移除（已备份至 {dst}）...")
            if IS_WINDOWS:
                _elevated_backup_and_remove_windows(old_file, dst)
            if old_file.exists():
                raise RuntimeError(
                    f"检测到旧版手动安装的插件残留：{old_file}，自动清理需要管理员权限（或被取消）。"
                    f"旧文件已备份至 {dst}，请手动删除 {old_file} 后再点击「一键安装 MCP」重试。"
                )
        except OSError as e:
            raise RuntimeError(
                f"检测到旧版手动安装的插件残留：{old_file}，自动删除失败（{e}）。"
                f"旧文件已备份至 {dst}，请关闭 3ds Max 并手动删除 {old_file} 后重试。"
            ) from e

        if old_file.exists():
            raise RuntimeError(
                f"检测到旧版手动安装的插件残留：{old_file}，未能确认已删除。"
                f"旧文件已备份至 {dst}，请手动删除 {old_file} 后重试。"
            )

        if log_fn:
            log_fn(f"已备份并清理旧版插件：{old_file} -> {dst}")
        cleaned.append({"source": str(old_file), "backup": str(dst)})

    return cleaned


def _running_3dsmax_pids() -> list[int]:
    pids: list[int] = []
    if psutil is None:
        return pids
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info.get("name") or "").lower() in ("3dsmax.exe", "3dsmax"):
                pids.append(int(proc.info["pid"]))
        except Exception:
            continue
    return pids


def _detect_mcp_installed(app_id: str, max_plugin: dict[str, Any]) -> tuple[bool, str]:
    """Real filesystem detection of whether each software's MCP is installed."""
    if app_id == "3dsmax":
        if max_plugin.get("installed"):
            return True, f"v{max_plugin.get('version') or '?'} 原生桥接已装"
        return False, "未安装插件"

    if app_id == "blender":
        addons = list((APPDATA / "Blender Foundation" / "Blender").glob("*/scripts/addons/*blender*mcp*")) + \
                 list((APPDATA / "Blender Foundation" / "Blender").glob("*/scripts/addons/mcp_for_blender*"))
        if addons:
            return True, f"Blender 插件已装 ({len(addons)} 个版本)"
        if (UV_BIN_DIR / "mcp-for-blender.exe").exists():
            return True, "MCP 服务端已装"
        return False, "未安装插件"

    if app_id == "houdini":
        if (UV_BIN_DIR / "houdinimcp-bridge.exe").exists() or (UV_BIN_DIR / "houdinimcp-install.exe").exists():
            return True, "houdini-mcp-server 已装"
        return False, "未安装"

    if app_id == "sketchup":
        rb_installed = list((APPDATA / "SketchUp").glob("SketchUp */SketchUp/Plugins/su_mcp.rb"))
        srv_installed = (UV_BIN_DIR / "sketchup-mcp.exe").exists()
        if rb_installed and srv_installed:
            return True, "服务端 + Ruby 扩展已装"
        if rb_installed:
            return True, "Ruby 扩展已装"
        if srv_installed:
            return True, "服务端已装（待装 Ruby 扩展）"
        return False, "未安装"

    if app_id == "c4d":
        if (HUB_DATA_DIR / "plugins" / "mcp-cinema4d").exists():
            return True, "插件文件已下载"
        return False, "未安装"

    if app_id == "rhino":
        if (UV_BIN_DIR / "rhinomcp.exe").exists():
            return True, "服务端已装（Rhino 内装 PackageManager）"
        return False, "未安装"

    if app_id == "unreal":
        if (HUB_DATA_DIR / "repos" / "unreal-mcp").exists():
            return True, "仓库已下载（需拷入工程 Plugins）"
        return False, "未安装"

    if app_id == "maya":
        if (UV_BIN_DIR / "maya-mcp.exe").exists():
            return True, "maya-mcp 已装"
        return False, "未安装"

    return False, "未安装"


def _read_max_instance_files() -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    if not MAX_INSTANCES_DIR.exists():
        return result
    for f in MAX_INSTANCES_DIR.glob("pid-*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
            pid = int(data.get("pid") or re.sub(r"\D", "", f.stem))
            result[pid] = data
        except Exception:
            continue
    return result


def _scan_processes() -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    by_app: dict[str, list[dict[str, Any]]] = {item["id"]: [] for item in CATALOG}
    codex_procs: list[dict[str, Any]] = []
    titles = _get_window_titles_by_pid()

    name_to_app: dict[str, str] = {}
    for item in CATALOG:
        for pn in item["process_names"]:
            name_to_app[pn.lower()] = item["id"]

    if psutil is not None:
        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                pname = (proc.info.get("name") or "").lower()
                pid = int(proc.info["pid"])
                exe = proc.info.get("exe") or ""
                if pname in ("codex.exe", "codex"):
                    codex_procs.append({"pid": pid, "name": proc.info.get("name"), "path": exe})
                app_id = name_to_app.get(pname)
                if app_id:
                    by_app[app_id].append({
                        "pid": pid,
                        "name": proc.info.get("name"),
                        "version": _extract_version_label(app_id, exe),
                        "path": exe,
                        "title": titles.get(pid, ""),
                    })
            except Exception:
                continue
    return by_app, codex_procs


# ---------------------------------------------------------------------------
# Safe section-preserving Codex config.toml parser & editor
# ---------------------------------------------------------------------------

def _read_config_text() -> str:
    if not CODEX_CONFIG_PATH.exists():
        return ""
    return CODEX_CONFIG_PATH.read_text(encoding="utf-8", errors="replace")


def parse_codex_mcp_servers(text: str | None = None) -> dict[str, dict[str, Any]]:
    if text is None:
        text = _read_config_text()
    servers: dict[str, dict[str, Any]] = {}
    current_name: str | None = None
    in_env = False

    header_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    kv_re = re.compile(r"""^\s*([A-Za-z0-9_\-"'\.]+)\s*=\s*(.+?)\s*$""")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        hm = header_re.match(raw_line)
        if hm:
            sec = hm.group(1).strip()
            current_name = None
            in_env = False
            if sec.startswith("mcp_servers."):
                rest = sec[len("mcp_servers."):]
                if rest.endswith(".env"):
                    current_name = rest[:-4].strip('"').strip("'")
                    in_env = True
                elif "." not in rest:
                    current_name = rest.strip('"').strip("'")
                    in_env = False
                if current_name and current_name not in servers:
                    servers[current_name] = {"name": current_name, "env": {}}
            continue
        if current_name:
            km = kv_re.match(raw_line)
            if km:
                k = km.group(1).strip().strip('"').strip("'")
                v = km.group(2).strip()
                if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                    v_clean: Any = v[1:-1]
                else:
                    v_clean = v
                if in_env:
                    servers[current_name]["env"][k] = v_clean
                else:
                    servers[current_name][k] = v_clean
    return servers


def _backup_codex_config() -> str | None:
    if not CODEX_CONFIG_PATH.exists():
        return None
    CODEX_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dst = CODEX_BACKUP_DIR / f"config.toml.{ts}.bak"
    shutil.copy2(CODEX_CONFIG_PATH, dst)
    baks = sorted(CODEX_BACKUP_DIR.glob("config.toml.*.bak"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in baks[20:]:
        try:
            old.unlink()
        except OSError:
            pass
    return str(dst)


def _remove_mcp_section(text: str, mcp_key: str) -> str:
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    skipping = False
    header_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    targets = {
        f"mcp_servers.{mcp_key}",
        f'mcp_servers."{mcp_key}"',
        f"mcp_servers.'{mcp_key}'",
        f"mcp_servers.{mcp_key}.env",
        f'mcp_servers."{mcp_key}".env',
        f"mcp_servers.'{mcp_key}'.env",
    }
    for line in lines:
        hm = header_re.match(line)
        if hm:
            sec = hm.group(1).strip()
            if sec in targets:
                skipping = True
                continue
            else:
                skipping = False
        if not skipping:
            out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "".join(out))


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False) if "'" in s else "'" + s + "'"


def _update_max_config(text: str, binding: dict[str, str] | None = None) -> str:
    """Update only Hub-managed keys. None preserves the current target, {} unpins."""
    cmd, args = _find_3dsmax_mcp_command()
    changes: dict[str, dict[str, str | None]] = {
        "": {"command": _toml_str(cmd), "args": "[" + ", ".join(map(_toml_str, args)) + "]"}
    }
    if binding is not None:
        changes[".env"] = {k: _toml_str(binding[k]) if k in binding else None
                           for k in ("MCP_MAX_PID", "MCP_MAX_PIPE")}

    # Preserve comments, unknown keys, other servers and existing TOML string escaping.
    header = re.compile(r"""^\s*\[\s*mcp_servers\s*\.\s*(?:"3dsmax-mcp"|'3dsmax-mcp'|3dsmax-mcp)"""
                        r'(\.env)?\s*\]\s*(?:#.*)?$')
    out = []
    seen = set()
    section = None
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*\[", line):
            match = header.fullmatch(line)
            section = (match.group(1) or "") if match else None
            out.append(line)
            if section in changes:
                if not line.endswith("\n"):
                    out.append("\n")
                out.extend(f"{k} = {v}\n" for k, v in changes[section].items() if v is not None)
                seen.add(section)
            continue
        if section in changes:
            key = re.match(r"""^\s*["']?(\w+)["']?\s*=\s*(.*)$""", line)
            if key and key[1] in changes[section]:
                if key[1] == "args" and not re.fullmatch(r"\[.*\]\s*(?:#.*)?", key[2]):
                    raise ValueError("Max args 需要单行数组，未改写配置")
                continue
            if key and key[1] == "env" and binding is not None:
                raise ValueError("Max 使用内联 env，请先改为独立 env 表，未改写配置")
        out.append(line)
    result = "".join(out)
    for suffix, items in changes.items():
        if suffix in seen:
            continue
        values = "".join(f"{k} = {v}\n" for k, v in items.items() if v is not None)
        if values:
            result = result.rstrip("\n") + f'\n\n[mcp_servers."3dsmax-mcp"{suffix}]\n' + values
    # Refuse ambiguous edits (e.g. table-like strings) when a TOML reader is available.
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            return result
    expected = tomllib.loads(text)
    entry = expected.setdefault("mcp_servers", {}).setdefault("3dsmax-mcp", {})
    entry.update(command=cmd, args=args)
    if binding is not None and ("env" in entry or binding):
        env = entry.setdefault("env", {})
        for key in changes[".env"]:
            env.pop(key, None)
        env.update(binding)
    if tomllib.loads(result) != expected:
        raise ValueError("Max 配置校验失败，未写入")
    return result


def _build_mcp_block(app_id: str, env_overrides: dict[str, str] | None = None) -> tuple[str, str]:
    env: dict[str, str] = {}
    if app_id == "3dsmax":
        cmd, args = _find_3dsmax_mcp_command()
        mcp_key = "3dsmax-mcp"
    elif app_id == "blender":
        cmd, args = _uvx_cmd(), ["mcp-for-blender"]
        mcp_key = "blender"
    elif app_id == "c4d":
        cmd, args = _npx_cmd(), ["-y", "@kumoproductions/mcp-cinema4d"]
        mcp_key = "cinema4d"
    elif app_id == "houdini":
        hb = UV_BIN_DIR / "houdinimcp-bridge.exe"
        if hb.exists():
            cmd, args = str(hb), []
        else:
            cmd, args = _uvx_cmd(), ["--from", "houdini-mcp-server", "houdinimcp-bridge"]
        mcp_key = "houdini"
    elif app_id == "rhino":
        rh = UV_BIN_DIR / "rhinomcp.exe"
        cmd, args = (str(rh), []) if rh.exists() else (_uvx_cmd(), ["rhinomcp@latest"])
        mcp_key = "rhino"
    elif app_id == "unreal":
        repo_py = HUB_DATA_DIR / "repos" / "unreal-mcp" / "Python"
        cmd, args = _uv_cmd(), ["--directory", str(repo_py), "run", "unreal_mcp_server.py"]
        mcp_key = "unreal"
    elif app_id == "sketchup":
        su = UV_BIN_DIR / "sketchup-mcp.exe"
        cmd, args = (str(su), []) if su.exists() else (_uvx_cmd(), ["sketchup-mcp"])
        mcp_key = "sketchup"
    elif app_id == "maya":
        ma = UV_BIN_DIR / "maya-mcp.exe"
        cmd, args = (str(ma), []) if ma.exists() else (_uvx_cmd(), ["--from", "git+https://github.com/science-animated/maya-mcp.git", "maya-mcp"])
        mcp_key = "maya"
    else:
        raise ValueError(f"Unknown app_id: {app_id}")

    if env_overrides:
        env.update({k: v for k, v in env_overrides.items() if v})

    header_key = f'"{mcp_key}"' if "-" in mcp_key else mcp_key
    args_toml = ", ".join(_toml_str(a) for a in args)
    lines = [
        f"\n[mcp_servers.{header_key}]\n",
        f"command = {_toml_str(cmd)}\n",
        f"args = [{args_toml}]\n",
    ]
    if env:
        lines.append(f"\n[mcp_servers.{header_key}.env]\n")
        for k, v in env.items():
            lines.append(f"{k} = {_toml_str(str(v))}\n")
    return mcp_key, "".join(lines)


# ---------------------------------------------------------------------------
# HubBackend Class
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Windows Error 448 (ERROR_UNTRUSTED_MOUNT_POINT) / Redirection Guard
# ---------------------------------------------------------------------------
# Inno Setup 6 enables ProcessRedirectionTrustPolicy (EnforceRedirectionTrust=1)
# on Setup, and Windows copies that mitigation into every child process. When the
# installer starts this client (post-install launch or /RESTARTAPPLICATIONS), the
# client inherits it, and a plain subprocess.Popen of 3ds Max passes it on again.
# 3ds Max then fails to load plug-ins that sit behind a junction / symlink made by
# a non-admin "C drive mover" (e.g. MAXtoA_2024) with DLL error 448.
#
# Measured on Windows 11 26100: a child started with subprocess.Popen,
# os.startfile/ShellExecute, "cmd /c start", COM Shell.Application.ShellExecute
# or WMI Win32_Process.Create keeps EnforceRedirectionTrust=1. Only asking the
# already running desktop explorer.exe to open the target starts it with
# EnforceRedirectionTrust=0 and with the user's normal environment (no
# PyInstaller _MEIPASS / PYTHONHOME / PATH pollution). A temporary .lnk lets us
# keep the working directory and pass arguments.

_PYI_ENV_VARS = (
    "_MEIPASS",
    "_MEIPASS2",
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_ARCHIVE_FILE",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
    "PYTHONHOME",
    "PYTHONPATH",
)


def clean_child_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Copy of the environment without PyInstaller bootloader variables.

    Also drops PATH entries that point into this frozen app's bundle directory
    (sys._MEIPASS / _internal), so a launched 3D app never picks up the client's
    bundled DLLs or Python runtime.
    """
    env = dict(os.environ if base is None else base)
    for key in list(env):
        if key in _PYI_ENV_VARS or key.upper().startswith("_PYI_"):
            env.pop(key, None)
    bundle = getattr(sys, "_MEIPASS", None)
    bundle_norm = os.path.normcase(os.path.abspath(bundle)) if bundle else None
    exe_dir = (
        os.path.normcase(os.path.abspath(Path(sys.executable).parent))
        if getattr(sys, "frozen", False)
        else None
    )
    kept: list[str] = []
    for part in env.get("PATH", "").split(os.pathsep):
        if not part:
            continue
        norm = os.path.normcase(os.path.abspath(part.strip('"')))
        if bundle_norm and (norm == bundle_norm or norm.startswith(bundle_norm.rstrip("\\/") + os.sep)):
            continue
        if exe_dir and norm == os.path.normcase(os.path.join(exe_dir, "_internal")):
            continue
        kept.append(part)
    if "PATH" in env:
        env["PATH"] = os.pathsep.join(kept)
    return env


def _quote_windows_arg(arg: str) -> str:
    if arg and not any(ch in arg for ch in ' \t"'):
        return arg
    return '"' + arg.replace('"', '\\"') + '"'


def _explorer_exe() -> str:
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
    cand = Path(windir) / "explorer.exe"
    return str(cand) if cand.exists() else "explorer.exe"


def _write_launch_shortcut(lnk: Path, target: Path, args: list[str], workdir: Path) -> bool:
    """Create a .lnk through WScript.Shell (COM in-process; nothing is launched here)."""
    arguments = " ".join(_quote_windows_arg(a) for a in args)
    script = (
        "$w = New-Object -ComObject WScript.Shell; "
        "$s = $w.CreateShortcut($env:CANS_LNK_PATH); "
        "$s.TargetPath = $env:CANS_LNK_TARGET; "
        "$s.Arguments = $env:CANS_LNK_ARGS; "
        "$s.WorkingDirectory = $env:CANS_LNK_WORKDIR; "
        "$s.WindowStyle = 1; "
        "$s.Save(); "
        "if (-not (Test-Path -LiteralPath $env:CANS_LNK_PATH)) { exit 3 }"
    )
    env = clean_child_env()
    env["CANS_LNK_PATH"] = str(lnk)
    env["CANS_LNK_TARGET"] = str(target)
    env["CANS_LNK_ARGS"] = arguments
    env["CANS_LNK_WORKDIR"] = str(workdir)
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            creationflags=_no_window_flags(),
        )
    except Exception:
        return False
    return res.returncode == 0 and lnk.exists()


def _remove_later(path: Path, delay: float = 20.0) -> None:
    def _rm() -> None:
        time.sleep(delay)
        try:
            path.unlink()
        except OSError:
            pass

    threading.Thread(target=_rm, daemon=True).start()


def launch_detached_clean(
    target: str | Path,
    args: list[str] | tuple[str, ...] = (),
    workdir: str | Path | None = None,
) -> str:
    """Start a GUI program so it does not inherit Redirection Guard or bundle env.

    Returns the method used: "explorer" (clean break via desktop Explorer) or
    "popen" (fallback with a cleaned environment; the mitigation may still be
    inherited if this process carries it). Non-Windows: plain detached Popen.
    """
    target = Path(target)
    workdir = Path(workdir) if workdir else target.parent
    args = [str(a) for a in args]
    if not IS_WINDOWS:
        subprocess.Popen(
            [str(target), *args],
            cwd=str(workdir),
            env=clean_child_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return "popen"

    try:
        launch_dir = HUB_DATA_DIR / "launch"
        launch_dir.mkdir(parents=True, exist_ok=True)
        lnk = launch_dir / f"launch-{os.getpid()}-{int(time.time() * 1000)}.lnk"
        if _write_launch_shortcut(lnk, target, args, workdir):
            # explorer.exe hands the request to the running desktop shell, which
            # opens the shortcut outside our process tree.
            subprocess.Popen(
                [_explorer_exe(), str(lnk)],
                cwd=str(workdir),
                env=clean_child_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            _remove_later(lnk)
            return "explorer"
    except Exception:
        pass

    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [str(target), *args],
        cwd=str(workdir),
        env=clean_child_env(),
        close_fds=True,
        creationflags=flags,
    )
    return "popen"



def _swarm_active(pid: int) -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.user32.FindWindowW(None, f"CansSwarm-{pid}"))
    except Exception:
        return False


def _swarm_script_dir() -> Path:
    """Directory that contains swarm_bridge.py / swarm_view.py (source tree or PyInstaller bundle)."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass))
    candidates.append(Path(__file__).resolve().parent)
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent)
        candidates.append(Path(sys.executable).resolve().parent / "_internal")
    for cand in candidates:
        if (cand / "swarm_bridge.py").is_file() and (cand / "swarm_view.py").is_file():
            return cand
    return candidates[0]


class HubBackend:
    def __init__(self) -> None:
        self.needs_codex_restart = False
        self.last_backup_path: str | None = None
        self._lock = threading.Lock()
        self.install_jobs: dict[str, dict[str, Any]] = {}
        self._swarm_lock = threading.Lock()


    def max_swarm(self, pid: int, action: str) -> dict[str, Any]:
        if type(pid) is not int or pid <= 0 or action not in ("start", "stop", "preview"):
            return {"ok": False, "error": "无效的实例或操作"}
        if not self._swarm_lock.acquire(blocking=False):
            return {"ok": False, "error": "正在切换演示模式，请稍候"}
        try:
            pipe = rf"\\.\pipe\3dsmax-mcp-pid-{pid}"
            inst = _read_max_instance_files().get(pid, {})
            if (not psutil or psutil.Process(pid).name().lower() != "3dsmax.exe"
                    or inst.get("pipe") != pipe or not _probe_named_pipe(pipe)):
                return {"ok": False, "error": "请等待目标 Max 的原生 MCP 管道就绪"}
            runtime = MAX_RUNTIME / "python.exe"
            bridge = _swarm_script_dir() / "swarm_bridge.py"
            if not runtime.is_file():
                return {"ok": False, "error": "未找到 3dsmax-mcp 官方运行时"}
            if not bridge.is_file():
                return {"ok": False, "error": "未找到 Swarm 演示脚本"}
            proc = subprocess.run(
                [str(runtime), str(bridge), action],
                env={**os.environ, "MCP_MAX_PID": str(pid), "MCP_MAX_PIPE": pipe},
                capture_output=True, timeout=25, creationflags=_no_window_flags())
            if proc.returncode or _swarm_active(pid) != (action != "stop"):
                return {"ok": False, "error": "Max 未确认切换，请检查 MAXScript 侦听器和弹窗"}
            result = {"ok": True, "message": {"start": "Swarm 已开启，等待对象变化",
                    "preview": "请切到 Max 查看多光标预览", "stop": "Swarm 已关闭"}[action]}
            return result
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Max 响应超时，请刷新查看状态"}
        except (OSError, psutil.Error) as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._swarm_lock.release()

    def _log_job(self, app_id: str, line: str, step: str | None = None) -> None:
        with self._lock:
            job = self.install_jobs.get(app_id)
            if not job:
                return
            if step:
                job["step"] = step
            if line:
                ts = datetime.datetime.now().strftime("%H:%M:%S")
                job["logs"].append(f"[{ts}] {line}")
                if len(job["logs"]) > 200:
                    job["logs"] = job["logs"][-200:]

    def _run_cmd_logged(self, app_id: str, cmd: list[str], cwd: str | None = None, timeout: int = 240) -> int:
        self._log_job(app_id, "$ " + " ".join(cmd))
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_no_window_flags(),
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                s = line.strip()
                if s:
                    self._log_job(app_id, s)
            return proc.wait(timeout=timeout)
        except Exception as e:
            self._log_job(app_id, f"命令执行异常: {e}")
            return -1

    def get_state(self, force_registry: bool = False) -> dict[str, Any]:
        reg_by_app = _scan_windows_registry(force=force_registry)
        by_app, codex_procs = _scan_processes()
        codex_servers = parse_codex_mcp_servers()
        max_plugin = _read_max_plugin_info()
        max_instance_files = _read_max_instance_files()

        max_cfg = codex_servers.get("3dsmax-mcp") or {}
        pinned_pid_raw = (max_cfg.get("env") or {}).get("MCP_MAX_PID")
        pinned_pid = int(pinned_pid_raw) if (pinned_pid_raw and str(pinned_pid_raw).isdigit()) else None

        apps_state: list[dict[str, Any]] = []
        legacy_local: dict[str, bool] = {}
        total_running = 0
        total_bridges_online = 0
        total_codex_registered = 0

        with self._lock:
            jobs_snapshot = {k: dict(v, logs=list(v.get("logs", []))) for k, v in self.install_jobs.items()}

        for item in CATALOG:
            app_id = item["id"]
            installed = _scan_installed(item, reg_by_app.get(app_id, []))
            running = by_app.get(app_id, [])
            total_running += len(running)

            mcp_key = item["mcp_key"]
            registered = mcp_key in codex_servers
            if registered:
                total_codex_registered += 1

            mcp_installed, mcp_status_note = _detect_mcp_installed(app_id, max_plugin)
            legacy_local[app_id] = mcp_installed

            bridge_online = False
            bridge_detail = "未检测到桥接"

            if app_id == "3dsmax":
                enriched_running = []
                for proc in running:
                    pid = proc["pid"]
                    inst = max_instance_files.get(pid, {})
                    pipe = inst.get("pipe") or inst.get("pipe_name") or f"\\\\.\\pipe\\3dsmax-mcp-{pid}"
                    pipe_alive = _probe_named_pipe(pipe)
                    if pipe_alive:
                        bridge_online = True
                    enriched_running.append({
                        **proc,
                        "pipe": pipe,
                        "pipe_alive": pipe_alive,
                        "claimed": bool(inst.get("claimed")),
                        "pinned": (pinned_pid == pid),
                        "swarm_active": _swarm_active(pid),
                    })
                running = enriched_running
                if bridge_online:
                    bridge_detail = "Native GUP 命名管道在线"
                elif running:
                    bridge_detail = "Max 运行中，等待插件管道就绪"
                elif max_plugin["installed"]:
                    ver = max_plugin["version"] or "已安装"
                    smin, smax = max_plugin.get("series_min"), max_plugin.get("series_max")
                    rng = f" ({smin}–{smax})" if smin and smax else ""
                    bridge_detail = f"插件 v{ver}{rng} 就绪，启动 Max 自动连"
                else:
                    bridge_detail = "尚未安装 3dsmax-mcp 插件"
            else:
                port = item["default_port"]
                if port:
                    bridge_online = _probe_tcp(port)
                    if bridge_online:
                        bridge_detail = f"TCP :{port} 桥接在线"
                    elif running:
                        bridge_detail = f"进程运行中 · 端口 :{port} 未开启"
                    else:
                        bridge_detail = f"默认端口 TCP :{port}"

            if bridge_online:
                total_bridges_online += 1

            apps_state.append({
                "id": app_id,
                "name": item["name"],
                "cn_name": item["cn_name"],
                "vendor": item["vendor"],
                "badge_color": item["badge_color"],
                "mcp_key": mcp_key,
                "repo": item["repo"],
                "repo_label": item["repo_label"],
                "license": item["license"],
                "bridge_type": item["bridge_type"],
                "default_port": item["default_port"],
                "summary": item["summary"],
                "auto_install_mode": item.get("auto_install_mode", "partial"),
                "setup_cmd": item["setup_cmd"],
                "setup_steps": item["setup_steps"],
                "installed_versions": installed,
                "running_instances": running,
                "bridge_online": bridge_online,
                "bridge_detail": bridge_detail,
                "mcp_installed": mcp_installed,
                "mcp_status_note": mcp_status_note,
                "install_job": jobs_snapshot.get(app_id),
                "codex_registered": registered,
                "codex_entry": codex_servers.get(mcp_key),
                "plugin_info": max_plugin if app_id == "3dsmax" else None,
            })

        try:
            detected = detect_mcp_installed(
                [a["id"] for a in apps_state],
                legacy_local=legacy_local,
            )
        except Exception:
            detected = {}
        for a in apps_state:
            d = detected.get(a["id"]) or {}
            sources = list(d.get("mcp_installed_sources") or [])
            if a["mcp_installed"] and "本地程序" not in sources:
                sources.append("本地程序")
            if a.get("codex_registered") and "Codex" not in sources:
                sources.insert(0, "Codex")
            a["mcp_installed_sources"] = sources
            a["mcp_local_artifacts"] = list(d.get("mcp_local_artifacts") or [])
            a["mcp_installed"] = bool(a["mcp_installed"] or sources)

        return {
            "timestamp": datetime.datetime.now().strftime("%H:%M:%S"),
            "machine": os.environ.get("COMPUTERNAME") or socket.gethostname(),
            "codex": {
                "running": len(codex_procs) > 0,
                "process_count": len(codex_procs),
                "config_path": str(CODEX_CONFIG_PATH),
                "config_exists": CODEX_CONFIG_PATH.exists(),
                "needs_restart": self.needs_codex_restart,
                "last_backup": self.last_backup_path,
                "all_servers": list(codex_servers.values()),
            },
            "summary": {
                "bridges_online": total_bridges_online,
                "running_processes": total_running,
                "codex_registered": total_codex_registered,
                "installed_apps": sum(1 for a in apps_state if a["installed_versions"]),
            },
            "pinned_max_pid": pinned_pid,
            "apps": apps_state,
        }

    def get_install_status(self, app_id: str) -> dict[str, Any]:
        with self._lock:
            job = self.install_jobs.get(app_id)
            if not job:
                return {"status": "idle", "logs": []}
            return dict(job, logs=list(job.get("logs", [])))

    def auto_install_mcp(self, app_id: str) -> dict[str, Any]:
        item = next((c for c in CATALOG if c["id"] == app_id), None)
        if not item:
            return {"ok": False, "error": f"未知软件: {app_id}"}

        with self._lock:
            cur = self.install_jobs.get(app_id)
            if cur and cur.get("status") == "running":
                return {"ok": True, "already_running": True, "message": f"{item['name']} MCP 正在安装中..."}
            self.install_jobs[app_id] = {
                "app_id": app_id,
                "app_name": item["name"],
                "status": "running",
                "step": "准备安装...",
                "logs": [],
                "note": "",
            }

        def worker() -> None:
            try:
                note = self._perform_auto_install(app_id)
                self._log_job(app_id, "正在写入 Codex config.toml...", step="写入 Codex 配置")
                t_res = self.toggle_mcp(app_id, True)
                if not t_res.get("ok"):
                    raise RuntimeError(f"写入 Codex 配置失败: {t_res.get('error')}")
                self._log_job(app_id, f"已完成！{note}", step="安装完成")
                with self._lock:
                    self.install_jobs[app_id]["status"] = "done"
                    self.install_jobs[app_id]["note"] = note
            except Exception as e:
                self._log_job(app_id, f"安装失败: {e}", step="安装失败")
                with self._lock:
                    self.install_jobs[app_id]["status"] = "error"
                    self.install_jobs[app_id]["note"] = str(e)

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "message": f"开始自动安装 {item['name']} MCP..."}

    def _perform_auto_install(self, app_id: str) -> str:
        HUB_DATA_DIR.mkdir(parents=True, exist_ok=True)
        uv = _uv_cmd()
        uvx = _uvx_cmd()
        git = _git_cmd()

        if app_id == "3dsmax":
            pinfo = _read_max_plugin_info()
            if pinfo.get("installed") and pinfo.get("version") == "2.2.0":
                self._log_job(app_id, "检测到 3dsmax-mcp v2.2.0 已安装（支持 2023–2027），跳过重复下载。", step="已安装 v2.2.0")
                cmd, args = _find_3dsmax_mcp_command()
                return f"已检测到 GUP v2.2.0。Codex 启动命令：{cmd} {' '.join(args)}。重启后需实测连接。"
            self._log_job(app_id, "检查 3ds Max 目录是否存在旧版手动安装的 mcp_bridge.gup 残留...", step="检查旧版插件残留")
            cleaned_legacy = _cleanup_legacy_max_mcp_plugins(
                log_fn=lambda msg: self._log_job(app_id, msg)
            )
            if cleaned_legacy:
                self._log_job(app_id, f"已自动备份并清理 {len(cleaned_legacy)} 个旧版 mcp_bridge.gup 插件，继续安装 v2.2.0。")
            setup_exe = HUB_DATA_DIR / "3dsmax-mcp-2.2.0-Setup.exe"
            url = "https://github.com/cl0nazepamm/3dsmax-mcp/releases/download/v2.2.0/3dsmax-mcp-2.2.0-Setup.exe"
            self._log_job(app_id, f"下载 {url} ...", step="下载 v2.2.0 安装包")
            urllib.request.urlretrieve(url, setup_exe)
            self._log_job(app_id, f"下载完成 ({setup_exe.stat().st_size // 1024 // 1024} MB)，静默安装中...", step="静默安装插件")
            log_dir = HUB_DATA_DIR / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            setup_log = log_dir / f"3dsmax-mcp-setup-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
            running_max = _running_3dsmax_pids()
            if running_max:
                self._log_job(app_id, "提示：检测到 3ds Max 正在运行 (PID " + ", ".join(str(x) for x in running_max)
                              + ")，3dsmax-mcp 安装程序要求先关闭 3ds Max，否则会以退出码 7 中断。")
            rc = self._run_cmd_logged(app_id, [
                str(setup_exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
                "/CLOSEAPPLICATIONS", f"/LOG={setup_log}",
            ])
            if rc != 0:
                detail = explain_inno_failure(rc, setup_log)
                legacy_from_log = extract_legacy_plugin_path(read_inno_log(setup_log))
                if legacy_from_log:
                    self._log_job(app_id, f"安装日志指出存在旧版手动安装插件残留：{legacy_from_log}，请备份并删除该文件后重试。")
                if running_max:
                    detail += " 当前仍在运行的 3ds Max PID：" + ", ".join(str(x) for x in running_max) + "。"
                for piece in detail.split(" | "):
                    self._log_job(app_id, piece)
                raise RuntimeError(detail)
            return "3dsmax-mcp v2.2.0 安装完成并接入 Codex，重启 Codex 后打开 3ds Max 即可连接。"

        if app_id == "blender":
            self._log_job(app_id, "通过 uvx 安装 Blender 插件...", step="安装 mcp-for-blender 插件")
            rc = self._run_cmd_logged(app_id, [uvx, "mcp-for-blender", "install-addon"])
            if rc != 0:
                raise RuntimeError(f"uvx mcp-for-blender install-addon 失败 (exit {rc})")
            return "Blender 插件已安装并接入 Codex。请在 Blender 中确认启用 Add-ons -> MCP for Blender，重启 Codex 生效。"

        if app_id == "houdini":
            self._log_job(app_id, "安装 houdini-mcp-server 工具...", step="安装 houdini-mcp-server")
            rc = self._run_cmd_logged(app_id, [uv, "tool", "install", "houdini-mcp-server", "--force"])
            if rc != 0:
                raise RuntimeError(f"uv tool install houdini-mcp-server 失败 (exit {rc})")
            inst_exe = UV_BIN_DIR / "houdinimcp-install.exe"
            if inst_exe.exists():
                self._log_job(app_id, "部署 Houdini 插件到本机 Houdini...", step="部署 Houdini 插件")
                self._run_cmd_logged(app_id, [str(inst_exe), "--yes"])
            return "Houdini MCP 服务端与插件已安装并接入 Codex，重启 Houdini 与 Codex 即可使用。"

        if app_id == "sketchup":
            self._log_job(app_id, "安装 sketchup-mcp Python 服务端...", step="安装 sketchup-mcp")
            rc = self._run_cmd_logged(app_id, [uv, "tool", "install", "sketchup-mcp", "--force"])
            if rc != 0:
                raise RuntimeError(f"uv tool install sketchup-mcp 失败 (exit {rc})")
            ext_dir = HUB_DATA_DIR / "extensions" / "sketchup-mcp"
            self._log_job(app_id, "拉取 SketchUp Ruby 扩展源码...", step="下载 Ruby 扩展")
            if ext_dir.exists():
                self._run_cmd_logged(app_id, [git, "-C", str(ext_dir), "pull", "--ff-only"])
            else:
                ext_dir.parent.mkdir(parents=True, exist_ok=True)
                rc2 = self._run_cmd_logged(app_id, [git, "clone", "--depth", "1", "https://github.com/mhyrr/sketchup-mcp.git", str(ext_dir)])
                if rc2 != 0:
                    raise RuntimeError(f"拉取 mhyrr/sketchup-mcp 失败 (exit {rc2})")
            # Auto-deploy su_mcp.rb + su_mcp/ into every detected SketchUp Plugins folder
            src_root = ext_dir / "su_mcp"
            deployed = []
            su_appdata = APPDATA / "SketchUp"
            if src_root.exists() and su_appdata.exists():
                for ver_dir in sorted(su_appdata.glob("SketchUp *")):
                    plugins_dir = ver_dir / "SketchUp" / "Plugins"
                    if plugins_dir.exists():
                        if (src_root / "su_mcp.rb").exists():
                            shutil.copy2(src_root / "su_mcp.rb", plugins_dir / "su_mcp.rb")
                        if (src_root / "su_mcp").is_dir():
                            shutil.copytree(src_root / "su_mcp", plugins_dir / "su_mcp", dirs_exist_ok=True)
                        deployed.append(ver_dir.name)
            if deployed:
                self._log_job(app_id, f"已自动部署 Ruby 扩展到: {', '.join(deployed)}")
                return f"已安装 sketchup-mcp 并部署 Ruby 扩展到 {', '.join(deployed)}。重启 SketchUp 后点击 Extensions -> SketchupMCP -> Start Server，并重启 Codex。"
            return f"已安装 sketchup-mcp 服务端，Ruby 扩展位于 {ext_dir}\\su_mcp（打开一次 SketchUp 生成 Plugins 目录后重装即可自动拷入）。"

        if app_id == "c4d":
            plg_dir = HUB_DATA_DIR / "plugins" / "mcp-cinema4d"
            self._log_job(app_id, "拉取 kumoproductions/mcp-cinema4d 插件与源码...", step="下载 C4D 插件")
            if plg_dir.exists():
                self._run_cmd_logged(app_id, [git, "-C", str(plg_dir), "pull", "--ff-only"])
            else:
                plg_dir.parent.mkdir(parents=True, exist_ok=True)
                rc = self._run_cmd_logged(app_id, [git, "clone", "--depth", "1", "https://github.com/kumoproductions/mcp-cinema4d.git", str(plg_dir)])
                if rc != 0:
                    raise RuntimeError(f"拉取 mcp-cinema4d 失败 (exit {rc})")
            self._log_job(app_id, "预热 @kumoproductions/mcp-cinema4d npm 包...", step="预热 npm 包")
            self._run_cmd_logged(
                app_id,
                [_npx_cmd(), "-y", "--package=@kumoproductions/mcp-cinema4d", "node", "-e", "console.log('mcp-cinema4d cached')"],
                timeout=120,
            )
            return f"已预热 npm 服务端并下载 C4D 插件到 {plg_dir}，同时写入 Codex 配置。请将插件目录放入 Cinema 4D plugins 文件夹并重启 Codex。"

        if app_id == "rhino":
            self._log_job(app_id, "安装 rhinomcp 服务端...", step="安装 rhinomcp")
            rc = self._run_cmd_logged(app_id, [uv, "tool", "install", "rhinomcp", "--force"])
            if rc != 0:
                raise RuntimeError(f"uv tool install rhinomcp 失败 (exit {rc})")
            return "rhinomcp 服务端已安装并接入 Codex。请在 Rhino 8 命令行运行 PackageManager 安装 RhinoMCP 后执行 mcpstart。"

        if app_id == "unreal":
            repo_dir = HUB_DATA_DIR / "repos" / "unreal-mcp"
            self._log_job(app_id, "拉取 chongdashu/unreal-mcp 仓库...", step="克隆 unreal-mcp")
            if repo_dir.exists():
                self._run_cmd_logged(app_id, [git, "-C", str(repo_dir), "pull", "--ff-only"])
            else:
                repo_dir.parent.mkdir(parents=True, exist_ok=True)
                rc = self._run_cmd_logged(app_id, [git, "clone", "--depth", "1", "https://github.com/chongdashu/unreal-mcp.git", str(repo_dir)])
                if rc != 0:
                    raise RuntimeError(f"拉取 unreal-mcp 失败 (exit {rc})")
            py_dir = repo_dir / "Python"
            if (py_dir / "pyproject.toml").exists():
                self._log_job(app_id, "同步 Python MCP 依赖 (uv sync)...", step="同步 Python 依赖")
                self._run_cmd_logged(app_id, [uv, "sync"], cwd=str(py_dir))
            return f"unreal-mcp 已安装并接入 Codex。请将 {repo_dir}\\MCPGameProject\\Plugins\\UnrealMCP 复制到你的 UE 工程 Plugins 目录中启用。"

        if app_id == "maya":
            self._log_job(app_id, "安装 science-animated/maya-mcp...", step="安装 maya-mcp")
            rc = self._run_cmd_logged(app_id, [uv, "tool", "install", "git+https://github.com/science-animated/maya-mcp", "--force"])
            if rc != 0:
                raise RuntimeError(f"uv tool install maya-mcp 失败 (exit {rc})")
            ext_dir = HUB_DATA_DIR / "extensions" / "maya-mcp"
            self._log_job(app_id, "拉取 maya_mcp_handlers.py 与 userSetup.py...", step="下载 Maya 脚本")
            if ext_dir.exists():
                self._run_cmd_logged(app_id, [git, "-C", str(ext_dir), "pull", "--ff-only"])
            else:
                ext_dir.parent.mkdir(parents=True, exist_ok=True)
                rc2 = self._run_cmd_logged(
                    app_id,
                    [git, "clone", "--depth", "1", "https://github.com/science-animated/maya-mcp.git", str(ext_dir)],
                )
                if rc2 != 0:
                    raise RuntimeError(f"拉取 science-animated/maya-mcp 失败 (exit {rc2})")
            maya_scripts = USER_HOME / "Documents" / "maya" / "scripts"
            if maya_scripts.exists():
                handler_src = ext_dir / "maya_mcp_handlers.py"
                if handler_src.is_file():
                    handler_dst = maya_scripts / "maya_mcp_handlers.py"
                    shutil.copy2(handler_src, handler_dst)
                    self._log_job(app_id, f"已自动部署 Maya 处理脚本: {handler_dst}")
                us = maya_scripts / "userSetup.py"
                snippet = (
                    "\n# Added by 3D MCP Hub\n"
                    "import maya.cmds as cmds\n"
                    "import maya.utils\n"
                    "def _cans_open_maya_mcp_port():\n"
                    "    if not cmds.commandPort(':9877', query=True):\n"
                    "        cmds.commandPort(name=':9877', sourceType='python')\n"
                    "maya.utils.executeDeferred(_cans_open_maya_mcp_port)\n"
                )
                cur_txt = us.read_text(encoding="utf-8", errors="ignore") if us.exists() else ""
                if ":9877" not in cur_txt:
                    us.write_text(cur_txt + snippet, encoding="utf-8")
                    self._log_job(app_id, f"已自动写入延迟自启端口脚本: {us}")
                return "maya-mcp 已安装，已部署 maya_mcp_handlers.py 与延迟自启 userSetup.py，并接入 Codex（打开 Maya 并重启 Codex 即可连接 :9877）。"
            return (
                f"maya-mcp 已安装并接入 Codex。尚未检测到 Maya scripts 目录，"
                f"请将 {ext_dir}\\maya_mcp_handlers.py 与 userSetup.py 复制到 %USERPROFILE%\\Documents\\maya\\scripts\\ 后启动 Maya (:9877)。"
            )

        raise ValueError(f"不支持自动安装: {app_id}")

    def toggle_mcp(self, app_id: str, enable: bool) -> dict[str, Any]:
        try:
            item = next((c for c in CATALOG if c["id"] == app_id), None)
            if not item:
                return {"ok": False, "error": f"未知软件: {app_id}"}

            if app_id == "unreal" and enable:
                ue_server = HUB_DATA_DIR / "repos" / "unreal-mcp" / "Python" / "unreal_mcp_server.py"
                if not ue_server.is_file():
                    return {
                        "ok": False,
                        "error": "Unreal Engine MCP 需先点击「一键安装 MCP」克隆仓库并同步 Python 依赖后，再接入 Codex。",
                    }

            text = _read_config_text()
            backup = _backup_codex_config()
            if backup:
                self.last_backup_path = backup

            mcp_key = item["mcp_key"]
            if app_id == "3dsmax" and enable:
                new_text = _update_max_config(text)
            else:
                new_text = _remove_mcp_section(text, mcp_key)
                if enable:
                    _, block = _build_mcp_block(app_id)
                    new_text = new_text.rstrip() + "\n" + block
            CODEX_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CODEX_CONFIG_PATH.write_text(new_text, encoding="utf-8")
            self.needs_codex_restart = True
            return {
                "ok": True,
                "enabled": enable,
                "mcp_key": mcp_key,
                "backup": backup,
                "message": f"已{'接入' if enable else '断开'} {item['name']} MCP（重启 Codex 后生效）",
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def pin_max_instance(self, pid: int | None, pipe: str | None = None) -> dict[str, Any]:
        try:
            text = _read_config_text()
            backup = _backup_codex_config()
            if backup:
                self.last_backup_path = backup

            env_overrides: dict[str, str] = {}
            if pid:
                env_overrides["MCP_MAX_PID"] = str(pid)
                if pipe:
                    env_overrides["MCP_MAX_PIPE"] = pipe
            new_text = _update_max_config(text, env_overrides)
            CODEX_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CODEX_CONFIG_PATH.write_text(new_text, encoding="utf-8")
            self.needs_codex_restart = True
            msg = f"已锁定目标 3ds Max PID={pid}（重启 Codex 生效）" if pid else "已切换为自动连接模式"
            return {"ok": True, "message": msg, "backup": backup}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def launch_app(self, exe_path: str) -> dict[str, Any]:
        try:
            p = Path(exe_path)
            if not p.exists():
                return {"ok": False, "error": f"找不到可执行文件: {exe_path}"}
            # Launch through desktop Explorer on Windows so 3ds Max / other 3D apps
            # do not inherit Redirection Guard (Windows DLL error 448) or the
            # PyInstaller environment from this client.
            method = launch_detached_clean(p, [], p.parent)
            return {"ok": True, "message": f"正在启动 {p.parent.name}...", "launch_method": method}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def run_setup_in_terminal(self, app_id: str) -> dict[str, Any]:
        return self.auto_install_mcp(app_id)

    def open_config_file(self) -> dict[str, Any]:
        try:
            if IS_WINDOWS and CODEX_CONFIG_PATH.exists():
                launch_detached_clean(CODEX_CONFIG_PATH, [], CODEX_CONFIG_PATH.parent)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def open_url(self, url: str) -> dict[str, Any]:
        if IS_WINDOWS and isinstance(url, str) and url.lower().startswith(("http://", "https://")):
            try:
                # Desktop Explorer opens the default browser outside our process tree.
                subprocess.Popen(
                    [_explorer_exe(), url],
                    env=clean_child_env(),
                    close_fds=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return {"ok": True}
            except Exception:
                pass
        import webbrowser
        webbrowser.open(url)
        return {"ok": True}
