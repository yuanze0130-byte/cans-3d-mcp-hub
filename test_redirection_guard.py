"""Tests for the Windows Error 448 / Redirection Guard launch fix (v0.3.6)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import hub_backend  # noqa: E402
import updater  # noqa: E402


class _FakeProc:
    def __init__(self, returncode=0):
        self.returncode = returncode


class CleanEnvTests(unittest.TestCase):
    def test_strips_pyinstaller_vars_and_bundle_path(self):
        with tempfile.TemporaryDirectory() as td:
            bundle = Path(td) / "_internal"
            bundle.mkdir()
            base = {
                "_MEIPASS": str(bundle),
                "_MEIPASS2": str(bundle),
                "_PYI_APPLICATION_HOME_DIR": str(bundle),
                "_PYI_ARCHIVE_FILE": "x",
                "PYTHONHOME": str(bundle),
                "PYTHONPATH": str(bundle),
                "PATH": os.pathsep.join([str(bundle), "/usr/bin", str(bundle / "sub")]),
                "KEEP": "yes",
            }
            with mock.patch.object(sys, "_MEIPASS", str(bundle), create=True):
                env = hub_backend.clean_child_env(base)
            for key in ("_MEIPASS", "_MEIPASS2", "_PYI_APPLICATION_HOME_DIR", "_PYI_ARCHIVE_FILE", "PYTHONHOME", "PYTHONPATH"):
                self.assertNotIn(key, env)
            self.assertEqual(env["KEEP"], "yes")
            parts = env["PATH"].split(os.pathsep)
            self.assertIn("/usr/bin", parts)
            self.assertNotIn(str(bundle), parts)
            self.assertNotIn(str(bundle / "sub"), parts)
            # input not mutated
            self.assertIn("PYTHONHOME", base)

    def test_keeps_path_when_not_frozen(self):
        base = {"PATH": os.pathsep.join(["/opt/x/_internal", "/usr/bin"])}
        with mock.patch.object(sys, "frozen", False, create=True):
            had = hasattr(sys, "_MEIPASS")
            saved = getattr(sys, "_MEIPASS", None)
            if had:
                delattr(sys, "_MEIPASS")
            try:
                env = hub_backend.clean_child_env(base)
            finally:
                if had:
                    sys._MEIPASS = saved
        self.assertEqual(env["PATH"], base["PATH"])


class WindowsLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.exe = self.root / "Program Files" / "Autodesk" / "3ds Max 2024" / "3dsmax.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"MZ")
        self.data = self.root / "hubdata"
        p = mock.patch.object(hub_backend, "HUB_DATA_DIR", self.data)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(hub_backend, "IS_WINDOWS", True)
        p2.start()
        self.addCleanup(p2.stop)
        p3 = mock.patch.object(hub_backend, "_remove_later", lambda path, delay=20.0: None)
        p3.start()
        self.addCleanup(p3.stop)

    def test_launch_app_uses_explorer_shortcut(self):
        calls = []

        def fake_write(lnk, target, args, workdir):
            calls.append(("lnk", Path(lnk), Path(target), list(args), Path(workdir)))
            Path(lnk).write_bytes(b"lnk")
            return True

        def fake_popen(cmd, **kw):
            calls.append(("popen", list(cmd), kw))
            return _FakeProc()

        with mock.patch.object(hub_backend, "_write_launch_shortcut", fake_write), \
             mock.patch.object(hub_backend.subprocess, "Popen", fake_popen):
            res = hub_backend.HubBackend().launch_app(str(self.exe))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["launch_method"], "explorer")
        lnk_call = calls[0]
        self.assertEqual(lnk_call[2], self.exe)
        self.assertEqual(lnk_call[3], [])
        self.assertEqual(lnk_call[4], self.exe.parent)
        pop = calls[1]
        self.assertEqual(len(pop[1]), 2)
        self.assertTrue(pop[1][0].lower().endswith("explorer.exe"), pop[1])
        self.assertEqual(Path(pop[1][1]), lnk_call[1])
        self.assertIn("env", pop[2])
        # never started the target directly
        self.assertFalse(any(c[0] == "popen" and c[1] and c[1][0] == str(self.exe) for c in calls))

    def test_fallback_popen_uses_clean_env(self):
        seen = {}

        def fake_popen(cmd, **kw):
            seen["cmd"] = list(cmd)
            seen["kw"] = kw
            return _FakeProc()

        polluted = {"PYTHONHOME": "bundle", "_MEIPASS2": "bundle", "PATH": os.environ.get("PATH", "")}
        with mock.patch.object(hub_backend, "_write_launch_shortcut", lambda *a, **k: False), \
             mock.patch.object(hub_backend.subprocess, "Popen", fake_popen), \
             mock.patch.dict(os.environ, polluted):
            res = hub_backend.HubBackend().launch_app(str(self.exe))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["launch_method"], "popen")
        self.assertEqual(seen["cmd"], [str(self.exe)])
        self.assertEqual(seen["kw"]["cwd"], str(self.exe.parent))
        self.assertNotIn("PYTHONHOME", seen["kw"]["env"])
        self.assertNotIn("_MEIPASS2", seen["kw"]["env"])

    def test_missing_exe(self):
        res = hub_backend.HubBackend().launch_app(str(self.root / "nope.exe"))
        self.assertFalse(res["ok"])

    def test_updater_launches_installer_through_clean_launcher(self):
        installer = self.root / "Cans-3D-MCP-Hub-Setup.exe"
        installer.write_bytes(b"MZ")
        with mock.patch.object(updater, "IS_WINDOWS", True), \
             mock.patch.object(hub_backend, "launch_detached_clean", return_value="explorer") as clean, \
             mock.patch.object(updater.subprocess, "Popen") as popen:
            updater._launch_detached(installer)
        clean.assert_called_once()
        args = clean.call_args[0]
        self.assertEqual(Path(args[0]), installer)
        self.assertEqual(list(args[1]), updater.INSTALLER_ARGS)
        popen.assert_not_called()

    def test_shortcut_arguments_are_quoted(self):
        self.assertEqual(hub_backend._quote_windows_arg("/SILENT"), "/SILENT")
        self.assertEqual(hub_backend._quote_windows_arg("a b"), '"a b"')


class VersionTests(unittest.TestCase):
    def test_version_034(self):
        self.assertEqual(updater.APP_VERSION, "0.3.8")
        root = Path(__file__).resolve().parent
        self.assertIn("v0.3.8", (root / "ui" / "index.html").read_text(encoding="utf-8"))
        self.assertIn("CURRENT_FALLBACK_VERSION = '0.3.8'", (root / "ui" / "app.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
