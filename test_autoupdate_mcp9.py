import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import updater
from updater import Updater, is_allowed_installer_url, is_newer, parse_latest_json, parse_semver, verify_sha256
import mcp_detect
from inno_diagnostics import explain_inno_failure, extract_key_lines, extract_legacy_plugin_path

INSTALLER = b"MZ fake installer payload for tests" * 100
INSTALLER_SHA = hashlib.sha256(INSTALLER).hexdigest()


class SemverTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_semver("0.3.0"), (0, 3, 0, 0))
        self.assertEqual(parse_semver("v1.2"), (1, 2, 0, 0))
        self.assertEqual(parse_semver("2.2.0-beta.1"), (2, 2, 0, 0))
        self.assertIsNone(parse_semver("abc"))
        self.assertIsNone(parse_semver(None))

    def test_compare(self):
        self.assertTrue(is_newer("0.3.1", "0.3.0"))
        self.assertTrue(is_newer("0.10.0", "0.9.9"))
        self.assertTrue(is_newer("1.0.0", "0.99.99"))
        self.assertFalse(is_newer("0.3.0", "0.3.0"))
        self.assertFalse(is_newer("0.2.9", "0.3.0"))
        self.assertFalse(is_newer("bad", "0.3.0"))


class LatestJsonTests(unittest.TestCase):
    def good(self, **kw):
        d = {
            "version": "0.3.0",
            "installer_url": "https://cans.mcp.xiaozestudio.top/downloads/Cans-3D-MCP-Hub-Setup.exe",
            "sha256": INSTALLER_SHA,
            "size_bytes": len(INSTALLER),
            "notes": "说明",
        }
        d.update(kw)
        return d

    def test_parse_ok(self):
        p = parse_latest_json(json.dumps(self.good()).encode())
        self.assertEqual(p["latest_version"], "0.3.0")
        self.assertEqual(p["sha256"], INSTALLER_SHA)
        self.assertEqual(p["size_bytes"], len(INSTALLER))

    def test_reject_bad(self):
        for bad in [
            self.good(version="x"),
            self.good(sha256="123"),
            self.good(installer_url="https://evil.example/downloads/a.exe"),
            self.good(installer_url="http://cans.mcp.xiaozestudio.top/downloads/a.exe"),
            self.good(installer_url="https://cans.mcp.xiaozestudio.top/downloads/a.zip"),
            self.good(installer_url="https://cans.mcp.xiaozestudio.top/other/a.exe"),
            self.good(installer_url="https://cans.mcp.xiaozestudio.top/downloads/../a.exe"),
            self.good(installer_url="https://cans.mcp.xiaozestudio.top/downloads/sub/a.exe"),
            self.good(installer_url="https://cans.mcp.xiaozestudio.top.evil.com/downloads/a.exe"),
        ]:
            with self.assertRaises(ValueError, msg=str(bad)):
                parse_latest_json(bad)
        with self.assertRaises(ValueError):
            parse_latest_json(b"not json")

    def test_allowed_url(self):
        self.assertTrue(is_allowed_installer_url("https://cans.mcp.xiaozestudio.top/downloads/Cans-3D-MCP-Hub-Setup.exe"))
        self.assertFalse(is_allowed_installer_url("https://cans.mcp.xiaozestudio.top/downloads/a.exe?x=1"))
        self.assertFalse(is_allowed_installer_url(None))

    def test_sha_verify(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.exe"
            f.write_bytes(INSTALLER)
            ok, actual = verify_sha256(f, INSTALLER_SHA.upper())
            self.assertTrue(ok)
            self.assertEqual(actual, INSTALLER_SHA)
            ok, _ = verify_sha256(f, "0" * 64)
            self.assertFalse(ok)


class _Server:
    def __init__(self, latest: dict, payload: bytes):
        outer = self
        self.latest = latest
        self.payload = payload

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/downloads/latest.json"):
                    body = json.dumps(outer.latest).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                elif self.path.startswith("/downloads/") and self.path.endswith(".exe"):
                    body = outer.payload
                    self.send_response(200)
                else:
                    self.send_response(404)
                    body = b""
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class UpdateFlowTests(unittest.TestCase):
    """End-to-end check/download/verify against a local HTTP server (URL allow-list patched to localhost)."""

    def run_flow(self, payload: bytes, sha: str):
        latest = {
            "version": "0.4.0",
            "installer_url": "https://cans.mcp.xiaozestudio.top/downloads/Cans-3D-MCP-Hub-Setup.exe",
            "sha256": sha,
            "size_bytes": len(INSTALLER),
            "notes": "n",
        }
        srv = _Server(latest, payload)
        tmp = tempfile.TemporaryDirectory()
        launched = []
        logs = []
        try:
            base = f"http://127.0.0.1:{srv.port}"

            def fake_open(url, timeout):
                import urllib.request
                local = url.replace("https://cans.mcp.xiaozestudio.top", base)
                return urllib.request.urlopen(local, timeout=timeout)

            with mock.patch.object(updater, "_open", fake_open):
                up = Updater(current_version="0.3.0", updates_dir=Path(tmp.name) / "updates",
                             log=lambda lvl, msg: logs.append((lvl, msg)),
                             launcher=lambda p: launched.append(Path(p)))
                res = up.check(force=True)
                self.assertTrue(res["has_update"])
                self.assertEqual(res["latest_version"], "0.4.0")
                self.assertIsNone(res["error"])
                bad = up.start_install("https://evil.example/downloads/x.exe")
                self.assertFalse(bad["ok"])
                st = up.start_install()
                self.assertTrue(st["ok"])
                deadline = time.time() + 10
                while time.time() < deadline and up.status()["phase"] not in ("launched", "error"):
                    time.sleep(0.05)
                status = up.status()
                files = sorted(p.name for p in (Path(tmp.name) / "updates").glob("*"))
                launched = [(p, p.read_bytes() if p.exists() else None) for p in launched]
        finally:
            srv.close()
            tmp.cleanup()
        return status, launched, files, logs

    def test_sha_pass_launches(self):
        status, launched, files, logs = self.run_flow(INSTALLER, INSTALLER_SHA)
        self.assertEqual(status["phase"], "launched", status)
        self.assertEqual(len(launched), 1)
        self.assertEqual(launched[0][1], INSTALLER)
        self.assertEqual(files, ["Cans-3D-MCP-Hub-0.4.0-Setup.exe"])

    def test_sha_fail_deletes(self):
        status, launched, files, logs = self.run_flow(b"X" + INSTALLER[1:], INSTALLER_SHA)
        self.assertEqual(status["phase"], "error", status)
        self.assertEqual(launched, [])
        self.assertEqual(files, [])
        self.assertTrue(any("SHA-256 校验失败" in m for _, m in logs))

    def test_check_unreachable(self):
        up = Updater(latest_url="https://cans.mcp.xiaozestudio.top/downloads/latest.json")
        with mock.patch.object(updater, "_open", side_effect=OSError("offline")):
            res = up.check(force=True)
        self.assertFalse(res["has_update"])
        self.assertIn("offline", res["error"])
        for k in ("current_version", "latest_version", "has_update", "installer_url", "sha256", "size_bytes", "notes", "checked_at", "error"):
            self.assertIn(k, res)

    def test_installer_args(self):
        self.assertEqual(updater.INSTALLER_ARGS, ["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/SP-"])
        self.assertEqual(updater.APP_VERSION, "0.3.8")


def _snapshot(root: Path) -> dict:
    snap = {}
    for p in sorted(root.rglob("*")):
        st = p.stat()
        snap[str(p)] = (st.st_mtime_ns, st.st_size, p.read_bytes() if p.is_file() else None)
    return snap


class McpDetectTests(unittest.TestCase):
    APPS = ["3dsmax", "blender", "c4d", "houdini", "rhino", "unreal", "sketchup", "maya"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "home"
        self.local = root / "local"
        self.appdata = root / "appdata"
        for d in (self.home, self.local, self.appdata):
            d.mkdir()
        self.paths = {
            "home": self.home, "local": self.local, "appdata": self.appdata,
            "codex": self.home / ".codex" / "config.toml",
            "cursor": self.home / ".cursor" / "mcp.json",
            "claude": [self.appdata / "Claude" / "claude_desktop_config.json", self.home / ".claude.json"],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, p: Path, text: str):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def detect(self, legacy=None):
        env_patch = {
            "ProgramW6432": str(Path(self.tmp.name) / "pf"),
            "ProgramFiles": str(Path(self.tmp.name) / "pf"),
            "PROGRAMDATA": str(Path(self.tmp.name) / "pdata"),
        }
        with mock.patch.dict(os.environ, env_patch, clear=False):
            return mcp_detect.detect_mcp_installed(self.APPS, self.paths, legacy_local=legacy, check_registry=False)

    def test_nothing(self):
        r = self.detect()
        for a in self.APPS:
            self.assertFalse(r[a]["mcp_installed"])
            self.assertEqual(r[a]["mcp_installed_sources"], [])

    def test_codex_toml(self):
        self.write(self.paths["codex"], '''
model = "gpt"
[mcp_servers.node_repl]
command = "node_repl"
[mcp_servers."3dsmax-mcp"]
command = 'C:\\Program Files\\3dsmax-mcp\\runtime\\python.exe'
args = ["-m", "maxmcp.server"]
[mcp_servers.blender]
command = "uvx"
args = ["mcp-for-blender"]
[mcp_servers.maya]
command = "maya-mcp"
enabled = false
''')
        r = self.detect()
        self.assertEqual(r["3dsmax"]["mcp_installed_sources"], ["Codex"])
        self.assertEqual(r["blender"]["mcp_installed_sources"], ["Codex"])
        self.assertFalse(r["maya"]["mcp_installed"])
        self.assertFalse(r["rhino"]["mcp_installed"])

    def test_cursor_and_claude(self):
        self.write(self.paths["cursor"], json.dumps({"mcpServers": {
            "rhino": {"command": "uvx", "args": ["rhinomcp"]},
            "ue": {"command": "python", "args": ["C:/tools/unreal-mcp/Python/unreal_mcp_server.py"]},
        }}))
        self.write(self.paths["claude"][0], json.dumps({"mcpServers": {
            "c4d": {"command": "npx", "args": ["-y", "@kumoproductions/mcp-cinema4d"]},
        }}))
        self.write(self.paths["claude"][1], json.dumps({"projects": {"/x": {"mcpServers": {
            "su": {"command": "sketchup-mcp"},
        }}}}))
        r = self.detect()
        self.assertEqual(r["rhino"]["mcp_installed_sources"], ["Cursor"])
        self.assertEqual(r["unreal"]["mcp_installed_sources"], ["Cursor"])
        self.assertEqual(r["c4d"]["mcp_installed_sources"], ["Claude"])
        self.assertEqual(r["sketchup"]["mcp_installed_sources"], ["Claude"])
        self.assertFalse(r["houdini"]["mcp_installed"])

    def test_local_artifacts(self):
        (self.local / "3D-MCP-Hub" / "repos" / "unreal-mcp").mkdir(parents=True)
        (self.local / "3D-MCP-Hub" / "plugins" / "mcp-cinema4d").mkdir(parents=True)
        (self.home / ".local" / "bin").mkdir(parents=True)
        (self.home / ".local" / "bin" / "rhinomcp.exe").write_bytes(b"x")
        addon = self.appdata / "Blender Foundation" / "Blender" / "4.2" / "scripts" / "addons" / "blender_mcp"
        addon.mkdir(parents=True)
        r = self.detect()
        for a in ("unreal", "c4d", "rhino", "blender"):
            self.assertEqual(r[a]["mcp_installed_sources"], ["本地程序"], a)
        r2 = self.detect(legacy={"maya": True})
        self.assertEqual(r2["maya"]["mcp_installed_sources"], ["本地程序"])

    def test_read_only_zero_writes(self):
        self.write(self.paths["codex"], '[mcp_servers.houdini]\ncommand = "houdini-mcp"\n')
        self.write(self.paths["cursor"], json.dumps({"mcpServers": {"maya": {"command": "maya-mcp"}}}))
        root = Path(self.tmp.name)
        before = _snapshot(root)
        real_open = open

        def guarded_open(file, mode="r", *a, **kw):
            if any(c in str(mode) for c in "wax+"):
                raise AssertionError(f"write attempted: {file} mode={mode}")
            return real_open(file, mode, *a, **kw)

        with mock.patch("builtins.open", guarded_open), \
             mock.patch.object(Path, "write_text", side_effect=AssertionError("write_text")), \
             mock.patch.object(Path, "write_bytes", side_effect=AssertionError("write_bytes")), \
             mock.patch.object(Path, "mkdir", side_effect=AssertionError("mkdir")), \
             mock.patch.object(Path, "unlink", side_effect=AssertionError("unlink")), \
             mock.patch.object(os, "remove", side_effect=AssertionError("remove")):
            r = self.detect()
        self.assertEqual(r["houdini"]["mcp_installed_sources"], ["Codex"])
        self.assertEqual(r["maya"]["mcp_installed_sources"], ["Cursor"])
        self.assertEqual(_snapshot(root), before)

    def test_malformed_configs_ignored(self):
        self.write(self.paths["codex"], "[mcp_servers.\n broken ===")
        self.write(self.paths["cursor"], "{not json")
        r = self.detect()
        self.assertFalse(any(r[a]["mcp_installed"] for a in self.APPS))


SAMPLE_LOG = """2026-12-29 13:32:32.004   Log opened. (Time zone: UTC+08:00)
2026-12-29 13:32:32.004   Setup version: Inno Setup version 6.7.3
2026-12-29 13:32:32.438   PrepareToInstall failed: Close 3ds Max, then click Install again. Setup will not close it for you.
2026-12-29 13:32:32.438   Need to restart Windows? No
2026-12-29 13:32:32.438   Defaulting to OK for suppressed message box (OK):
                          Close 3ds Max, then click Install again. Setup will not close it for you.
2026-12-29 13:32:32.438   Got EAbort exception.
2026-12-29 13:32:32.438   Deinitializing Setup.
2026-12-29 13:32:32.438   Log closed.
"""


class InnoDiagTests(unittest.TestCase):
    def test_exit7_close_max(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "setup.log"
            p.write_text(SAMPLE_LOG, encoding="utf-8")
            msg = explain_inno_failure(7, p)
        self.assertIn("退出码 7", msg)
        self.assertIn("准备安装阶段中断", msg)
        self.assertIn("需要先关闭 3ds Max", msg)
        self.assertIn("PrepareToInstall failed: Close 3ds Max", msg)
        self.assertIn(str(p), msg)

    def test_exit7_generic_without_log(self):
        msg = explain_inno_failure(7, None)
        self.assertIn("退出码 7", msg)
        self.assertIn("3ds Max", msg)
        self.assertIn("未能读取安装日志", msg)

    def test_other_codes(self):
        msg = explain_inno_failure(5, "/nonexistent/log.txt")
        self.assertIn("退出码 5", msg)
        self.assertEqual(extract_key_lines([]), [])


class BackendWiringTests(unittest.TestCase):
    def test_backend_uses_log_and_closeapps(self):
        src = Path(__file__).with_name("hub_backend.py").read_text(encoding="utf-8")
        self.assertIn('"/CLOSEAPPLICATIONS", f"/LOG={setup_log}"', src)
        self.assertIn("explain_inno_failure(rc, setup_log)", src)
        self.assertIn("mcp_installed_sources", src)

    def test_state_has_sources(self):
        import hub_backend
        st = hub_backend.HubBackend().get_state()
        self.assertEqual(len(st["apps"]), 8)
        for a in st["apps"]:
            self.assertIn("mcp_installed", a)
            self.assertIsInstance(a["mcp_installed_sources"], list)



REAL_LEGACY_PLUGIN_LOG = r"""2026-12-29 14:20:43.001   Log opened. (Time zone: UTC+08:00)
2026-12-29 14:20:43.001   Setup version: Inno Setup version 6.7.3
2026-12-29 14:20:43.002   Setup commandline: /SL5="$B2B80,56896425,997376,C:\Users\ASUS\AppData\Local\3D-MCP-Hub\3dsmax-mcp-2.2.0-Setup.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /CLOSEAPPLICATIONS /LOG=C:\Users\ASUS\AppData\Local\3D-MCP-Hub\logs\3dsmax-mcp-setup-20261229-142043.log
2026-12-29 14:20:43.010   User privileges: Administrative
2026-12-29 14:20:43.438   PrepareToInstall failed: An old manually installed plugin exists at C:\Program Files\Autodesk\3ds Max 2025\plugins\mcp_bridge.gup. Remove that old copy before installing to avoid loading the plugin twice.
2026-12-29 14:20:43.439   Got EAbort exception.
2026-12-29 14:20:43.440   Deinitializing Setup.
2026-12-29 14:20:43.440   Log closed.
"""

RUNNING_MCP_LOG = """2026-12-29 14:25:00.001   Log opened.
2026-12-29 14:25:00.100   PrepareToInstall failed: 3dsmax-mcp is still running. Please close 3dsmax-mcp before continuing.
2026-12-29 14:25:00.101   Got EAbort exception.
"""


class LegacyPluginDiagnosticsAndCleanupTests(unittest.TestCase):
    def test_real_legacy_plugin_log_diagnosed_accurately(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "setup.log"
            p.write_text(REAL_LEGACY_PLUGIN_LOG, encoding="utf-8")
            msg = explain_inno_failure(7, p)
        expected_path = r"C:\Program Files\Autodesk\3ds Max 2025\plugins\mcp_bridge.gup"
        self.assertIn("旧版手动安装的插件残留", msg)
        self.assertIn(expected_path, msg)
        self.assertNotIn("仍在运行", msg)
        self.assertNotIn("权限不足", msg)
        self.assertEqual(
            extract_legacy_plugin_path(REAL_LEGACY_PLUGIN_LOG.splitlines()),
            expected_path,
        )

    def test_running_mcp_still_diagnosed_when_genuinely_running(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "setup.log"
            p.write_text(RUNNING_MCP_LOG, encoding="utf-8")
            msg = explain_inno_failure(7, p)
        self.assertIn("仍在运行", msg)
        self.assertNotIn("旧版手动安装的插件残留", msg)

    def test_cleanup_legacy_plugins_backs_up_and_removes(self):
        import hub_backend
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            max2025 = root / "3ds Max 2025"
            max2026 = root / "3ds Max 2026"
            p1 = max2025 / "plugins" / "mcp_bridge.gup"
            p2 = max2026 / "stdplugs" / "mcp_bridge.gup"
            p1.parent.mkdir(parents=True)
            p2.parent.mkdir(parents=True)
            p1.write_bytes(b"LEGACY-GUP-2025")
            p2.write_bytes(b"LEGACY-GUP-2026")
            backup_base = root / "backups"
            logs: list[str] = []

            cleaned = hub_backend._cleanup_legacy_max_mcp_plugins(
                log_fn=logs.append,
                backup_base=backup_base,
                extra_roots=[max2025, max2026],
                timestamp="20261229-143000",
            )

            self.assertEqual(len(cleaned), 2)
            self.assertFalse(p1.exists())
            self.assertFalse(p2.exists())
            b1 = backup_base / "3ds Max 2025-20261229-143000" / "mcp_bridge.gup"
            b2 = backup_base / "3ds Max 2026-stdplugs-20261229-143000" / "mcp_bridge.gup"
            self.assertEqual(b1.read_bytes(), b"LEGACY-GUP-2025")
            self.assertEqual(b2.read_bytes(), b"LEGACY-GUP-2026")
            self.assertTrue(any("已备份并清理旧版插件" in l for l in logs))

    def test_cleanup_permission_error_raises_clear_chinese_error(self):
        import hub_backend
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            max2025 = root / "3ds Max 2025"
            p1 = max2025 / "plugins" / "mcp_bridge.gup"
            p1.parent.mkdir(parents=True)
            p1.write_bytes(b"PROTECTED-GUP")
            backup_base = root / "backups"
            logs: list[str] = []

            with mock.patch.object(Path, "unlink", side_effect=PermissionError("Access denied")),                  mock.patch.object(hub_backend, "IS_WINDOWS", True),                  mock.patch.object(hub_backend, "_elevated_backup_and_remove_windows", return_value=False) as elev:
                with self.assertRaises(RuntimeError) as ctx:
                    hub_backend._cleanup_legacy_max_mcp_plugins(
                        log_fn=logs.append,
                        backup_base=backup_base,
                        extra_roots=[max2025],
                        timestamp="20261229-143100",
                    )
            elev.assert_called_once()
            err = str(ctx.exception)
            self.assertIn(str(p1), err)
            self.assertIn("管理员权限", err)
            # Backup must still exist even if elevated delete was canceled
            b1 = backup_base / "3ds Max 2025-20261229-143100" / "mcp_bridge.gup"
            self.assertEqual(b1.read_bytes(), b"PROTECTED-GUP")

    def test_backend_wires_legacy_cleanup(self):
        src = Path(__file__).with_name("hub_backend.py").read_text(encoding="utf-8")
        self.assertIn("_cleanup_legacy_max_mcp_plugins(", src)
        self.assertIn("extract_legacy_plugin_path(", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
