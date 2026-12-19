"""Shared run-receipt writer/reader for LangHuan skills (pure stdlib).

Receipts live at ``<workdir>/receipts/<skill-name>.json`` and record what a
skill run actually did so downstream reports (e.g. PCS) can prove dual-skill
execution instead of silently skipping a partner skill.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "RECEIPT_VERSION",
    "utc_now_iso",
    "sha256_file",
    "safe_name_part",
    "receipt_path",
    "write_json_atomic",
    "write_receipt",
    "read_receipt",
]

RECEIPT_VERSION = 1


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_name_part(value: str, fallback: str = "run") -> str:
    text = re.sub(r"[^\w.-]+", "-", str(value or "").strip(), flags=re.UNICODE).strip(".-")
    if text in ("", ".", ".."):
        text = fallback
    return text[:80]


def receipt_path(workdir: Path, skill_name: str) -> Path:
    return Path(workdir).expanduser().resolve() / "receipts" / f"{safe_name_part(skill_name)}.json"


def write_json_atomic(path: Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _input_entries(inputs: Optional[Iterable[Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in inputs or []:
        if isinstance(item, dict):
            result.append(item)
            continue
        p = Path(str(item)).expanduser()
        entry: dict[str, Any] = {"name": p.name}
        try:
            if p.is_file():
                entry["size_bytes"] = p.stat().st_size
                entry["sha256"] = sha256_file(p)
            else:
                entry["exists"] = False
        except OSError as exc:
            entry["error"] = str(exc)
        result.append(entry)
    return result


def write_receipt(
    workdir: Path,
    skill_name: str,
    *,
    status: str,
    version: str = "",
    mode: str = "pipeline",
    started_at: Optional[str] = None,
    inputs: Optional[Iterable[Any]] = None,
    outputs: Optional[Iterable[str]] = None,
    record_count: Optional[int] = None,
    source_db: Optional[str] = None,
    extra: Optional[dict[str, Any]] = None,
    error: Optional[str] = None,
    dest: Optional[Path] = None,
) -> Path:
    base = Path(workdir).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "receipt_version": RECEIPT_VERSION,
        "skill": str(skill_name),
        "version": version,
        "mode": mode,
        "status": status,
        "started_at": started_at or utc_now_iso(),
        "finished_at": utc_now_iso(),
        "workdir": str(base),
        "inputs": _input_entries(inputs),
        "outputs": [str(o) for o in (outputs or [])],
        "record_count": record_count,
    }
    if source_db:
        payload["source_db"] = str(source_db)
    if error:
        payload["error"] = str(error)[:2000]
    if extra:
        safe_extra = {k: v for k, v in extra.items() if "key" not in k.lower() or k in ("api_key_env",)}
        payload["extra"] = safe_extra
    target = Path(dest).expanduser().resolve() if dest is not None else receipt_path(base, skill_name)
    if not target.is_relative_to(base):
        raise ValueError(f"回执目标路径越出 workdir: {target}")
    write_json_atomic(target, payload)
    return target


def read_receipt(path: Path, workdir: Optional[Path] = None) -> dict[str, Any]:
    p = Path(path).expanduser().resolve()
    if workdir is not None:
        base = Path(workdir).expanduser().resolve()
        if not p.is_relative_to(base):
            raise ValueError(f"回执路径越出 workdir: {path}")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("skill"), str) or not isinstance(data.get("status"), str):
        raise ValueError(f"回执 JSON 结构不合法（缺 skill/status）: {path}")
    return data
