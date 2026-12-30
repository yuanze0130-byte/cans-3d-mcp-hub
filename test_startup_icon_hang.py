"""Regression tests for the v0.3.6 startup hang caused by cross-thread SendMessageW / WinForms icon access."""
from __future__ import annotations

import ctypes
import inspect
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app  # noqa: E402
import updater  # noqa: E402


class _FakeEvent:
    def __init__(self) -> None:
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self) -> None:
        for fn in list(self.handlers):
            fn()


class _FakeEvents:
    def __init__(self) -> None:
        self.shown = _FakeEvent()
        self.closing = _FakeEvent()


class _NoNativeWindow:
    """Window whose .native property blows up if accessed, mirroring the v0.3.6 ban."""

    def __init__(self, title: str = "罐头 · 3D MCP Hub") -> None:
        self.title = title
        self.events = _FakeEvents()

    @property
    def native(self):
        raise AssertionError("WinForms native must not be touched")


class _FailingShownEvents:
    @property
    def shown(self):
        raise RuntimeError("event hook failed")


class _FailingShownEvent:
    def __iadd__(self, fn):
        raise RuntimeError("subscribe failed")


class _FakeFunc:
    def __init__(self, impl):
        self._impl = impl
        self.argtypes = None
        self.restype = None
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self._impl(*args)


def _forbid_send_message(*_args):
    raise AssertionError("SendMessage must never be called")


def _make_fake_windll(
    *,
    find_window_impl=lambda cls, title: 0x123456,
    load_image_impl=lambda hinst, name, typ, cx, cy, flags: 0xA000 + cx,
    post_message_impl=lambda hwnd, msg, wparam, lparam: 1,
    aumid_impl=lambda app_id: 0,
):
    user32 = types.SimpleNamespace(
        FindWindowW=_FakeFunc(find_window_impl),
        LoadImageW=_FakeFunc(load_image_impl),
        PostMessageW=_FakeFunc(post_message_impl),
        SendMessageW=_FakeFunc(_forbid_send_message),
        SendMessageA=_FakeFunc(_forbid_send_message),
    )
    shell32 = types.SimpleNamespace(
        SetCurrentProcessExplicitAppUserModelID=_FakeFunc(aumid_impl),
    )
    return types.SimpleNamespace(user32=user32, shell32=shell32)


class StaticIconGuardTests(unittest.TestCase):
    def test_icon_helpers_never_reference_send_message_or_winforms(self):
        forbidden = ("SendMessage", "native.Icon", "native.Handle", "System.Drawing")
        for fn in (app.apply_window_icon, app._find_window_hwnd, app.hook_window_icon):
            src = inspect.getsource(fn)
            for token in forbidden:
                self.assertNotIn(token, src, f"{fn.__name__} must not reference {token}")


class IconPostMessageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ico = Path(self.tmp.name) / "cans-mcp.ico"
        self.ico.write_bytes(b"\x00\x00\x01\x00")

    def test_apply_window_icon_uses_post_message_and_proper_signatures(self):
        windll = _make_fake_windll()
        window = _NoNativeWindow()

        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(ctypes, "windll", windll, create=True):
            ok = app.apply_window_icon(window, icon_path=self.ico)

        self.assertTrue(ok)
        u32 = windll.user32
        self.assertEqual(u32.SendMessageW.calls, [])
        self.assertEqual(u32.SendMessageA.calls, [])

        self.assertEqual(u32.FindWindowW.argtypes, [ctypes.c_wchar_p, ctypes.c_wchar_p])
        self.assertEqual(u32.FindWindowW.restype, ctypes.c_void_p)
        self.assertEqual(u32.FindWindowW.calls, [(None, "罐头 · 3D MCP Hub")])

        self.assertEqual(
            u32.LoadImageW.argtypes,
            [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint],
        )
        self.assertEqual(u32.LoadImageW.restype, ctypes.c_void_p)
        self.assertEqual(
            u32.LoadImageW.calls,
            [
                (None, str(self.ico), 1, 16, 16, 0x10),
                (None, str(self.ico), 1, 32, 32, 0x10),
            ],
        )

        self.assertEqual(
            u32.PostMessageW.argtypes,
            [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t],
        )
        self.assertEqual(u32.PostMessageW.restype, ctypes.c_int)
        self.assertEqual(
            u32.PostMessageW.calls,
            [
                (0x123456, 0x0080, app.ICON_SMALL, 0xA000 + 16),
                (0x123456, 0x0080, app.ICON_BIG, 0xA000 + 32),
            ],
        )

    def test_set_app_user_model_id_signatures_and_return_values(self):
        windll_ok = _make_fake_windll(aumid_impl=lambda app_id: 0)
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(ctypes, "windll", windll_ok, create=True):
            self.assertTrue(app.set_app_user_model_id("CansStudio.3DMCPHub"))
        fn = windll_ok.shell32.SetCurrentProcessExplicitAppUserModelID
        self.assertEqual(fn.argtypes, [ctypes.c_wchar_p])
        self.assertEqual(fn.restype, ctypes.c_long)
        self.assertEqual(fn.calls, [("CansStudio.3DMCPHub",)])

        windll_nonzero = _make_fake_windll(aumid_impl=lambda app_id: -1)
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(ctypes, "windll", windll_nonzero, create=True):
            self.assertFalse(app.set_app_user_model_id())

        def _boom(_app_id):
            raise OSError("shell32 error")

        windll_err = _make_fake_windll(aumid_impl=_boom)
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(ctypes, "windll", windll_err, create=True):
            self.assertFalse(app.set_app_user_model_id())

    def test_apply_window_icon_swallows_win32_exceptions(self):
        window = _NoNativeWindow()
        for kwargs in (
            {"find_window_impl": mock.Mock(side_effect=OSError("find failed"))},
            {"load_image_impl": mock.Mock(side_effect=OSError("load failed"))},
            {"post_message_impl": mock.Mock(side_effect=OSError("post failed"))},
        ):
            windll = _make_fake_windll(**kwargs)
            with mock.patch.object(sys, "platform", "win32"), \
                 mock.patch.object(ctypes, "windll", windll, create=True):
                self.assertFalse(app.apply_window_icon(window, icon_path=self.ico))

    def test_hook_window_icon_swallows_subscribe_and_callback_errors(self):
        win_bad_events = types.SimpleNamespace(events=_FailingShownEvents())
        win_bad_iadd = types.SimpleNamespace(events=types.SimpleNamespace(shown=_FailingShownEvent()))
        win_ok = _NoNativeWindow()

        with mock.patch.object(sys, "platform", "win32"):
            app.hook_window_icon(win_bad_events)
            app.hook_window_icon(win_bad_iadd)
            app.hook_window_icon(win_ok, retries=0, delay=0.01)

            with mock.patch.object(app, "apply_window_icon", side_effect=RuntimeError("boom")):
                # Must not raise from the shown handler
                win_ok.events.shown.fire()

    def test_hook_window_icon_retries_asynchronously_until_hwnd_exists(self):
        done = threading.Event()
        find_calls = {"n": 0}

        def fake_find(_cls, _title):
            find_calls["n"] += 1
            return 0 if find_calls["n"] == 1 else 0x5555

        def fake_post(hwnd, msg, wparam, lparam):
            if wparam == app.ICON_BIG:
                done.set()
            return 1

        windll = _make_fake_windll(find_window_impl=fake_find, post_message_impl=fake_post)
        window = _NoNativeWindow()

        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(ctypes, "windll", windll, create=True), \
             mock.patch.object(app, "_icon_path", return_value=self.ico):
            app.hook_window_icon(window, retries=2, delay=0.01)
            window.events.shown.fire()
            self.assertTrue(done.wait(timeout=2.0), "retry did not apply icon")

        self.assertEqual(find_calls["n"], 2)
        self.assertEqual(windll.user32.SendMessageW.calls, [])
        self.assertEqual(len(windll.user32.PostMessageW.calls), 2)

    def test_non_windows_noop(self):
        window = _NoNativeWindow()
        with mock.patch.object(sys, "platform", "linux"):
            self.assertFalse(app.set_app_user_model_id())
            self.assertEqual(app._find_window_hwnd(window), 0)
            self.assertFalse(app.apply_window_icon(window, icon_path=self.ico))
            app.hook_window_icon(window)
            self.assertEqual(window.events.shown.handlers, [])


class StartupErrorLoggingTests(unittest.TestCase):
    def test_main_logs_unhandled_startup_exception_and_creates_dir(self):
        with tempfile.TemporaryDirectory() as td:
            local_appdata = Path(td) / "LocalAppData"
            expected_log = local_appdata / "3D-MCP-Hub" / "startup-error.log"
            self.assertFalse(expected_log.parent.exists())

            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local_appdata)}, clear=False), \
                 mock.patch.object(app, "_run_main", side_effect=RuntimeError("boom startup")):
                with self.assertRaisesRegex(RuntimeError, "boom startup"):
                    app.main()

            self.assertTrue(expected_log.is_file())
            content = expected_log.read_text(encoding="utf-8")
            self.assertIn("RuntimeError: boom startup", content)
            self.assertIn(updater.APP_VERSION, content)

    def test_icon_failures_do_not_prevent_window_from_opening(self):
        fake_window = _NoNativeWindow()
        fake_httpd = mock.Mock()
        fake_webview = types.SimpleNamespace(
            create_window=mock.Mock(return_value=fake_window),
            start=mock.Mock(),
        )
        fake_pystray = types.SimpleNamespace(
            Icon=mock.Mock(return_value=mock.Mock(run=mock.Mock())),
            Menu=lambda *a, **kw: None,
            MenuItem=lambda *a, **kw: None,
        )

        with mock.patch.object(sys, "argv", ["app.py"]), \
             mock.patch.dict(sys.modules, {"webview": fake_webview, "pystray": fake_pystray}), \
             mock.patch.object(app, "HubBackend", return_value=mock.Mock()), \
             mock.patch.object(app, "_start_http_server", return_value=(fake_httpd, 54321)), \
             mock.patch.object(app, "_create_tray_icon_image", return_value=None), \
             mock.patch.object(app, "set_app_user_model_id", side_effect=RuntimeError("aumid boom")), \
             mock.patch.object(app, "hook_window_icon", side_effect=RuntimeError("icon boom")):
            app.main()

        fake_webview.create_window.assert_called_once()
        fake_webview.start.assert_called_once_with(debug=False)
        fake_httpd.shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
