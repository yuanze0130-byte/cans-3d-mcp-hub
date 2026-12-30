"""Regression tests for audited MCP install, fallback, prewarm, license, and port-note fixes."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import hub_backend  # noqa: E402


class McpFixesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.hub_dir = self.root / "hub"
        self.codex_cfg = self.home / ".codex" / "config.toml"
        self.codex_bak = self.home / ".codex" / "backups"
        self.home.mkdir(parents=True, exist_ok=True)
        self.hub_dir.mkdir(parents=True, exist_ok=True)

        for attr, val in (
            ("USER_HOME", self.home),
            ("HUB_DATA_DIR", self.hub_dir),
            ("CODEX_CONFIG_PATH", self.codex_cfg),
            ("CODEX_BACKUP_DIR", self.codex_bak),
        ):
            p = mock.patch.object(hub_backend, attr, val)
            p.start()
            self.addCleanup(p.stop)

    def test_maya_auto_install_deploys_handlers_and_deferred_user_setup(self):
        maya_scripts = self.home / "Documents" / "maya" / "scripts"
        maya_scripts.mkdir(parents=True)
        user_setup = maya_scripts / "userSetup.py"
        user_setup.write_text("# existing user startup\nprint('hello')\n", encoding="utf-8")

        calls = []
        backend = hub_backend.HubBackend()
        backend.install_jobs["maya"] = {"status": "running", "logs": [], "step": ""}

        def fake_run(app_id, cmd, cwd=None, timeout=180):
            calls.append(list(cmd))
            if "clone" in cmd:
                dest = Path(cmd[-1])
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "maya_mcp_handlers.py").write_text("# handler stub\n", encoding="utf-8")
                (dest / "userSetup.py").write_text("# upstream stub\n", encoding="utf-8")
            return 0

        with mock.patch.object(backend, "_run_cmd_logged", side_effect=fake_run):
            note = backend._perform_auto_install("maya")

        self.assertIn("maya_mcp_handlers.py", note)
        self.assertTrue((maya_scripts / "maya_mcp_handlers.py").is_file())
        self.assertEqual(
            (maya_scripts / "maya_mcp_handlers.py").read_text(encoding="utf-8"),
            "# handler stub\n",
        )
        us_text = user_setup.read_text(encoding="utf-8")
        self.assertIn("# existing user startup", us_text)
        self.assertIn("executeDeferred", us_text)
        self.assertIn(":9877", us_text)
        self.assertTrue(any("git+https://github.com/science-animated/maya-mcp" in " ".join(c) for c in calls))

    def test_unreal_build_block_and_toggle_guard(self):
        key, block = hub_backend._build_mcp_block("unreal")
        self.assertEqual(key, "unreal")
        self.assertIn("unreal_mcp_server.py", block)
        self.assertIn("--directory", block)
        self.assertNotIn("uvx", block)
        self.assertNotIn("git+https://github.com/chongdashu/unreal-mcp.git", block)

        self.codex_cfg.parent.mkdir(parents=True, exist_ok=True)
        orig = '[mcp_servers.memory]\ncommand = "node"\n'
        self.codex_cfg.write_text(orig, encoding="utf-8")

        backend = hub_backend.HubBackend()
        res_missing = backend.toggle_mcp("unreal", True)
        self.assertFalse(res_missing["ok"])
        self.assertIn("一键安装 MCP", res_missing["error"])
        # Existing config.toml must stay completely untouched when rejected
        self.assertEqual(self.codex_cfg.read_text(encoding="utf-8"), orig)

        # Once cloned locally, enabling succeeds and writes valid section
        ue_py = self.hub_dir / "repos" / "unreal-mcp" / "Python"
        ue_py.mkdir(parents=True)
        (ue_py / "unreal_mcp_server.py").write_text("# server\n", encoding="utf-8")
        res_ok = backend.toggle_mcp("unreal", True)
        self.assertTrue(res_ok["ok"], res_ok)
        updated = self.codex_cfg.read_text(encoding="utf-8")
        self.assertIn("[mcp_servers.memory]", updated)
        self.assertIn("[mcp_servers.unreal]", updated)
        self.assertIn("unreal_mcp_server.py", updated)

    def test_c4d_prewarm_does_not_pass_help_to_stdio_server(self):
        calls = []
        backend = hub_backend.HubBackend()
        backend.install_jobs["c4d"] = {"status": "running", "logs": [], "step": ""}

        def fake_run(app_id, cmd, cwd=None, timeout=180):
            calls.append(list(cmd))
            return 0

        with mock.patch.object(backend, "_run_cmd_logged", side_effect=fake_run):
            backend._perform_auto_install("c4d")

        npx_calls = [c for c in calls if any("npx" in part.lower() for part in c)]
        self.assertEqual(len(npx_calls), 1, npx_calls)
        cmd = npx_calls[0]
        self.assertIn("--package=@kumoproductions/mcp-cinema4d", cmd)
        self.assertIn("node", cmd)
        self.assertNotIn("--help", cmd)

    def test_catalog_licenses_and_port_notes(self):
        by_id = {c["id"]: c for c in hub_backend.CATALOG}
        self.assertEqual(by_id["blender"]["license"], "GPL-3.0")
        self.assertEqual(by_id["unreal"]["license"], "未声明")
        self.assertTrue(any(":9877" in s for s in by_id["houdini"]["setup_steps"]))
        self.assertTrue(any(":9877" in s for s in by_id["maya"]["setup_steps"]))
        self.assertTrue(any("maya_mcp_handlers.py" in s for s in by_id["maya"]["setup_steps"]))
        self.assertTrue(any("2026" in s for s in by_id["c4d"]["setup_steps"]))


if __name__ == "__main__":
    unittest.main()
