"""Thread-safe in-memory event log ring buffer, sanitization, and state diff trackers."""
from __future__ import annotations

from collections import deque
import datetime
import html
import re
import threading
import time
from typing import Any

VALID_LEVELS = ("INFO", "OK", "WARN", "ERR")
VALID_SOURCES = ("HUB", "BRIDGE", "MAX", "SKILLS", "CODEX", "INSTALL", "UI")
CLIENT_ALLOWED_SOURCES = ("UI", "HUB", "SKILLS", "CODEX", "MAX", "BRIDGE")

_WS_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]+")
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}")
_GHP_TOKEN_RE = re.compile(r"\bghp_[A-Za-z0-9]{10,}")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[_\-]?key)\s*([:=])\s*\S+"
)
_AUTH_HDR_RE = re.compile(r"(?i)\b(authorization\s*[:=]\s*)(?!Bearer\s+\*\*\*)(\S+)")


def sanitize_message(message: str, max_len: int = 500, escape_html: bool = False) -> str:
    text = _WS_CTRL_RE.sub(" ", str(message)).strip()
    text = _BEARER_RE.sub("Bearer ***", text)
    text = _SK_TOKEN_RE.sub("sk-***", text)
    text = _GHP_TOKEN_RE.sub("ghp_***", text)
    text = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _AUTH_HDR_RE.sub(lambda m: f"{m.group(1)}***", text)
    if max_len > 0 and len(text) > max_len:
        text = text[: max_len - 1] + "…"
    if escape_html:
        text = html.escape(text, quote=False)
    return text


class EventLog:
    """Thread-safe ring buffer for real-time console events."""

    def __init__(self, max_entries: int = 500) -> None:
        self._max_entries = max(1, int(max_entries))
        self._entries: deque[dict[str, Any]] = deque(maxlen=self._max_entries)
        self._seq = 0
        self._generation = 0
        self._lock = threading.Lock()

    def append(
        self,
        level: str,
        source: str,
        message: str,
        *,
        escape_html: bool = False,
        max_len: int = 500,
    ) -> dict[str, Any] | None:
        lvl = str(level or "INFO").strip().upper()
        if lvl not in VALID_LEVELS:
            lvl = "INFO"
        src = str(source or "HUB").strip().upper()
        if src not in VALID_SOURCES:
            src = "HUB"
        clean = sanitize_message(message, max_len=max_len, escape_html=escape_html)
        if not clean:
            return None
        now = datetime.datetime.now().astimezone()
        with self._lock:
            self._seq += 1
            entry = {
                "seq": self._seq,
                "time": now.strftime("%H:%M:%S"),
                "iso": now.isoformat(timespec="seconds"),
                "level": lvl,
                "source": src,
                "message": clean,
            }
            self._entries.append(entry)
            return dict(entry)

    def append_client(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("请求体必须为 JSON 对象")
        raw_level = payload.get("level", "INFO")
        if not isinstance(raw_level, str):
            raise ValueError("日志级别无效")
        lvl = raw_level.strip().upper()
        if lvl not in VALID_LEVELS:
            raise ValueError(f"不支持的日志级别: {raw_level}")

        raw_source = payload.get("source", "UI")
        if not isinstance(raw_source, str):
            raise ValueError("日志来源无效")
        src = raw_source.strip().upper()
        if src not in CLIENT_ALLOWED_SOURCES:
            raise ValueError(f"不支持的日志来源: {raw_source}")

        raw_msg = payload.get("message")
        if not isinstance(raw_msg, str) or not raw_msg.strip():
            raise ValueError("日志消息不能为空")

        entry = self.append(lvl, src, raw_msg, escape_html=True, max_len=240)
        if entry is None:
            raise ValueError("日志消息不能为空")
        return {"ok": True, "entry": entry}

    def query(self, since: int = 0, limit: int | None = None) -> dict[str, Any]:
        try:
            since_seq = max(0, int(since))
        except (TypeError, ValueError):
            since_seq = 0
        with self._lock:
            items = [dict(e) for e in self._entries if e["seq"] > since_seq]
            if limit is not None and limit > 0 and len(items) > limit:
                items = items[-limit:]
            return {
                "ok": True,
                "entries": items,
                "latest_seq": self._seq,
                "total": len(self._entries),
                "max_entries": self._max_entries,
                "generation": self._generation,
            }

    def clear(self) -> dict[str, Any]:
        with self._lock:
            self._entries.clear()
            self._generation += 1
            return {
                "ok": True,
                "latest_seq": self._seq,
                "total": 0,
                "generation": self._generation,
            }


class StateDiffTracker:
    """Logs initial state snapshot and subsequent meaningful changes only."""

    def __init__(self, event_log: EventLog) -> None:
        self._log = event_log
        self._lock = threading.Lock()
        self._prev: dict[str, Any] | None = None

    def record_state(self, state: dict[str, Any] | None, force: bool = False) -> None:
        if not isinstance(state, dict):
            return
        apps = state.get("apps")
        if not isinstance(apps, list):
            return

        summary = state.get("summary") or {}
        codex = state.get("codex") or {}
        bridges_online = int(summary.get("bridges_online", 0))
        running_processes = int(summary.get("running_processes", 0))
        codex_registered = int(summary.get("codex_registered", 0))
        installed_apps = int(summary.get("installed_apps", 0))
        codex_running = bool(codex.get("running", False))
        codex_proc_count = int(codex.get("process_count", 0))
        config_exists = bool(codex.get("config_exists", False))
        config_path = str(codex.get("config_path") or "")
        all_servers = codex.get("all_servers") or []
        pinned_max_pid = state.get("pinned_max_pid")

        app_map: dict[str, dict[str, Any]] = {}
        installed_names: list[str] = []
        for app in apps:
            if not isinstance(app, dict):
                continue
            app_id = str(app.get("id") or "")
            if not app_id:
                continue
            running_cnt = len(app.get("running_instances") or [])
            installed_cnt = len(app.get("installed_versions") or [])
            if installed_cnt > 0:
                installed_names.append(str(app.get("name") or app_id))
            app_map[app_id] = {
                "name": str(app.get("name") or app_id),
                "bridge_online": bool(app.get("bridge_online", False)),
                "bridge_detail": str(app.get("bridge_detail") or ""),
                "running_cnt": running_cnt,
                "installed_cnt": installed_cnt,
                "plugin_info": app.get("plugin_info") or {},
            }

        snapshot = {
            "bridges_online": bridges_online,
            "running_processes": running_processes,
            "codex_registered": codex_registered,
            "installed_apps": installed_apps,
            "codex_running": codex_running,
            "codex_proc_count": codex_proc_count,
            "pinned_max_pid": pinned_max_pid,
            "apps": app_map,
        }

        with self._lock:
            prev = self._prev
            self._prev = snapshot

        if prev is None:
            names_note = f"（{'、'.join(installed_names[:6])}{' 等' if len(installed_names) > 6 else ''}）" if installed_names else ""
            self._log.append(
                "OK" if installed_apps > 0 else "INFO",
                "HUB",
                f"初始扫描完成：识别 {installed_apps} 款三维软件{names_note}，运行中进程 {running_processes} 个，桥接在线 {bridges_online} 个",
            )
            max_info = app_map.get("3dsmax")
            if max_info is not None:
                pinfo = max_info.get("plugin_info") or {}
                if pinfo.get("installed"):
                    ver = pinfo.get("version") or "?"
                    plugin_note = f"原生插件 v{ver} 已装"
                else:
                    plugin_note = "原生插件未安装"
                pin_note = f"，目标锁定 PID {pinned_max_pid}" if pinned_max_pid else ""
                detail = f" · {max_info['bridge_detail']}" if max_info["bridge_detail"] else ""
                self._log.append(
                    "OK" if max_info["bridge_online"] else "INFO",
                    "MAX",
                    f"3ds Max 状态探测：{plugin_note}，已装版本 {max_info['installed_cnt']} 个，运行实例 {max_info['running_cnt']} 个{pin_note}{detail}",
                )
            client_note = f"Codex 运行中 ({codex_proc_count})" if codex_running else "Codex 未运行"
            if config_exists:
                self._log.append(
                    "OK",
                    "CODEX",
                    f"Codex 配置只读检查：已读取 config.toml（共 {len(all_servers)} 项 MCP，其中 3D MCP {codex_registered} 项） · {client_note}",
                )
            else:
                path_note = f"（{config_path}）" if config_path else ""
                self._log.append(
                    "INFO",
                    "CODEX",
                    f"Codex 配置只读检查：未检测到 config.toml{path_note} · {client_note}",
                )
            return

        if force:
            self._log.append(
                "INFO",
                "HUB",
                f"已执行强制刷新：识别 {installed_apps} 款三维软件，运行中进程 {running_processes} 个，桥接在线 {bridges_online} 个，Codex 已接入 {codex_registered} 项",
            )

        if bridges_online != prev["bridges_online"]:
            self._log.append(
                "OK" if bridges_online > prev["bridges_online"] else "WARN",
                "BRIDGE",
                f"桥接在线数变化：{prev['bridges_online']} → {bridges_online}",
            )
        if running_processes != prev["running_processes"]:
            self._log.append(
                "INFO",
                "HUB",
                f"运行中三维进程数变化：{prev['running_processes']} → {running_processes}",
            )
        if codex_registered != prev["codex_registered"]:
            self._log.append(
                "INFO",
                "CODEX",
                f"Codex 已接入 3D MCP 数变化：{prev['codex_registered']} → {codex_registered}",
            )
        if installed_apps != prev["installed_apps"]:
            self._log.append(
                "INFO",
                "HUB",
                f"本机识别三维软件数变化：{prev['installed_apps']} → {installed_apps}",
            )
        if codex_running != prev["codex_running"]:
            self._log.append(
                "OK" if codex_running else "WARN",
                "CODEX",
                f"Codex 客户端已{'启动' if codex_running else '退出'}" + (f"（进程数 {codex_proc_count}）" if codex_running else ""),
            )
        if pinned_max_pid != prev["pinned_max_pid"]:
            msg = f"3ds Max 目标实例已切换：PID {pinned_max_pid}" if pinned_max_pid else "3ds Max 目标锁定已解除，恢复自动连接"
            self._log.append("INFO", "MAX", msg)

        prev_apps = prev["apps"]
        for app_id, cur in app_map.items():
            old = prev_apps.get(app_id)
            if not old:
                continue
            src = "MAX" if app_id == "3dsmax" else "BRIDGE"
            if cur["bridge_online"] != old["bridge_online"]:
                if cur["bridge_online"]:
                    detail = f"（{cur['bridge_detail']}）" if cur["bridge_detail"] else ""
                    self._log.append("OK", src, f"{cur['name']} 桥接已上线{detail}")
                else:
                    self._log.append("WARN", src, f"{cur['name']} 桥接已离线")
            if cur["running_cnt"] != old["running_cnt"]:
                proc_src = "MAX" if app_id == "3dsmax" else "HUB"
                self._log.append(
                    "INFO",
                    proc_src,
                    f"{cur['name']} 运行实例数变化：{old['running_cnt']} → {cur['running_cnt']}",
                )


class SkillsLogTracker:
    """Records real outcomes returned by skills_store.handle()."""

    def __init__(self, event_log: EventLog) -> None:
        self._log = event_log
        self._lock = threading.Lock()
        self._last_status_msg: str | None = None
        self._last_status_ts = 0.0

    def record(self, action: str, payload: dict[str, Any] | None, res: dict[str, Any] | None) -> None:
        res = res if isinstance(res, dict) else {}
        payload = payload if isinstance(payload, dict) else {}
        ok = bool(res.get("ok"))

        if not ok:
            err = res.get("error") or "未知错误"
            self._log.append("ERR", "SKILLS", f"Skills {action} 失败：{err}")
            return

        if action == "sync":
            status_text = str(res.get("status") or "已完成同步")
            source_mode = str(res.get("source_mode") or "")
            pkg_count = len(res.get("packages") or [])
            level = "OK" if source_mode == "synced" else "WARN"
            self._log.append(level, "SKILLS", f"Skills 同步结果：{status_text}（{pkg_count} 个可用包）")
            return

        if action == "status":
            targets = res.get("targets") or {}
            parts: list[str] = []
            warn = False
            for key, label in (("codex", "Codex"), ("agents", "通用 Agents")):
                info = targets.get(key)
                if not isinstance(info, dict):
                    continue
                if info.get("integrity") == "corrupt_manifest":
                    parts.append(f"{label}: 清单异常")
                    warn = True
                elif not info.get("installed"):
                    parts.append(f"{label}: 未安装")
                else:
                    ver = info.get("version") or "?"
                    integrity = info.get("integrity") or "ok"
                    h = info.get("health") or {}
                    if integrity != "ok" or (h and not h.get("ok", True)):
                        parts.append(f"{label}: v{ver} 检查异常")
                        warn = True
                    else:
                        parts.append(f"{label}: v{ver} 正常")
            cfg_note = ""
            codex_info = targets.get("codex") or {}
            cfg = (codex_info.get("health") or {}).get("config_toml") or {}
            if cfg:
                cfg_note = " · config.toml 只读正常" if cfg.get("readable", True) else " · config.toml 不可读"
            msg = f"Skills 状态校验：{' / '.join(parts) if parts else '已完成'}{cfg_note}"
            # Suppress consecutive identical status lines (startup calls status twice:
            # once directly and once after sync). Log again only when the status text
            # changes or when the user explicitly clicks 「校验状态」 (manual=true).
            manual = payload.get("manual") is True
            with self._lock:
                if not manual and msg == self._last_status_msg:
                    return
                self._last_status_msg = msg
                self._last_status_ts = time.monotonic()
            self._log.append("WARN" if warn else "INFO", "SKILLS", msg)
            return

        if action == "download":
            path = res.get("path") or ""
            self._log.append("OK", "SKILLS", f"Skills ZIP 已校验并下载：{path}" if path else "Skills ZIP 已校验并下载")
            return

        if action == "install":
            msg = res.get("message") or f"已安装 Skills 到 {payload.get('target', 'codex')}"
            level = "WARN" if res.get("config_toml_untouched") is False else "OK"
            self._log.append(level, "SKILLS", f"Skills 安装：{msg}")
            return

        if action == "uninstall":
            msg = res.get("message") or f"已卸载 {payload.get('target', 'codex')} 受管 Skills"
            self._log.append("OK", "SKILLS", f"Skills 卸载：{msg}")
            return

        if action == "open-folder":
            msg = res.get("message") or res.get("path") or "已请求打开 Skills 目录"
            self._log.append("INFO", "SKILLS", f"打开目录：{msg}")
            return

        if action == "open-site":
            msg = res.get("message") or res.get("url") or "已请求打开 Skills 官网"
            self._log.append("INFO", "SKILLS", f"打开官网：{msg}")
            return

        self._log.append("INFO", "SKILLS", f"Skills {action} 已完成")
