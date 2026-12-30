import hashlib
import io
import json
import os
import stat
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

import app
import skills_store as store


def _make_zip(entries):
    """Build an in-memory zip from list of (filename, data, external_attr)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in entries:
            if len(item) == 2:
                name, data = item
                attr = (stat.S_IFREG | 0o644) << 16
            else:
                name, data, attr = item
            zi = zipfile.ZipInfo(name)
            if attr is not None:
                zi.external_attr = attr
            zf.writestr(zi, data)
    return buf.getvalue()


def _stage_dirs_under(path: Path) -> list[Path]:
    if not path.exists():
        return []
    return [p for p in path.iterdir() if "-stage-" in p.name]


class SkillsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        settings = patch.multiple(store, SITE="", CACHE=root / "cache", DOWNLOADS=root / "downloads")
        settings.start()
        self.addCleanup(settings.stop)

    def test_site_unavailable_uses_bundle_and_filters_lite(self):
        with patch.object(store, "SITE", "https://cans.mcp.xiaozestudio.top/skills"), patch.object(
                store.urllib.request, "urlopen", side_effect=OSError) as request:
            result = store.handle("sync", {})
            request.assert_called_once_with("https://cans.mcp.xiaozestudio.top/skills/catalog.json", timeout=6)
            self.assertEqual(result["status"], "网站同步失败 · 使用内置包")
            self.assertEqual(result["source_mode"], "bundled")
            self.assertEqual(len(result["packages"]), 1)
            self.assertEqual(result["packages"][0]["edition"], "full")
            self.assertEqual(result["packages"][0]["dcc"], "3dsmax")
            self.assertEqual(result["packages"][0]["schema_version"], 1)
            self.assertIn("3dsmax", result["packages_by_dcc"])
            for row in result["packages"]:
                path = store.handle("download", row)["path"]
                self.assertTrue(store.valid(Path(path).read_bytes(), row))

    def test_site_and_app(self):
        server, port = app._start_http_server(None, demo_state={})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{port}"

        def post(action, payload):
            req = urllib.request.Request(
                origin + "/api/skills/" + action,
                json.dumps(payload).encode(),
                {"Origin": origin, "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req) as resp:
                return json.load(resp)

        # Website static catalog retains both full (95) and lite (19).
        with urllib.request.urlopen(origin + "/skills/catalog.json") as resp:
            raw_rows = json.load(resp)
        self.assertEqual([len(r["topics"]) for r in raw_rows], [95, 19])

        # Client sync endpoint filters out lite and returns normalized full contract.
        synced = post("sync", {})
        self.assertTrue(synced["ok"])
        self.assertEqual(len(synced["packages"]), 1)
        full_pkg = synced["packages"][0]
        self.assertEqual(full_pkg["edition"], "full")
        self.assertEqual(len(full_pkg["topics"]), 95)
        self.assertEqual(full_pkg["skills"], full_pkg["topics"])

        # Static site still serves both ZIPs cleanly.
        for row in raw_rows:
            with urllib.request.urlopen(origin + "/skills/" + row["file"]) as resp:
                body = resp.read()
            self.assertTrue(store.valid(body, row))
            if row["edition"] == "full":
                result = post("download", {"sha256": row["sha256"]})
                self.assertEqual(Path(result["path"]).read_bytes(), body)
            else:
                blocked = post("download", {"sha256": row["sha256"]})
                self.assertFalse(blocked["ok"])
                self.assertIn("Lite", blocked["error"])

    def test_cache_integrity_caches_all_but_client_filters_lite(self):
        rows, _ = store.sync()
        self.assertEqual([r["edition"] for r in rows], ["full", "lite"])
        rows_updated = [dict(r) for r in rows]
        rows_updated[0]["version"] = "0.2.1"
        rows_updated[0]["file"] = rows_updated[0]["file"].replace("0.2.0", "0.2.1")
        new = b"new zip fixture"
        rows_updated[0].update(size=len(new), sha256=hashlib.sha256(new).hexdigest())
        # Serialize legacy v0.2.0 array format (like production server).
        raw_site_rows = [
            {k: r[k] for k in ("file", "name", "edition", "version", "topics", "size", "sha256")}
            for r in rows_updated
        ]
        site = {
            "catalog.json": json.dumps(raw_site_rows).encode(),
            rows_updated[0]["file"]: new,
            rows_updated[1]["file"]: (store.ROOT / rows_updated[1]["file"]).read_bytes(),
        }
        with patch.object(store, "SITE", "https://example.invalid/skills"), patch.object(
                store, "fetch", side_effect=lambda k, n: site[k]):
            site[rows_updated[0]["file"]] = b"broken"
            synced_rows, status = store.sync()
            self.assertNotEqual(synced_rows, rows_updated)
            self.assertEqual(status, "网站同步失败 · 使用内置包")

            site[rows_updated[0]["file"]] = new
            synced_rows, status = store.sync()
            self.assertEqual(synced_rows, rows_updated)
            self.assertEqual(status, "网站已同步 · 离线可用")

            # Client handle("sync") filters out lite while cache holds both.
            client_res = store.handle("sync", {})
            self.assertEqual([p["edition"] for p in client_res["packages"]], ["full"])
            self.assertEqual(client_res["packages"][0]["version"], "0.2.1")

            site["catalog.json"] = b"invalid"
            fallback_rows, fallback_status = store.sync()
            self.assertEqual(fallback_rows, rows_updated)
            self.assertEqual(fallback_status, "网站同步未完成 · 使用已校验缓存")

            with patch.object(store, "fetch", side_effect=OSError):
                offline_rows, offline_status = store.sync()
                self.assertEqual(offline_rows, rows_updated)
                self.assertEqual(offline_status, "网站同步未完成 · 使用已校验缓存")
                target = Path(store.handle("download", rows_updated[0])["path"])
                self.assertEqual(target.read_bytes(), new)
                target.write_bytes(b"existing")
                with self.assertRaises(ValueError):
                    store.handle("download", rows_updated[0])
                self.assertEqual(target.read_bytes(), b"existing")

    def test_invalid_catalog_and_contract_normalization(self):
        raw_legacy = (store.ROOT / "catalog.json").read_bytes()
        norm = store.catalog(raw_legacy)
        self.assertEqual(len(norm), 2)
        for item in norm:
            self.assertEqual(item["schema_version"], 1)
            self.assertEqual(item["dcc"], "3dsmax")
            self.assertEqual(item["package_id"], "cans-3dsmax-skills")
            self.assertIsNone(item["min_mcp_version"])
            self.assertEqual(item["changelog"], [])
            self.assertEqual(item["skills"], item["topics"])
        # Idempotent round-trip
        self.assertEqual(store.catalog(json.dumps(norm)), norm)

        # Future v2 object contract with multiple DCCs, min_mcp_version, changelog, skills->topics derivation
        v2_doc = {
            "schema_version": 2,
            "packages": [
                {
                    "file": "cans-3dsmax-skills-0.3.0-full.zip",
                    "name": "Cans 3ds Max Skills",
                    "dcc": "3dsmax",
                    "edition": "full",
                    "version": "0.3.0",
                    "min_mcp_version": "2.2.0",
                    "changelog": "新增原子安装与健康检查",
                    "skills": [{"id": "s1", "title": "硬表面建模"}, {"id": "s2", "name": "材质校样"}],
                    "size": 1024,
                    "sha256": "a" * 64,
                },
                {
                    "file": "cans-blender-skills-1.0.0.zip",
                    "name": "Cans Blender Skills",
                    "version": "1.0.0",
                    "min_mcp_version": "1.4.0",
                    "changelog": ["初始发布", "支持 Cycles 节点检查"],
                    "skills": ["几何节点", "Cycles 灯光"],
                    "size": 2048,
                    "sha256": "b" * 64,
                },
                {
                    "file": "cans-c4d-skills-0.5.0-standard.zip",
                    "name": "Cans C4D Skills",
                    "version": "0.5.0",
                    "topics": ["MoGraph 克隆", "Redshift 材质"],
                    "size": 512,
                    "sha256": "c" * 64,
                },
            ],
        }
        v2_norm = store.catalog(json.dumps(v2_doc))
        self.assertEqual(len(v2_norm), 3)
        self.assertEqual(v2_norm[0]["topics"], ["硬表面建模", "材质校样"])
        self.assertEqual(v2_norm[0]["changelog"], ["新增原子安装与健康检查"])
        self.assertEqual(v2_norm[1]["dcc"], "blender")
        self.assertEqual(v2_norm[1]["edition"], "full")
        self.assertEqual(v2_norm[1]["topics"], ["几何节点", "Cycles 灯光"])
        self.assertEqual(v2_norm[2]["dcc"], "c4d")
        self.assertEqual(v2_norm[2]["edition"], "standard")
        grouped = store.group_packages_by_dcc(v2_norm)
        self.assertEqual(sorted(grouped.keys()), ["3dsmax", "blender", "c4d"])

        # Strict validation failures
        bad_cases = [
            ("escape_file", [{**norm[0], "file": "../escape.zip"}]),
            ("bad_schema", {"schema_version": 0, "packages": [norm[0]]}),
            ("bool_schema", {"schema_version": True, "packages": [norm[0]]}),
            ("dcc_mismatch", {"schema_version": 2, "packages": [{**v2_doc["packages"][0], "dcc": "blender"}]}),
            ("bad_min_mcp", {"schema_version": 2, "packages": [{**v2_doc["packages"][0], "min_mcp_version": "2.x"}]}),
            ("bad_changelog", {"schema_version": 2, "packages": [{**v2_doc["packages"][0], "changelog": 123}]}),
            ("bad_sha", {"schema_version": 2, "packages": [{**v2_doc["packages"][0], "sha256": "XYZ"}]}),
            ("bool_size", {"schema_version": 2, "packages": [{**v2_doc["packages"][0], "size": True}]}),
            ("dup_file", {"schema_version": 2, "packages": [v2_doc["packages"][0], v2_doc["packages"][0]]}),
            ("missing_skills_topics", {
                "schema_version": 2,
                "packages": [{k: v for k, v in v2_doc["packages"][0].items() if k not in ("skills", "topics")}],
            }),
        ]
        for label, bad in bad_cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    store.catalog(json.dumps(bad))

    def test_dcc_alias_normalization_and_filename_compat(self):
        cases = {
            "cinema4d": "c4d",
            "c4d": "c4d",
            "cinema-4d": "c4d",
            "cinema_4d": "c4d",
            "3ds-max": "3dsmax",
            "3ds_max": "3dsmax",
            "max": "3dsmax",
            "rhino3d": "rhino",
            "rhino-8": "rhino",
            "ue": "unreal",
            "ue5": "unreal",
            "unrealengine": "unreal",
            "unreal-engine": "unreal",
            "sketch-up": "sketchup",
            "zbrush": "zbrush",
            None: "3dsmax",
            "": "3dsmax",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(store._normalize_dcc(raw), expected)

        base_entry = {
            "file": "cans-cinema4d-skills-1.0.0-full.zip",
            "name": "Cans Cinema 4D Skills",
            "edition": "full",
            "version": "1.0.0",
            "topics": ["MoGraph 克隆"],
            "size": 1024,
            "sha256": "d" * 64,
        }
        for label, extra in (
            ("omitted", {}),
            ("canonical", {"dcc": "c4d"}),
            ("alias", {"dcc": "cinema-4d"}),
            ("alias_pkg_id", {"dcc": "cinema4d", "package_id": "cans-cinema4d-skills"}),
        ):
            with self.subTest(entry=label):
                doc = {"schema_version": 2, "packages": [{**base_entry, **extra}]}
                norm = store.catalog(json.dumps(doc))
                self.assertEqual(len(norm), 1)
                self.assertEqual(norm[0]["dcc"], "c4d")
                self.assertEqual(norm[0]["package_id"], "cans-c4d-skills")

        with self.assertRaises(ValueError):
            store.catalog(json.dumps({"schema_version": 2, "packages": [{**base_entry, "dcc": "blender"}]}))

    def test_one_pack_per_dcc_selection_from_multi_dcc_catalog(self):
        def make_entry(dcc_file, ver, ed, sha_char, size, **extra):
            return {
                "file": f"cans-{dcc_file}-skills-{ver}-{ed}.zip",
                "name": f"Cans {dcc_file} Skills",
                "edition": ed,
                "version": ver,
                "topics": [f"{dcc_file} {ver}"],
                "size": size,
                "sha256": sha_char * 64,
                **extra,
            }

        cat_doc = {
            "schema_version": 2,
            "packages": [
                make_entry("3dsmax", "0.2.0", "full", "1", 1000),
                make_entry("3dsmax", "0.2.0", "lite", "2", 300),
                make_entry("3dsmax", "0.3.0", "full", "3", 1200),
                make_entry("blender", "1.0.0", "standard", "4", 900),
                make_entry("blender", "1.0.0", "full", "5", 800),
                make_entry("cinema4d", "1.0.0", "full", "6", 700, dcc="c4d"),
            ],
        }
        # Seed cache with matching dummy bytes so sync fallback picks cache cleanly.
        for entry in cat_doc["packages"]:
            dummy = b"x" * entry["size"]
            entry["sha256"] = hashlib.sha256(dummy).hexdigest()
            store.atomic(store.CACHE / entry["sha256"], dummy)
        store.atomic(store.CACHE / "catalog.json", json.dumps(cat_doc).encode("utf-8"))

        res = store.handle("sync", {})
        self.assertTrue(res["ok"])
        self.assertEqual([p["dcc"] for p in res["packages"]], ["3dsmax", "blender", "c4d"])
        self.assertEqual(res["primary_by_dcc"]["3dsmax"]["version"], "0.3.0")
        self.assertEqual(res["primary_by_dcc"]["blender"]["edition"], "full")
        self.assertEqual(res["primary_by_dcc"]["c4d"]["package_id"], "cans-c4d-skills")
        for dcc_key, lst in res["packages_by_dcc"].items():
            self.assertEqual(len(lst), 1)
            self.assertEqual(lst[0]["sha256"], res["primary_by_dcc"][dcc_key]["sha256"])


class SkillsInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.cache = self.root / "cache"
        self.downloads = self.root / "downloads"
        env_patch = patch.dict(os.environ, {
            "CANS_SKILLS_INSTALL_HOME": str(self.home),
            "CANS_SKILLS_NO_OPEN": "1",
        }, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        for key in ("CANS_SKILLS_CODEX_DIR", "CANS_SKILLS_AGENTS_DIR", "CANS_SKILLS_CODEX_CONFIG"):
            if key in os.environ:
                old = os.environ.pop(key)
                self.addCleanup(os.environ.__setitem__, key, old)
        settings = patch.multiple(
            store,
            SITE="",
            CACHE=self.cache,
            DOWNLOADS=self.downloads,
            INSTALL_HOME=None,
        )
        settings.start()
        self.addCleanup(settings.stop)

    def _register_cached_zip(self, zip_bytes, version="0.2.1", edition="full", dcc="3dsmax", topics=None):
        fname = f"cans-{dcc}-skills-{version}-{edition}.zip"
        digest = hashlib.sha256(zip_bytes).hexdigest()
        row = {
            "file": fname,
            "name": f"Cans {dcc} Skills",
            "dcc": dcc,
            "edition": edition,
            "version": version,
            "topics": topics or ["测试技能"],
            "size": len(zip_bytes),
            "sha256": digest,
        }
        store.atomic(self.cache / digest, zip_bytes)
        cat_rows = [row]
        if dcc == "3dsmax":
            bundled = json.loads((store.ROOT / "catalog.json").read_text(encoding="utf-8"))
            lite = next(r for r in bundled if r["edition"] == "lite")
            store.atomic(self.cache / lite["sha256"], (store.ROOT / lite["file"]).read_bytes())
            cat_rows.append(lite)
        doc = {"schema_version": 2, "packages": cat_rows}
        store.atomic(self.cache / "catalog.json", json.dumps(doc).encode("utf-8"))
        return row

    def _simulate_legacy_round1_lite_install(self, target="codex"):
        """Write a realistic Round-1 Lite manifest & extracted files directly into temp home."""
        target_dir = store.get_target_dir(target)
        target_dir.mkdir(parents=True, exist_ok=True)
        bundled = json.loads((store.ROOT / "catalog.json").read_text(encoding="utf-8"))
        lite_row = next(r for r in bundled if r["edition"] == "lite")
        lite_bytes = (store.ROOT / lite_row["file"]).read_bytes()
        extracted, _meta = store._extract_verified_entries(lite_bytes)
        for rel, data in extracted.items():
            p = target_dir / Path(*rel.split("/"))
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        skill_dirs = sorted({rel.split("/", 1)[0] for rel in extracted if rel.split("/", 1)[0] != "references"})
        manifest = {
            "schema_version": 1,
            "package_id": "cans-3dsmax-skills",
            "name": lite_row["name"],
            "target": target,
            "target_dir": str(target_dir),
            "version": lite_row["version"],
            "edition": "lite",
            "file": lite_row["file"],
            "sha256": lite_row["sha256"],
            "installed_at": "2026-12-28T00:00:00+00:00",
            "skill_dirs": skill_dirs,
            "shared_dirs": ["references"],
            "files": {
                rel: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
                for rel, data in sorted(extracted.items())
            },
        }
        mpath = store._manifest_path(target, target_dir)
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return lite_row

    def test_install_layout_full_both_targets_and_license_notice_retained(self):
        for target, rel_root in (("codex", ".codex"), ("agents", ".agents")):
            res = store.handle("install", {"target": target})
            self.assertTrue(res["ok"])
            self.assertEqual(res["edition"], "full")
            self.assertEqual(res["skill_count"], 95)

            skills_dir = self.home / rel_root / "skills"
            self.assertTrue((skills_dir / "3dsmax-archviz" / "SKILL.md").is_file())
            self.assertTrue((skills_dir / "references" / "mcp-tools.md").is_file())
            self.assertFalse((skills_dir / "skills").exists())
            # LICENSE and NOTICE.md must NOT be inside the skills discovery dir.
            self.assertFalse((skills_dir / "LICENSE").exists())
            self.assertFalse((skills_dir / "NOTICE.md").exists())

            # LICENSE and NOTICE.md MUST be preserved in managed metadata dir alongside manifest.
            meta_dir = Path(res["metadata_dir"])
            self.assertEqual(meta_dir.parent, self.home / rel_root)
            self.assertTrue((meta_dir / "LICENSE").is_file())
            self.assertTrue((meta_dir / "NOTICE.md").is_file())
            self.assertIn("MIT License", (meta_dir / "LICENSE").read_text(encoding="utf-8"))
            self.assertIn("blender-skills", (meta_dir / "NOTICE.md").read_text(encoding="utf-8"))

            mpath = Path(res["target_status"]["manifest_path"])
            self.assertEqual(mpath.parent, self.home / rel_root)
            self.assertTrue(mpath.is_file())

            # Zero staging residue.
            self.assertEqual(_stage_dirs_under(self.home / rel_root), [])

            full_dirs = [p.name for p in skills_dir.iterdir() if p.is_dir() and p.name != "references"]
            self.assertEqual(len(full_dirs), 95)

    def test_lite_rejected_and_legacy_lite_upgrades_to_full(self):
        bundled = json.loads((store.ROOT / "catalog.json").read_text(encoding="utf-8"))
        lite_row = next(r for r in bundled if r["edition"] == "lite")

        with self.assertRaisesRegex(ValueError, "Lite"):
            store.handle("install", {"target": "codex", "edition": "lite"})
        with self.assertRaisesRegex(ValueError, "Lite"):
            store.handle("install", {"target": "codex", "sha256": lite_row["sha256"]})
        with self.assertRaisesRegex(ValueError, "Lite"):
            store.handle("download", {"sha256": lite_row["sha256"]})

        # Simulate a Round-1 Lite installation and verify honest status + one-click upgrade to Full.
        self._simulate_legacy_round1_lite_install("codex")
        st = store.handle("status")["targets"]["codex"]
        self.assertTrue(st["installed"])
        self.assertEqual(st["edition"], "lite")
        self.assertTrue(st["legacy_edition"])
        self.assertTrue(st["update_available"])
        self.assertEqual(st["latest_edition"], "full")
        self.assertEqual(st["skill_count"], 19)

        up = store.handle("install", {"target": "codex"})
        self.assertTrue(up["ok"])
        self.assertEqual(up["action"], "switched")
        self.assertEqual(up["edition"], "full")
        self.assertEqual(up["skill_count"], 95)
        self.assertFalse(up["target_status"]["legacy_edition"])
        self.assertFalse(up["target_status"]["update_available"])
        self.assertTrue(up["target_status"]["health"]["ok"])
        self.assertTrue((Path(up["metadata_dir"]) / "LICENSE").is_file())
        self.assertTrue((Path(up["metadata_dir"]) / "NOTICE.md").is_file())

    def test_atomic_install_rollback_on_fresh_and_update_failure(self):
        codex_root = self.home / ".codex"
        codex_dir = codex_root / "skills"
        custom_skill = codex_dir / "my-custom-skill" / "SKILL.md"
        custom_skill.parent.mkdir(parents=True, exist_ok=True)
        custom_skill.write_text("# Keep Me\n", encoding="utf-8")

        # 1) Fresh install failure mid-commit: roll back cleanly, keep custom skill, leave no stage dir.
        calls = {"n": 0}
        real_swap = store._swap_stage_dir

        def fail_second_swap(src, dst, saved, journal):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated disk error during commit")
            return real_swap(src, dst, saved, journal)

        with patch.object(store, "_swap_stage_dir", side_effect=fail_second_swap):
            with self.assertRaisesRegex(OSError, "simulated disk error"):
                store.handle("install", {"target": "codex"})

        self.assertEqual(custom_skill.read_text(encoding="utf-8"), "# Keep Me\n")
        self.assertEqual([p.name for p in codex_dir.iterdir()], ["my-custom-skill"])
        self.assertFalse(store._manifest_path("codex", codex_dir).exists())
        self.assertFalse(store._metadata_dir("codex", codex_dir).exists())
        self.assertEqual(_stage_dirs_under(codex_root), [])

        # 2) Succeed with initial v0.2.0 full install.
        init = store.handle("install", {"target": "codex"})
        self.assertTrue(init["ok"])
        mpath = Path(init["target_status"]["manifest_path"])
        meta_dir = Path(init["metadata_dir"])
        before_manifest = mpath.read_bytes()
        before_license = (meta_dir / "LICENSE").read_bytes()
        before_notice = (meta_dir / "NOTICE.md").read_bytes()
        before_skill = (codex_dir / "3dsmax-archviz" / "SKILL.md").read_bytes()

        # 3) Update fails at manifest atomic write -> everything rolls back byte-for-byte.
        newer_zip = _make_zip([
            ("LICENSE", b"MIT v2"),
            ("NOTICE.md", b"notice v2"),
            ("skills/3dsmax-new-only/SKILL.md", b"# New Only\n"),
            ("skills/references/mcp-tools.md", b"tools v0.2.1\n"),
        ])
        newer_row = self._register_cached_zip(newer_zip, version="0.2.1", edition="full")

        real_atomic = store.atomic

        def fail_manifest(path, data):
            if Path(path) == mpath:
                raise OSError("simulated manifest failure")
            return real_atomic(path, data)

        with patch.object(store, "atomic", side_effect=fail_manifest):
            with self.assertRaisesRegex(OSError, "simulated manifest failure"):
                store.handle("install", {"target": "codex", "sha256": newer_row["sha256"]})

        self.assertEqual(mpath.read_bytes(), before_manifest)
        self.assertEqual((meta_dir / "LICENSE").read_bytes(), before_license)
        self.assertEqual((meta_dir / "NOTICE.md").read_bytes(), before_notice)
        self.assertEqual((codex_dir / "3dsmax-archviz" / "SKILL.md").read_bytes(), before_skill)
        self.assertFalse((codex_dir / "3dsmax-new-only").exists())
        self.assertEqual(custom_skill.read_text(encoding="utf-8"), "# Keep Me\n")
        self.assertEqual(_stage_dirs_under(codex_root), [])

    def test_license_notice_cleanup_and_preserve_on_user_edit(self):
        # Clean uninstall removes unmodified LICENSE, NOTICE.md, and empty meta dir.
        inst = store.handle("install", {"target": "codex"})
        meta_dir = Path(inst["metadata_dir"])
        self.assertTrue((meta_dir / "LICENSE").is_file())
        self.assertTrue((meta_dir / "NOTICE.md").is_file())

        un = store.handle("uninstall", {"target": "codex"})
        self.assertTrue(un["ok"])
        self.assertEqual(un["removed_metadata_count"], 2)
        self.assertEqual(un["preserved_metadata_files"], [])
        self.assertFalse(meta_dir.exists())

        # Modified NOTICE.md is preserved while unmodified LICENSE is removed.
        inst2 = store.handle("install", {"target": "agents"})
        meta_dir2 = Path(inst2["metadata_dir"])
        notice_path = meta_dir2 / "NOTICE.md"
        notice_path.write_text("user annotated notice", encoding="utf-8")

        un2 = store.handle("uninstall", {"target": "agents"})
        self.assertTrue(un2["ok"])
        self.assertEqual(un2["removed_metadata_count"], 1)
        self.assertEqual(un2["preserved_metadata_files"], ["NOTICE.md"])
        self.assertFalse((meta_dir2 / "LICENSE").exists())
        self.assertEqual(notice_path.read_text(encoding="utf-8"), "user annotated notice")
        self.assertTrue(meta_dir2.is_dir())

    def test_health_check_and_config_toml_untouched(self):
        # Case A: config.toml does NOT exist -> never created, healthy absent_unchanged.
        cfg_path = self.home / ".codex" / "config.toml"
        self.assertFalse(cfg_path.exists())
        inst_a = store.handle("install", {"target": "codex"})
        self.assertTrue(inst_a["config_toml_untouched"])
        self.assertFalse(cfg_path.exists())
        ha = inst_a["target_status"]["health"]
        self.assertTrue(ha["ok"])
        self.assertEqual(ha["skills_valid"], 95)
        self.assertEqual(ha["config_toml"]["status"], "absent_unchanged")
        self.assertTrue(ha["config_toml"]["untouched"])

        # Case B: pre-existing config.toml with node_repl & memory -> untouched, verified.
        original_toml = (
            '[mcp_servers.node_repl]\ncommand = "node"\n\n'
            '[mcp_servers.memory]\ncommand = "memory"\n'
        ).encode("utf-8")
        cfg_path.write_bytes(original_toml)
        inst_b = store.handle("install", {"target": "codex"})
        self.assertTrue(inst_b["config_toml_untouched"])
        self.assertEqual(cfg_path.read_bytes(), original_toml)
        hb = inst_b["target_status"]["health"]
        self.assertTrue(hb["ok"])
        self.assertTrue(hb["skills_ok"])
        self.assertTrue(hb["metadata_ok"])
        self.assertTrue(hb["config_toml"]["untouched"])
        self.assertEqual(hb["config_toml"]["status"], "unchanged")

        # Empty SKILL.md -> health flags invalid skill.
        md_file = self.home / ".codex" / "skills" / "3dsmax-archviz" / "SKILL.md"
        md_orig = md_file.read_bytes()
        md_file.write_bytes(b"   \n")
        st_bad_md = store.handle("status")["targets"]["codex"]
        self.assertFalse(st_bad_md["health"]["skills_ok"])
        self.assertFalse(st_bad_md["health"]["ok"])
        self.assertIn("3dsmax-archviz", st_bad_md["health"]["invalid_skills"])
        md_file.write_bytes(md_orig)

        # Missing LICENSE in metadata dir -> health flags metadata failure.
        lic_file = Path(inst_b["metadata_dir"]) / "LICENSE"
        lic_orig = lic_file.read_bytes()
        lic_file.unlink()
        st_bad_meta = store.handle("status")["targets"]["codex"]
        self.assertFalse(st_bad_meta["health"]["metadata_ok"])
        self.assertFalse(st_bad_meta["health"]["ok"])
        self.assertIn("LICENSE", st_bad_meta["health"]["missing_metadata"])
        lic_file.write_bytes(lic_orig)

        # External modification to config.toml -> honestly detected.
        cfg_path.write_bytes(original_toml + b"\n# external edit\n")
        st_cfg = store.handle("status")["targets"]["codex"]
        self.assertFalse(st_cfg["health"]["config_toml"]["untouched"])
        self.assertEqual(st_cfg["health"]["config_toml"]["status"], "changed_externally")
        self.assertFalse(st_cfg["health"]["ok"])

    def test_multi_dcc_isolated_manifests_and_metadata(self):
        # Install 3ds Max first.
        res_max = store.handle("install", {"target": "codex", "dcc": "3dsmax"})
        self.assertTrue(res_max["ok"])
        self.assertEqual(res_max["dcc"], "3dsmax")

        # Install a future Blender package into the same target dir without colliding.
        blender_zip = _make_zip([
            ("LICENSE", b"MIT Blender"),
            ("NOTICE.md", b"Blender notice"),
            ("skills/blender-geo-nodes/SKILL.md", b"# Geo Nodes\n"),
        ])
        blender_row = self._register_cached_zip(
            blender_zip, version="1.0.0", edition="full", dcc="blender", topics=["几何节点"]
        )
        res_bl = store.handle("install", {"target": "codex", "dcc": "blender", "sha256": blender_row["sha256"]})
        self.assertTrue(res_bl["ok"])
        self.assertEqual(res_bl["dcc"], "blender")
        self.assertNotEqual(res_bl["metadata_dir"], res_max["metadata_dir"])
        self.assertNotEqual(res_bl["target_status"]["manifest_path"], res_max["target_status"]["manifest_path"])
        self.assertTrue((self.home / ".codex" / "skills" / "blender-geo-nodes" / "SKILL.md").is_file())
        self.assertTrue((self.home / ".codex" / "skills" / "3dsmax-archviz" / "SKILL.md").is_file())

        st_max = store.handle("status", {"dcc": "3dsmax"})["targets"]["codex"]
        st_bl = store.handle("status", {"dcc": "blender"})["targets"]["codex"]
        self.assertTrue(st_max["installed"] and st_max["health"]["ok"])
        self.assertTrue(st_bl["installed"] and st_bl["health"]["ok"])

    def test_env_override_dirs(self):
        self.assertEqual(store.get_target_dir("codex"), self.home / ".codex" / "skills")
        custom_codex = self.root / "custom-codex"
        custom_agents = self.root / "custom-agents"
        with patch.dict(os.environ, {
            "CANS_SKILLS_CODEX_DIR": str(custom_codex),
            "CANS_SKILLS_AGENTS_DIR": str(custom_agents),
        }):
            self.assertEqual(store.get_target_dir("codex"), custom_codex)
            self.assertEqual(store.get_target_dir("agents"), custom_agents)

    def test_status_integrity_and_update_available(self):
        st0 = store.handle("status")["targets"]["codex"]
        self.assertFalse(st0["installed"])
        self.assertEqual(st0["integrity"], "not_installed")

        store.handle("install", {"target": "codex"})
        st1 = store.handle("status")["targets"]["codex"]
        self.assertTrue(st1["installed"])
        self.assertEqual(st1["version"], "0.2.0")
        self.assertEqual(st1["edition"], "full")
        self.assertEqual(st1["integrity"], "ok")
        self.assertFalse(st1["update_available"])

        target_file = self.home / ".codex" / "skills" / "3dsmax-director" / "SKILL.md"
        original = target_file.read_bytes()
        target_file.write_text("user edited", encoding="utf-8")
        st_mod = store.handle("status")["targets"]["codex"]
        self.assertEqual(st_mod["integrity"], "modified")
        self.assertEqual(st_mod["modified_count"], 1)

        target_file.unlink()
        st_miss = store.handle("status")["targets"]["codex"]
        self.assertEqual(st_miss["integrity"], "missing")
        self.assertEqual(st_miss["missing_count"], 1)
        target_file.write_bytes(original)

        newer_zip = _make_zip([
            ("LICENSE", b"MIT"),
            ("NOTICE.md", b"notice"),
            ("skills/3dsmax-director/SKILL.md", b"# 3dsmax-director v0.2.1\n"),
            ("skills/references/mcp-tools.md", b"tools v0.2.1\n"),
        ])
        self._register_cached_zip(newer_zip, version="0.2.1", edition="full")
        st_upd = store.handle("status")["targets"]["codex"]
        self.assertTrue(st_upd["update_available"])
        self.assertEqual(st_upd["latest_version"], "0.2.1")

    def test_upgrade_cleans_obsolete_and_protects_user_files(self):
        codex_dir = self.home / ".codex" / "skills"
        custom_skill = codex_dir / "my-custom-skill" / "SKILL.md"
        custom_skill.parent.mkdir(parents=True, exist_ok=True)
        custom_skill.write_text("# My Custom Skill\n", encoding="utf-8")
        user_ref = codex_dir / "references" / "user-notes.md"
        user_ref.parent.mkdir(parents=True, exist_ok=True)
        user_ref.write_text("keep my note\n", encoding="utf-8")

        store.handle("install", {"target": "codex"})
        self.assertTrue((codex_dir / "3dsmax-archviz" / "SKILL.md").is_file())
        self.assertEqual(custom_skill.read_text(encoding="utf-8"), "# My Custom Skill\n")
        self.assertEqual(user_ref.read_text(encoding="utf-8"), "keep my note\n")

        newer_zip = _make_zip([
            ("LICENSE", b"MIT"),
            ("NOTICE.md", b"notice"),
            ("skills/3dsmax-new-skill/SKILL.md", b"# New Skill\n"),
            ("skills/references/mcp-tools.md", b"tools v0.2.1\n"),
        ])
        row = self._register_cached_zip(newer_zip, version="0.2.1", edition="full")
        up = store.handle("install", {"target": "codex", "sha256": row["sha256"]})
        self.assertEqual(up["action"], "updated")
        self.assertTrue((codex_dir / "3dsmax-new-skill" / "SKILL.md").is_file())
        self.assertFalse((codex_dir / "3dsmax-archviz").exists())
        self.assertEqual(custom_skill.read_text(encoding="utf-8"), "# My Custom Skill\n")
        self.assertEqual(user_ref.read_text(encoding="utf-8"), "keep my note\n")

        store.handle("uninstall", {"target": "codex"})
        self.assertEqual(custom_skill.read_text(encoding="utf-8"), "# My Custom Skill\n")
        self.assertEqual(user_ref.read_text(encoding="utf-8"), "keep my note\n")
        self.assertFalse((codex_dir / "3dsmax-new-skill").exists())

        # Unmanaged conflicting skill directory is never overwritten.
        conflict_skill = codex_dir / "3dsmax-new-skill" / "SKILL.md"
        conflict_skill.parent.mkdir(parents=True, exist_ok=True)
        conflict_skill.write_text("unmanaged skill", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "非本客户端安装"):
            store.handle("install", {"target": "codex"})
        self.assertEqual(conflict_skill.read_text(encoding="utf-8"), "unmanaged skill")

        # Unmanaged conflicting file inside shared references/ is never overwritten.
        conflict_skill.unlink()
        conflict_skill.parent.rmdir()
        conflict_ref = codex_dir / "references" / "mcp-tools.md"
        conflict_ref.write_text("unmanaged ref", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "非受管同名文件"):
            store.handle("install", {"target": "codex"})
        self.assertEqual(conflict_ref.read_text(encoding="utf-8"), "unmanaged ref")

    def test_modified_managed_files_preserved_and_backup_on_overwrite(self):
        codex_dir = self.home / ".codex" / "skills"
        store.handle("install", {"target": "codex"})
        edited = codex_dir / "3dsmax-director" / "SKILL.md"
        edited.write_text("my local tweak", encoding="utf-8")

        un = store.handle("uninstall", {"target": "codex"})
        self.assertTrue(un["ok"])
        self.assertIn("3dsmax-director/SKILL.md", un["preserved_files"])
        self.assertEqual(edited.read_text(encoding="utf-8"), "my local tweak")
        self.assertFalse((codex_dir / "3dsmax-lighting").exists())

        # Re-test update preservation & overwrite backup on a fresh target (agents).
        agents_dir = self.home / ".agents" / "skills"
        store.handle("install", {"target": "agents"})
        a_edited = agents_dir / "3dsmax-director" / "SKILL.md"
        a_edited.write_text("keep during update", encoding="utf-8")

        newer_zip = _make_zip([
            ("LICENSE", b"MIT"),
            ("NOTICE.md", b"notice"),
            ("skills/3dsmax-director/SKILL.md", b"# Upstream v0.2.1\n"),
            ("skills/references/mcp-tools.md", b"tools v0.2.1\n"),
        ])
        row = self._register_cached_zip(newer_zip, version="0.2.1", edition="full")
        up = store.handle("install", {"target": "agents", "sha256": row["sha256"]})
        self.assertIn("3dsmax-director/SKILL.md", up["preserved_files"])
        self.assertEqual(a_edited.read_text(encoding="utf-8"), "keep during update")
        self.assertEqual(up["target_status"]["integrity"], "modified")

        ov = store.handle("install", {
            "target": "agents",
            "sha256": row["sha256"],
            "overwrite_modified": True,
        })
        self.assertTrue(ov["ok"])
        self.assertIsNotNone(ov["backup_path"])
        backup_file = Path(ov["backup_path"]) / "3dsmax-director" / "SKILL.md"
        self.assertEqual(backup_file.read_text(encoding="utf-8"), "keep during update")
        self.assertEqual(a_edited.read_bytes(), b"# Upstream v0.2.1\n")

    def test_zip_safety_rejections(self):
        base = [("LICENSE", b"MIT"), ("NOTICE.md", b"notice")]
        symlink_attr = (stat.S_IFLNK | 0o777) << 16
        cases = [
            ("dotdot", base + [("../escape.md", b"x"), ("skills/a/SKILL.md", b"# A")], "非法路径段"),
            ("nested_dotdot", base + [("skills/../../escape.md", b"x"), ("skills/a/SKILL.md", b"# A")], "非法路径段"),
            ("abs_path", base + [("/etc/passwd", b"x"), ("skills/a/SKILL.md", b"# A")], "绝对路径"),
            ("drive_letter", base + [("C:/evil.md", b"x"), ("skills/a/SKILL.md", b"# A")], "绝对路径"),
            ("unc", base + [("//server/share/evil.md", b"x"), ("skills/a/SKILL.md", b"# A")], "绝对路径"),
            ("backslash", base + [(r"skills\..\evil.md", b"x"), ("skills/a/SKILL.md", b"# A")], "非法路径"),
            ("symlink", base + [("skills/a/link", b"/etc/passwd", symlink_attr), ("skills/a/SKILL.md", b"# A")], "符号链接"),
            ("duplicate", base + [("skills/a/SKILL.md", b"# A"), ("skills/a/SKILL.md", b"# B")], "重复条目"),
            ("case_dup", base + [("skills/MySkill/SKILL.md", b"# A"), ("skills/myskill/SKILL.md", b"# B")], "大小写冲突"),
            ("root_file", base + [("evil.exe", b"x"), ("skills/a/SKILL.md", b"# A")], "非预期文件"),
            ("loose_skill_file", base + [("skills/loose.md", b"x"), ("skills/a/SKILL.md", b"# A")], "直接放置文件"),
            ("missing_license", [("NOTICE.md", b"n"), ("skills/a/SKILL.md", b"# A")], "LICENSE"),
            ("missing_notice", [("LICENSE", b"MIT"), ("skills/a/SKILL.md", b"# A")], "NOTICE.md"),
            ("no_skill_md", base + [("skills/references/only.md", b"x")], "SKILL.md"),
            ("one_dir_missing_skill_md", base + [("skills/a/SKILL.md", b"# A"), ("skills/b/README.md", b"# B")], "SKILL.md"),
        ]
        for label, entries, expected_msg in cases:
            with self.subTest(case=label):
                data = _make_zip(entries)
                row = self._register_cached_zip(data, version="0.9.9", edition="full")
                with self.assertRaisesRegex(ValueError, expected_msg):
                    store.handle("install", {"target": "codex", "sha256": row["sha256"]})

        # Uncompressed size limit
        big_data = _make_zip(base + [
            ("skills/a/SKILL.md", b"# A"),
            ("skills/a/big.md", b"a" * (1024 * 64)),
        ])
        row = self._register_cached_zip(big_data, version="0.9.8", edition="full")
        with patch.object(store, "MAX_UNCOMPRESSED_SIZE", 1024):
            with self.assertRaisesRegex(ValueError, "超出安全上限|大小上限"):
                store.handle("install", {"target": "codex", "sha256": row["sha256"]})

        # Corrupted cached archive fails SHA-256 verification and is refused.
        bundled = json.loads((store.ROOT / "catalog.json").read_text(encoding="utf-8"))
        tampered_row = dict(bundled[0])
        tampered_zip = base + [("skills/evil/SKILL.md", b"# Evil")]
        tampered_row["sha256"] = "0" * 64
        tampered_bytes = _make_zip(tampered_zip)
        tampered_row["size"] = len(tampered_bytes)
        store.atomic(self.cache / tampered_row["sha256"], tampered_bytes + b"!")
        store.atomic(self.cache / "catalog.json", json.dumps([tampered_row, bundled[1]]).encode("utf-8"))
        with self.assertRaisesRegex(ValueError, "已校验技能包"):
            store.handle("install", {"target": "codex", "sha256": tampered_row["sha256"]})

    def test_open_folder_and_open_site_guards(self):
        missing = store.handle("open-folder", {"target": "codex"})
        self.assertFalse(missing["ok"])
        self.assertIn(str(self.home / ".codex" / "skills"), missing["path"])

        store.handle("install", {"target": "codex"})
        with patch.object(store.sys, "platform", "linux"):
            res = store.handle("open-folder", {"target": "codex"})
            self.assertTrue(res["ok"])
            self.assertFalse(res["opened"])
            self.assertEqual(res["path"], str(self.home / ".codex" / "skills"))

        with patch.object(store.sys, "platform", "win32"), \
                patch.object(store.os, "startfile", create=True) as startfile:
            res_win = store.handle("open-folder", {"target": "codex"})
            self.assertTrue(res_win["ok"])
            self.assertTrue(res_win["opened"])
            startfile.assert_called_once_with(str(self.home / ".codex" / "skills"))

        with self.assertRaisesRegex(ValueError, "官方 Skills 页面"):
            store.handle("open-site", {"url": "https://evil.example/skills"})

        with patch.object(store, "_open_url_external", return_value=True) as opener:
            site_res = store.handle("open-site", {"url": store.OFFICIAL_SITE_URL})
            self.assertTrue(site_res["ok"])
            self.assertTrue(site_res["opened"])
            opener.assert_called_once_with(store.OFFICIAL_SITE_URL)

        with patch.object(store.webbrowser, "open") as wb_open:
            site_no_open = store.handle("open-site", {})
            self.assertTrue(site_no_open["ok"])
            self.assertFalse(site_no_open["opened"])
            wb_open.assert_not_called()

    def test_http_api_skills_lifecycle_and_security(self):
        server, port = app._start_http_server(None, demo_state={})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{port}"

        for page in ("/index.html", "/skills/index.html"):
            with urllib.request.urlopen(origin + page) as resp:
                self.assertEqual(resp.status, 200)

        endpoints = ("sync", "download", "status", "install", "uninstall", "open-folder", "open-site")
        for ep in endpoints:
            bad_origin = urllib.request.Request(
                f"{origin}/api/skills/{ep}", b"{}",
                {"Origin": "https://evil.example", "Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_origin)
            self.assertEqual(ctx.exception.code, 403)

            bad_ct = urllib.request.Request(
                f"{origin}/api/skills/{ep}", b"{}",
                {"Origin": origin, "Content-Type": "text/plain"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_ct)
            self.assertEqual(ctx.exception.code, 403)

        def post(action, payload=None, raw=None):
            data = raw if raw is not None else json.dumps(payload or {}).encode("utf-8")
            req = urllib.request.Request(
                f"{origin}/api/skills/{action}", data,
                {"Origin": origin, "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req) as resp:
                return json.load(resp)

        bad_json = post("status", raw=b"{not-json")
        self.assertFalse(bad_json["ok"])

        self.assertFalse(post("status")["targets"]["codex"]["installed"])
        inst = post("install", {"target": "codex"})
        self.assertTrue(inst["ok"])
        self.assertEqual(inst["edition"], "full")
        st = post("status")["targets"]["codex"]
        self.assertTrue(st["installed"])
        self.assertEqual(st["edition"], "full")
        self.assertEqual(st["integrity"], "ok")
        self.assertTrue(st["health"]["ok"])

        folder = post("open-folder", {"target": "codex"})
        self.assertTrue(folder["ok"])

        with patch.object(store, "_open_url_external", return_value=True):
            site = post("open-site", {})
            self.assertTrue(site["ok"])
            self.assertEqual(site["url"], store.OFFICIAL_SITE_URL)

        un = post("uninstall", {"target": "codex"})
        self.assertTrue(un["ok"])
        self.assertFalse(post("status")["targets"]["codex"]["installed"])

    def _register_multi_cached_zips(self, items):
        """Register multiple (dcc_file, version, edition, zip_bytes, extra) entries in cache catalog."""
        cat_rows = []
        for dcc_file, version, edition, zbytes, extra in items:
            digest = hashlib.sha256(zbytes).hexdigest()
            row = {
                "file": f"cans-{dcc_file}-skills-{version}-{edition}.zip",
                "name": f"Cans {dcc_file} Skills",
                "edition": edition,
                "version": version,
                "topics": extra.pop("topics", [f"{dcc_file} 技能"]),
                "size": len(zbytes),
                "sha256": digest,
                **extra,
            }
            store.atomic(self.cache / digest, zbytes)
            cat_rows.append(row)
        doc = {"schema_version": 2, "packages": cat_rows}
        store.atomic(self.cache / "catalog.json", json.dumps(doc).encode("utf-8"))
        return cat_rows

    def test_multi_dcc_isolated_lifecycle_and_user_skill_intact(self):
        codex_dir = self.home / ".codex" / "skills"
        user_skill = codex_dir / "my-user-skill" / "SKILL.md"
        user_skill.parent.mkdir(parents=True, exist_ok=True)
        user_skill.write_text("# User Skill\n", encoding="utf-8")
        user_ref = codex_dir / "references" / "user-note.md"
        user_ref.parent.mkdir(parents=True, exist_ok=True)
        user_ref.write_text("keep user note\n", encoding="utf-8")

        bundled = json.loads((store.ROOT / "catalog.json").read_text(encoding="utf-8"))
        max_full = next(r for r in bundled if r["edition"] == "full")
        max_bytes = (store.ROOT / max_full["file"]).read_bytes()

        bl_v1 = _make_zip([
            ("LICENSE", b"MIT Blender v1"),
            ("NOTICE.md", b"Blender notice v1"),
            ("skills/blender-geo-nodes/SKILL.md", b"# Geo Nodes v1\n"),
            ("skills/references/blender-tools.md", b"blender tools v1\n"),
        ])
        bl_v2 = _make_zip([
            ("LICENSE", b"MIT Blender v2"),
            ("NOTICE.md", b"Blender notice v2"),
            ("skills/blender-cycles/SKILL.md", b"# Cycles v2\n"),
            ("skills/references/blender-tools.md", b"blender tools v2\n"),
        ])

        rows_v1 = self._register_multi_cached_zips([
            ("3dsmax", max_full["version"], "full", max_bytes, {"topics": max_full["topics"]}),
            ("blender", "1.0.0", "full", bl_v1, {"topics": ["几何节点"]}),
        ])
        self.assertTrue(store.handle("install", {"target": "codex", "dcc": "3dsmax"})["ok"])
        max_ref_before = (codex_dir / "references" / "mcp-tools.md").read_bytes()

        res_bl1 = store.handle("install", {"target": "codex", "dcc": "blender", "sha256": rows_v1[1]["sha256"]})
        self.assertTrue(res_bl1["ok"])
        self.assertTrue((codex_dir / "blender-geo-nodes" / "SKILL.md").is_file())
        self.assertTrue((codex_dir / "references" / "blender-tools.md").is_file())

        # Status without dcc returns 3dsmax in targets and includes all known DCCs in by_dcc.
        st_all = store.handle("status", {})
        self.assertEqual(st_all["dcc"], "3dsmax")
        self.assertTrue(st_all["targets"]["codex"]["installed"])
        for known in store.KNOWN_DCCS:
            self.assertIn(known, st_all["by_dcc"])
        self.assertTrue(st_all["by_dcc"]["blender"]["codex"]["installed"])
        self.assertFalse(st_all["by_dcc"]["c4d"]["codex"]["installed"])
        self.assertFalse(st_all["by_dcc"]["maya"]["codex"]["installed"])

        # Status with alias for a DCC that has no pack succeeds cleanly.
        st_c4d = store.handle("status", {"dcc": "cinema4d"})
        self.assertTrue(st_c4d["ok"])
        self.assertEqual(st_c4d["dcc"], "c4d")
        self.assertFalse(st_c4d["targets"]["codex"]["installed"])
        self.assertIsNone(st_c4d["targets"]["codex"]["latest_version"])
        self.assertFalse(st_c4d["targets"]["codex"]["update_available"])

        # Update blender to v1.1.0 -> 3dsmax & user skills stay 100% untouched.
        rows_v2 = self._register_multi_cached_zips([
            ("3dsmax", max_full["version"], "full", max_bytes, {"topics": max_full["topics"]}),
            ("blender", "1.1.0", "full", bl_v2, {"topics": ["Cycles"]}),
        ])
        up_bl = store.handle("install", {"target": "codex", "dcc": "blender", "sha256": rows_v2[1]["sha256"]})
        self.assertTrue(up_bl["ok"])
        self.assertEqual(up_bl["action"], "updated")
        self.assertFalse((codex_dir / "blender-geo-nodes").exists())
        self.assertTrue((codex_dir / "blender-cycles" / "SKILL.md").is_file())
        self.assertEqual((codex_dir / "references" / "mcp-tools.md").read_bytes(), max_ref_before)
        self.assertEqual(user_skill.read_text(encoding="utf-8"), "# User Skill\n")
        self.assertEqual(user_ref.read_text(encoding="utf-8"), "keep user note\n")

        # Uninstall blender -> ONLY blender files/metadata/manifest removed.
        un_bl = store.handle("uninstall", {"target": "codex", "dcc": "blender"})
        self.assertTrue(un_bl["ok"])
        self.assertFalse((codex_dir / "blender-cycles").exists())
        self.assertFalse((codex_dir / "references" / "blender-tools.md").exists())
        self.assertFalse(store._manifest_path("codex", codex_dir, "blender").exists())
        self.assertFalse(store._metadata_dir("codex", codex_dir, "blender").exists())

        st_max_after = store.handle("status", {"dcc": "3dsmax"})["targets"]["codex"]
        self.assertTrue(st_max_after["installed"])
        self.assertTrue(st_max_after["health"]["ok"])
        self.assertEqual((codex_dir / "references" / "mcp-tools.md").read_bytes(), max_ref_before)
        self.assertEqual(user_skill.read_text(encoding="utf-8"), "# User Skill\n")
        self.assertEqual(user_ref.read_text(encoding="utf-8"), "keep user note\n")

    def test_cross_dcc_shared_path_conflict_rejected(self):
        codex_dir = self.home / ".codex" / "skills"
        self.assertTrue(store.handle("install", {"target": "codex", "dcc": "3dsmax"})["ok"])
        max_ref_orig = (codex_dir / "references" / "mcp-tools.md").read_bytes()

        conflicting_bl = _make_zip([
            ("LICENSE", b"MIT Blender"),
            ("NOTICE.md", b"Blender notice"),
            ("skills/blender-geo-nodes/SKILL.md", b"# Geo Nodes\n"),
            ("skills/references/mcp-tools.md", b"COLLIDING REF\n"),
        ])
        rows = self._register_multi_cached_zips([
            ("blender", "1.0.0", "full", conflicting_bl, {"topics": ["几何节点"]}),
        ])
        with self.assertRaisesRegex(ValueError, "安装冲突.*3dsmax"):
            store.handle("install", {"target": "codex", "dcc": "blender", "sha256": rows[0]["sha256"]})

        self.assertEqual((codex_dir / "references" / "mcp-tools.md").read_bytes(), max_ref_orig)
        self.assertFalse((codex_dir / "blender-geo-nodes").exists())
        self.assertFalse(store._manifest_path("codex", codex_dir, "blender").exists())
        self.assertFalse(store._metadata_dir("codex", codex_dir, "blender").exists())
        self.assertTrue(store.handle("status", {"dcc": "3dsmax"})["targets"]["codex"]["health"]["ok"])

    def test_v1_single_package_manifest_backward_compat_with_second_dcc(self):
        # Write a Round-1 v1 3dsmax manifest (no dcc field, schema_version 1).
        self._simulate_legacy_round1_lite_install("codex")
        codex_dir = self.home / ".codex" / "skills"
        max_mpath = store._manifest_path("codex", codex_dir, "3dsmax")
        max_manifest_before = max_mpath.read_bytes()

        bl_zip = _make_zip([
            ("LICENSE", b"MIT Blender"),
            ("NOTICE.md", b"Blender notice"),
            ("skills/blender-modeling/SKILL.md", b"# Modeling\n"),
            ("skills/references/blender-ref.md", b"blender ref\n"),
        ])
        rows = self._register_multi_cached_zips([
            ("blender", "1.0.0", "full", bl_zip, {"topics": ["建模"]}),
        ])
        res_bl = store.handle("install", {"target": "codex", "dcc": "blender", "sha256": rows[0]["sha256"]})
        self.assertTrue(res_bl["ok"])

        st = store.handle("status", {})
        self.assertTrue(st["by_dcc"]["3dsmax"]["codex"]["installed"])
        self.assertEqual(st["by_dcc"]["3dsmax"]["codex"]["edition"], "lite")
        self.assertTrue(st["by_dcc"]["blender"]["codex"]["installed"])

        un_bl = store.handle("uninstall", {"target": "codex", "dcc": "blender"})
        self.assertTrue(un_bl["ok"])
        self.assertEqual(max_mpath.read_bytes(), max_manifest_before)
        st_after = store.handle("status", {"dcc": "3dsmax"})["targets"]["codex"]
        self.assertTrue(st_after["installed"])
        self.assertEqual(st_after["integrity"], "ok")
