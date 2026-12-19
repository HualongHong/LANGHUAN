from __future__ import annotations

import importlib.util
import json
import re
import sys
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for entry in (str(ROOT), str(ROOT / "libs")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import build_plugin  # noqa: E402
from agentkit.packaging import SkillSpec, build_skill_zip  # noqa: E402


def _load_script(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = _load_script("langhuan_install_plugin_layout", "scripts/install_plugin.py")
host_builder = _load_script("langhuan_build_host_plugin_layout", "scripts/build_host_plugin.py")


def _suite_members() -> list[dict]:
    return yaml.safe_load((ROOT / "suite.yaml").read_text(encoding="utf-8"))["members"]


def _walk_skill_md_files(base: Path) -> list[str]:
    found = []
    for p in base.rglob("*"):
        if not p.is_file() or p.name.lower() != "skill.md":
            continue
        if any(part in {".venv", "venv", "__pycache__", ".git", "dist", "output", ".langhuan-backups"} for part in p.relative_to(base).parts):
            continue
        found.append(p.relative_to(base).as_posix())
    return sorted(found)


def test_suite_manifest_fields_all_root_skill_md():
    members = _suite_members()
    assert len(members) == 5
    for member in members:
        assert member["skill_manifest"] == "SKILL.md"
        root = ROOT / member["path"]
        assert (root / "SKILL.md").is_file()
        assert _walk_skill_md_files(root) == ["SKILL.md"]


@pytest.mark.parametrize("member_name", ["peer-collab-strategizer", "anchor-verify-strategizer"])
def test_merged_skill_md_backticked_package_paths_exist(member_name: str):
    members = {m["name"]: m for m in _suite_members()}
    member = members[member_name]
    skill_root = ROOT / member["path"]
    text = (skill_root / "SKILL.md").read_text(encoding="utf-8")
    inner_dirs = [
        p.name for p in skill_root.iterdir()
        if p.is_dir() and p.name not in {"scripts", "__pycache__", ".venv", "tests", "dist", "output"}
    ]
    tokens = re.findall(r"`([^`\n]+)`", text)
    checked = 0
    for token in tokens:
        if token.startswith(("scripts/", "requirements.txt")) or any(
            token.startswith(d + "/") for d in inner_dirs
        ):
            rel = token.split()[0].strip()
            assert (skill_root / rel).exists(), f"{member_name}: missing referenced path {rel}"
            checked += 1
    assert checked >= 8


def test_build_all_skill_zips_unique_entry_manifest_and_real_install(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    specs = [replace(build_plugin.make_spec(m), wheel=False) for m in _suite_members()]
    for spec in specs:
        result = build_skill_zip(spec, dist)
        assert result.zip_path.is_file()
        with zipfile.ZipFile(result.zip_path) as zf:
            names = zf.namelist()
            assert [n for n in names if n.lower() == "skill.md"] == ["SKILL.md"]
            manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
            assert manifest["entry"] == "SKILL.md"
            assert manifest["paths"]["agentkit"] == "agentkit"
            if "templates" in manifest["paths"]:
                prefix = manifest["paths"]["templates"].rstrip("/") + "/"
                assert any(n.startswith(prefix) for n in names)
        installer.validate_archive(result.zip_path)

    target = tmp_path / "installed"
    pcs_old = target / "langhuan-peer-collab-strategizer" / "peer-collab-strategizer"
    pcs_old.mkdir(parents=True)
    (pcs_old / "SKILL.md").write_text("old nested manifest\n", encoding="utf-8")
    (target / "langhuan-peer-collab-strategizer" / "MANIFEST.json").write_text(
        json.dumps({"files": ["SKILL.md", "peer-collab-strategizer/SKILL.md"]}),
        encoding="utf-8",
    )

    monkeypatch.setattr(installer, "DIST_ROOT", dist)
    rc = installer.main(["install", "--target", str(target)])
    assert rc == 0
    for spec in specs:
        dest = target / f"langhuan-{spec.name}"
        installer._assert_single_skill_md(dest)
        data = json.loads((dest / "MANIFEST.json").read_text(encoding="utf-8"))
        assert data["entry"] == "SKILL.md"
    assert not (target / "langhuan-peer-collab-strategizer" / "peer-collab-strategizer" / "SKILL.md").exists()
    backups = list((target / ".langhuan-backups").rglob("peer-collab-strategizer/SKILL.md"))
    assert backups, "retired legacy nested SKILL.md should be moved to backup, not silently deleted"


def test_build_skill_zip_rejects_nested_skill_md(tmp_path):
    skill_root = tmp_path / "skill"
    (skill_root / "content").mkdir(parents=True)
    (skill_root / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    (skill_root / "content" / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    spec = SkillSpec(name="demo", root=skill_root, dirs=("content",), files=("SKILL.md",), wheel=False)
    with pytest.raises(RuntimeError, match="SKILL.md"):
        build_skill_zip(spec, tmp_path / "out")


def test_installer_archive_preflight_rejects_nested_skill_md(tmp_path):
    zip_path = tmp_path / "nested.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("SKILL.md", "# root\n")
        zf.writestr("sub/SKILL.md", "# nested\n")
        zf.writestr("MANIFEST.json", "{}")
    with pytest.raises(installer.InstallError, match="SKILL.md"):
        installer.validate_archive(zip_path)


def test_host_plugin_copy_skill_has_single_root_skill_md(tmp_path):
    for member in _suite_members():
        spec = build_plugin.make_spec(member)
        dst = tmp_path / member["name"] / f"langhuan-{member['name']}"
        host_builder.copy_skill(spec, dst)
        assert _walk_skill_md_files(dst) == ["SKILL.md"]
