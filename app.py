#!/usr/bin/env python3
"""
罐头 · 3D MCP Hub — Native Windows Desktop & System Tray App
Built with pywebview (Edge WebView2) + pystray, matching cans.xiaozestudio.top.
"""
from __future__ import annotations

import argparse
import datetime
import http.server
import json
import os
import socketserver
import sys
import threading
import traceback
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from event_log import EventLog, SkillsLogTracker, StateDiffTracker
from hub_backend import CATALOG, HubBackend
import skills_store
from updater import APP_VERSION, Updater

# PyInstaller-safe: _MEIPASS is the bundle dir when frozen (--onedir/_internal or --onefile).
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
UI_DIR = BASE_DIR / "ui"
_APP_NAMES = {item["id"]: item["name"] for item in CATALOG}


class _LoggedBackend:
    """Wraps HubBackend actions and install logs into the shared EventLog without modifying hub_backend.py."""

    def __init__(self, backend: HubBackend, event_log: EventLog, state_tracker: StateDiffTracker) -> None:
        self._backend = backend
        self._log = event_log
        self._state_tracker = state_tracker
        self._install_hook_lock = threading.Lock()
        self._hook_install_logger()

    def _hook_install_logger(self) -> None:
        orig_log_job = getattr(self._backend, "_log_job", None)
        if not callable(orig_log_job):
            return
        with self._install_hook_lock:
            if getattr(self._backend, "_event_log_hooked", False):
                return

            def wrapped_log_job(app_id: str, line: str, step: str | None = None) -> None:
                orig_log_job(app_id, line, step=step)
                text = (line or "").strip()
                if not text:
                    return
                app_name = _APP_NAMES.get(app_id, app_id)
                if "安装失败" in text or "异常" in text or "失败 (" in text:
                    level = "ERR"
                elif text.startswith("已完成！"):
                    level = "OK"
                else:
                    level = "INFO"
                self._log.append(level, "INSTALL", f"[{app_name}] {text}")

            self._backend._log_job = wrapped_log_job
            self._backend._event_log_hooked = True

    def get_state(self, force_registry: bool = False):
        data = self._backend.get_state(force_registry=force_registry)
        self._state_tracker.record_state(data, force=force_registry)
        return data

    def toggle_mcp(self, app_id: str, enable: bool):
        res = self._backend.toggle_mcp(app_id, enable)
        name = _APP_NAMES.get(app_id, app_id)
        if res.get("ok"):
            self._log.append("OK", "CODEX", res.get("message") or f"已{'接入' if enable else '断开'} {name} MCP")
        else:
            self._log.append("ERR", "CODEX", f"{'接入' if enable else '断开'} {name} MCP 失败：{res.get('error') or '未知错误'}")
        return res

    def auto_install_mcp(self, app_id: str):
        res = self._backend.auto_install_mcp(app_id)
        name = _APP_NAMES.get(app_id, app_id)
        if res.get("ok"):
            if not res.get("already_running"):
                self._log.append("INFO", "INSTALL", res.get("message") or f"开始自动安装 {name} MCP...")
        else:
            self._log.append("ERR", "INSTALL", f"启动 {name} MCP 自动安装失败：{res.get('error') or '未知错误'}")
        return res

    def get_install_status(self, app_id: str):
        return self._backend.get_install_status(app_id)

    def pin_max_instance(self, pid, pipe=None):
        res = self._backend.pin_max_instance(pid, pipe)
        if res.get("ok"):
            self._log.append("INFO", "MAX", res.get("message") or "已更新 3ds Max 目标实例绑定")
        else:
            self._log.append("ERR", "MAX", f"3ds Max 目标绑定失败：{res.get('error') or '未知错误'}")
        return res


    def max_swarm(self, pid, action):
        res = self._backend.max_swarm(pid, action)
        if res.get("ok"):
            self._log.append("OK", "SWARM", res.get("message") or f"Swarm {action}")
        else:
            self._log.append("ERR", "SWARM", f"Swarm {action} 失败：{res.get('error') or '未知错误'}")
        return res


    def launch_app(self, exe_path: str):
        res = self._backend.launch_app(exe_path)
        if res.get("ok"):
            self._log.append("INFO", "HUB", res.get("message") or f"正在启动 {exe_path}")
        else:
            self._log.append("ERR", "HUB", f"启动软件失败：{res.get('error') or '未知错误'}")
        return res

    def open_config_file(self):
        res = self._backend.open_config_file()
        if res.get("ok"):
            self._log.append("INFO", "CODEX", "已请求打开 Codex config.toml")
        else:
            self._log.append("ERR", "CODEX", f"打开 config.toml 失败：{res.get('error') or '未知错误'}")
        return res

    def open_url(self, url: str):
        res = self._backend.open_url(url)
        if res.get("ok"):
            self._log.append("INFO", "HUB", f"已打开外部链接：{url}")
        else:
            self._log.append("ERR", "HUB", f"打开链接失败：{res.get('error') or '未知错误'}")
        return res

APP_USER_MODEL_ID = "CansStudio.3DMCPHub"
ICON_SMALL = 0
ICON_BIG = 1


def _startup_error_log_path() -> Path:
    """Return %LOCALAPPDATA%\\3D-MCP-Hub\\startup-error.log (computed dynamically)."""
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        base = Path(local_appdata)
    else:
        user_home = Path(os.environ.get("USERPROFILE") or os.path.expanduser("~"))
        base = user_home / "AppData" / "Local"
    return base / "3D-MCP-Hub" / "startup-error.log"


def _log_startup_error(exc: BaseException | None = None) -> Path | None:
    """Append an unhandled startup traceback to startup-error.log. Never raises."""
    try:
        log_path = _startup_error_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        if exc is not None:
            tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        else:
            tb = traceback.format_exc()
        entry = f"[{ts}] v{APP_VERSION} unhandled startup error:\n{tb}\n"
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(entry)
        return log_path
    except Exception:
        return None


def _icon_path() -> Path:
    """Locate cans-mcp.ico (bundle root first, then next to app.py)."""
    for cand in (BASE_DIR / "cans-mcp.ico", Path(__file__).resolve().parent / "cans-mcp.ico"):
        if cand.is_file():
            return cand
    return BASE_DIR / "cans-mcp.ico"


def set_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Give the process an explicit AppUserModelID so the taskbar groups/uses our icon (Windows only)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        fn = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [ctypes.c_wchar_p]
        fn.restype = ctypes.c_long
        return int(fn(app_id)) == 0
    except Exception:
        return False


def _find_window_hwnd(window) -> int:
    """Best-effort HWND lookup by window title without touching WinForms UI objects."""
    if sys.platform != "win32" or window is None:
        return 0
    try:
        title = getattr(window, "title", None)
        if not isinstance(title, str) or not title:
            return 0
        import ctypes

        find_window = ctypes.windll.user32.FindWindowW
        find_window.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        find_window.restype = ctypes.c_void_p
        hwnd = find_window(None, title)
        return int(hwnd or 0)
    except Exception:
        return 0


def apply_window_icon(window, icon_path: Path | None = None) -> bool:
    """Apply cans-mcp.ico asynchronously via PostMessageW(WM_SETICON). Never blocks or raises."""
    if sys.platform != "win32" or window is None:
        return False
    try:
        path = Path(icon_path) if icon_path else _icon_path()
        if not path.is_file():
            return False
        hwnd = _find_window_hwnd(window)
        if not hwnd:
            return False
        import ctypes

        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.PostMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_size_t,
        ]
        user32.PostMessageW.restype = ctypes.c_int

        IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x10, 0x0080
        small = user32.LoadImageW(None, str(path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        big = user32.LoadImageW(None, str(path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        posted = False
        if small:
            posted = bool(user32.PostMessageW(hwnd, WM_SETICON, ICON_SMALL, int(small))) or posted
        if big:
            posted = bool(user32.PostMessageW(hwnd, WM_SETICON, ICON_BIG, int(big))) or posted
        return posted
    except Exception:
        return False


def hook_window_icon(window, retries: int = 5, delay: float = 0.4) -> None:
    """Apply the icon when the window is shown, retrying briefly if the HWND is not ready yet."""
    if sys.platform != "win32" or window is None:
        return

    def attempt(left: int = retries) -> None:
        try:
            if not apply_window_icon(window) and left > 0:
                timer = threading.Timer(delay, attempt, args=(left - 1,))
                timer.daemon = True
                timer.start()
        except Exception:
            pass

    try:
        window.events.shown += lambda *a: attempt()
    except Exception:
        pass


def _create_tray_icon_image():
    from PIL import Image, ImageDraw

    ico_path = _icon_path()
    png_path = UI_DIR / "cans-mcp-nano3.png"
    for candidate in (png_path, ico_path):
        if candidate.exists():
            try:
                with Image.open(candidate) as raw:
                    return raw.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            except Exception:
                pass

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 60, 60], radius=16, fill="#FC7C08", outline="#111111", width=4)
    d.polygon([(32, 16), (48, 25), (32, 34), (16, 25)], fill="#FFFFFF", outline="#111111")
    d.polygon([(16, 25), (32, 34), (32, 50), (16, 41)], fill="#089CFC", outline="#111111")
    d.polygon([(48, 25), (32, 34), (32, 50), (48, 41)], fill="#FFF5EB", outline="#111111")
    return img


def _start_http_server(
    backend: HubBackend | None,
    port: int = 0,
    demo_state: dict | None = None,
    event_log: EventLog | None = None,
):
    log = event_log if event_log is not None else EventLog()
    state_tracker = StateDiffTracker(log)
    skills_tracker = SkillsLogTracker(log)
    logged_backend = (
        backend
        if isinstance(backend, _LoggedBackend) or backend is None
        else _LoggedBackend(backend, log, state_tracker)
    )

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(UI_DIR), **kwargs)

        def log_message(self, format, *args):
            return

        def _send_json(self, data: dict, status: int = 200, no_store: bool = False) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if no_store:
                self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _is_trusted_json_post(self) -> bool:
            expected_origin = f"http://127.0.0.1:{self.server.server_address[1]}"
            return (
                self.headers.get("Origin") == expected_origin
                and self.headers.get_content_type() == "application/json"
            )

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/api/state":
                qs = parse_qs(parsed.query)
                force = "1" in qs.get("force", [])
                if demo_state is not None:
                    data = demo_state
                    state_tracker.record_state(data, force=force)
                else:
                    data = logged_backend.get_state(force_registry=force)
                self._send_json(data, status=200, no_store=True)
                return
            if parsed.path == "/api/app/version":
                self._send_json({"version": APP_VERSION}, status=200, no_store=True)
                return
            if parsed.path == "/api/app/update-check":
                qs = parse_qs(parsed.query)
                force = "1" in qs.get("force", [])
                self._send_json(updater.check(force=force), status=200, no_store=True)
                return
            if parsed.path == "/api/app/update-status":
                self._send_json(updater.status(), status=200, no_store=True)
                return
            if parsed.path == "/api/logs":
                qs = parse_qs(parsed.query)
                since_raw = qs.get("since", ["0"])[0]
                try:
                    since = max(0, int(since_raw))
                except (TypeError, ValueError):
                    since = 0
                self._send_json(log.query(since=since), status=200, no_store=True)
                return
            super().do_GET()

        def do_POST(self):
            skills_routes = {
                "/api/skills/sync",
                "/api/skills/download",
                "/api/skills/status",
                "/api/skills/install",
                "/api/skills/uninstall",
                "/api/skills/open-folder",
                "/api/skills/open-site",
            }
            if self.path in skills_routes:
                if not self._is_trusted_json_post():
                    self.send_error(403)
                    return
                action = self.path.split("/")[-1]
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                payload = None
                try:
                    payload = json.loads(raw or "{}")
                    if not isinstance(payload, dict):
                        raise ValueError("请求体必须为 JSON 对象")
                    res = skills_store.handle(action, payload)
                except (ValueError, OSError) as exc:
                    res = {"ok": False, "error": str(exc)}
                skills_tracker.record(action, payload if isinstance(payload, dict) else None, res)
                self._send_json(res, status=200, no_store=True)
                return

            if self.path == "/api/app/update-install":
                if not self._is_trusted_json_post():
                    self.send_error(403)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                try:
                    payload = json.loads(raw or "{}")
                    if not isinstance(payload, dict):
                        raise ValueError("请求体必须为 JSON 对象")
                except (json.JSONDecodeError, ValueError) as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400, no_store=True)
                    return
                url = payload.get("installer_url")
                res = updater.start_install(str(url) if url else None)
                self._send_json(res, status=200 if res.get("ok") else 400, no_store=True)
                return

            if self.path == "/api/logs/clear":
                if not self._is_trusted_json_post():
                    self.send_error(403)
                    return
                res = log.clear()
                self._send_json(res, status=200, no_store=True)
                return

            if self.path == "/api/logs/client":
                if not self._is_trusted_json_post():
                    self.send_error(403)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                try:
                    payload = json.loads(raw or "{}")
                    res = log.append_client(payload)
                except (json.JSONDecodeError, ValueError) as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400, no_store=True)
                    return
                self._send_json(res, status=200, no_store=True)
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            try:
                payload = json.loads(raw or "{}")
            except json.JSONDecodeError:
                self._send_json({"ok": False, "error": "JSON 格式无效"}, status=400)
                return
            if self.path == "/api/toggle":
                res = logged_backend.toggle_mcp(payload.get("app_id", ""), bool(payload.get("enable")))
            elif self.path == "/api/auto-install":
                res = logged_backend.auto_install_mcp(payload.get("app_id", ""))
            elif self.path == "/api/install-status":
                res = logged_backend.get_install_status(payload.get("app_id", ""))
            elif self.path == "/api/max-swarm":
                res = logged_backend.max_swarm(payload.get("pid"), payload.get("action"))
            elif self.path == "/api/pin":
                res = logged_backend.pin_max_instance(payload.get("pid"), payload.get("pipe"))
            elif self.path == "/api/launch":
                res = logged_backend.launch_app(payload.get("path", ""))
            elif self.path == "/api/open-config":
                res = logged_backend.open_config_file()
            elif self.path == "/api/open-url":
                res = logged_backend.open_url(payload.get("url", ""))
            else:
                res = {"ok": False, "error": "Unknown endpoint"}
            self._send_json(res, status=200)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    actual_port = httpd.server_address[1]
    httpd.event_log = log
    log.append("INFO", "HUB", f"本地控制台服务已启动，监听 http://127.0.0.1:{actual_port}（客户端 v{APP_VERSION}）")
    updater = Updater(log=lambda level, msg: log.append(level, "UPDATE", msg))
    httpd.updater = updater
    try:
        if demo_state is not None:
            state_tracker.record_state(demo_state, force=False)
        elif logged_backend is not None:
            logged_backend.get_state(force_registry=False)
    except Exception as exc:
        log.append("WARN", "HUB", f"初始状态探测失败：{exc}")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, actual_port


def _run_main() -> None:
    parser = argparse.ArgumentParser(description="罐头 · 3D MCP Hub")
    parser.add_argument("--web", action="store_true", help="Run in local browser mode instead of pywebview")
    parser.add_argument("--preview-port", type=int, default=0, help="Serve UI on fixed port for headless screenshot")
    parser.add_argument("--demo-json", type=str, default="", help="Optional JSON file for screenshot preview")
    args = parser.parse_args()

    event_log = EventLog()
    state_tracker = StateDiffTracker(event_log)
    backend = _LoggedBackend(HubBackend(), event_log, state_tracker)

    if args.preview_port:
        demo = json.loads(Path(args.demo_json).read_text(encoding="utf-8")) if args.demo_json else None
        httpd, port = _start_http_server(backend, port=args.preview_port, demo_state=demo, event_log=event_log)
        if sys.stdout is not None:  # windowed (console=False) frozen exe has no stdout
            try:
                print(f"Preview server listening on http://127.0.0.1:{port}", flush=True)
            except Exception:
                pass
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            httpd.shutdown()
        return

    httpd, port = _start_http_server(backend, port=0, event_log=event_log)
    url = f"http://127.0.0.1:{port}/index.html"

    if args.web:
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            httpd.shutdown()
        return

    try:
        import webview
    except ImportError:
        webbrowser.open(url)
        threading.Event().wait()
        return

    try:
        set_app_user_model_id()
    except Exception:
        pass
    window = webview.create_window(
        title="罐头 · 3D MCP Hub",
        url=url,
        js_api=backend,
        width=1180,
        height=820,
        min_size=(940, 640),
        background_color="#FFFFFF",
    )

    tray_icon = None
    quitting = {"value": False}

    def on_closing():
        if quitting["value"]:
            return True
        if tray_icon is not None:
            window.hide()
            return False
        return True

    window.events.closing += on_closing
    try:
        hook_window_icon(window)
    except Exception:
        pass

    def start_tray():
        nonlocal tray_icon
        try:
            import pystray
            from pystray import MenuItem as item

            def show_window(_icon=None, _item=None):
                window.show()
                try:
                    window.restore()
                except Exception:
                    pass

            def quit_app(icon, _item=None):
                quitting["value"] = True
                icon.stop()
                window.destroy()

            tray_icon = pystray.Icon(
                "3D-MCP-Hub",
                _create_tray_icon_image(),
                "罐头 · 3D MCP Hub",
                menu=pystray.Menu(
                    item("打开 3D MCP Hub", show_window, default=True),
                    item("退出", quit_app),
                ),
            )
            tray_icon.run()
        except Exception:
            tray_icon = None

    threading.Thread(target=start_tray, daemon=True).start()
    webview.start(debug=False)
    httpd.shutdown()


def main() -> None:
    try:
        _run_main()
    except Exception as exc:
        _log_startup_error(exc)
        raise


if __name__ == "__main__":
    main()
