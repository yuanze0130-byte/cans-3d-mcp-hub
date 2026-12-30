#!/usr/bin/env python3
"""Diagnostics for Inno Setup based MCP installers (e.g. 3dsmax-mcp Setup.exe)."""
from __future__ import annotations

import re
from pathlib import Path

INNO_EXIT_CODES: dict[int, str] = {
    0: "安装成功",
    1: "安装程序初始化失败",
    2: "安装在开始前被取消",
    3: "准备进入安装阶段时发生致命错误",
    4: "实际安装过程中发生致命错误",
    5: "安装过程中被取消",
    6: "安装进程被强制终止",
    7: "准备安装阶段中断，通常是旧版手动安装插件残留、3ds Max 正在运行占用文件，或未检测到受支持的 3ds Max 路径",
    8: "准备安装阶段中断，且需要重启后才能继续",
}

_KEY_RE = re.compile(
    r"(PrepareToInstall failed|InitializeSetup|old manually installed plugin|mcp_bridge\.gup|"
    r"remove that old copy|failed|failure|error|错误|失败|abort|"
    r"close|关闭|not enough|disk space|access is denied|permission denied|"
    r"requires administrator|must be logged in as an administrator|管理员|denied|拒绝|"
    r"in use|being used by|占用|not found|未找到|unsupported|不支持|exception)",
    re.IGNORECASE,
)
_NOISE_RE = re.compile(
    r"(Need to restart Windows|Deinitializing Setup|Log closed|Log opened|"
    r"^Setup commandline:|^User privileges:)",
    re.IGNORECASE,
)
_META_LINE_RE = re.compile(r"^(Setup commandline:|User privileges:)", re.IGNORECASE)
_LEGACY_PLUGIN_RE = re.compile(
    r'''old manually installed plugin exists at\s+([^\r\n]+?\.gup)(?=[\s.,;!?"']|$)''',
    re.IGNORECASE,
)
_MCP_BRIDGE_PATH_RE = re.compile(
    r'''([A-Za-z]:\\[^\r\n"'|]+?mcp_bridge\.gup|/[^\r\n"'|]+?mcp_bridge\.gup)''',
    re.IGNORECASE,
)
_PREPARE_FAILED_RE = re.compile(r"PrepareToInstall failed:\s*(.+)", re.IGNORECASE)
_RUNNING_MCP_RE = re.compile(
    r"(3dsmax-mcp|maxmcp).*(still running|is running|in use|being used|locked|close\s+3dsmax-mcp|占用|正在运行)|"
    r"(close|terminate|stop)\s+.*(3dsmax-mcp|maxmcp)",
    re.IGNORECASE,
)


def read_inno_log(log_path: str | Path | None, max_lines: int = 4000) -> list[str]:
    if not log_path:
        return []
    p = Path(log_path)
    try:
        if not p.is_file():
            return []
        raw = p.read_bytes()
    except OSError:
        return []
    for enc in ("utf-8-sig", "utf-16", "gbk"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    return text.splitlines()[-max_lines:]


def _strip_ts(line: str) -> str:
    return re.sub(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+\s+", "", line.strip())


def extract_key_lines(lines: list[str], limit: int = 8) -> list[str]:
    keys: list[str] = []
    prev_was_key = False
    for line in lines:
        s = _strip_ts(line)
        if not s:
            continue
        if _NOISE_RE.search(s):
            prev_was_key = False
            continue
        # Continuation lines of a message box are indented in the raw log.
        if _KEY_RE.search(s) or (prev_was_key and line.startswith("                          ")):
            if s not in keys:
                keys.append(s)
            prev_was_key = True
        else:
            prev_was_key = False
    return keys[-limit:]


def extract_legacy_plugin_path(lines: list[str]) -> str | None:
    """Return the exact legacy plugin path reported by Inno Setup, if any."""
    for raw in lines:
        s = _strip_ts(raw)
        if _META_LINE_RE.match(s):
            continue
        m = _LEGACY_PLUGIN_RE.search(s)
        if m:
            return m.group(1).strip()
    for raw in lines:
        s = _strip_ts(raw)
        if _META_LINE_RE.match(s):
            continue
        m = _MCP_BRIDGE_PATH_RE.search(s)
        if m:
            return m.group(1).strip()
    return None


def _specific_hint(rc: int, key_lines: list[str]) -> str | None:
    diag_lines = [l for l in key_lines if not _META_LINE_RE.match(l.strip())]
    blob = " ".join(diag_lines)
    blob_l = blob.lower()

    # 1. Legacy manually installed mcp_bridge.gup (MUST be checked first!)
    legacy_path = extract_legacy_plugin_path(diag_lines)
    if (
        legacy_path
        or "old manually installed plugin" in blob_l
        or "remove that old copy" in blob_l
        or "mcp_bridge.gup" in blob_l
    ):
        if legacy_path:
            return (
                f"检测到旧版手动安装的插件残留：{legacy_path}，"
                "安装包为避免重复加载中止了安装。请先备份并删除该文件后重试。"
            )
        return (
            "检测到旧版手动安装的 mcp_bridge.gup 插件残留，"
            "安装包为避免重复加载中止了安装。请先备份并删除该旧文件后重试。"
        )

    # 2. 3ds Max currently running
    if "close 3ds max" in blob_l or "关闭 3ds max" in blob_l:
        return "安装日志显示：需要先关闭 3ds Max（安装程序不会自动关闭它）。请保存并关闭所有 3ds Max 窗口后，再点击「一键安装 MCP」重试。"

    # 3. Legacy 3dsmax-mcp process actually running / file locked
    if any(_RUNNING_MCP_RE.search(l) for l in diag_lines):
        return "安装日志显示：旧版 3dsmax-mcp 进程仍在运行或文件被占用。请退出 Codex / 结束 3dsmax-mcp 进程后重试。"

    # 4. Disk space
    if "not enough" in blob_l or "disk space" in blob_l:
        return "安装日志显示：磁盘空间不足，请清理磁盘后重试。"

    # 5. Permission / elevation failure (never match "User privileges: Administrative")
    if (
        "access is denied" in blob_l
        or "permission denied" in blob_l
        or "requires administrator" in blob_l
        or "must be logged in as an administrator" in blob_l
        or "管理员权限" in blob_l
    ):
        return "安装日志显示：权限不足，请以管理员身份运行客户端后重试。"

    # 6. Missing supported 3ds Max installation
    if (
        "no supported" in blob_l
        or "3ds max is not installed" in blob_l
        or ("3ds max" in blob_l and ("not found" in blob_l or "unsupported" in blob_l))
    ):
        return "安装日志显示：未检测到受支持的 3ds Max 安装路径（需 3ds Max 2023–2027）。"

    # 7. Any other explicit PrepareToInstall failure reason
    for l in diag_lines:
        m = _PREPARE_FAILED_RE.search(l)
        if m:
            return f"安装前置检查未通过：{m.group(1).strip()}"

    if rc == 7:
        return "建议：保存并关闭 3ds Max 与 Codex（释放 3dsmax-mcp 占用的文件），检查 3ds Max plugins 目录是否存在旧版 mcp_bridge.gup 残留，确认已安装受支持的 3ds Max（2023–2027），然后重新安装。"
    return None


def explain_inno_failure(rc: int, log_path: str | Path | None, tail: int = 6) -> str:
    """Build a clear Chinese explanation for a failed Inno Setup run."""
    meaning = INNO_EXIT_CODES.get(rc, "未知错误")
    lines = read_inno_log(log_path)
    keys = extract_key_lines(lines)
    parts = [f"Setup.exe 返回退出码 {rc}（{meaning}）。"]
    hint = _specific_hint(rc, keys)
    if hint:
        parts.append(hint)
    if keys:
        parts.append("安装日志关键信息：" + " | ".join(keys))
    elif lines:
        tail_lines = [_strip_ts(l) for l in lines if l.strip()][-tail:]
        parts.append("安装日志末尾：" + " | ".join(tail_lines))
    else:
        parts.append("未能读取安装日志。")
    if log_path:
        parts.append(f"完整日志：{log_path}")
    return " ".join(parts)
