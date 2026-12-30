"""Offline unit & HTTP API tests for event_log and real-time log endpoints."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import app
import event_log as elog
import skills_store as store


def _sample_state(
    *,
    bridges_online: int = 0,
    running_processes: int = 0,
    codex_registered: int = 0,
    installed_apps: int = 1,
    max_bridge: bool = False,
    max_running: int = 0,
    blender_bridge: bool = False,
    codex_running: bool = False,
    config_exists: bool = True,
    pinned_max_pid: int | None = None,
) -> dict:
    return {
        "timestamp": "10:00:00",
        "machine": "TEST-PC",
        "codex": {
            "running": codex_running,
            "process_count": 1 if codex_running else 0,
            "config_path": "/tmp/fake/.codex/config.toml",
            "config_exists": config_exists,
            "all_servers": [{"name": "node_repl"}] + ([{"name": "3dsmax-mcp"}] if codex_registered else []),
        },
        "summary": {
            "bridges_online": bridges_online,
            "running_processes": running_processes,
            "codex_registered": codex_registered,
            "installed_apps": installed_apps,
        },
        "pinned_max_pid": pinned_max_pid,
        "apps": [
            {
                "id": "3dsmax",
                "name": "3ds Max",
                "bridge_online": max_bridge,
                "bridge_detail": "Native GUP 命名管道在线" if max_bridge else "插件未安装",
                "running_instances": [{"pid": 1234}] if max_running else [],
                "installed_versions": [{"label": "3ds Max 2025"}] if installed_apps else [],
                "plugin_info": {"installed": max_bridge, "version": "2.2.0" if max_bridge else None},
            },
            {
                "id": "blender",
                "name": "Blender",
                "bridge_online": blender_bridge,
                "bridge_detail": "TCP :9876 桥接在线" if blender_bridge else "默认端口 TCP :9876",
                "running_instances": [],
                "installed_versions": [],
            },
        ],
    }


class EventLogUnitTests(unittest.TestCase):
    def test_ring_buffer_capacity_seq_and_since(self):
        log = elog.EventLog(max_entries=3)
        e1 = log.append("INFO", "HUB", "第一条")
        e2 = log.append("OK", "MAX", "第二条")
        e3 = log.append("WARN", "BRIDGE", "第三条")
        e4 = log.append("ERR", "CODEX", "第四条")
        self.assertEqual([e1["seq"], e2["seq"], e3["seq"], e4["seq"]], [1, 2, 3, 4])

        all_res = log.query(since=0)
        self.assertTrue(all_res["ok"])
        self.assertEqual(all_res["total"], 3)
        self.assertEqual(all_res["latest_seq"], 4)
        self.assertEqual(all_res["max_entries"], 3)
        self.assertEqual([e["seq"] for e in all_res["entries"]], [2, 3, 4])

        inc = log.query(since=2)
        self.assertEqual([e["seq"] for e in inc["entries"]], [3, 4])

        cleared = log.clear()
        self.assertEqual(cleared["total"], 0)
        self.assertEqual(cleared["latest_seq"], 4)
        self.assertEqual(cleared["generation"], 1)

        e5 = log.append("INFO", "UI", "清空后的新条目")
        self.assertEqual(e5["seq"], 5)
        after = log.query(since=4)
        self.assertEqual(len(after["entries"]), 1)
        self.assertEqual(after["generation"], 1)

    def test_sanitize_secrets_and_client_validation(self):
        cleaned = elog.sanitize_message(
            "hdr Authorization: Bearer abcdef123456 sk-abcdefghijklm1234 ghp_1234567890abcdef api_key=topsecret",
            escape_html=False,
        )
        self.assertNotIn("abcdef123456", cleaned)
        self.assertNotIn("sk-abcdefghijklm1234", cleaned)
        self.assertNotIn("ghp_1234567890abcdef", cleaned)
        self.assertNotIn("topsecret", cleaned)
        self.assertIn("Bearer ***", cleaned)
        self.assertIn("sk-***", cleaned)
        self.assertIn("ghp_***", cleaned)
        self.assertIn("api_key=***", cleaned)

        log = elog.EventLog()
        with self.assertRaises(ValueError):
            log.append_client({"level": "TRACE", "source": "UI", "message": "bad level"})
        with self.assertRaises(ValueError):
            log.append_client({"level": "INFO", "source": "EVIL", "message": "bad source"})
        with self.assertRaises(ValueError):
            log.append_client({"level": "INFO", "source": "UI", "message": "   "})

        res = log.append_client({
            "level": "warn",
            "source": "ui",
            "message": "<script>alert(1)</script> " + ("字" * 300),
        })
        self.assertTrue(res["ok"])
        msg = res["entry"]["message"]
        self.assertNotIn("<script>", msg)
        self.assertIn("&lt;script&gt;", msg)
        self.assertLessEqual(len(msg), 260)
        self.assertTrue(msg.endswith("…"))

    def test_state_diff_tracker_logs_initial_and_changes_only(self):
        log = elog.EventLog()
        tracker = elog.StateDiffTracker(log)

        s0 = _sample_state()
        tracker.record_state(s0)
        entries = log.query()["entries"]
        self.assertEqual(len(entries), 3)
        self.assertEqual([e["source"] for e in entries], ["HUB", "MAX", "CODEX"])
        self.assertIn("初始扫描完成", entries[0]["message"])
        self.assertIn("3ds Max 状态探测", entries[1]["message"])
        self.assertIn("只读检查", entries[2]["message"])

        # Identical poll must not spam logs.
        tracker.record_state(s0)
        self.assertEqual(log.query()["total"], 3)

        # Bridge & process & codex changes must be logged.
        s1 = _sample_state(
            bridges_online=1,
            running_processes=1,
            codex_registered=1,
            max_bridge=True,
            max_running=1,
            codex_running=True,
            pinned_max_pid=1234,
        )
        tracker.record_state(s1)
        new_entries = log.query(since=3)["entries"]
        joined = "\n".join(e["message"] for e in new_entries)
        self.assertIn("桥接在线数变化：0 → 1", joined)
        self.assertIn("3ds Max 桥接已上线", joined)
        self.assertIn("运行中三维进程数变化：0 → 1", joined)
        self.assertIn("Codex 客户端已启动", joined)
        self.assertIn("PID 1234", joined)

        # Force refresh emits one summary line even if unchanged.
        before = log.query()["latest_seq"]
        tracker.record_state(s1, force=True)
        forced = log.query(since=before)["entries"]
        self.assertEqual(len(forced), 1)
        self.assertIn("强制刷新", forced[0]["message"])

        # Bridge going offline logs WARN.
        s2 = _sample_state(
            bridges_online=0,
            running_processes=1,
            codex_registered=1,
            max_bridge=False,
            max_running=1,
            codex_running=True,
            pinned_max_pid=1234,
        )
        before2 = log.query()["latest_seq"]
        tracker.record_state(s2)
        offline_msgs = "\n".join(e["message"] for e in log.query(since=before2)["entries"])
        self.assertIn("3ds Max 桥接已离线", offline_msgs)


class EventLogHttpApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()
        p_env = patch.dict(os.environ, {
            "CANS_SKILLS_INSTALL_HOME": str(self.home),
            "CANS_SKILLS_NO_OPEN": "1",
        })
        p_env.start()
        self.addCleanup(p_env.stop)

    def test_logs_endpoints_security_and_skills_integration(self):
        demo = _sample_state(installed_apps=1)
        httpd, port = app._start_http_server(None, demo_state=demo)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        origin = f"http://127.0.0.1:{port}"

        with urllib.request.urlopen(f"{origin}/api/logs") as resp:
            self.assertEqual(resp.status, 200)
            initial = json.load(resp)
        self.assertTrue(initial["ok"])
        self.assertGreaterEqual(len(initial["entries"]), 4)  # startup + 3 initial probes
        self.assertIn("本地控制台服务已启动", initial["entries"][0]["message"])
        seq0 = initial["latest_seq"]

        # Incremental query returns empty when no new events.
        with urllib.request.urlopen(f"{origin}/api/logs?since={seq0}") as resp:
            inc_empty = json.load(resp)
        self.assertEqual(inc_empty["entries"], [])
        self.assertEqual(inc_empty["latest_seq"], seq0)

        # Origin & Content-Type guards on clear and client endpoints.
        for path in ("/api/logs/clear", "/api/logs/client"):
            bad_origin = urllib.request.Request(
                origin + path, b"{}",
                {"Origin": "https://evil.example", "Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_origin)
            self.assertEqual(ctx.exception.code, 403)

            bad_ct = urllib.request.Request(
                origin + path, b"{}",
                {"Origin": origin, "Content-Type": "text/plain"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_ct)
            self.assertEqual(ctx.exception.code, 403)

        def post(path, payload):
            req = urllib.request.Request(
                origin + path,
                json.dumps(payload).encode("utf-8"),
                {"Origin": origin, "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req) as resp:
                return json.load(resp)

        # Client log endpoint records sanitized entry.
        bad_client = urllib.request.Request(
            origin + "/api/logs/client",
            json.dumps({"level": "BAD", "source": "UI", "message": "x"}).encode("utf-8"),
            {"Origin": origin, "Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_client)
        self.assertEqual(ctx.exception.code, 400)

        client_res = post("/api/logs/client", {"level": "INFO", "source": "UI", "message": "<b>切换主题</b>"})
        self.assertTrue(client_res["ok"])
        self.assertIn("&lt;b&gt;", client_res["entry"]["message"])

        # Skills sync and status outcomes appear in logs using real returned status text.
        fake_sync = {
            "ok": True,
            "packages": [{"file": "cans-3dsmax-skills-0.2.0-full.zip"}],
            "status": "网站同步未完成 · 使用已校验缓存",
            "source_mode": "cache",
        }
        with patch.object(store, "handle", return_value=fake_sync):
            sync_res = post("/api/skills/sync", {})
        self.assertTrue(sync_res["ok"])

        status_res = post("/api/skills/status", {})
        self.assertTrue(status_res["ok"])

        with urllib.request.urlopen(f"{origin}/api/logs?since={seq0}") as resp:
            delta = json.load(resp)
        msgs = [e["message"] for e in delta["entries"]]
        self.assertTrue(any("网站同步未完成 · 使用已校验缓存" in m for m in msgs), msgs)
        self.assertFalse(any("网站已同步 · 离线可用" in m for m in msgs), msgs)
        self.assertTrue(any("Skills 状态校验" in m for m in msgs), msgs)

        # Clear endpoint empties ring buffer and increments generation.
        cleared = post("/api/logs/clear", {})
        self.assertTrue(cleared["ok"])
        self.assertEqual(cleared["total"], 0)
        self.assertEqual(cleared["generation"], 1)

        with urllib.request.urlopen(f"{origin}/api/logs?since=0") as resp:
            after_clear = json.load(resp)
        self.assertEqual(after_clear["entries"], [])
        self.assertEqual(after_clear["generation"], 1)

    def test_logged_backend_mirrors_install_logs_and_actions(self):
        class FakeBackend:
            def __init__(self):
                self.logs = []

            def _log_job(self, app_id, line, step=None):
                self.logs.append((app_id, line, step))

            def get_state(self, force_registry=False):
                return _sample_state()

            def toggle_mcp(self, app_id, enable):
                return {"ok": True, "message": f"已接入 {app_id} MCP"}

            def pin_max_instance(self, pid, pipe=None):
                return {"ok": True, "message": f"已锁定 PID={pid}"}

            def auto_install_mcp(self, app_id):
                self._log_job(app_id, "正在安装依赖...", step="安装")
                self._log_job(app_id, "已完成！插件就绪", step="完成")
                return {"ok": True, "message": f"开始自动安装 {app_id} MCP..."}

        log = elog.EventLog()
        tracker = elog.StateDiffTracker(log)
        wrapped = app._LoggedBackend(FakeBackend(), log, tracker)
        wrapped.toggle_mcp("blender", True)
        wrapped.pin_max_instance(4321, r"\\.\pipe\test")
        wrapped.auto_install_mcp("3dsmax")
        entries = log.query()["entries"]
        texts = [e["message"] for e in entries]
        self.assertTrue(any("已接入 blender MCP" in t for t in texts), texts)
        self.assertTrue(any("已锁定 PID=4321" in t for t in texts), texts)
        self.assertTrue(any("正在安装依赖" in t for t in texts), texts)
        self.assertTrue(any("已完成！插件就绪" in t for t in texts), texts)


if __name__ == "__main__":
    unittest.main()


class SkillsStatusLogDedupeTests(unittest.TestCase):
    STATUS = {
        "ok": True,
        "targets": {
            "codex": {"installed": False},
            "agents": {"installed": False},
        },
    }

    @staticmethod
    def _status_lines(log):
        return [e["message"] for e in log.query()["entries"] if "Skills 状态校验" in e["message"]]

    def test_consecutive_identical_status_logged_once_until_change_or_manual(self):
        log = elog.EventLog()
        tracker = elog.SkillsLogTracker(log)
        # Startup: direct status check + status check after sync -> one line.
        tracker.record("status", {}, dict(self.STATUS))
        tracker.record("status", {}, dict(self.STATUS))
        self.assertEqual(len(self._status_lines(log)), 1)

        # Explicit manual 「校验状态」 click logs again even if unchanged.
        tracker.record("status", {"manual": True}, dict(self.STATUS))
        self.assertEqual(len(self._status_lines(log)), 2)

        # Changed status is logged; then identical repeats are suppressed again.
        changed = {"ok": True, "targets": {"codex": {"installed": True, "version": "0.2.0"}, "agents": {"installed": False}}}
        tracker.record("status", {}, changed)
        tracker.record("status", {}, changed)
        lines = self._status_lines(log)
        self.assertEqual(len(lines), 3)
        self.assertIn("Codex: v0.2.0 正常", lines[-1])

        # Returning to the earlier status counts as a change.
        tracker.record("status", {}, dict(self.STATUS))
        self.assertEqual(len(self._status_lines(log)), 4)
