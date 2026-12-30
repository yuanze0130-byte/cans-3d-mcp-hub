#!/usr/bin/env python3
"""
Read-only MCP "installed" detection for 罐头 · 3D MCP Hub.

Inspects AI client config files (Codex config.toml, Cursor mcp.json, Claude Desktop
config, ~/.claude.json) and local MCP artifacts. Every file access here is
read-only ("r"/"rb"); nothing is created, modified or deleted.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

IS_WINDOWS = sys.platform == "win32"

# Distinctive markers per DCC. Matched (case-insensitive) against the server key,
# command, args, url and cwd of each configured MCP server.
MARKERS: dict[str, list[str]] = {
    "3dsmax": ["3dsmax-mcp", "3dsmax_mcp", "maxmcp"],
    "blender": ["mcp-for-blender", "blender-mcp", "blender_mcp", "blendermcp"],
    "c4d": ["mcp-cinema4d", "cinema4d-mcp", "cinema4d_mcp", "c4d-mcp"],
    "houdini": ["houdini-mcp", "houdinimcp", "houdini_mcp"],
    "rhino": ["rhinomcp", "rhino-mcp", "rhino_mcp"],
    "unreal": ["unreal-mcp", "unrealmcp", "unreal_mcp", "unrealmcpp"],
    "sketchup": ["sketchup-mcp", "sketchup_mcp", "sketchupc"],
    "maya": ["maya-mcp", "maya_mcp", "mayamcp"],
}
# Server keys that are generic but used by this hub's own Codex writer.
KEY_ALIASES: dict[str, set[str]] = {
    "3dsmax": {"3dsmax-mcp", "3dsmax"},
    "blender": {"blender", "blender-mcp", "mcp-for-blender"},
    "c4d": {"cinema4d", "c4d", "mcp-cinema4d"},
    "houdini": {"houdini", "houdini-mcp"},
    "rhino": {"rhino", "rhinomcp"},
    "unreal": {"unreal", "unreal-mcp"},
    "sketchup": {"sketchup", "sketchup-mcp"},
    "maya": {"maya", "maya-mcp"},
}


def default_paths() -> dict[str, Any]:
    home = Path(os.environ.get("USERPROFILE") or os.path.expanduser("~"))
    local = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    appdata = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
    return {
        "home": home,
        "local": local,
        "appdata": appdata,
        "codex": home / ".codex" / "config.toml",
        "cursor": home / ".cursor" / "mcp.json",
        "claude": [
            appdata / "Claude" / "claude_desktop_config.json",
            home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",
            home / ".config" / "Claude" / "claude_desktop_config.json",
            home / ".claude.json",
        ],
    }


def _read_text(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _entry_text(name: str, entry: Any) -> str:
    parts = [str(name)]
    if isinstance(entry, dict):
        for key in ("command", "url", "cwd"):
            if entry.get(key):
                parts.append(str(entry[key]))
        args = entry.get("args")
        if isinstance(args, list):
            parts.extend(str(a) for a in args)
        elif args:
            parts.append(str(args))
    return " ".join(parts).lower().replace("\\\\", "\\")


def _parse_toml_servers(text: str) -> dict[str, dict[str, Any]]:
    try:
        import tomllib  # Python 3.11+
        data = tomllib.loads(text)
        servers = data.get("mcp_servers") or {}
        return {str(k): (v if isinstance(v, dict) else {}) for k, v in servers.items()} if isinstance(servers, dict) else {}
    except Exception:
        pass
    # Minimal fallback parser (also used when tomllib rejects the file).
    servers: dict[str, dict[str, Any]] = {}
    current: str | None = None
    header_re = re.compile(r'''^\s*\[mcp_servers\.(?:"([^"]+)"|'([^']+)'|([^\.\]]+))\]\s*$''')
    kv_re = re.compile(r"^\s*([A-Za-z0-9_\-]+)\s*=\s*(.+?)\s*$")
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            m = header_re.match(line)
            current = next((g for g in m.groups() if g), None).strip() if m else None
            if current is not None:
                servers.setdefault(current, {})
            continue
        if current is None or not s or s.startswith("#"):
            continue
        km = kv_re.match(line)
        if not km:
            continue
        key, val = km.group(1), km.group(2)
        if val.startswith("["):
            servers[current][key] = [a.strip().strip('"').strip("'") for a in val.strip("[]").split(",") if a.strip()]
        else:
            servers[current][key] = val.strip('"').strip("'")
    return servers


def _parse_json_servers(text: str) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    out: dict[str, dict[str, Any]] = {}

    def collect(obj: Any) -> None:
        if not isinstance(obj, dict):
            return
        for key in ("mcpServers", "mcp_servers", "servers"):
            servers = obj.get(key)
            if isinstance(servers, dict):
                for name, entry in servers.items():
                    out.setdefault(str(name), entry if isinstance(entry, dict) else {})
        projects = obj.get("projects")
        if isinstance(projects, dict):
            for proj in projects.values():
                collect(proj)

    collect(data)
    return out


def _match_app(app_id: str, name: str, entry: dict[str, Any]) -> bool:
    if isinstance(entry, dict) and entry.get("enabled") is False:
        return False
    if name.strip().lower() in KEY_ALIASES.get(app_id, set()):
        return True
    blob = _entry_text(name, entry)
    return any(marker in blob for marker in MARKERS.get(app_id, []))


def read_client_configs(paths: dict[str, Any] | None = None) -> list[tuple[str, dict[str, dict[str, Any]]]]:
    """Return [(client_label, servers)] for every readable AI client config."""
    p = paths or default_paths()
    found: list[tuple[str, dict[str, dict[str, Any]]]] = []
    codex_text = _read_text(Path(p["codex"]))
    if codex_text is not None:
        found.append(("Codex", _parse_toml_servers(codex_text)))
    cursor_text = _read_text(Path(p["cursor"]))
    if cursor_text is not None:
        found.append(("Cursor", _parse_json_servers(cursor_text)))
    claude_servers: dict[str, dict[str, Any]] = {}
    claude_seen = False
    for cp in p.get("claude", []):
        text = _read_text(Path(cp))
        if text is None:
            continue
        claude_seen = True
        for k, v in _parse_json_servers(text).items():
            claude_servers.setdefault(k, v)
    if claude_seen:
        found.append(("Claude", claude_servers))
    return found


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _glob(base: Path, pattern: str) -> bool:
    try:
        return base.is_dir() and next(base.glob(pattern), None) is not None
    except OSError:
        return False


def _registry_has_3dsmax_mcp() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import winreg  # type: ignore
    except ImportError:
        return False
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for root, sub in roots:
        try:
            with winreg.OpenKey(root, sub, 0, winreg.KEY_READ) as key:
                i = 0
                while True:
                    try:
                        name = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    i += 1
                    if "3dsmax-mcp" in name.lower() or "3ds max mcp" in name.lower():
                        return True
                    try:
                        with winreg.OpenKey(key, name, 0, winreg.KEY_READ) as sk:
                            disp = str(winreg.QueryValueEx(sk, "DisplayName")[0]).lower()
                            if "3dsmax-mcp" in disp or "3ds max mcp" in disp:
                                return True
                    except OSError:
                        continue
        except OSError:
            continue
    return False


def detect_local_artifacts(app_id: str, paths: dict[str, Any] | None = None, check_registry: bool = True) -> list[str]:
    """Return human-readable local artifact hits (empty if none)."""
    p = paths or default_paths()
    home, local, appdata = Path(p["home"]), Path(p["local"]), Path(p["appdata"])
    hub = local / "3D-MCP-Hub"
    uv_bin = home / ".local" / "bin"
    uv_tools = appdata / "uv" / "tools"
    pf = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files")
    pdata = Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")
    hits: list[str] = []

    def hit(cond: bool, label: str) -> None:
        if cond:
            hits.append(label)

    if app_id == "3dsmax":
        hit(_exists(pdata / "Autodesk" / "ApplicationPlugins" / "3dsmax-mcp" / "PackageContents.xml"), "GUP 插件")
        runtime = pf / "3dsmax-mcp" / "runtime"
        hit(_exists(runtime / "Lib" / "site-packages" / "maxmcp" / "server.py"), "官方运行时")
        hit(_exists(pf / "3dsmax-mcp"), "Program Files\\3dsmax-mcp")
        hit(_exists(local / "3dsmax-mcp" / "3dsmax-mcp.exe") or _exists(local / "Programs" / "3dsmax-mcp"), "本地程序目录")
        hit(_exists(uv_bin / "3dsmax-mcp.exe") or _exists(uv_bin / "3dsmax-mcp"), "uv 工具")
        if check_registry and not hits:
            hit(_registry_has_3dsmax_mcp(), "卸载注册表")
    elif app_id == "blender":
        hit(_glob(appdata / "Blender Foundation" / "Blender", "*/scripts/addons/*blender*mcp*")
            or _glob(appdata / "Blender Foundation" / "Blender", "*/scripts/addons/mcp_for_blender*")
            or _glob(home / ".config" / "blender", "*/scripts/addons/*blender*mcp*"), "Blender 插件")
        hit(_exists(uv_bin / "mcp-for-blender.exe") or _exists(uv_tools / "mcp-for-blender"), "uv 工具")
    elif app_id == "houdini":
        hit(any(_exists(uv_bin / n) for n in ("houdinimcp-bridge.exe", "houdinimcp-install.exe", "houdini-mcp-server.exe"))
            or _exists(uv_tools / "houdini-mcp-server"), "uv 工具")
    elif app_id == "sketchup":
        hit(_glob(appdata / "SketchUp", "SketchUp */SketchUp/Plugins/su_mcp.rb"), "Ruby 扩展")
        hit(_exists(uv_bin / "sketchup-mcp.exe") or _exists(uv_tools / "sketchup-mcp"), "uv 工具")
        hit(_exists(hub / "extensions" / "sketchup-mcp"), "扩展源码已下载")
    elif app_id == "c4d":
        hit(_exists(hub / "plugins" / "mcp-cinema4d"), "插件文件已下载")
    elif app_id == "rhino":
        hit(_exists(uv_bin / "rhinomcp.exe") or _exists(uv_tools / "rhinomcp"), "uv 工具")
    elif app_id == "unreal":
        hit(_exists(hub / "repos" / "unreal-mcp"), "仓库已下载")
    elif app_id == "maya":
        hit(_exists(uv_bin / "maya-mcp.exe") or _exists(uv_tools / "maya-mcp"), "uv 工具")
        hit(_exists(hub / "extensions" / "maya-mcp"), "脚本源码已下载")
        hit(_exists(home / "Documents" / "maya" / "scripts" / "maya_mcp_handlers.py"), "Maya 脚本已部署")
    return hits


def detect_mcp_installed(
    app_ids: list[str],
    paths: dict[str, Any] | None = None,
    legacy_local: dict[str, bool] | None = None,
    check_registry: bool = True,
) -> dict[str, dict[str, Any]]:
    """Per-DCC read-only detection.

    Returns {app_id: {"mcp_installed": bool, "mcp_installed_sources": [..], "mcp_local_artifacts": [..]}}.
    Sources are client labels ("Codex", "Cursor", "Claude") and/or "本地程序".
    """
    p = paths or default_paths()
    configs = read_client_configs(p)
    result: dict[str, dict[str, Any]] = {}
    for app_id in app_ids:
        sources: list[str] = []
        for label, servers in configs:
            if any(_match_app(app_id, name, entry) for name, entry in servers.items()):
                sources.append(label)
        artifacts = detect_local_artifacts(app_id, p, check_registry=check_registry)
        if artifacts or (legacy_local or {}).get(app_id):
            sources.append("本地程序")
        result[app_id] = {
            "mcp_installed": bool(sources),
            "mcp_installed_sources": sources,
            "mcp_local_artifacts": artifacts,
        }
    return result
