#!/usr/bin/env python3
"""
罐头 · 3D MCP Hub — client auto-update.

Checks https://cans.mcp.xiaozestudio.top/downloads/latest.json (5 s timeout),
compares semantic versions, downloads the installer into
%LOCALAPPDATA%\\3D-MCP-Hub\\updates\\, verifies its SHA-256 against latest.json
(deletes the file on mismatch) and launches it detached with
/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /SP-.
Only installers hosted under https://cans.mcp.xiaozestudio.top/downloads/ and
ending in .exe are ever accepted.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

APP_VERSION = "0.3.8"
UPDATE_HOST = "cans.mcp.xiaozestudio.top"
DOWNLOAD_PREFIX = f"https://{UPDATE_HOST}/downloads/"
LATEST_JSON_URL = DOWNLOAD_PREFIX + "latest.json"
CHECK_TIMEOUT = 5.0
DOWNLOAD_TIMEOUT = 30.0
MAX_INSTALLER_BYTES = 400 * 1024 * 1024
CACHE_TTL = 60.0

IS_WINDOWS = sys.platform == "win32"
_USER_HOME = Path(os.environ.get("USERPROFILE") or os.path.expanduser("~"))
_LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA") or (_USER_HOME / "AppData" / "Local"))
UPDATES_DIR = _LOCAL_APPDATA / "3D-MCP-Hub" / "updates"

INSTALLER_ARGS = ["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/SP-"]

_SEMVER_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?(?:[-+][0-9A-Za-z.\-]+)?$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def parse_semver(value: Any) -> tuple[int, ...] | None:
    if value is None:
        return None
    m = _SEMVER_RE.match(str(value).strip())
    if not m:
        return None
    parts = [int(g) if g is not None else 0 for g in m.groups()]
    return tuple(parts)


def is_newer(latest: Any, current: Any) -> bool:
    a, b = parse_semver(latest), parse_semver(current)
    if a is None or b is None:
        return False
    return a > b


def is_allowed_installer_url(url: Any) -> bool:
    if not isinstance(url, str) or not url:
        return False
    if any(ch in url for ch in ("\\", " ", "\n", "\r", "\t")):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.netloc.lower() != UPDATE_HOST:
        return False
    if parts.query or parts.fragment:
        return False
    path = parts.path
    if not path.startswith("/downloads/") or not path.lower().endswith(".exe"):
        return False
    decoded = urllib.parse.unquote(path)
    if ".." in decoded or "\\" in decoded or decoded.count("/") != 2:
        return False
    name = decoded[len("/downloads/"):]
    if not name or name.startswith("."):
        return False
    return True


def parse_latest_json(raw: bytes | str | dict[str, Any]) -> dict[str, Any]:
    """Validate latest.json. Raises ValueError with a Chinese message on bad data."""
    if isinstance(raw, dict):
        data = raw
    else:
        try:
            data = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw.lstrip("\ufeff"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"latest.json 不是有效的 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("latest.json 顶层必须是 JSON 对象")
    version = data.get("version") or data.get("latest_version")
    if parse_semver(version) is None:
        raise ValueError(f"latest.json 版本号无效：{version!r}")
    installer_url = data.get("installer_url") or ""
    if installer_url and not str(installer_url).startswith(("http://", "https://")):
        installer_url = urllib.parse.urljoin(DOWNLOAD_PREFIX, str(installer_url).lstrip("/").removeprefix("downloads/"))
    if not is_allowed_installer_url(installer_url):
        raise ValueError(f"latest.json 安装包地址不在官方下载目录：{installer_url!r}")
    sha = str(data.get("sha256") or "").strip().lower()
    if not _SHA_RE.match(sha):
        raise ValueError("latest.json 缺少有效的 SHA-256")
    size = data.get("size_bytes")
    try:
        size = int(size) if size is not None else None
    except (TypeError, ValueError):
        size = None
    notes = data.get("notes") or ""
    if isinstance(notes, list):
        notes = "\n".join(str(n) for n in notes)
    return {
        "latest_version": str(version).strip().lstrip("vV"),
        "installer_url": installer_url,
        "sha256": sha,
        "size_bytes": size,
        "notes": str(notes),
        "published_at": data.get("published_at"),
    }


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme != "https" or parts.netloc.lower() != UPDATE_HOST:
            raise urllib.error.URLError(f"拒绝跳转到非官方地址：{newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, timeout: float):
    opener = urllib.request.build_opener(_SameHostRedirect)
    req = urllib.request.Request(url, headers={
        "User-Agent": f"Cans-3D-MCP-Hub/{APP_VERSION}",
        "Cache-Control": "no-cache",
    })
    return opener.open(req, timeout=timeout)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(path: Path, expected: str) -> tuple[bool, str]:
    actual = sha256_file(path)
    return actual.lower() == str(expected or "").strip().lower(), actual


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _launch_detached(exe: Path) -> None:
    if IS_WINDOWS:
        # Start Setup through desktop Explorer (temporary shortcut keeps the
        # silent-update arguments) so it does not inherit this client's
        # Redirection Guard state or PyInstaller environment. Setup itself turns
        # Redirection Guard on; the app it restarts is protected because
        # launch_app() also goes through Explorer.
        try:
            from hub_backend import launch_detached_clean
        except Exception:
            launch_detached_clean = None
        if launch_detached_clean is not None:
            launch_detached_clean(exe, list(INSTALLER_ARGS), exe.parent)
            return
    flags = 0
    if IS_WINDOWS:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(exe), *INSTALLER_ARGS], cwd=str(exe.parent), close_fds=True, creationflags=flags)


class Updater:
    def __init__(
        self,
        current_version: str = APP_VERSION,
        latest_url: str = LATEST_JSON_URL,
        updates_dir: Path | None = None,
        log: Callable[[str, str], None] | None = None,
        launcher: Callable[[Path], None] | None = None,
    ) -> None:
        self.current_version = current_version
        self.latest_url = latest_url
        self.updates_dir = Path(updates_dir) if updates_dir else UPDATES_DIR
        self._log = log or (lambda level, msg: None)
        self._launcher = launcher or _launch_detached
        self._lock = threading.Lock()
        self._cache: dict[str, Any] | None = None
        self._cache_ts = 0.0
        self._latest: dict[str, Any] | None = None
        self.progress: dict[str, Any] = {
            "phase": "idle", "message": "", "downloaded": 0, "total": None, "error": None,
        }

    # ---- check -----------------------------------------------------------
    def check(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._cache and (time.time() - self._cache_ts) < CACHE_TTL:
                return dict(self._cache)
        result: dict[str, Any] = {
            "current_version": self.current_version,
            "latest_version": None,
            "has_update": False,
            "installer_url": None,
            "sha256": None,
            "size_bytes": None,
            "notes": "",
            "published_at": None,
            "checked_at": _now_iso(),
            "error": None,
        }
        try:
            with _open(self.latest_url, CHECK_TIMEOUT) as resp:
                raw = resp.read(256 * 1024)
            latest = parse_latest_json(raw)
            result.update(latest)
            result["has_update"] = is_newer(latest["latest_version"], self.current_version)
            with self._lock:
                self._latest = latest
        except Exception as exc:  # network, timeout, invalid json
            result["error"] = f"检查更新失败：{exc}"
        with self._lock:
            self._cache = dict(result)
            self._cache_ts = time.time()
        if result["error"]:
            self._log("WARN", f"检查更新失败：{result['error'].removeprefix('检查更新失败：')}")
        elif result["has_update"]:
            self._log("INFO", f"发现新版本 v{result['latest_version']}（当前 v{self.current_version}）")
        else:
            self._log("OK", f"已是最新版本 v{self.current_version}")
        return result

    # ---- install ---------------------------------------------------------
    def _set(self, phase: str, message: str = "", **extra: Any) -> None:
        with self._lock:
            self.progress.update({"phase": phase, "message": message, **extra})

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self.progress)

    def start_install(self, installer_url: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self.progress.get("phase") in ("downloading", "verifying", "launching"):
                return {"ok": True, "already_running": True, **self.progress}
        latest = self._latest
        if latest is None:
            self.check(force=True)
            latest = self._latest
        if latest is None:
            return {"ok": False, "error": "无法获取最新版本信息，请稍后重试"}
        url = installer_url or latest["installer_url"]
        if not is_allowed_installer_url(url):
            self._log("ERR", f"拒绝下载非官方安装包：{url}")
            return {"ok": False, "error": "安装包地址不在官方下载目录 https://cans.mcp.xiaozestudio.top/downloads/ 或不是 .exe"}
        if url != latest["installer_url"]:
            return {"ok": False, "error": "安装包地址与 latest.json 不一致，已拒绝"}
        self._set("downloading", "正在下载安装包...", downloaded=0, total=latest.get("size_bytes"), error=None)
        threading.Thread(target=self._install_worker, args=(dict(latest),), daemon=True).start()
        return {"ok": True, "phase": "downloading", "message": "正在下载安装包..."}

    def _install_worker(self, latest: dict[str, Any]) -> None:
        url = latest["installer_url"]
        name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
        target = self.updates_dir / f"Cans-3D-MCP-Hub-{latest['latest_version']}-Setup.exe"
        part = target.with_suffix(".exe.part")
        try:
            self.updates_dir.mkdir(parents=True, exist_ok=True)
            self._log("INFO", f"开始下载 v{latest['latest_version']} 安装包：{url}")
            downloaded = 0
            last_logged = 0
            with _open(url, DOWNLOAD_TIMEOUT) as resp, open(part, "wb") as out:
                total = latest.get("size_bytes")
                try:
                    total = int(resp.headers.get("Content-Length") or total or 0) or total
                except (TypeError, ValueError):
                    pass
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if downloaded > MAX_INSTALLER_BYTES:
                        raise RuntimeError("安装包超过大小上限，已中止")
                    self._set("downloading", f"正在下载安装包... {downloaded // 1024 // 1024} MB", downloaded=downloaded, total=total)
                    if downloaded - last_logged >= 5 * 1024 * 1024:
                        last_logged = downloaded
                        self._log("INFO", f"下载进度 {downloaded // 1024 // 1024} MB" + (f" / {total // 1024 // 1024} MB" if total else ""))
            if latest.get("size_bytes") and downloaded != latest["size_bytes"]:
                part.unlink(missing_ok=True)
                raise RuntimeError(f"安装包大小不符（期望 {latest['size_bytes']} 字节，实际 {downloaded} 字节），已删除")
            self._set("verifying", "正在校验 SHA-256...", downloaded=downloaded)
            ok, actual = verify_sha256(part, latest["sha256"])
            if not ok:
                part.unlink(missing_ok=True)
                self._log("ERR", f"SHA-256 校验失败：期望 {latest['sha256']}，实际 {actual}，已删除下载文件")
                self._set("error", "SHA-256 校验失败，已删除下载文件，请稍后重试", error="sha256_mismatch")
                return
            os.replace(part, target)
            self._log("OK", f"SHA-256 校验通过（{actual[:16]}…），安装包已保存到 {target}")
            self._set("launching", "校验通过，正在启动安装程序...")
            self._launcher(target)
            self._log("OK", f"已启动安装程序 {name}（/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /SP-），客户端将自动关闭并在升级后重新打开")
            self._set("launched", "安装程序已启动，客户端将自动关闭并在升级后重新打开")
        except Exception as exc:
            try:
                part.unlink(missing_ok=True)
            except Exception:
                pass
            self._log("ERR", f"升级失败：{exc}")
            self._set("error", f"升级失败：{exc}", error=str(exc))
