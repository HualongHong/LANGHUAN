from __future__ import annotations

import importlib.util
import json
import os
import stat
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("langhuan_install_plugin", ROOT / "scripts/install_plugin.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def make_skill_zip(path: Path, files: dict[str, str] | None = None) -> Path:
    payload = {
        "SKILL.md": "# test skill\n",
        "MANIFEST.json": json.dumps({"files": ["SKILL.md"]}),
        "scripts/main.py": "VALUE = 'new'\n",
    }
    payload.update(files or {})
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in payload.items():
            archive.writestr(name, text)
    return path


def make_suite(dist: Path) -> None:
    for member in installer.MEMBERS:
        files = {}
        if member == "lit-scout-harvester":
            files["config/providers.json"] = json.dumps({
                "providers": [{"id": "custom", "api_key_env": "CUSTOM_API_KEY"}],
            })
        make_skill_zip(dist / f"{member}-skill.zip", files)


@pytest.mark.parametrize(
    "name",
    [
        "../escape.txt",
        "/absolute.txt",
        "C:/drive.txt",
        "dir/CON.txt",
        "dir/trailing.",
        "dir/./dot.txt",
        "dir/control\nname.txt",
    ],
)
def test_archive_rejects_unsafe_or_nonportable_paths(tmp_path, name):
    archive = make_skill_zip(tmp_path / "bad.zip", {name: "bad"})
    with pytest.raises(installer.InstallError):
        installer.validate_archive(archive)
    assert not (tmp_path / "escape.txt").exists()


def test_archive_path_validator_rejects_backslash_paths():
    info = zipfile.ZipInfo("safe.txt")
    info.filename = "dir\\backslash.txt"
    with pytest.raises(installer.InstallError, match="非法路径"):
        installer._validate_archive_path(info)


def test_archive_rejects_symlink(tmp_path):
    path = make_skill_zip(tmp_path / "link.zip")
    with zipfile.ZipFile(path, "a") as archive:
        info = zipfile.ZipInfo("linked")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "target")
    with pytest.raises(installer.InstallError, match="链接"):
        installer.validate_archive(path)


def test_archive_rejects_case_collision(tmp_path):
    archive = make_skill_zip(tmp_path / "collision.zip", {"README.md": "a", "Readme.md": "b"})
    with pytest.raises(installer.InstallError, match="大小写"):
        installer.validate_archive(archive)


def test_archive_rejects_macos_unicode_normalization_collision(tmp_path):
    archive = make_skill_zip(tmp_path / "unicode.zip", {"café.txt": "a", "cafe\u0301.txt": "b"})
    with pytest.raises(installer.InstallError, match="大小写"):
        installer.validate_archive(archive)


def test_archive_rejects_file_directory_collision(tmp_path):
    archive = make_skill_zip(tmp_path / "prefix.zip", {"node": "file", "node/child.txt": "child"})
    with pytest.raises(installer.InstallError, match="文件及其子路径"):
        installer.validate_archive(archive)


def test_archive_enforces_member_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "MAX_MEMBER_SIZE", 8)
    archive = make_skill_zip(tmp_path / "large.zip", {"large.bin": "123456789"})
    with pytest.raises(installer.InstallError, match="上限"):
        installer.validate_archive(archive)


def test_all_archives_pass_preflight_before_any_install(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    make_suite(dist)
    make_skill_zip(dist / f"{installer.MEMBERS[1]}-skill.zip", {"../escape": "bad"})
    monkeypatch.setattr(installer, "DIST_ROOT", dist)
    target = tmp_path / "skills"

    rc = installer.main(["install", "--target", str(target)])

    assert rc == 1
    assert not target.exists()


def test_extraction_failure_leaves_existing_skills_untouched(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    make_suite(dist)
    monkeypatch.setattr(installer, "DIST_ROOT", dist)
    target = tmp_path / "skills"
    existing = target / f"langhuan-{installer.MEMBERS[0]}" / "keep.txt"
    existing.parent.mkdir(parents=True)
    existing.write_text("old", encoding="utf-8")
    original_extract = installer.extract_archive

    def fail_second(source, staging):
        if installer.MEMBERS[1] in source.name:
            raise installer.InstallError("simulated corrupt payload")
        return original_extract(source, staging)

    monkeypatch.setattr(installer, "extract_archive", fail_second)
    rc = installer.main(["install", "--target", str(target)])

    assert rc == 1
    assert existing.read_text(encoding="utf-8") == "old"
    assert not (existing.parent / "SKILL.md").exists()
    assert not list(target.glob(".langhuan-install-*"))


def test_upgrade_preserves_user_config_and_unknown_data(tmp_path, monkeypatch):
    archive = make_skill_zip(
        tmp_path / "skill.zip",
        {"config/providers.json": '{"providers": []}', "new.py": "new = True\n"},
    )
    target_root = tmp_path / "skills"
    destination = target_root / "langhuan-lit-scout-harvester"
    (destination / "config").mkdir(parents=True)
    (destination / "config/providers.json").write_text('{"custom": true}', encoding="utf-8")
    (destination / "output").mkdir()
    (destination / "output/result.csv").write_text("research data", encoding="utf-8")

    installer.install_skill(archive, destination, target_root, tmp_path / "stage")

    assert (destination / "scripts/main.py").is_file()
    assert (destination / "new.py").is_file()
    assert (destination / "config/providers.json").read_text(encoding="utf-8") == '{"custom": true}'
    assert (destination / "output/result.csv").read_text(encoding="utf-8") == "research data"
    assert not list(destination.rglob("*.tmp"))

    def unexpected_replace(_source, _destination):
        raise AssertionError("相同文件不应再次替换")

    monkeypatch.setattr(installer.os, "replace", unexpected_replace)
    installer.install_skill(archive, destination, target_root, tmp_path / "stage-2")


def test_full_install_preserves_central_secret_and_distributes_it(tmp_path, monkeypatch, capsys):
    dist = tmp_path / "dist"
    make_suite(dist)
    monkeypatch.setattr(installer, "DIST_ROOT", dist)
    target = tmp_path / "skills"
    target.mkdir()
    central = target / installer.SUITE_ENV
    central.write_text("CUSTOM_API_KEY=test-only-dummy\n", encoding="utf-8")

    rc = installer.main(["install", "--target", str(target)])

    assert rc == 0
    assert central.read_text(encoding="utf-8") == "CUSTOM_API_KEY=test-only-dummy\n"
    for member in installer.MEMBERS:
        env = target / f"langhuan-{member}" / ".env"
        assert env.read_text(encoding="utf-8") == "CUSTOM_API_KEY=test-only-dummy\n"
        if os.name != "nt":
            assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert not list(target.glob(".langhuan-install-*"))
    assert "完成" in capsys.readouterr().out


def test_env_propagation_falls_back_to_private_copy(tmp_path, monkeypatch):
    target = tmp_path / "skills"
    skill = target / f"langhuan-{installer.MEMBERS[0]}"
    skill.mkdir(parents=True)
    central = target / installer.SUITE_ENV
    central.write_text("KEY=dummy\n", encoding="utf-8")

    def no_hardlink(*_args):
        raise OSError("hard links unavailable")

    monkeypatch.setattr(installer.os, "link", no_hardlink)
    assert installer.propagate_env(target) == 1
    assert (skill / ".env").read_text(encoding="utf-8") == "KEY=dummy\n"
    if os.name != "nt":
        assert stat.S_IMODE((skill / ".env").stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="Windows symlink creation may require elevated privileges")
def test_existing_skill_symlink_is_rejected(tmp_path):
    archive = make_skill_zip(tmp_path / "skill.zip")
    target_root = tmp_path / "skills"
    outside = tmp_path / "outside"
    target_root.mkdir()
    outside.mkdir()
    destination = target_root / "langhuan-lit-scout-harvester"
    destination.symlink_to(outside, target_is_directory=True)

    with pytest.raises(installer.InstallError, match="符号链接"):
        installer.install_skill(archive, destination, target_root, tmp_path / "stage")
    assert not (outside / "SKILL.md").exists()


def test_removed_manifest_files_move_to_backup_without_touching_preserved_data(tmp_path):
    archive = make_skill_zip(tmp_path / "new.zip")
    target_root = tmp_path / "skills"
    destination = target_root / "langhuan-lit-scout-harvester"
    (destination / "legacy").mkdir(parents=True)
    (destination / "config").mkdir()
    (destination / "output").mkdir()
    (destination / "MANIFEST.json").write_text(json.dumps({
        "files": ["legacy/old.py", "config/providers.json", ".env", "output/old.txt"],
    }), encoding="utf-8")
    (destination / "legacy/old.py").write_text("user modified old code", encoding="utf-8")
    (destination / "config/providers.json").write_text("custom providers", encoding="utf-8")
    (destination / ".env").write_text("KEY=dummy", encoding="utf-8")
    (destination / "output/old.txt").write_text("old managed data", encoding="utf-8")
    (destination / "output/keep.txt").write_text("unknown user data", encoding="utf-8")
    backup_root = target_root / ".langhuan-backups" / "test-backup"

    installer.extract_archive(archive, tmp_path / "stage")
    moved, backup = installer.install_staged_skill(
        tmp_path / "stage", destination, target_root, backup_root=backup_root,
    )

    assert moved == 2
    assert backup == backup_root
    assert not (destination / "legacy/old.py").exists()
    assert (backup / "legacy/old.py").read_text(encoding="utf-8") == "user modified old code"
    assert (backup / "output/old.txt").read_text(encoding="utf-8") == "old managed data"
    assert (destination / "config/providers.json").read_text(encoding="utf-8") == "custom providers"
    assert (destination / ".env").read_text(encoding="utf-8") == "KEY=dummy"
    assert (destination / "output/keep.txt").read_text(encoding="utf-8") == "unknown user data"
    assert not (backup / "config/providers.json").exists()
    assert not (backup / ".env").exists()


def test_manifest_path_traversal_aborts_before_writing(tmp_path):
    archive = make_skill_zip(tmp_path / "new.zip")
    target_root = tmp_path / "skills"
    destination = target_root / "langhuan-lit-scout-harvester"
    destination.mkdir(parents=True)
    (destination / "MANIFEST.json").write_text('{"files": ["../outside.txt"]}', encoding="utf-8")
    outside = target_root / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    installer.extract_archive(archive, tmp_path / "stage")

    with pytest.raises(installer.InstallError, match="越界"):
        installer.install_staged_skill(tmp_path / "stage", destination, target_root)

    assert outside.read_text(encoding="utf-8") == "keep"
    assert not (destination / "SKILL.md").exists()


def test_corrupt_manifest_aborts_before_writing(tmp_path):
    archive = make_skill_zip(tmp_path / "new.zip")
    target_root = tmp_path / "skills"
    destination = target_root / "langhuan-lit-scout-harvester"
    destination.mkdir(parents=True)
    (destination / "MANIFEST.json").write_text("{bad json", encoding="utf-8")
    installer.extract_archive(archive, tmp_path / "stage")

    with pytest.raises(installer.InstallError, match="无法解析旧清单"):
        installer.install_staged_skill(tmp_path / "stage", destination, target_root)

    assert not (destination / "SKILL.md").exists()


def test_stale_path_that_became_user_directory_is_never_recursively_deleted(tmp_path):
    archive = make_skill_zip(tmp_path / "new.zip")
    target_root = tmp_path / "skills"
    destination = target_root / "langhuan-lit-scout-harvester"
    (destination / "legacy").mkdir(parents=True)
    (destination / "MANIFEST.json").write_text('{"files": ["legacy"]}', encoding="utf-8")
    (destination / "legacy/keep.txt").write_text("user data", encoding="utf-8")
    installer.extract_archive(archive, tmp_path / "stage")

    moved, backup = installer.install_staged_skill(tmp_path / "stage", destination, target_root)

    assert moved == 0
    assert backup is None
    assert (destination / "legacy/keep.txt").read_text(encoding="utf-8") == "user data"


def test_archive_rejects_nested_skill_md_entries(tmp_path):
    archive = make_skill_zip(tmp_path / "nested-skill.zip", {"inner/SKILL.md": "# nested\n"})
    with pytest.raises(installer.InstallError, match="SKILL.md"):
        installer.validate_archive(archive)
