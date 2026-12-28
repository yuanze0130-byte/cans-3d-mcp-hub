#!/usr/bin/env python3
"""
罐头 · 3D MCP Hub — Native Windows Desktop & System Tray App
Built with pywebview (Edge WebView2) + pystray, matching cans.xiaozestudio.top.
"""
from __future__ import annotations

import argparse
import http.server
import json
import socketserver
import threading
import webbrowser
from pathlib import Path

from hub_backend import HubBackend

BASE_DIR = Path(__file__).resolve().parent
UI_DIR = BASE_DIR / "ui"


def _create_tray_icon_image():
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 60, 60], radius=16, fill="#FC7C08", outline="#111111", width=4)
    d.polygon([(32, 16), (48, 25), (32, 34), (16, 25)], fill="#FFFFFF", outline="#111111")
    d.polygon([(16, 25), (32, 34), (32, 50), (16, 41)], fill="#089CFC", outline="#111111")
    d.polygon([(48, 25), (32, 34), (32, 50), (48, 41)], fill="#FFF5EB", outline="#111111")
    return img


def _start_http_server(backend: HubBackend, port: int = 0, demo_state: dict | None = None):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(UI_DIR), **kwargs)

        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path.startswith("/api/state"):
                force = "force=1" in self.path
                data = demo_state if demo_state is not None else backend.get_state(force_registry=force)
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            payload = json.loads(raw or "{}")
            if self.path == "/api/toggle":
                res = backend.toggle_mcp(payload.get("app_id", ""), bool(payload.get("enable")))
            elif self.path == "/api/auto-install":
                res = backend.auto_install_mcp(payload.get("app_id", ""))
            elif self.path == "/api/install-status":
                res = backend.get_install_status(payload.get("app_id", ""))
            elif self.path == "/api/pin":
                res = backend.pin_max_instance(payload.get("pid"), payload.get("pipe"))
            elif self.path == "/api/launch":
                res = backend.launch_app(payload.get("path", ""))
            elif self.path == "/api/open-config":
                res = backend.open_config_file()
            elif self.path == "/api/open-url":
                res = backend.open_url(payload.get("url", ""))
            else:
                res = {"ok": False, "error": "Unknown endpoint"}
            body = json.dumps(res, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = socketserver.TCPServer(("127.0.0.1", port), Handler)
    actual_port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, actual_port


def main() -> None:
    parser = argparse.ArgumentParser(description="罐头 · 3D MCP Hub")
    parser.add_argument("--web", action="store_true", help="Run in local browser mode instead of pywebview")
    parser.add_argument("--preview-port", type=int, default=0, help="Serve UI on fixed port for headless screenshot")
    parser.add_argument("--demo-json", type=str, default="", help="Optional JSON file for screenshot preview")
    args = parser.parse_args()

    backend = HubBackend()

    if args.preview_port:
        demo = json.loads(Path(args.demo_json).read_text(encoding="utf-8")) if args.demo_json else None
        httpd, port = _start_http_server(backend, port=args.preview_port, demo_state=demo)
        print(f"Preview server listening on http://127.0.0.1:{port}", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            httpd.shutdown()
        return

    httpd, port = _start_http_server(backend, port=0)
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


if __name__ == "__main__":
    main()
