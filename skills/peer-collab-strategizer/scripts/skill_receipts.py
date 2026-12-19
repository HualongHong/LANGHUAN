"""PCS 运行回执登记、汇总与首页证据区块写入工具（stdlib + vendored agentkit）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path


def _bootstrap_agentkit() -> None:
    here = Path(__file__).resolve()
    for candidate in (here.parents[3] / "libs", here.parents[1]):
        if (candidate / "agentkit").is_dir() and str(candidate) not in _sys.path:
            _sys.path.insert(0, str(candidate))


_bootstrap_agentkit()
_sys.dont_write_bytecode = True

import argparse
import json
from datetime import datetime
from typing import Any, Iterable, Optional

from agentkit.receipt import read_receipt, write_json_atomic, write_receipt

from report_blocks import render_evidence_block, upsert_evidence_block

PCS_SKILL = "langhuan-peer-collab-strategizer"
LSH_SKILL = "langhuan-lit-scout-harvester"
RECEIPT_REL = f"receipts/{PCS_SKILL}.json"
LSH_RECEIPT_REL = f"receipts/{LSH_SKILL}.json"


def _rel_posix(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def record_pcs_receipt(
    workdir: Path,
    *,
    status: str = "success",
    mode: str = "orchestration",
    phase: Optional[str] = None,
    inputs: Iterable[Any] = (),
    outputs: Iterable[str] = (),
    record_count: Optional[int] = None,
    note: Optional[str] = None,
    error: Optional[str] = None,
) -> Path:
    extra = {}
    if phase:
        extra["phase"] = phase
    if note:
        extra["note"] = note
    return write_receipt(
        workdir,
        PCS_SKILL,
        status=status,
        version="0.1.0",
        mode=mode,
        inputs=list(inputs),
        outputs=list(outputs),
        record_count=record_count,
        extra=extra or None,
        error=error,
    )


def safe_load_receipt(path: Path, workdir: Path) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    try:
        return read_receipt(path, workdir=workdir), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def build_receipt_rows(workdir: Path, include_lsh: bool = True) -> list[dict[str, Any]]:
    base = Path(workdir).expanduser().resolve()
    rows: list[dict[str, Any]] = []

    pcs_path = base / RECEIPT_REL
    pcs_rec, pcs_err = safe_load_receipt(pcs_path, base) if pcs_path.is_file() else (None, "未找到回执文件")
    if pcs_rec and pcs_rec.get("status") == "success":
        rows.append({
            "skill": PCS_SKILL,
            "status": "已运行",
            "receipt": RECEIPT_REL,
            "records": pcs_rec.get("record_count") if pcs_rec.get("record_count") is not None else "-",
            "reason": "",
        })
    else:
        reason = pcs_err or f"PCS 回执状态为 {pcs_rec.get('status')}（非成功完成）"
        rows.append({"skill": PCS_SKILL, "status": "未运行", "receipt": "", "records": "-", "reason": reason})

    if include_lsh:
        lsh_path = base / LSH_RECEIPT_REL
        lsh_rec, lsh_err = safe_load_receipt(lsh_path, base) if lsh_path.is_file() else (None, "未找到 LSH 运行回执文件")
        if lsh_rec and lsh_rec.get("status") == "success":
            db = lsh_rec.get("source_db")
            rows.append({
                "skill": LSH_SKILL,
                "status": "已运行",
                "receipt": LSH_RECEIPT_REL,
                "records": lsh_rec.get("record_count") if lsh_rec.get("record_count") is not None else "-",
                "reason": f"数据源：{db}" if db else "",
            })
        else:
            detail = lsh_err or f"LSH 最近回执状态为 {lsh_rec.get('status')}，不作为已完成证据"
            rows.append({"skill": LSH_SKILL, "status": "未运行", "receipt": "", "records": "-", "reason": detail})
    return rows


def verify_workdir_receipts(workdir: Path, require_skills: Iterable[str] = ()) -> dict[str, Any]:
    base = Path(workdir).expanduser().resolve()
    present: list[str] = []
    problems: list[str] = []
    for skill in require_skills:
        if not skill or not str(skill).strip():
            problems.append("空的 require-skill 名称")
            continue
        p = base / "receipts" / f"{skill.strip()}.json"
        if not p.is_file():
            problems.append(f"{skill}: 回执不存在（{p.relative_to(base).as_posix()}）")
            continue
        rec, err = safe_load_receipt(p, base)
        if rec is None:
            problems.append(f"{skill}: {err}")
        elif rec.get("skill") != skill.strip():
            problems.append(f"{skill}: 回执内 skill 字段不符（{rec.get('skill')}）")
        elif rec.get("status") != "success":
            problems.append(f"{skill}: 回执状态为 {rec.get('status')}，非 success")
        else:
            present.append(skill.strip())
    return {
        "ok": not problems,
        "workdir": str(base),
        "required": list(require_skills),
        "verified": present,
        "problems": problems,
        "exit_code": 0 if not problems else 1,
    }


def update_report_evidence_block(
    report: Path,
    workdir: Path,
    coverage: dict[str, Any],
    *,
    receipt_rows: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    base = Path(workdir).expanduser().resolve()
    target = Path(report).expanduser().resolve()
    if not target.is_file():
        raise FileNotFoundError(f"报告不存在: {report}")
    raw = target.read_bytes()
    text = raw.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    normalized = text.replace("\r\n", "\n")
    rows = receipt_rows if receipt_rows is not None else build_receipt_rows(base)
    block = render_evidence_block(rows, coverage)
    updated_norm = upsert_evidence_block(normalized, block)
    backup_rel = ""
    written = updated_norm != normalized
    if written:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = base / "backups" / stamp / target.name
        write_json_atomic(base / "backups" / stamp / f"{target.name}.receipt-rows.json", rows)
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(raw)
        backup_rel = _rel_posix(backup, base)
        out_bytes = updated_norm.replace("\n", newline).encode("utf-8")
        tmp = target.with_name(f".{target.name}.{stamp}.tmp")
        tmp.write_bytes(out_bytes)
        tmp.replace(target)
    return {
        "report": str(target),
        "updated": written,
        "block": block,
        "backup": backup_rel,
        "receipt_rows": rows,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PCS 运行回执登记与强制校验")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="记录 PCS 阶段/工具运行回执")
    p_rec.add_argument("--workdir", type=Path, default=Path("."))
    p_rec.add_argument("--status", default="success", choices=("success", "partial", "failed"))
    p_rec.add_argument("--mode", default="orchestration")
    p_rec.add_argument("--phase", default=None)
    p_rec.add_argument("--input", action="append", default=[])
    p_rec.add_argument("--output", action="append", default=[])
    p_rec.add_argument("--record-count", type=int, default=None)
    p_rec.add_argument("--note", default=None)

    p_ver = sub.add_parser("verify", help="校验指定技能在工作目录内具有 success 回执")
    p_ver.add_argument("--workdir", type=Path, default=Path("."))
    p_ver.add_argument("--require-skill", action="append", required=True)

    args = parser.parse_args(argv)
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if args.cmd == "record":
        path = record_pcs_receipt(
            args.workdir,
            status=args.status,
            mode=args.mode,
            phase=args.phase,
            inputs=args.input,
            outputs=args.output,
            record_count=args.record_count,
            note=args.note,
        )
        print(json.dumps({"ok": True, "receipt": str(path)}, ensure_ascii=False))
        return 0

    result = verify_workdir_receipts(args.workdir, args.require_skill)
    print(json.dumps(result, ensure_ascii=False))
    return int(result["exit_code"])


if __name__ == "__main__":
    _sys.exit(main())
