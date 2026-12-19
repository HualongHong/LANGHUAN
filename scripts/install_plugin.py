"""跨平台安装 LangHuan 技能包，并集中分发可选凭据配置。

仅使用 Python 标准库，支持 Windows、macOS 和 Linux。归档先完整预检，
再逐文件原子安装；用户已有的密钥、LSH providers.json 和未知数据文件不覆盖。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
import tempfile
import unicodedata
import uuid
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
DIST_ROOT = ROOT / "dist"
SUITE_ENV = "langhuan.env"
SKILL_PREFIX = "langhuan-"
MEMBERS = (
    "lit-scout-harvester",
    "archive-plate-assembler",
    "anchor-verify-strategizer",
    "peer-collab-strategizer",
    "percolation-scout",
)
MAX_ARCHIVE_FILES = 20_000
MAX_MEMBER_SIZE = 128 * 1024 * 1024
MAX_ARCHIVE_SIZE = 512 * 1024 * 1024
MAX_MANIFEST_SIZE = 2 * 1024 * 1024
COPY_CHUNK_SIZE = 1024 * 1024
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
ENV_TEMPLATE = """# ============================================================
# LangHuan Suite 统一密钥配置（单一事实来源）
# 本文件经硬链接分发给各 langhuan-*/.env —— 改这里即改全部。
# 若硬链接失效（跨卷/复制后），重跑: scripts/install_plugin.sh sync-env
# 不配置任何 key 也能运行：技能自动走 agent_bridge 零 key 模式。
# ============================================================

# ---- DeepSeek（LSH 标注/抽取 · AVS 锚点验证 · PCS 合作分析）----
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1

# ---- MiniMax（APA 图版识别 · 角色 A 视觉）----
MINIMAX_API_KEY=
MINIMAX_BASE_URL=https://api.minimaxi.com/v1
MINIMAX_MODEL=

# ---- Qwen（APA 角色 B 视觉，需阿里云百炼开通）----
QWEN_API_KEY=
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
QWEN_MODEL=qwen-vl-max

# ---- APA 其它运行时参数（可调）----
MODEL_REQUEST_TIMEOUT_SECONDS=120
MODEL_MAX_RETRIES=3
PDF_RENDER_DPI=300

# ---- 在线源礼貌池（OpenAlex 免费额度建议填写）----
AGENTKIT_OPENALEX_MAILTO=

# ---- OpenDataLab 体系平台（全部可选，留空自动降级）----
MINERU_API_TOKEN=
SCIVERSE_API_KEY=
DIANSHI_SSO_TOKEN=

# ---- 宿主能力租约（DSH Capsule 接入后由宿主注入，勿手填）----
# AGENTKIT_HOST_LEASE=
"""


class InstallError(Exception):
    pass


def log(message: str) -> None:
    print(f"[LangHuan] {message}", flush=True)


def _validate_archive_path(info: zipfile.ZipInfo) -> PurePosixPath:
    name = info.filename
    if not name or "\\" in name or "\x00" in name or any(ord(ch) < 32 for ch in name):
        raise InstallError(f"归档含非法路径: {name!r}")
    raw_parts = name.split("/")
    if raw_parts[-1] == "":
        raw_parts.pop()
    if not raw_parts or any(part in ("", ".", "..") for part in raw_parts):
        raise InstallError(f"归档路径越界: {name!r}")
    path = PurePosixPath(name)
    if path.is_absolute():
        raise InstallError(f"归档路径越界: {name!r}")
    for part in path.parts:
        if ":" in part or part.endswith((" ", ".")) or part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
            raise InstallError(f"归档路径不兼容 Windows: {name!r}")
    mode = info.external_attr >> 16
    file_type = stat.S_IFMT(mode)
    if stat.S_ISLNK(mode) or file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise InstallError(f"归档不得包含链接或特殊文件: {name!r}")
    if info.flag_bits & 0x1:
        raise InstallError(f"不支持加密归档成员: {name!r}")
    if info.file_size > MAX_MEMBER_SIZE:
        raise InstallError(f"归档成员超过 {MAX_MEMBER_SIZE} 字节上限: {name!r}")
    return path


def validate_archive(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > MAX_ARCHIVE_FILES:
                raise InstallError(f"归档为空或成员数超过 {MAX_ARCHIVE_FILES}: {path}")
            total_size = 0
            seen: dict[str, bool] = {}
            for info in infos:
                relative = _validate_archive_path(info)
                total_size += info.file_size
                if total_size > MAX_ARCHIVE_SIZE:
                    raise InstallError(f"归档解压后超过 {MAX_ARCHIVE_SIZE} 字节上限: {path}")
                collision_key = unicodedata.normalize("NFC", relative.as_posix()).casefold()
                if collision_key in seen:
                    raise InstallError(f"归档含重名、大小写或 Unicode 规范化冲突路径: {relative}")
                seen[collision_key] = info.is_dir()
            file_paths: set[str] = set()
            for collision_key in sorted(seen):
                parts = PurePosixPath(collision_key).parts
                for depth in range(1, len(parts)):
                    parent = PurePosixPath(*parts[:depth]).as_posix()
                    if parent in file_paths:
                        raise InstallError(f"归档同时包含文件及其子路径: {collision_key}")
                if not seen[collision_key]:
                    file_paths.add(collision_key)
            if seen.get("skill.md") is not False or seen.get("manifest.json") is not False:
                raise InstallError(f"技能包缺 SKILL.md 或 MANIFEST.json: {path}")
            nested_skill_mds = sorted(
                k for k, is_dir in seen.items()
                if not is_dir and k != "skill.md" and PurePosixPath(k).name == "skill.md"
            )
            if nested_skill_mds:
                raise InstallError(
                    f"技能包内 SKILL.md 必须唯一且位于根目录，检出嵌套入口: {nested_skill_mds[:5]}"
                )
    except (OSError, zipfile.BadZipFile) as exc:
        raise InstallError(f"无法读取技能包 {path}: {exc}") from exc


def _safe_mode(info: zipfile.ZipInfo) -> int:
    return (info.external_attr >> 16) & 0o777


def _assert_single_skill_md(root: Path) -> None:
    found: list[str] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirs[:] = [
            name for name in dirs
            if not (current_path / name).is_symlink()
            and not (hasattr(current_path / name, "is_junction") and (current_path / name).is_junction())
        ]
        for name in files:
            if name.lower() == "skill.md":
                found.append((current_path / name).relative_to(root).as_posix())
    root_md = root / "SKILL.md"
    if sorted(found) != ["SKILL.md"] or not root_md.is_file() or root_md.is_symlink():
        raise InstallError(f"技能目录内 SKILL.md 必须唯一且位于根目录: {sorted(found)}")


def extract_archive(path: Path, staging: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            relative = _validate_archive_path(info)
            target = staging.joinpath(*relative.parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with archive.open(info) as source, target.open("xb") as output:
                while chunk := source.read(COPY_CHUNK_SIZE):
                    output.write(chunk)
                    written += len(chunk)
                    if written > MAX_MEMBER_SIZE:
                        raise InstallError(f"归档成员实际大小超过限制: {info.filename!r}")
                output.flush()
                os.fsync(output.fileno())
            if written != info.file_size:
                raise InstallError(f"归档成员大小不一致: {info.filename!r}")
            mode = _safe_mode(info)
            if mode:
                target.chmod(mode)
    _assert_single_skill_md(staging)


def _is_directory_redirect(path: Path) -> bool:
    is_junction = getattr(path, "is_junction", None)
    return path.is_symlink() or bool(is_junction and is_junction())


def _assert_safe_destination(destination: Path, target_root: Path) -> None:
    current = destination
    while True:
        if _is_directory_redirect(current):
            raise InstallError(f"安装目标不得包含符号链接或 junction: {current}")
        if current == target_root:
            return
        if current.parent == current:
            raise InstallError(f"安装目标越出技能目录: {destination}")
        current = current.parent


def _files_equal(source: Path, destination: Path) -> bool:
    if destination.is_symlink() or not destination.is_file():
        return False
    try:
        if source.stat().st_size != destination.stat().st_size:
            return False
        with source.open("rb") as left, destination.open("rb") as right:
            while True:
                left_chunk = left.read(COPY_CHUNK_SIZE)
                right_chunk = right.read(COPY_CHUNK_SIZE)
                if left_chunk != right_chunk:
                    return False
                if not left_chunk:
                    return True
    except OSError:
        return False


def atomic_copy(source: Path, destination: Path, mode: int | None = None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    desired_mode = mode if mode is not None else stat.S_IMODE(source.stat().st_mode)
    if _files_equal(source, destination):
        destination.chmod(desired_mode)
        return
    fd, tmp_name = tempfile.mkstemp(dir=destination.parent, prefix=destination.name + ".", suffix=".tmp")
    try:
        with source.open("rb") as input_file, os.fdopen(fd, "wb") as output:
            shutil.copyfileobj(input_file, output, COPY_CHUNK_SIZE)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(tmp_name, desired_mode)
        os.replace(tmp_name, destination)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _is_preserved_file(relative: PurePosixPath | Path, destination: Path) -> bool:
    relative = PurePosixPath(relative.as_posix())
    if relative.name == ".env":
        return True
    return (
        destination.name == f"{SKILL_PREFIX}lit-scout-harvester"
        and relative.as_posix() == "config/providers.json"
    )


def _load_managed_files(destination: Path, target_root: Path) -> set[PurePosixPath]:
    manifest = destination / "MANIFEST.json"
    _assert_safe_destination(manifest, target_root)
    if not manifest.exists():
        return set()
    if not manifest.is_file() or manifest.stat().st_size > MAX_MANIFEST_SIZE:
        raise InstallError(f"旧清单不是普通文件或超过大小限制: {manifest}")
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError(f"无法解析旧清单，已中止升级: {manifest}: {exc}") from exc
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list) or len(files) > MAX_ARCHIVE_FILES:
        raise InstallError(f"旧清单 files 必须是有限字符串数组: {manifest}")
    managed: set[PurePosixPath] = set()
    for value in files:
        if not isinstance(value, str) or value.endswith("/"):
            raise InstallError(f"旧清单含非法文件路径: {value!r}")
        managed.add(_validate_archive_path(zipfile.ZipInfo(value)))
    return managed


def _staged_files(staging: Path) -> set[PurePosixPath]:
    return {
        PurePosixPath(path.relative_to(staging).as_posix())
        for path in staging.rglob("*") if path.is_file()
    }


def _retire_removed_files(
    staging: Path,
    destination: Path,
    target_root: Path,
    managed: set[PurePosixPath],
    backup_root: Path,
) -> tuple[int, Path | None]:
    stale = sorted(managed - _staged_files(staging), key=lambda path: path.as_posix())
    moved = 0
    for relative in stale:
        if _is_preserved_file(relative, destination):
            continue
        target = destination.joinpath(*relative.parts)
        _assert_safe_destination(target.parent, target_root)
        if not target.exists() and not target.is_symlink():
            continue
        if target.is_dir() and not target.is_symlink():
            log(f"废弃清单路径现为用户目录，跳过退役: {target}")
            continue
        _assert_safe_destination(backup_root, target_root)
        backup = backup_root.joinpath(*relative.parts)
        backup.parent.mkdir(parents=True, exist_ok=True)
        os.replace(target, backup)
        moved += 1
        parent = target.parent
        while parent != destination:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return moved, backup_root if moved else None


def install_staged_skill(
    staging: Path,
    destination: Path,
    target_root: Path,
    managed_files: set[PurePosixPath] | None = None,
    backup_root: Path | None = None,
) -> tuple[int, Path | None]:
    if destination.exists() and not destination.is_dir():
        raise InstallError(f"技能目标不是目录: {destination}")
    _assert_safe_destination(destination, target_root)
    managed = _load_managed_files(destination, target_root) if managed_files is None else managed_files
    destination.mkdir(parents=True, exist_ok=True)
    for source in sorted(staging.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(staging)
        if _is_preserved_file(relative, destination) and (destination / relative).exists():
            _assert_safe_destination((destination / relative).parent, target_root)
            continue
        output = destination / relative
        _assert_safe_destination(output.parent, target_root)
        atomic_copy(source, output)
    backup = backup_root or target_root / ".langhuan-backups" / uuid.uuid4().hex
    return _retire_removed_files(staging, destination, target_root, managed, backup)


def install_skill(archive_path: Path, destination: Path, target_root: Path, staging: Path) -> tuple[int, Path | None]:
    extract_archive(archive_path, staging)
    return install_staged_skill(staging, destination, target_root)


def ensure_central_env(target_root: Path) -> Path:
    central = target_root / SUITE_ENV
    if central.is_symlink():
        raise InstallError(f"中央配置不得是符号链接: {central}")
    if central.exists():
        if not central.is_file():
            raise InstallError(f"中央配置不是普通文件: {central}")
        central.chmod(0o600)
        log("保留既有中央配置，不覆盖密钥")
        return central
    try:
        fd = os.open(central, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise InstallError(f"中央配置创建冲突，请检查后重试: {central}") from exc
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
        output.write(ENV_TEMPLATE)
        output.flush()
        os.fsync(output.fileno())
    log(f"已创建统一配置: {central}")
    return central


def _copy_env_fallback(central: Path, destination: Path) -> None:
    atomic_copy(central, destination, mode=0o600)


def propagate_env(target_root: Path) -> int:
    central = ensure_central_env(target_root)
    count = 0
    for member in MEMBERS:
        skill_dir = target_root / f"{SKILL_PREFIX}{member}"
        if not skill_dir.is_dir() or _is_directory_redirect(skill_dir):
            continue
        destination = skill_dir / ".env"
        temporary = skill_dir / f".env.{uuid.uuid4().hex}.tmp"
        try:
            os.link(central, temporary)
            os.replace(temporary, destination)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            _copy_env_fallback(central, destination)
        destination.chmod(0o600)
        count += 1
    log(f"已分发 {SUITE_ENV} → {count} 个技能（硬链接优先，失败自动复制）")
    return count


def reconcile_card_env(target_root: Path) -> None:
    providers = target_root / f"{SKILL_PREFIX}lit-scout-harvester" / "config" / "providers.json"
    if not providers.is_file():
        log("跳过卡片配置核对：providers.json 尚未生成")
        return
    result = subprocess_run([
        sys.executable,
        str(ROOT / "scripts" / "sync_card_env.py"),
        "--providers", str(providers),
        "--env", str(target_root / SUITE_ENV),
    ])
    if result == 0:
        log(f"卡片 ↔ {SUITE_ENV} 一致")
    else:
        log("卡片配置存在需关注项；WARN 不阻断安装")


def subprocess_run(arguments: list[str]) -> int:
    import subprocess

    return subprocess.run(arguments, cwd=ROOT, check=False).returncode


def install(args: argparse.Namespace) -> None:
    if args.build or not DIST_ROOT.is_dir():
        log("构建全部技能 zip ...")
        if subprocess_run([sys.executable, str(ROOT / "build_plugin.py"), "build"]) != 0:
            raise InstallError("构建失败")
    archives = [(member, DIST_ROOT / f"{member}-skill.zip") for member in MEMBERS]
    for member, archive in archives:
        if not archive.is_file():
            raise InstallError(f"缺少构建产物: {archive}")
        validate_archive(archive)
        log(f"归档预检通过: {member}")
    target_root = Path(args.target).expanduser().resolve()
    target_root.mkdir(parents=True, exist_ok=True)
    transaction = Path(tempfile.mkdtemp(prefix=".langhuan-install-", dir=target_root))
    try:
        for member, archive in archives:
            extract_archive(archive, transaction / member)
        managed = {
            member: _load_managed_files(target_root / f"{SKILL_PREFIX}{member}", target_root)
            for member, _archive in archives
        }
        backup_root = target_root / ".langhuan-backups" / transaction.name
        for member, _archive in archives:
            destination = target_root / f"{SKILL_PREFIX}{member}"
            retired, backup = install_staged_skill(
                transaction / member,
                destination,
                target_root,
                managed_files=managed[member],
                backup_root=backup_root / f"{SKILL_PREFIX}{member}",
            )
            _assert_single_skill_md(destination)
            log(f"已安装 {SKILL_PREFIX}{member}")
            if backup is not None:
                log(f"已备份 {retired} 个废弃包文件 → {backup}")
    finally:
        shutil.rmtree(transaction, ignore_errors=True)
    propagate_env(target_root)
    reconcile_card_env(target_root)
    log(f"完成。技能目录: {target_root}；重启宿主 Agent 后生效")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    install_parser = subparsers.add_parser("install", help="安装或升级全部技能")
    install_parser.add_argument("--target", default=str(Path.home() / ".agents" / "skills"))
    install_parser.add_argument("--build", action="store_true", help="先重新构建技能 zip")
    sync_parser = subparsers.add_parser("sync-env", help="重新分发中央凭据配置")
    sync_parser.add_argument("--target", default=str(Path.home() / ".agents" / "skills"))
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        if args.command == "install":
            install(args)
        else:
            target_root = Path(args.target).expanduser().resolve()
            propagate_env(target_root)
            reconcile_card_env(target_root)
        return 0
    except (InstallError, OSError, zipfile.BadZipFile) as exc:
        print(f"[LangHuan] 错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
