"""Execute approved update plans.

Currently only ``schema_tuning`` plans are applied automatically.
Other update types produce a patch stub and are marked ``manual_stub``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import yaml

from scripts.loop_engineering.common import move_plan, plan_dirs
from scripts.loop_engineering.issue_manager import solve_issue


ValidateFn = Callable[[Path], bool]
_PLAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_VALIDATION_OUTPUT_LIMIT = 4000


def _atomic_write_text(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        if path.exists():
            shutil.copymode(path, tmp_name)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _resolve_schema_path(value: object, executed_dir: Path) -> Path:
    allowed_root = executed_dir.parent.parent.resolve()
    try:
        candidate = Path(value or "lit_scout_harvester/schemas/sample_rst.json").resolve()
    except TypeError as exc:
        raise ValueError("schema_path 必须是路径字符串") from exc
    if not candidate.is_relative_to(allowed_root):
        raise ValueError(f"schema_path 越出计划工作根目录 {allowed_root}: {candidate}")
    return candidate


def _parse_front_matter(text: str) -> Dict[str, Any]:
    if text.strip().startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            return yaml.safe_load(parts[1]) or {}
    return {}


def _schema_tuning_execute(
    plan_path: Path,
    front: Dict[str, Any],
    executed_dir: Path,
    validate: Optional[ValidateFn] = None,
) -> bool:
    """Apply a schema_tuning plan and return success status."""
    try:
        schema_path = _resolve_schema_path(front.get("schema_path"), executed_dir)
    except ValueError as exc:
        print(str(exc))
        return False
    affected_field = front.get("affected_field") or "unknown"
    proposed_solution = _extract_proposed_solution(plan_path.read_text(encoding="utf-8"))

    if not schema_path.is_file():
        print(f"Schema not found: {schema_path}")
        return False

    try:
        with schema_path.open("r", encoding="utf-8", newline="") as source:
            original = source.read()
        schema = json.loads(original)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"Cannot read schema {schema_path}: {exc}")
        return False

    hint = f"针对字段 `{affected_field}`：{proposed_solution}"
    try:
        schema.setdefault("prompt_hints", []).append(hint)
    except (AttributeError, TypeError):
        print("Schema prompt_hints must be an array")
        return False

    # Backup original schema.
    plan_id = str(front.get("plan_id", "unknown"))
    if not _PLAN_ID_RE.fullmatch(plan_id):
        print(f"Invalid plan_id: {plan_id!r}")
        return False
    backup_dir = executed_dir / plan_id
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / "schema.json.bak"
    _atomic_write_text(backup_path, original)

    _atomic_write_text(schema_path, json.dumps(schema, ensure_ascii=False, indent=2))

    success = True
    if validate is not None:
        try:
            success = validate(schema_path)
        except Exception as exc:
            print(f"Validation raised {type(exc).__name__}; restored {schema_path}")
            success = False

    if not success:
        _atomic_write_text(schema_path, original)
        print(f"Validation failed; restored {schema_path}")
        return False

    print(f"Updated schema: {schema_path}")
    return True


def _extract_proposed_solution(plan_text: str) -> str:
    in_solution = False
    lines: List[str] = []
    for line in plan_text.splitlines():
        if line.strip().startswith("## 建议方案"):
            in_solution = True
            continue
        if in_solution:
            if line.strip().startswith("## "):
                break
            if line.strip():
                lines.append(line.strip())
    return " ".join(lines) if lines else "请根据问题描述调整 schema prompt。"


def _default_validate(schema_path: Path) -> bool:
    """Default validation: JSON parseable and pytest smoke test if available."""
    try:
        json.loads(schema_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON after update: {exc}")
        return False

    project_root = Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/unit", "-q", "--tb=short"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            print("Pytest validation failed:")
            print(result.stdout[-2000:])
            print(result.stderr[-1000:])
            return False
    except FileNotFoundError:
        # pytest not installed; accept JSON validity only.
        pass
    except subprocess.TimeoutExpired:
        print("Pytest validation timed out.")
        return False

    return True


def _split_validation_command(command: str) -> List[str]:
    parts = shlex.split(command, posix=os.name != "nt")
    if os.name == "nt":
        parts = [part[1:-1] if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'" else part for part in parts]
    if not parts:
        raise ValueError("validate-command cannot be empty")
    return parts


def _drain_output(stream, buffer: bytearray) -> None:
    with stream:
        while chunk := stream.read(4096):
            buffer.extend(chunk)
            if len(buffer) > _VALIDATION_OUTPUT_LIMIT:
                del buffer[: -_VALIDATION_OUTPUT_LIMIT]


def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        proc.kill()


def _run_validation_command(command: str, schema_path: Path, timeout: float, use_shell: bool) -> bool:
    if not 0 < timeout <= 3600:
        raise ValueError("validate-timeout must be greater than 0 and at most 3600 seconds")
    executable: str | List[str]
    if use_shell:
        executable = command
    else:
        executable = [str(schema_path) if part == "{schema}" else part for part in _split_validation_command(command)]
    env = os.environ.copy()
    env["LANGHUAN_SCHEMA_PATH"] = str(schema_path)
    try:
        proc = subprocess.Popen(
            executable,
            shell=use_shell,
            cwd=str(Path(__file__).resolve().parents[2]),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=os.name != "nt",
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
    except OSError as exc:
        print(f"Cannot start validation command: {exc}")
        return False
    stdout, stderr = bytearray(), bytearray()
    threads = [
        threading.Thread(target=_drain_output, args=(proc.stdout, stdout), daemon=True),
        threading.Thread(target=_drain_output, args=(proc.stderr, stderr), daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        returncode = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        proc.wait(timeout=10)
        returncode = None
    for thread in threads:
        thread.join(timeout=10)
    if returncode is None:
        print(f"Validation command timed out after {timeout}s; process tree terminated.")
        return False
    if returncode != 0:
        print(f"Validation command failed with exit code {returncode}.")
        if stdout:
            print("stdout tail:\n" + stdout.decode("utf-8", errors="replace"))
        if stderr:
            print("stderr tail:\n" + stderr.decode("utf-8", errors="replace"))
        return False
    return True


def execute_plans(
    update_plan_dir: Path,
    men_issues_path: Path,
    validate: Optional[ValidateFn] = None,
) -> Dict[str, List[Path]]:
    """Execute all approved plans.

    Returns a mapping of outcome ('executed'/'rejected') to plan paths.
    """
    dirs = plan_dirs(update_plan_dir)
    approved = sorted(dirs["approved"].glob("UPDATE_PLAN_*.md"))

    if validate is None:
        validate = _default_validate

    outcomes: Dict[str, List[Path]] = {"executed": [], "rejected": []}

    for plan_path in approved:
        text = plan_path.read_text(encoding="utf-8")
        front = _parse_front_matter(text)
        update_type = front.get("update_type", "unknown")
        plan_id = str(front.get("plan_id", plan_path.stem))
        if not _PLAN_ID_RE.fullmatch(plan_id):
            print(f"Invalid plan_id: {plan_id!r}; rejecting {plan_path.name}")
            move_plan(plan_path, dirs["rejected"])
            outcomes["rejected"].append(plan_path)
            continue

        if update_type == "schema_tuning":
            success = _schema_tuning_execute(plan_path, front, dirs["executed"], validate)
        else:
            print(f"Update type '{update_type}' not auto-executed; generating manual stub.")
            print(f"  Affected field: {front.get('affected_field')}")
            print(f"  Proposed solution: {_extract_proposed_solution(text)}")
            # Mark as manual stub by copying to executed dir.
            stub_dir = dirs["executed"] / plan_id
            stub_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(plan_path, stub_dir / plan_path.name)
            success = True

        if success:
            move_plan(plan_path, dirs["executed"])
            outcomes["executed"].append(plan_path)
            issue_id = front.get("issue_id")
            if issue_id:
                solve_issue(Path(men_issues_path), issue_id)
        else:
            move_plan(plan_path, dirs["rejected"])
            outcomes["rejected"].append(plan_path)

    return outcomes


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Execute approved update plans")
    parser.add_argument("--update-plan-dir", type=Path, default=Path("update_plan"))
    parser.add_argument("--men-issues", type=Path, default=Path("data/Men_issues.md"))
    parser.add_argument(
        "--validate-command",
        default=None,
        help="Trusted validation command; parsed as argv by default. Use {schema} as an exact argument placeholder",
    )
    parser.add_argument(
        "--validate-shell",
        action="store_true",
        help="Run validate-command through the platform shell (only for trusted commands needing shell syntax)",
    )
    parser.add_argument(
        "--validate-timeout",
        type=float,
        default=120.0,
        help="Validation timeout in seconds (default 120, maximum 3600)",
    )
    args = parser.parse_args(argv)

    def validate(path: Path) -> bool:
        if args.validate_command:
            return _run_validation_command(
                args.validate_command,
                path,
                timeout=args.validate_timeout,
                use_shell=args.validate_shell,
            )
        return _default_validate(path)

    outcomes = execute_plans(args.update_plan_dir, args.men_issues, validate)
    print(f"Executed: {len(outcomes['executed'])}, Rejected: {len(outcomes['rejected'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
