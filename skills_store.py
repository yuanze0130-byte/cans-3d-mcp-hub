"""Hub catalog, verified local mirror, explicit ZIP downloads, and safe managed Skills install."""
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "ui" / "skills"
SITE = os.getenv("CANS_SKILLS_URL", "https://cans.mcp.xiaozestudio.top/skills").rstrip("/")
CACHE = Path(os.getenv("LOCALAPPDATA", Path.home())) / "3D-MCP-Hub" / "skills"
DOWNLOADS = Path.home() / "Downloads"
LOCK = threading.Lock()

OFFICIAL_SITE_URL = "https://cans.mcp.xiaozestudio.top/skills/"
INSTALL_HOME: Path | None = None

DEFAULT_DCC = "3dsmax"
KNOWN_DCCS = ("3dsmax", "blender", "c4d", "houdini", "rhino", "unreal", "sketchup", "maya")
DCC_ALIASES = {
    "3dsmax": "3dsmax",
    "3ds-max": "3dsmax",
    "3ds_max": "3dsmax",
    "max": "3dsmax",
    "autodesk-3dsmax": "3dsmax",
    "blender": "blender",
    "blender3d": "blender",
    "c4d": "c4d",
    "cinema4d": "c4d",
    "cinema-4d": "c4d",
    "cinema_4d": "c4d",
    "houdini": "houdini",
    "sidefx-houdini": "houdini",
    "rhino": "rhino",
    "rhino3d": "rhino",
    "rhino-3d": "rhino",
    "rhino_3d": "rhino",
    "rhino8": "rhino",
    "rhino-8": "rhino",
    "rhinoceros": "rhino",
    "unreal": "unreal",
    "ue": "unreal",
    "ue4": "unreal",
    "ue5": "unreal",
    "unrealengine": "unreal",
    "unreal-engine": "unreal",
    "unreal_engine": "unreal",
    "sketchup": "sketchup",
    "sketch-up": "sketchup",
    "sketch_up": "sketchup",
    "su": "sketchup",
    "maya": "maya",
    "autodesk-maya": "maya",
}
DEFAULT_SCHEMA_VERSION = 1
CURRENT_MANIFEST_SCHEMA = 2

MAX_ZIP_ENTRIES = 2000
MAX_UNCOMPRESSED_SIZE = 64 * 1024 * 1024
MAX_SINGLE_FILE_SIZE = 10 * 1024 * 1024
MAX_CATALOG_ENTRIES = 100
MAX_PACKAGE_BYTES = 32 * 1024 * 1024

DCC_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
PACKAGE_FILE_RE = re.compile(
    r"^cans-([a-z0-9][a-z0-9_-]{0,31})-skills-(\d+\.\d+\.\d+)(?:-(full|lite|standard))?\.zip$"
)
MANIFEST_FILE_RE = re.compile(
    r"^\.cans-([a-z0-9][a-z0-9_-]{0,31})-skills-manifest-(codex|agents)\.json$"
)

TARGET_META = {
    "codex": {"label": "Codex", "rel": (".codex", "skills"), "env": "CANS_SKILLS_CODEX_DIR"},
    "agents": {"label": "通用 Agents", "rel": (".agents", "skills"), "env": "CANS_SKILLS_AGENTS_DIR"},
}

ALLOWED_EDITIONS = ("full", "lite", "standard")
EDITION_LABELS = {
    "full": "完整版",
    "standard": "标准版",
    "lite": "精简版 Lite",
}

METADATA_FILENAMES = ("LICENSE", "NOTICE.md")

WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _user_home() -> Path:
    if sys.platform == "win32":
        profile = os.environ.get("USERPROFILE")
        if profile:
            return Path(profile)
    return Path.home()


def _normalize_target(target: str | None) -> str:
    value = (target or "codex").strip().lower()
    if value not in TARGET_META:
        raise ValueError("不支持的安装目标，仅支持 codex 或 agents")
    return value


def _normalize_dcc(dcc: str | None) -> str:
    if dcc is None or dcc == "":
        return DEFAULT_DCC
    if not isinstance(dcc, str):
        raise ValueError("DCC 标识必须为字符串")
    value = dcc.strip().lower()
    if not DCC_RE.fullmatch(value):
        raise ValueError(f"不支持的 DCC 标识: {dcc!r}")
    return DCC_ALIASES.get(value, value)


def get_target_dir(target: str = "codex") -> Path:
    key = _normalize_target(target)
    meta = TARGET_META[key]
    override_dir = os.environ.get(meta["env"])
    if override_dir:
        return Path(override_dir).expanduser()
    override_home = os.environ.get("CANS_SKILLS_INSTALL_HOME")
    if override_home:
        return Path(override_home).expanduser().joinpath(*meta["rel"])
    if INSTALL_HOME is not None:
        return Path(INSTALL_HOME).joinpath(*meta["rel"])
    return _user_home().joinpath(*meta["rel"])


def _codex_config_path() -> Path:
    override_cfg = os.environ.get("CANS_SKILLS_CODEX_CONFIG")
    if override_cfg:
        return Path(override_cfg).expanduser()
    override_home = os.environ.get("CANS_SKILLS_INSTALL_HOME")
    if override_home:
        return Path(override_home).expanduser() / ".codex" / "config.toml"
    if INSTALL_HOME is not None:
        return Path(INSTALL_HOME) / ".codex" / "config.toml"
    return _user_home() / ".codex" / "config.toml"


def _snapshot_codex_config() -> dict:
    """Strictly read-only snapshot of Codex config.toml for integrity verification."""
    cfg = _codex_config_path()
    try:
        exists = cfg.exists()
    except OSError as exc:
        return {
            "path": str(cfg),
            "exists": False,
            "sha256": None,
            "size": 0,
            "readable": False,
            "error": str(exc),
        }
    if not exists:
        return {
            "path": str(cfg),
            "exists": False,
            "sha256": None,
            "size": 0,
            "readable": True,
            "error": None,
        }
    try:
        if not cfg.is_file():
            return {
                "path": str(cfg),
                "exists": True,
                "sha256": None,
                "size": 0,
                "readable": False,
                "error": "config.toml 不是常规文件",
            }
        data = cfg.read_bytes()
        return {
            "path": str(cfg),
            "exists": True,
            "sha256": _sha256_bytes(data),
            "size": len(data),
            "readable": True,
            "error": None,
        }
    except OSError as exc:
        return {
            "path": str(cfg),
            "exists": True,
            "sha256": None,
            "size": 0,
            "readable": False,
            "error": str(exc),
        }


def _manifest_path(target: str, target_dir: Path, dcc: str = DEFAULT_DCC) -> Path:
    dcc_key = _normalize_dcc(dcc)
    return target_dir.parent / f".cans-{dcc_key}-skills-manifest-{target}.json"


def _metadata_dir(target: str, target_dir: Path, dcc: str = DEFAULT_DCC) -> Path:
    dcc_key = _normalize_dcc(dcc)
    return target_dir.parent / f".cans-{dcc_key}-skills-meta-{target}"


def _backup_root(target: str, target_dir: Path, dcc: str = DEFAULT_DCC) -> Path:
    dcc_key = _normalize_dcc(dcc)
    return target_dir.parent / f".cans-{dcc_key}-skills-backups-{target}"


def _package_id(dcc: str = DEFAULT_DCC) -> str:
    return f"cans-{_normalize_dcc(dcc)}-skills"


def fetch(name, limit):
    url = SITE + "/" + name
    origin = urlsplit(SITE)
    if origin.scheme != "https" or not origin.hostname or origin.query or origin.fragment:
        raise ValueError("请设置 HTTPS 技能目录")
    with urllib.request.urlopen(url, timeout=6) as res:
        if res.url != url:
            raise ValueError("技能下载地址发生跳转")
        data = res.read(limit + 1)
        if len(data) > limit:
            raise ValueError("响应超出大小限制")
        return data


def _validate_positive_int(value, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} 无效")
    return value


def _normalize_changelog(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        return [text] if text else []
    if isinstance(raw, list):
        out: list[str] = []
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("changelog 列表项必须为非空字符串")
            out.append(item.strip())
        return out
    raise ValueError("changelog 格式无效")


def _normalize_skill_label(item) -> str:
    if isinstance(item, str):
        label = item.strip()
        if not label:
            raise ValueError("技能名称不能为空")
        return label
    if isinstance(item, dict):
        for key in ("title", "name", "id"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        raise ValueError("skills 对象项缺少有效的 title/name/id")
    raise ValueError("skills 列表项格式无效")


def _normalize_catalog_entry(raw, default_schema: int) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("技能信息无效")

    raw_schema = raw.get("schema_version")
    schema_version = default_schema if raw_schema is None else _validate_positive_int(raw_schema, "schema_version")

    filename = raw.get("file")
    if not isinstance(filename, str):
        raise ValueError("技能包文件名无效")
    m = PACKAGE_FILE_RE.fullmatch(filename)
    if not m:
        raise ValueError(f"技能包文件名无效: {filename!r}")
    file_dcc_raw, file_version, file_edition = m.groups()
    file_dcc = _normalize_dcc(file_dcc_raw)

    raw_dcc = raw.get("dcc")
    if raw_dcc is None:
        dcc = file_dcc
    else:
        dcc = _normalize_dcc(raw_dcc)
        if dcc != file_dcc:
            raise ValueError(f"技能包 dcc 与文件名不匹配: {dcc!r} vs {file_dcc!r}")

    expected_pkg_id = _package_id(dcc)
    raw_pkg_id = raw.get("package_id")
    if raw_pkg_id is not None and raw_pkg_id not in (expected_pkg_id, f"cans-{file_dcc_raw}-skills"):
        raise ValueError("技能包 package_id 与 dcc 不匹配")

    version = raw.get("version")
    if not isinstance(version, str) or not SEMVER_RE.fullmatch(version) or version != file_version:
        raise ValueError("技能包版本无效")

    raw_edition = raw.get("edition")
    if raw_edition is None:
        edition = file_edition or "full"
    else:
        if not isinstance(raw_edition, str):
            raise ValueError("技能包 edition 无效")
        edition = raw_edition.strip().lower()
    if edition not in ALLOWED_EDITIONS:
        raise ValueError(f"不支持的技能包 edition: {edition!r}")
    if file_edition is not None and edition != file_edition:
        raise ValueError("技能包 edition 与文件名不匹配")

    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("技能包名称无效")

    sha256 = raw.get("sha256")
    if not isinstance(sha256, str) or not SHA256_RE.fullmatch(sha256):
        raise ValueError("技能包 SHA-256 格式无效")

    size = raw.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or not (0 < size <= MAX_PACKAGE_BYTES):
        raise ValueError("技能包大小无效")

    min_mcp_version = raw.get("min_mcp_version")
    if min_mcp_version is not None:
        if not isinstance(min_mcp_version, str) or not SEMVER_RE.fullmatch(min_mcp_version):
            raise ValueError("min_mcp_version 格式无效")

    changelog = _normalize_changelog(raw.get("changelog"))

    raw_topics = raw.get("topics")
    raw_skills = raw.get("skills")

    topics: list[str] | None = None
    if raw_topics is not None:
        if not isinstance(raw_topics, list) or not raw_topics or not all(
            isinstance(t, str) and t.strip() for t in raw_topics
        ):
            raise ValueError("topics 必须为非空字符串列表")
        topics = [t.strip() for t in raw_topics]

    skills: list | None = None
    if raw_skills is not None:
        if not isinstance(raw_skills, list) or not raw_skills:
            raise ValueError("skills 必须为非空列表")
        derived_labels = [_normalize_skill_label(item) for item in raw_skills]
        skills = [dict(item) if isinstance(item, dict) else item.strip() for item in raw_skills]
        if topics is None:
            topics = derived_labels

    if topics is None:
        raise ValueError("技能包缺少有效的 topics 或 skills")
    if skills is None:
        skills = list(topics)

    return {
        "schema_version": schema_version,
        "dcc": dcc,
        "package_id": expected_pkg_id,
        "file": filename,
        "name": name.strip(),
        "edition": edition,
        "version": version,
        "min_mcp_version": min_mcp_version,
        "changelog": changelog,
        "topics": topics,
        "skills": skills,
        "size": size,
        "sha256": sha256,
    }


def catalog(data) -> list[dict]:
    parsed = json.loads(data)
    if isinstance(parsed, list):
        default_schema = DEFAULT_SCHEMA_VERSION
        rows_raw = parsed
    elif isinstance(parsed, dict):
        default_schema = _validate_positive_int(parsed.get("schema_version"), "schema_version")
        rows_raw = parsed.get("packages")
    else:
        raise ValueError("技能列表无效")

    if not isinstance(rows_raw, list) or not 1 <= len(rows_raw) <= MAX_CATALOG_ENTRIES:
        raise ValueError("技能列表无效")

    normalized: list[dict] = []
    seen_files: set[str] = set()
    for raw in rows_raw:
        entry = _normalize_catalog_entry(raw, default_schema)
        if entry["file"] in seen_files:
            raise ValueError(f"技能包文件名重复: {entry['file']}")
        seen_files.add(entry["file"])
        normalized.append(entry)
    return normalized


def is_lite_package(row: dict) -> bool:
    return str(row.get("edition", "")).strip().lower() == "lite"


def filter_client_packages(rows: list[dict], dcc: str | None = None) -> list[dict]:
    dcc_key = _normalize_dcc(dcc) if dcc else None
    out: list[dict] = []
    for row in rows:
        if is_lite_package(row):
            continue
        if dcc_key is not None and row.get("dcc", DEFAULT_DCC) != dcc_key:
            continue
        out.append(row)
    return out


def group_packages_by_dcc(rows: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        dcc_key = _normalize_dcc(row.get("dcc", DEFAULT_DCC))
        grouped.setdefault(dcc_key, []).append(row)
    return grouped


def _package_rank_key(row: dict) -> tuple:
    return (
        _version_tuple(str(row.get("version", "0.0.0"))),
        1 if str(row.get("edition", "")).strip().lower() == "full" else 0,
        int(row.get("size", 0)),
        str(row.get("file", "")),
    )


def select_primary_packages_by_dcc(rows: list[dict]) -> dict[str, dict]:
    """Select at most one non-lite official package per normalized DCC (newest version, full preferred)."""
    grouped: dict[str, list[dict]] = {}
    for row in filter_client_packages(rows):
        dcc_key = _normalize_dcc(row.get("dcc", DEFAULT_DCC))
        grouped.setdefault(dcc_key, []).append(row)
    out: dict[str, dict] = {}
    for dcc_key, items in grouped.items():
        best = _pick_latest_package(items, dcc=dcc_key)
        if best is not None:
            out[dcc_key] = best
    return out


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def valid(data, row):
    return len(data) == row["size"] and _sha256_bytes(data) == row["sha256"]


def _available_catalog() -> tuple[list[dict], str]:
    try:
        rows = catalog((CACHE / "catalog.json").read_bytes())
        if all((CACHE / r["sha256"]).is_file() and valid((CACHE / r["sha256"]).read_bytes(), r) for r in rows):
            return rows, "cache"
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return catalog((ROOT / "catalog.json").read_bytes()), "bundled"


def _source_mode_from_status(status: str) -> str:
    if status.startswith("网站已同步"):
        return "synced"
    if "已校验缓存" in status:
        return "cache"
    return "bundled"


def _validate_rel_parts(raw_parts: list[str]) -> list[str]:
    if not raw_parts:
        raise ValueError("技能包包含空路径")
    for part in raw_parts:
        if not part or part in (".", ".."):
            raise ValueError(f"技能包包含非法路径段: {part!r}")
        if ":" in part or "\x00" in part or "\\" in part or "/" in part:
            raise ValueError(f"技能包包含非法字符: {part!r}")
        if part.endswith(" ") or part.endswith("."):
            raise ValueError(f"技能包包含不兼容 Windows 的路径: {part!r}")
        stem = part.split(".", 1)[0].upper()
        if stem in WINDOWS_RESERVED_NAMES:
            raise ValueError(f"技能包包含 Windows 保留名: {part!r}")
    return raw_parts


def _is_valid_skill_md(data: bytes) -> bool:
    if not data or not data.strip():
        return False
    try:
        return bool(data.decode("utf-8").strip())
    except UnicodeDecodeError:
        return False


def _extract_verified_entries(body: bytes) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """Validate archive structure/safety and return (skill_files, metadata_files)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(body))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("技能包不是有效的 ZIP 文件") from exc

    with zf:
        if zf.testzip() is not None:
            raise ValueError("技能包 ZIP CRC 校验失败")
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError("技能包文件数量超出安全上限")

        raw_seen: set[str] = set()
        rel_seen_lower: set[str] = set()
        meta_files: dict[str, bytes] = {}
        extracted: dict[str, bytes] = {}
        declared_skill_dirs: set[str] = set()
        total_size = 0

        for info in infos:
            name = info.filename
            if name in raw_seen:
                raise ValueError(f"技能包存在重复条目: {name}")
            raw_seen.add(name)

            if info.flag_bits & 0x1:
                raise ValueError("技能包包含加密条目，已拒绝")
            if not name or "\x00" in name or "\\" in name:
                raise ValueError(f"技能包包含非法路径: {name!r}")
            if name.startswith("/") or name.startswith("//") or re.match(r"^[A-Za-z]:", name):
                raise ValueError(f"技能包包含绝对路径或盘符: {name}")

            mode = info.external_attr >> 16
            ftype = stat.S_IFMT(mode)
            if ftype == stat.S_IFLNK:
                raise ValueError(f"技能包包含符号链接，已拒绝: {name}")
            if ftype != 0 and ftype not in (stat.S_IFREG, stat.S_IFDIR):
                raise ValueError(f"技能包包含不支持的文件类型: {name}")

            is_dir = info.is_dir() or name.endswith("/")
            stripped = name[:-1] if name.endswith("/") else name
            if not stripped:
                raise ValueError("技能包包含空路径条目")
            parts = _validate_rel_parts(stripped.split("/"))

            if is_dir:
                if parts[0] != "skills":
                    raise ValueError(f"技能包包含非预期目录: {name}")
                if len(parts) >= 2 and parts[1] != "references":
                    declared_skill_dirs.add(parts[1])
                continue

            if len(parts) == 1:
                if parts[0] not in METADATA_FILENAMES:
                    raise ValueError(f"技能包根目录包含非预期文件: {name}")
                remaining = MAX_UNCOMPRESSED_SIZE - total_size
                read_limit = min(MAX_SINGLE_FILE_SIZE, max(remaining, 0)) + 1
                with zf.open(info, "r") as fh:
                    meta_data = fh.read(read_limit)
                if len(meta_data) > MAX_SINGLE_FILE_SIZE or total_size + len(meta_data) > MAX_UNCOMPRESSED_SIZE:
                    raise ValueError("技能包解压大小超出安全上限")
                total_size += len(meta_data)
                meta_files[parts[0]] = meta_data
                continue

            if parts[0] != "skills":
                raise ValueError(f"技能包包含非预期路径: {name}")
            if len(parts) < 3:
                raise ValueError(f"技能包 skills/ 目录下不允许直接放置文件: {name}")

            rel = "/".join(parts[1:])
            rel_lower = rel.lower()
            if rel_lower in rel_seen_lower:
                raise ValueError(f"技能包存在大小写冲突的重复路径: {rel}")
            rel_seen_lower.add(rel_lower)

            if parts[1] != "references":
                declared_skill_dirs.add(parts[1])

            remaining = MAX_UNCOMPRESSED_SIZE - total_size
            read_limit = min(MAX_SINGLE_FILE_SIZE, max(remaining, 0)) + 1
            with zf.open(info, "r") as fh:
                data = fh.read(read_limit)
            if len(data) > MAX_SINGLE_FILE_SIZE:
                raise ValueError(f"单个文件超出大小上限: {rel}")
            total_size += len(data)
            if total_size > MAX_UNCOMPRESSED_SIZE:
                raise ValueError("技能包解压总大小超出安全上限")
            extracted[rel] = data

        for meta_name in METADATA_FILENAMES:
            if meta_name not in meta_files or not meta_files[meta_name].strip():
                raise ValueError(f"技能包缺少必需的 {meta_name}")

        skill_dirs = sorted(
            {rel.split("/", 1)[0] for rel in extracted if rel.split("/", 1)[0] != "references"}
            | declared_skill_dirs
        )
        if not skill_dirs:
            raise ValueError("技能包中未发现有效技能（缺少 <技能名>/SKILL.md）")

        missing_md: list[str] = []
        for sdir in skill_dirs:
            md_key = f"{sdir}/SKILL.md"
            if md_key not in extracted or not _is_valid_skill_md(extracted[md_key]):
                missing_md.append(sdir)
        if missing_md:
            sample = "、".join(missing_md[:5])
            raise ValueError(f"技能目录缺少有效的 SKILL.md：{sample}")

        return extracted, meta_files


def _load_candidate_rows() -> list[dict]:
    candidates: list[dict] = []
    if (CACHE / "catalog.json").is_file():
        try:
            candidates.extend(catalog((CACHE / "catalog.json").read_bytes()))
        except (OSError, ValueError, TypeError, KeyError):
            pass
    candidates.extend(catalog((ROOT / "catalog.json").read_bytes()))
    return candidates


def _resolve_verified_package(payload: dict) -> tuple[dict, bytes]:
    dcc = _normalize_dcc(payload.get("dcc"))
    sha = payload.get("sha256")
    edition = payload.get("edition")

    if edition is not None:
        if not isinstance(edition, str):
            raise ValueError("技能包版本类型无效")
        ed_norm = edition.strip().lower()
        if ed_norm == "lite":
            raise ValueError("客户端已移除精简版 Lite，请安装完整版技能包")
        if ed_norm not in ("full", "standard"):
            raise ValueError("技能包版本类型无效，仅支持完整版技能包")
    else:
        ed_norm = None

    candidates = _load_candidate_rows()
    if sha:
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
            raise ValueError("技能包 SHA-256 参数无效")
        matched_all = [r for r in candidates if r["sha256"] == sha]
        if matched_all and all(is_lite_package(r) for r in matched_all):
            raise ValueError("客户端已移除精简版 Lite，请安装完整版技能包")
        matched = [r for r in matched_all if not is_lite_package(r)]
        if payload.get("dcc") is not None:
            matched = [r for r in matched if r.get("dcc", DEFAULT_DCC) == dcc]
    else:
        avail, _ = _available_catalog()
        avail_dcc = filter_client_packages(avail, dcc=dcc)
        if ed_norm is not None:
            matched = [r for r in avail_dcc if r["edition"] == ed_norm]
        else:
            matched = sorted(
                avail_dcc,
                key=_package_rank_key,
                reverse=True,
            )

    for row in matched:
        for path in (CACHE / row["sha256"], ROOT / row["file"]):
            if not path.is_file():
                continue
            body = path.read_bytes()
            if valid(body, row):
                return row, body
    raise ValueError("没有匹配的已校验技能包，请重新同步")


def _load_manifest(path: Path, dcc: str = DEFAULT_DCC) -> tuple[dict | None, str | None]:
    expected_pkg_id = _package_id(dcc)
    if not path.exists():
        return None, None
    if path.is_symlink():
        return None, "安装清单是符号链接，已拒绝读取"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"安装清单已损坏: {exc}"
    schema = data.get("schema_version", 1) if isinstance(data, dict) else None
    if (not isinstance(data, dict)
            or schema not in (1, 2)
            or data.get("package_id") != expected_pkg_id
            or not isinstance(data.get("files"), dict)
            or not isinstance(data.get("version"), str)
            or data.get("edition") not in ALLOWED_EDITIONS
            or not SHA256_RE.fullmatch(str(data.get("sha256", "")))):
        return None, "安装清单格式无效"
    return data, None


def _ensure_safe_target_child(target_dir: Path, resolved_target: Path, rel: str) -> Path:
    parts = _validate_rel_parts(rel.split("/"))
    cur = target_dir
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"目标路径包含符号链接，已拒绝操作: {rel}")
    resolved = cur.resolve()
    if not resolved.is_relative_to(resolved_target):
        raise ValueError(f"目标路径超出技能目录范围，已拒绝操作: {rel}")
    return cur


def _remove_empty_managed_dirs(target_dir: Path, resolved_target: Path, rel_paths: list[str]) -> None:
    dirs: set[Path] = set()
    for rel in rel_paths:
        try:
            parts = _validate_rel_parts(rel.split("/"))
        except ValueError:
            continue
        for i in range(len(parts) - 1, 0, -1):
            dirs.add(target_dir.joinpath(*parts[:i]))
    for d in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        if d == target_dir or d.is_symlink() or not d.is_dir():
            continue
        try:
            if not d.resolve().is_relative_to(resolved_target):
                continue
            d.rmdir()
        except OSError:
            continue


def _version_tuple(version: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in version.split("."))
    except ValueError:
        return (0, 0, 0)


def _select_primary_package(avail_rows: list[dict], dcc: str = DEFAULT_DCC) -> dict | None:
    return _pick_latest_package(avail_rows, dcc=dcc)


def _pick_latest_package(avail_rows: list[dict], dcc: str = DEFAULT_DCC) -> dict | None:
    candidates = filter_client_packages(avail_rows, dcc=dcc)
    if not candidates:
        return None
    return sorted(
        candidates,
        key=_package_rank_key,
        reverse=True,
    )[0]


def _discover_installed_manifests(target: str, target_dir: Path) -> dict[str, tuple[Path, dict | None, str | None]]:
    """Discover all per-DCC managed manifests for the given target."""
    found: dict[str, tuple[Path, dict | None, str | None]] = {}
    parent = target_dir.parent
    if not parent.is_dir() or parent.is_symlink():
        return found
    try:
        entries = sorted(parent.iterdir(), key=lambda p: p.name)
    except OSError:
        return found
    for entry in entries:
        m = MANIFEST_FILE_RE.fullmatch(entry.name)
        if not m:
            continue
        raw_dcc, entry_target = m.groups()
        if entry_target != target:
            continue
        dcc_key = _normalize_dcc(raw_dcc)
        # Prefer canonical manifest path if both alias and canonical somehow exist.
        if dcc_key in found and raw_dcc != dcc_key:
            continue
        manifest, m_err = _load_manifest(entry, dcc_key)
        found[dcc_key] = (entry, manifest, m_err)
    return found


def _evaluate_config_health(manifest: dict | None) -> dict:
    current = _snapshot_codex_config()
    if manifest is None:
        return {
            "path": current["path"],
            "exists": current["exists"],
            "readable": current["readable"],
            "untouched": current["readable"],
            "status": "not_installed" if current["readable"] else "unreadable",
            "error": current["error"],
        }
    baseline = manifest.get("codex_config_snapshot")
    if not isinstance(baseline, dict) or "exists" not in baseline:
        return {
            "path": current["path"],
            "exists": current["exists"],
            "readable": current["readable"],
            "untouched": current["readable"],
            "status": "unrecorded" if current["readable"] else "unreadable",
            "error": current["error"],
        }
    if not current["readable"]:
        return {
            "path": current["path"],
            "exists": current["exists"],
            "readable": False,
            "untouched": False,
            "status": "unreadable",
            "error": current["error"],
        }
    if bool(baseline.get("exists")) == current["exists"] and baseline.get("sha256") == current["sha256"]:
        return {
            "path": current["path"],
            "exists": current["exists"],
            "readable": True,
            "untouched": True,
            "status": "unchanged" if current["exists"] else "absent_unchanged",
            "error": None,
        }
    return {
        "path": current["path"],
        "exists": current["exists"],
        "readable": True,
        "untouched": False,
        "status": "changed_externally",
        "error": None,
    }


def _evaluate_metadata_health(manifest: dict, target: str, target_dir: Path, dcc: str) -> dict:
    meta_dir = _metadata_dir(target, target_dir, dcc)
    recorded = manifest.get("metadata_files")
    if not isinstance(recorded, dict) or not recorded:
        return {
            "metadata_dir": str(meta_dir),
            "recorded": False,
            "metadata_ok": True,
            "missing_metadata": [],
            "modified_metadata": [],
        }

    missing: list[str] = []
    modified: list[str] = []
    if meta_dir.is_symlink() or not meta_dir.is_dir():
        return {
            "metadata_dir": str(meta_dir),
            "recorded": True,
            "metadata_ok": False,
            "missing_metadata": sorted(recorded.keys()),
            "modified_metadata": [],
        }

    resolved_meta = meta_dir.resolve()
    for fname, fmeta in sorted(recorded.items()):
        if fname not in METADATA_FILENAMES or not isinstance(fmeta, dict):
            modified.append(str(fname))
            continue
        expected_sha = str(fmeta.get("sha256", ""))
        if not SHA256_RE.fullmatch(expected_sha):
            modified.append(fname)
            continue
        try:
            fpath = _ensure_safe_target_child(meta_dir, resolved_meta, fname)
        except ValueError:
            modified.append(fname)
            continue
        if not fpath.is_file():
            missing.append(fname)
            continue
        try:
            if _sha256_file(fpath) != expected_sha:
                modified.append(fname)
        except OSError:
            modified.append(fname)

    return {
        "metadata_dir": str(meta_dir),
        "recorded": True,
        "metadata_ok": not missing and not modified,
        "missing_metadata": missing,
        "modified_metadata": modified,
    }


def _evaluate_skills_health(manifest: dict, target_dir: Path) -> dict:
    skill_dirs = manifest.get("skill_dirs") if isinstance(manifest.get("skill_dirs"), list) else []
    if not target_dir.is_dir() or target_dir.is_symlink():
        return {
            "skills_checked": len(skill_dirs),
            "skills_valid": 0,
            "invalid_skills": [str(s) for s in skill_dirs[:50]],
            "skills_ok": False if skill_dirs else True,
        }
    resolved_target = target_dir.resolve()
    valid_count = 0
    invalid: list[str] = []
    for sdir in skill_dirs:
        if not isinstance(sdir, str) or not sdir:
            invalid.append(str(sdir))
            continue
        try:
            md_path = _ensure_safe_target_child(target_dir, resolved_target, f"{sdir}/SKILL.md")
        except ValueError:
            invalid.append(sdir)
            continue
        if not md_path.is_file():
            invalid.append(sdir)
            continue
        try:
            if _is_valid_skill_md(md_path.read_bytes()):
                valid_count += 1
            else:
                invalid.append(sdir)
        except OSError:
            invalid.append(sdir)

    return {
        "skills_checked": len(skill_dirs),
        "skills_valid": valid_count,
        "invalid_skills": invalid[:50],
        "skills_ok": len(skill_dirs) > 0 and not invalid,
    }


def _build_health_summary(integrity: str, skills_h: dict, meta_h: dict, cfg_h: dict) -> str:
    issues: list[str] = []
    if not skills_h["skills_ok"]:
        issues.append(
            f"有效 SKILL.md {skills_h['skills_valid']}/{skills_h['skills_checked']}"
        )
    if integrity == "modified":
        issues.append("存在本地修改的受管文件")
    elif integrity == "missing":
        issues.append("存在缺失的受管文件")
    if meta_h["recorded"] and not meta_h["metadata_ok"]:
        issues.append("LICENSE/NOTICE 元数据缺失或已修改")
    if not cfg_h["untouched"]:
        if cfg_h["status"] == "changed_externally":
            issues.append("Codex config.toml 在安装后发生外部变更")
        else:
            issues.append("Codex config.toml 无法读取")

    if not issues:
        meta_note = "LICENSE/NOTICE 已保留" if meta_h["recorded"] else "旧版清单未记录元数据"
        cfg_note_map = {
            "unchanged": "Codex config.toml 未被修改",
            "absent_unchanged": "Codex config.toml 不存在（未创建）",
            "unrecorded": "旧版清单未记录 config.toml 基线",
        }
        cfg_note = cfg_note_map.get(cfg_h["status"], "Codex config.toml 正常")
        return f"健康检查通过：{skills_h['skills_valid']}/{skills_h['skills_checked']} 项技能 SKILL.md 有效 · {meta_note} · {cfg_note}"
    return "健康检查发现异常：" + "；".join(issues)


def _target_status(target: str, packages: list[dict] | None = None, dcc: str = DEFAULT_DCC) -> dict:
    key = _normalize_target(target)
    dcc_key = _normalize_dcc(dcc)
    meta = TARGET_META[key]
    target_dir = get_target_dir(key)
    mpath = _manifest_path(key, target_dir, dcc_key)
    meta_dir = _metadata_dir(key, target_dir, dcc_key)
    manifest, m_err = _load_manifest(mpath, dcc_key)

    base = {
        "target": key,
        "dcc": dcc_key,
        "package_id": _package_id(dcc_key),
        "label": meta["label"],
        "path": str(target_dir),
        "dir_exists": target_dir.exists(),
        "manifest_path": str(mpath),
        "metadata_dir": str(meta_dir),
        "installed": False,
        "version": None,
        "edition": None,
        "edition_label": None,
        "legacy_edition": False,
        "sha256": None,
        "installed_at": None,
        "skill_count": 0,
        "file_count": 0,
        "integrity": "not_installed",
        "integrity_ok": True,
        "missing_files": [],
        "modified_files": [],
        "missing_count": 0,
        "modified_count": 0,
        "update_available": False,
        "latest_version": None,
        "latest_edition": None,
        "latest_sha256": None,
        "health": {
            "ok": True,
            "skills_checked": 0,
            "skills_valid": 0,
            "invalid_skills": [],
            "skills_ok": True,
            "metadata_dir": str(meta_dir),
            "recorded": False,
            "metadata_ok": True,
            "missing_metadata": [],
            "modified_metadata": [],
            "config_toml": _evaluate_config_health(None),
            "summary": "尚未安装受管技能包（config.toml 仅只读检查）",
        },
        "error": None,
    }

    if m_err:
        base["integrity"] = "corrupt_manifest"
        base["integrity_ok"] = False
        base["health"]["ok"] = False
        base["health"]["summary"] = m_err
        base["error"] = m_err
        return base

    if manifest is None:
        return base

    resolved_target = target_dir.resolve()
    missing: list[str] = []
    modified: list[str] = []
    for rel, fmeta in manifest["files"].items():
        if not isinstance(fmeta, dict) or not SHA256_RE.fullmatch(str(fmeta.get("sha256", ""))):
            modified.append(rel)
            continue
        try:
            fpath = _ensure_safe_target_child(target_dir, resolved_target, rel)
        except ValueError:
            modified.append(rel)
            continue
        if not fpath.is_file():
            missing.append(rel)
            continue
        try:
            if _sha256_file(fpath) != fmeta["sha256"]:
                modified.append(rel)
        except OSError:
            modified.append(rel)

    if modified:
        integrity = "modified"
    elif missing:
        integrity = "missing"
    else:
        integrity = "ok"

    avail_rows = packages
    if avail_rows is None:
        try:
            avail_rows, _ = _available_catalog()
        except (OSError, ValueError, TypeError, KeyError):
            avail_rows = []

    latest = _pick_latest_package(avail_rows, dcc=dcc_key)
    legacy_edition = manifest["edition"] == "lite"
    update_available = False
    if latest:
        base["latest_version"] = latest["version"]
        base["latest_edition"] = latest["edition"]
        base["latest_sha256"] = latest["sha256"]
        if legacy_edition:
            update_available = True
        elif (
            _version_tuple(latest["version"]) > _version_tuple(manifest["version"])
            or (latest["version"] == manifest["version"] and latest["sha256"] != manifest["sha256"])
        ):
            update_available = True

    skills_h = _evaluate_skills_health(manifest, target_dir)
    meta_h = _evaluate_metadata_health(manifest, key, target_dir, dcc_key)
    cfg_h = _evaluate_config_health(manifest)
    health_ok = (integrity == "ok") and skills_h["skills_ok"] and meta_h["metadata_ok"] and cfg_h["untouched"]
    health = {
        "ok": health_ok,
        **skills_h,
        **meta_h,
        "config_toml": cfg_h,
        "summary": _build_health_summary(integrity, skills_h, meta_h, cfg_h),
    }

    ed_label = "精简版 Lite（旧版）" if legacy_edition else EDITION_LABELS.get(manifest["edition"], manifest["edition"])
    skill_dirs = manifest.get("skill_dirs") if isinstance(manifest.get("skill_dirs"), list) else []
    base.update({
        "installed": True,
        "version": manifest["version"],
        "edition": manifest["edition"],
        "edition_label": ed_label,
        "legacy_edition": legacy_edition,
        "sha256": manifest["sha256"],
        "installed_at": manifest.get("installed_at"),
        "skill_count": len(skill_dirs),
        "file_count": len(manifest["files"]),
        "integrity": integrity,
        "integrity_ok": integrity == "ok",
        "missing_files": missing[:50],
        "modified_files": modified[:50],
        "missing_count": len(missing),
        "modified_count": len(modified),
        "update_available": update_available,
        "health": health,
    })
    return base


def get_install_status(packages: list[dict] | None = None, dcc: str | None = None) -> dict:
    primary_dcc = _normalize_dcc(dcc)
    avail_rows = packages
    if avail_rows is None:
        try:
            avail_rows, _ = _available_catalog()
        except (OSError, ValueError, TypeError, KeyError):
            avail_rows = []

    ordered_dccs: list[str] = []
    seen: set[str] = set()

    def _add_dcc(raw_d: str | None) -> None:
        if not raw_d:
            return
        try:
            norm = _normalize_dcc(raw_d)
        except ValueError:
            return
        if norm not in seen:
            seen.add(norm)
            ordered_dccs.append(norm)

    for d in KNOWN_DCCS:
        _add_dcc(d)
    _add_dcc(primary_dcc)
    for r in avail_rows:
        _add_dcc(r.get("dcc", DEFAULT_DCC))
    for t_key in ("codex", "agents"):
        for d in _discover_installed_manifests(t_key, get_target_dir(t_key)):
            _add_dcc(d)

    by_dcc: dict[str, dict] = {}
    for d in ordered_dccs:
        by_dcc[d] = {
            "codex": _target_status("codex", avail_rows, d),
            "agents": _target_status("agents", avail_rows, d),
        }

    return {
        "ok": True,
        "dcc": primary_dcc,
        "site_url": OFFICIAL_SITE_URL,
        "targets": by_dcc[primary_dcc],
        "by_dcc": by_dcc,
    }


def _backup_file(backup_dir: Path, target_dir: Path, rel: str) -> None:
    src = target_dir / Path(*rel.split("/"))
    if src.is_file() and not src.is_symlink():
        dst = backup_dir / Path(*rel.split("/"))
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _ensure_dir_tracked(path: Path, created_dirs: list[Path]) -> None:
    missing: list[Path] = []
    cur = path
    while not cur.exists():
        missing.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for d in reversed(missing):
        d.mkdir(exist_ok=True)
        created_dirs.append(d)


def _swap_stage_dir(src_dir: Path, dst_dir: Path, saved_dir: Path | None, journal: list[tuple]) -> None:
    """Windows-safe directory replacement: rename existing dir aside, then rename staged dir in."""
    if dst_dir.exists():
        if saved_dir is None:
            raise ValueError(f"缺少目录回滚位置: {dst_dir}")
        saved_dir.parent.mkdir(parents=True, exist_ok=True)
        os.rename(dst_dir, saved_dir)
        journal.append(("dir_moved_out", dst_dir, saved_dir))
    os.rename(src_dir, dst_dir)
    journal.append(("dir_moved_in", dst_dir, src_dir))


def _swap_stage_file(src_file: Path, dst_file: Path, saved_file: Path | None, journal: list[tuple], created_dirs: list[Path]) -> None:
    """Atomically move a staged file into place while recording rollback state."""
    _ensure_dir_tracked(dst_file.parent, created_dirs)
    if dst_file.exists():
        if saved_file is None:
            raise ValueError(f"缺少文件回滚位置: {dst_file}")
        saved_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst_file, saved_file)
        os.replace(src_file, dst_file)
        journal.append(("file_replaced", dst_file, saved_file))
    else:
        os.replace(src_file, dst_file)
        journal.append(("file_created", dst_file, src_file))


def _rollback_journal(journal: list[tuple], created_dirs: list[Path]) -> None:
    for entry in reversed(journal):
        kind = entry[0]
        try:
            if kind == "manifest":
                _, mpath, saved = entry
                if saved is not None and saved.exists():
                    os.replace(saved, mpath)
                else:
                    mpath.unlink(missing_ok=True)
            elif kind == "file_replaced":
                _, dst_file, saved_file = entry
                if saved_file.exists():
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(saved_file, dst_file)
            elif kind == "file_created":
                _, dst_file, _src_file = entry
                dst_file.unlink(missing_ok=True)
            elif kind == "file_moved_out":
                _, orig_file, saved_file = entry
                if saved_file.exists():
                    orig_file.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(saved_file, orig_file)
            elif kind == "dir_moved_in":
                _, dst_dir, stage_src = entry
                if dst_dir.exists():
                    stage_src.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(dst_dir, stage_src)
            elif kind == "dir_moved_out":
                _, orig_dir, saved_dir = entry
                if saved_dir.exists() and not orig_dir.exists():
                    orig_dir.parent.mkdir(parents=True, exist_ok=True)
                    os.rename(saved_dir, orig_dir)
        except OSError:
            continue

    for d in reversed(created_dirs):
        try:
            if d.is_dir() and not d.is_symlink():
                d.rmdir()
        except OSError:
            continue


def _write_staged_tree(
    stage_skills: Path,
    stage_meta: Path,
    new_files: dict[str, bytes],
    meta_files: dict[str, bytes],
    new_skill_dirs: list[str],
) -> None:
    stage_skills.mkdir(parents=True, exist_ok=True)
    stage_meta.mkdir(parents=True, exist_ok=True)
    resolved_stage_skills = stage_skills.resolve()
    resolved_stage_meta = stage_meta.resolve()

    for rel, data in new_files.items():
        dst = _ensure_safe_target_child(stage_skills, resolved_stage_skills, rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)

    for fname, data in meta_files.items():
        dst = _ensure_safe_target_child(stage_meta, resolved_stage_meta, fname)
        dst.write_bytes(data)

    # Verify staged tree on disk before touching live target_dir.
    for sdir in new_skill_dirs:
        md = _ensure_safe_target_child(stage_skills, resolved_stage_skills, f"{sdir}/SKILL.md")
        if not md.is_file() or not _is_valid_skill_md(md.read_bytes()):
            raise ValueError(f"暂存校验失败：技能目录缺少有效的 SKILL.md ({sdir})")
    for rel, data in new_files.items():
        dst = _ensure_safe_target_child(stage_skills, resolved_stage_skills, rel)
        if _sha256_file(dst) != _sha256_bytes(data):
            raise ValueError(f"暂存校验失败：文件哈希不一致 ({rel})")
    for fname in METADATA_FILENAMES:
        dst = _ensure_safe_target_child(stage_meta, resolved_stage_meta, fname)
        if not dst.is_file() or _sha256_file(dst) != _sha256_bytes(meta_files[fname]):
            raise ValueError(f"暂存校验失败：元数据校验失败 ({fname})")


def _is_whole_dir_safe_for_obsolete_move(
    dir_path: Path,
    dir_name: str,
    prev_files: dict,
    preserved_files: set[str],
) -> bool:
    if not dir_path.is_dir() or dir_path.is_symlink():
        return False
    prefix = f"{dir_name}/"
    for rel in preserved_files:
        if rel.startswith(prefix):
            return False
    for root, dirs, files in os.walk(dir_path):
        for d in dirs:
            if (Path(root) / d).is_symlink():
                return False
        for f in files:
            fpath = Path(root) / f
            if fpath.is_symlink():
                return False
            rel = f"{dir_name}/{fpath.relative_to(dir_path).as_posix()}"
            if rel not in prev_files:
                return False
    return True


def install_package(payload: dict) -> dict:
    target = _normalize_target(payload.get("target"))
    overwrite_modified = bool(payload.get("overwrite_modified", False))
    row, body = _resolve_verified_package(payload)
    dcc_key = _normalize_dcc(row.get("dcc"))
    new_files, meta_files = _extract_verified_entries(body)

    target_dir = get_target_dir(target)
    if target_dir.is_symlink():
        raise ValueError(f"目标目录是符号链接，已拒绝安装: {target_dir}")
    resolved_target = target_dir.resolve()

    meta_dir = _metadata_dir(target, target_dir, dcc_key)
    if meta_dir.is_symlink():
        raise ValueError(f"元数据目录是符号链接，已拒绝安装: {meta_dir}")
    if meta_dir.exists() and not meta_dir.is_dir():
        raise ValueError(f"元数据路径已存在非目录文件，已拒绝安装: {meta_dir}")

    mpath = _manifest_path(target, target_dir, dcc_key)
    prev_manifest, m_err = _load_manifest(mpath, dcc_key)
    if m_err:
        raise ValueError(f"{m_err}，为避免覆盖用户文件已中止安装")

    prev_files: dict = prev_manifest["files"] if prev_manifest else {}
    prev_skill_dirs = set(prev_manifest.get("skill_dirs", [])) if prev_manifest else set()

    new_skill_dirs = sorted({rel.split("/", 1)[0] for rel in new_files if rel.split("/", 1)[0] != "references"})
    shared_dirs = sorted({rel.split("/", 1)[0] for rel in new_files if rel.split("/", 1)[0] == "references"})

    # Cross-DCC managed ownership conflict check (prevents silent overwrite or uninstall deletion).
    other_owned_dirs: dict[str, str] = {}
    other_owned_files: dict[str, str] = {}
    for other_dcc, (_other_path, other_manifest, other_err) in _discover_installed_manifests(target, target_dir).items():
        if other_dcc == dcc_key or other_err or not other_manifest:
            continue
        for o_dir in (other_manifest.get("skill_dirs") or []):
            if isinstance(o_dir, str) and o_dir:
                other_owned_dirs[o_dir.lower()] = other_dcc
        for o_rel in (other_manifest.get("files") or {}):
            if isinstance(o_rel, str) and o_rel:
                other_owned_files[o_rel.lower()] = other_dcc

    cross_conflicts: list[str] = []
    conflict_owners: set[str] = set()
    for sdir in new_skill_dirs:
        owner = other_owned_dirs.get(sdir.lower())
        if owner:
            cross_conflicts.append(sdir)
            conflict_owners.add(owner)
    for rel in sorted(new_files):
        owner = other_owned_files.get(rel.lower())
        if owner:
            cross_conflicts.append(rel)
            conflict_owners.add(owner)
    if cross_conflicts:
        owners = "、".join(sorted(conflict_owners))
        sample = "、".join(cross_conflicts[:5])
        more = f" 等 {len(cross_conflicts)} 项" if len(cross_conflicts) > 5 else ""
        raise ValueError(
            f"安装冲突：以下路径已由其他受管技能包（{owners}）占用（{sample}{more}），为避免跨软件覆盖或卸载误删已中止安装"
        )

    # Pre-flight conflict and symlink checks (zero writes if anything fails).
    unmanaged_dirs: list[str] = []
    for sdir in new_skill_dirs:
        p = target_dir / sdir
        if p.is_symlink():
            raise ValueError(f"目标技能目录是符号链接，已拒绝安装: {sdir}")
        if p.exists() and sdir not in prev_skill_dirs:
            unmanaged_dirs.append(sdir)

    unmanaged_files: list[str] = []
    for rel in new_files:
        p = _ensure_safe_target_child(target_dir, resolved_target, rel)
        if p.is_dir():
            raise ValueError(f"目标路径已存在同名目录，已拒绝覆盖: {rel}")
        if p.exists() and rel not in prev_files:
            unmanaged_files.append(rel)

    if unmanaged_dirs:
        sample = "、".join(unmanaged_dirs[:5])
        more = f" 等 {len(unmanaged_dirs)} 个" if len(unmanaged_dirs) > 5 else ""
        raise ValueError(f"目标目录已存在非本客户端安装的同名技能目录（{sample}{more}），为保护你的技能已取消覆盖")
    if unmanaged_files:
        sample = "、".join(unmanaged_files[:5])
        more = f" 等 {len(unmanaged_files)} 个" if len(unmanaged_files) > 5 else ""
        raise ValueError(f"目标位置已存在非受管同名文件（{sample}{more}），为保护你的资料已取消覆盖")

    # Detect user-modified managed files before staging/writing.
    modified_prev: set[str] = set()
    for rel, fmeta in prev_files.items():
        if not isinstance(fmeta, dict):
            continue
        p = _ensure_safe_target_child(target_dir, resolved_target, rel)
        if p.is_file():
            try:
                if _sha256_file(p) != fmeta.get("sha256"):
                    modified_prev.add(rel)
            except OSError:
                modified_prev.add(rel)

    # Read-only baseline snapshot of Codex config.toml prior to install.
    cfg_before = _snapshot_codex_config()

    # Check if we need to create target_dir.parent; if so track it safely.
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    stage_root = Path(tempfile.mkdtemp(prefix=f".cans-{dcc_key}-stage-", dir=target_dir.parent))
    stage_skills = stage_root / "skills"
    stage_meta = stage_root / "meta"
    rollback_root = stage_root / "rollback"

    backup_dir: Path | None = None
    if overwrite_modified and modified_prev:
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_dir = _backup_root(target, target_dir, dcc_key) / ts

    preserved_files: list[str] = []
    preserved_set: set[str] = set()
    written_count = 0
    removed_rels: list[str] = []
    removed_count = 0

    journal: list[tuple] = []
    created_dirs: list[Path] = []
    parent_existed = target_dir.exists()

    try:
        _write_staged_tree(stage_skills, stage_meta, new_files, meta_files, new_skill_dirs)

        # Backup user-modified managed files when explicitly overwriting.
        if overwrite_modified and modified_prev and backup_dir is not None:
            for rel in sorted(modified_prev):
                _backup_file(backup_dir, target_dir, rel)

        _ensure_dir_tracked(target_dir, created_dirs)

        # Identify which top-level new skill dirs contain preserved modified files or extra unmanaged files.
        dir_needs_file_swap: set[str] = set()
        for rel in new_files:
            top = rel.split("/", 1)[0]
            if top == "references":
                dir_needs_file_swap.add(top)
                continue
            if rel in modified_prev and not overwrite_modified:
                dir_needs_file_swap.add(top)
        for rel in prev_files:
            top = rel.split("/", 1)[0]
            if rel in modified_prev and not overwrite_modified and top in new_skill_dirs:
                dir_needs_file_swap.add(top)
        for sdir in new_skill_dirs:
            if sdir in dir_needs_file_swap:
                continue
            live_dir = target_dir / sdir
            if live_dir.exists() and not _is_whole_dir_safe_for_obsolete_move(
                live_dir, sdir, prev_files, set()
            ):
                dir_needs_file_swap.add(sdir)

        # 1) Whole skill directory atomic swaps (Windows-safe rename aside + rename in).
        for sdir in new_skill_dirs:
            if sdir in dir_needs_file_swap:
                continue
            src_dir = stage_skills / sdir
            dst_dir = target_dir / sdir
            saved_dir = rollback_root / "dirs" / sdir if dst_dir.exists() else None
            _swap_stage_dir(src_dir, dst_dir, saved_dir, journal)
            written_count += sum(1 for rel in new_files if rel.startswith(f"{sdir}/"))

        # 2) File-by-file swaps for shared references/ or dirs with preserved/extra user files.
        for rel in sorted(new_files):
            top = rel.split("/", 1)[0]
            if top not in dir_needs_file_swap:
                continue
            if rel in modified_prev and not overwrite_modified:
                preserved_files.append(rel)
                preserved_set.add(rel)
                continue
            src_file = stage_skills / Path(*rel.split("/"))
            dst_file = _ensure_safe_target_child(target_dir, resolved_target, rel)
            saved_file = rollback_root / "files" / Path(*rel.split("/")) if dst_file.exists() else None
            _swap_stage_file(src_file, dst_file, saved_file, journal, created_dirs)
            written_count += 1

        # 3) Move obsolete previously managed files/dirs aside (recorded in journal).
        obsolete_rels = sorted(rel for rel in prev_files if rel not in new_files)
        for rel in obsolete_rels:
            if rel in modified_prev and not overwrite_modified:
                preserved_files.append(rel)
                preserved_set.add(rel)
                continue

        obsolete_whole_dirs: set[str] = set()
        for sdir in sorted(prev_skill_dirs - set(new_skill_dirs)):
            live_dir = target_dir / sdir
            if _is_whole_dir_safe_for_obsolete_move(live_dir, sdir, prev_files, preserved_set):
                saved_dir = rollback_root / "obsolete_dirs" / sdir
                saved_dir.parent.mkdir(parents=True, exist_ok=True)
                os.rename(live_dir, saved_dir)
                journal.append(("dir_moved_out", live_dir, saved_dir))
                obsolete_whole_dirs.add(sdir)
                for rel in obsolete_rels:
                    if rel.startswith(f"{sdir}/"):
                        removed_rels.append(rel)
                        removed_count += 1

        for rel in obsolete_rels:
            top = rel.split("/", 1)[0]
            if top in obsolete_whole_dirs or rel in preserved_set:
                continue
            p = _ensure_safe_target_child(target_dir, resolved_target, rel)
            if p.is_file() and not p.is_symlink():
                saved_file = rollback_root / "obsolete_files" / Path(*rel.split("/"))
                saved_file.parent.mkdir(parents=True, exist_ok=True)
                os.replace(p, saved_file)
                journal.append(("file_moved_out", p, saved_file))
                removed_rels.append(rel)
                removed_count += 1

        if removed_rels:
            _remove_empty_managed_dirs(target_dir, resolved_target, removed_rels)

        # 4) Install LICENSE and NOTICE.md into managed metadata dir (outside target_dir).
        _ensure_dir_tracked(meta_dir, created_dirs)
        resolved_meta = meta_dir.resolve()
        for fname in METADATA_FILENAMES:
            src_meta = stage_meta / fname
            dst_meta = _ensure_safe_target_child(meta_dir, resolved_meta, fname)
            saved_meta = rollback_root / "meta" / fname if dst_meta.exists() else None
            _swap_stage_file(src_meta, dst_meta, saved_meta, journal, created_dirs)

        # 5) Commit manifest atomically (with rollback snapshot of prior manifest).
        prev_manifest_saved: Path | None = None
        if mpath.exists():
            prev_manifest_saved = rollback_root / "manifest.json"
            prev_manifest_saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(mpath, prev_manifest_saved)
        journal.append(("manifest", mpath, prev_manifest_saved))

        installed_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        manifest = {
            "schema_version": CURRENT_MANIFEST_SCHEMA,
            "dcc": dcc_key,
            "package_id": _package_id(dcc_key),
            "name": row["name"],
            "target": target,
            "target_dir": str(target_dir),
            "metadata_dir": str(meta_dir),
            "version": row["version"],
            "edition": row["edition"],
            "min_mcp_version": row.get("min_mcp_version"),
            "file": row["file"],
            "sha256": row["sha256"],
            "installed_at": installed_at,
            "skill_dirs": new_skill_dirs,
            "shared_dirs": shared_dirs,
            "metadata_files": {
                fname: {"sha256": _sha256_bytes(meta_files[fname]), "size": len(meta_files[fname])}
                for fname in METADATA_FILENAMES
            },
            "codex_config_snapshot": cfg_before,
            "files": {
                rel: {"sha256": _sha256_bytes(data), "size": len(data)}
                for rel, data in sorted(new_files.items())
            },
        }
        atomic(mpath, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    except Exception:
        _rollback_journal(journal, created_dirs)
        if not parent_existed and target_dir.is_dir():
            try:
                target_dir.rmdir()
            except OSError:
                pass
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)

    # Confirm Codex config.toml remained completely untouched during install.
    cfg_after = _snapshot_codex_config()
    config_untouched = (
        cfg_before["exists"] == cfg_after["exists"]
        and cfg_before["sha256"] == cfg_after["sha256"]
    )

    if prev_manifest is None:
        action = "installed"
        verb = "已安装"
    elif prev_manifest["edition"] != row["edition"]:
        action = "switched"
        verb = "已升级为" if prev_manifest["edition"] == "lite" else "已切换为"
    elif prev_manifest["version"] != row["version"] or prev_manifest["sha256"] != row["sha256"]:
        action = "updated"
        verb = "已更新至"
    else:
        action = "reinstalled"
        verb = "已校验并重装"

    ed_label = EDITION_LABELS.get(row["edition"], row["edition"])
    msg = f"{verb} {row['name']} v{row['version']} · {ed_label}（{len(new_skill_dirs)} 项技能）至 {TARGET_META[target]['label']}"
    if preserved_files:
        msg += f"；已保留 {len(preserved_files)} 个本地修改文件"
    if backup_dir is not None and backup_dir.exists():
        msg += f"；已备份旧文件到 {backup_dir}"

    return {
        "ok": True,
        "dcc": dcc_key,
        "target": target,
        "path": str(target_dir),
        "metadata_dir": str(meta_dir),
        "version": row["version"],
        "edition": row["edition"],
        "edition_label": ed_label,
        "action": action,
        "skill_count": len(new_skill_dirs),
        "file_count": len(new_files),
        "written_count": written_count,
        "removed_count": removed_count,
        "preserved_files": preserved_files,
        "backup_path": str(backup_dir) if (backup_dir is not None and backup_dir.exists()) else None,
        "config_toml_untouched": config_untouched,
        "message": msg,
        "target_status": _target_status(target, dcc=dcc_key),
    }


def uninstall_package(payload: dict) -> dict:
    target = _normalize_target(payload.get("target"))
    dcc_key = _normalize_dcc(payload.get("dcc"))
    target_dir = get_target_dir(target)
    if target_dir.is_symlink():
        raise ValueError(f"目标目录是符号链接，已拒绝卸载: {target_dir}")
    resolved_target = target_dir.resolve()

    mpath = _manifest_path(target, target_dir, dcc_key)
    manifest, m_err = _load_manifest(mpath, dcc_key)
    if m_err:
        raise ValueError(m_err)
    if manifest is None:
        return {"ok": False, "error": "该目标尚未通过本客户端安装受管 Skills"}

    other_owned_files_lower: set[str] = set()
    for other_dcc, (_other_path, other_manifest, other_err) in _discover_installed_manifests(target, target_dir).items():
        if other_dcc == dcc_key or other_err or not other_manifest:
            continue
        for o_rel in (other_manifest.get("files") or {}):
            if isinstance(o_rel, str) and o_rel:
                other_owned_files_lower.add(o_rel.lower())

    preserved_files: list[str] = []
    removed_rels: list[str] = []
    removed_count = 0

    for rel, fmeta in manifest["files"].items():
        if not isinstance(fmeta, dict):
            preserved_files.append(rel)
            continue
        if rel.lower() in other_owned_files_lower:
            preserved_files.append(rel)
            continue
        try:
            p = _ensure_safe_target_child(target_dir, resolved_target, rel)
        except ValueError:
            preserved_files.append(rel)
            continue
        if not p.exists():
            removed_rels.append(rel)
            continue
        if p.is_symlink() or not p.is_file():
            preserved_files.append(rel)
            continue
        try:
            if _sha256_file(p) != fmeta.get("sha256"):
                preserved_files.append(rel)
                continue
        except OSError:
            preserved_files.append(rel)
            continue
        p.unlink()
        removed_rels.append(rel)
        removed_count += 1

    if removed_rels:
        _remove_empty_managed_dirs(target_dir, resolved_target, removed_rels)

    # Clean up managed LICENSE / NOTICE.md metadata (preserving user-modified files).
    meta_dir = _metadata_dir(target, target_dir, dcc_key)
    preserved_metadata_files: list[str] = []
    removed_metadata_count = 0
    recorded_meta = manifest.get("metadata_files")
    if isinstance(recorded_meta, dict) and meta_dir.exists() and not meta_dir.is_symlink() and meta_dir.is_dir():
        resolved_meta = meta_dir.resolve()
        for fname, fmeta in recorded_meta.items():
            if fname not in METADATA_FILENAMES or not isinstance(fmeta, dict):
                preserved_metadata_files.append(str(fname))
                continue
            try:
                mp = _ensure_safe_target_child(meta_dir, resolved_meta, fname)
            except ValueError:
                preserved_metadata_files.append(fname)
                continue
            if not mp.exists():
                continue
            if mp.is_symlink() or not mp.is_file():
                preserved_metadata_files.append(fname)
                continue
            try:
                if _sha256_file(mp) != fmeta.get("sha256"):
                    preserved_metadata_files.append(fname)
                    continue
            except OSError:
                preserved_metadata_files.append(fname)
                continue
            mp.unlink()
            removed_metadata_count += 1
        try:
            meta_dir.rmdir()
        except OSError:
            pass

    mpath.unlink(missing_ok=True)
    pkg_name = manifest.get("name") or _package_id(dcc_key)
    msg = f"已从 {TARGET_META[target]['label']} 卸载 {pkg_name} 受管文件（共移除 {removed_count} 个技能文件"
    if removed_metadata_count:
        msg += f"、{removed_metadata_count} 个元数据文件"
    msg += "）"
    if preserved_files:
        msg += f"；已保留 {len(preserved_files)} 个本地修改或异常文件"
    if preserved_metadata_files:
        msg += f"；已保留 {len(preserved_metadata_files)} 个本地修改的元数据文件"

    return {
        "ok": True,
        "dcc": dcc_key,
        "target": target,
        "path": str(target_dir),
        "metadata_dir": str(meta_dir),
        "removed_count": removed_count,
        "removed_metadata_count": removed_metadata_count,
        "preserved_files": preserved_files,
        "preserved_metadata_files": preserved_metadata_files,
        "message": msg,
        "target_status": _target_status(target, dcc=dcc_key),
    }


def _open_directory(path: Path) -> bool:
    if sys.platform == "win32":
        os.startfile(str(path))
        return True
    return False


def _open_url_external(url: str) -> bool:
    if os.environ.get("CANS_SKILLS_NO_OPEN") == "1":
        return False
    webbrowser.open(url)
    return True


def open_target_folder(payload: dict) -> dict:
    target = _normalize_target(payload.get("target"))
    target_dir = get_target_dir(target)
    if not target_dir.exists():
        return {
            "ok": False,
            "target": target,
            "path": str(target_dir),
            "opened": False,
            "error": f"目录尚未创建：{target_dir}",
        }
    opened = _open_directory(target_dir)
    msg = f"已打开目录：{target_dir}" if opened else f"当前平台仅返回目录路径：{target_dir}"
    return {"ok": True, "target": target, "path": str(target_dir), "opened": opened, "message": msg}


def open_official_site(payload: dict) -> dict:
    raw = payload.get("url")
    if raw is not None and raw != "":
        if not isinstance(raw, str) or raw.rstrip("/") != OFFICIAL_SITE_URL.rstrip("/"):
            raise ValueError("仅允许打开官方 Skills 页面")
    opened = _open_url_external(OFFICIAL_SITE_URL)
    msg = f"已打开官方 Skills 页面：{OFFICIAL_SITE_URL}" if opened else f"官方 Skills 页面：{OFFICIAL_SITE_URL}"
    return {"ok": True, "url": OFFICIAL_SITE_URL, "opened": opened, "message": msg}


def sync():
    """Validate and cache all catalog packages (including legacy lite entries for mirror integrity)."""
    if SITE:
        try:
            data = fetch("catalog.json", 512 * 1024)
            rows = catalog(data)
            for r in rows:
                path = CACHE / r["sha256"]
                if not path.exists() or not valid(path.read_bytes(), r):
                    body = fetch(r["file"], r["size"])
                    if not valid(body, r):
                        raise ValueError("SHA-256 校验失败")
                    atomic(path, body)
            atomic(CACHE / "catalog.json", data)
            return rows, "网站已同步 · 离线可用"
        except (OSError, ValueError, TypeError, KeyError):
            pass
    try:
        rows = catalog((CACHE / "catalog.json").read_bytes())
        if all(valid((CACHE / r["sha256"]).read_bytes(), r) for r in rows):
            return rows, "网站同步未完成 · 使用已校验缓存"
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return catalog((ROOT / "catalog.json").read_bytes()), ("网站同步失败 · 使用内置包" if SITE else "内置技能包 · 尚未配置网站")


def handle(action, payload=None):
    payload = payload if isinstance(payload, dict) else {}
    with LOCK:
        if action == "sync":
            all_rows, status = sync()
            primary_by_dcc = select_primary_packages_by_dcc(all_rows)
            client_rows = list(primary_by_dcc.values())
            return dict(
                ok=True,
                schema_version=max((r["schema_version"] for r in client_rows), default=DEFAULT_SCHEMA_VERSION),
                packages=client_rows,
                packages_by_dcc={k: [v] for k, v in primary_by_dcc.items()},
                primary_by_dcc=primary_by_dcc,
                status=status,
                source_mode=_source_mode_from_status(status),
                site_url=OFFICIAL_SITE_URL,
            )
        if action == "download":
            rows = _load_candidate_rows()
            sha = payload.get("sha256")
            matched_all = [r for r in rows if r["sha256"] == sha]
            if matched_all and all(is_lite_package(r) for r in matched_all):
                raise ValueError("客户端已移除精简版 Lite，请使用完整版技能包")
            for r in matched_all:
                if is_lite_package(r):
                    continue
                for path in (CACHE / r["sha256"], ROOT / r["file"]):
                    if not path.is_file():
                        continue
                    body = path.read_bytes()
                    if not valid(body, r):
                        continue
                    DOWNLOADS.mkdir(parents=True, exist_ok=True)
                    target = DOWNLOADS / r["file"]
                    try:
                        with target.open("xb") as f:
                            f.write(body)
                    except FileExistsError:
                        if not valid(target.read_bytes(), r):
                            raise ValueError("下载目录有同名不同内容文件，请先移走")
                    return dict(ok=True, path=str(target))
            raise ValueError("没有匹配的已校验技能包，请重新同步")
        if action == "status":
            dcc_key = _normalize_dcc(payload.get("dcc"))
            return get_install_status(dcc=dcc_key)
        if action == "install":
            return install_package(payload)
        if action == "uninstall":
            return uninstall_package(payload)
        if action == "open-folder":
            return open_target_folder(payload)
        if action == "open-site":
            return open_official_site(payload)
        raise ValueError(f"未知 Skills 操作: {action}")
