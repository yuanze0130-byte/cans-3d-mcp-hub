"""Offline Max regression checks. Never use the live config or the network."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import hub_backend as hub

try:
    import tomllib
except ImportError:  # Python 3.10 dev environment
    from pip._vendor import tomli as tomllib


class MaxHubTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.config = base / "config.toml"
        self.runtime = base / "Program Files" / "3dsmax-mcp" / "runtime"
        self.site = self.runtime / "Lib" / "site-packages"
        for file in [self.runtime / "python.exe", self.site / "maxmcp/server.py",
                     self.site / "3dsmax_mcp-2.2.0.dist-info/METADATA"]:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("Name: 3dsmax-mcp\nVersion: 2.2.0\n")
        for name, value in dict(CODEX_CONFIG_PATH=self.config, CODEX_BACKUP_DIR=base/"backup",
                                HUB_DATA_DIR=base/"hub", LOCAL_APPDATA=base/"local",
                                UV_BIN_DIR=base/"bin", MAX_RUNTIME=self.runtime).items():
            p = patch.object(hub, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.backend = hub.HubBackend()
        self.config.write_text(r"""[mcp_servers.node_repl]
command = "node"
[mcp_servers.node_repl.env]
TEST = 'unchanged'
[mcp_servers."3dsmax-mcp"]
command = "uvx"
args = ["3dsmax-mcp"]
startup_timeout_sec = 35
[mcp_servers."3dsmax-mcp".env]
MCP_MAX_PID = '63152'
MCP_MAX_PIPE = '\\.\pipe\3dsmax-mcp-pid-63152'
OTHER = 'keep'
[mcp_servers.memory] # keep
command = "memory"
""", encoding="utf-8")

    def servers(self):
        return tomllib.loads(self.config.read_text(encoding="utf-8"))["mcp_servers"]

    def test_runtime_preferred_and_fallback(self):
        hub.UV_BIN_DIR.mkdir()
        alt = hub.UV_BIN_DIR / "3dsmax-mcp.exe"
        alt.touch()
        self.assertEqual(hub._find_3dsmax_mcp_command(),
                         (str(self.runtime/"python.exe"), ["-m", "maxmcp.server"]))
        (self.site/"maxmcp/server.py").unlink()
        self.assertEqual(hub._find_3dsmax_mcp_command(), (str(alt), []))

    def test_install_preserves_pin_and_other_servers(self):
        original = self.config.read_bytes()
        expected = self.servers()
        expected["3dsmax-mcp"].update(command=str(self.runtime/"python.exe"), args=["-m", "maxmcp.server"])
        with patch.object(hub, "_read_max_plugin_info", return_value={"installed":True, "version":"2.2.0"}), \
                patch.object(hub.urllib.request, "urlretrieve", side_effect=AssertionError("download")) as download, \
                patch.object(self.backend, "_run_cmd_logged", side_effect=AssertionError("installer")) as run:
            self.assertTrue(self.backend.auto_install_mcp("3dsmax")["ok"])
            for _ in range(200):
                job = self.backend.get_install_status("3dsmax")
                if job["status"] != "running":
                    break
                time.sleep(0.01)
            self.assertEqual(job["status"], "done", job)
            download.assert_not_called()
            run.assert_not_called()
        self.assertEqual(Path(self.backend.last_backup_path).read_bytes(), original)
        self.assertEqual(self.servers(), expected)
        first = self.config.read_bytes()
        self.assertTrue(self.backend.toggle_mcp("3dsmax", True)["ok"])
        self.assertEqual(self.config.read_bytes(), first)
        self.assertEqual(len(list(hub.CODEX_BACKUP_DIR.glob("*.bak"))), 2)

    def test_pin_switch_and_clear(self):
        for pid, pipe in [(777, r"\\.\pipe\3dsmax-mcp-pid-777"), (888, None), (None, None)]:
            self.assertTrue(self.backend.pin_max_instance(pid, pipe)["ok"])
            expected = {"OTHER":"keep"}
            if pid:
                expected["MCP_MAX_PID"] = str(pid)
            if pipe:
                expected["MCP_MAX_PIPE"] = pipe
            self.assertEqual(self.servers()["3dsmax-mcp"]["env"], expected)

    def test_first_pin_and_reinstall(self):
        self.config.write_text("[mcp_servers.memory]\ncommand='mem'\n")
        self.assertTrue(self.backend.pin_max_instance(63152, r"\\.\pipe\3dsmax-mcp-pid-63152")["ok"])
        before = self.servers()
        self.assertTrue(self.backend.toggle_mcp("3dsmax", True)["ok"])
        self.assertEqual(self.servers(), before)
        self.assertEqual(before["3dsmax-mcp"]["env"]["MCP_MAX_PID"], "63152")
