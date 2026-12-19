"""来源覆盖矩阵生成器：汇总 LSH 运行回执与各采集源 JSON，输出覆盖结论、首页区块与中文代检 SD 草稿。

诚实性规则：
- 只有真实存在的 LSH `success`/`partial` 回执才能生成 CNKI/万方/维普等 LSH 来源的「已运行成功/部分成功」行；
  干跑（dry-run）回执一律归为「未运行」并说明原因。
- 外部采集 JSON 通过 `source_reports`（或 `--extra-source-json`）提供各自状态；失败项不会被丢弃，
  合并同名来源时保留既往失败原因说明。
- 中文源成功覆盖数 < `--min-zh`（默认 2）或英文源 < `--min-en`（默认 1）时：`meets_target=False`，
  首页结论明确写出缺口，并自动生成不与现有编号冲突的 SD-XX 代检草稿。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path

_sys.dont_write_bytecode = True

import argparse
import json
import re
from typing import Any, Iterable, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
_here = Path(__file__).resolve()
for _cand in (_here.parents[3] / "libs", _here.parents[1]):
    if (_cand / "agentkit").is_dir() and str(_cand) not in _sys.path:
        _sys.path.insert(0, str(_cand))
if str(SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(SCRIPTS_DIR))

from agentkit.receipt import write_json_atomic  # noqa: E402

from report_blocks import render_evidence_block  # noqa: E402
from skill_receipts import build_receipt_rows, record_pcs_receipt, update_report_evidence_block  # noqa: E402

CHINESE_DBS = {
    "cnki": "CNKI",
    "中国知网": "CNKI",
    "知网": "CNKI",
    "万方": "万方",
    "万方数据": "万方",
    "wanfang": "万方",
    "维普": "维普",
    "维普资讯": "维普",
    "vip": "维普",
}
ENGLISH_DBS = {
    "openalex": "OpenAlex",
    "wos": "Web of Science",
    "web of science": "Web of Science",
    "pubmed": "PubMed",
    "crossref": "Crossref",
    "semantic scholar": "Semantic Scholar",
    "semanticscholar": "Semantic Scholar",
    "s2": "Semantic Scholar",
}
CANONICAL_STATUSES = ("已运行成功", "部分成功", "失败", "未运行", "无权限", "仅人工核验")


def normalize_source_name(name: str) -> str:
    text = str(name or "").strip()
    key = text.casefold()
    return CHINESE_DBS.get(key, ENGLISH_DBS.get(key, text))


def canonical_category_label(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    s = str(text).strip()
    if s.startswith("中文"):
        return "中文源"
    if s.startswith("英文"):
        return "英文源"
    return "其他"


def normalize_category(source: str, category: Optional[str] = None) -> str:
    if category in ("中文源", "英文源", "其他"):
        return category
    labeled = canonical_category_label(category) if category else None
    if labeled:
        return labeled
    canon = normalize_source_name(source)
    if canon in ("CNKI", "万方", "维普"):
        return "中文源"
    if canon in ("OpenAlex", "Web of Science", "PubMed", "Crossref", "Semantic Scholar"):
        return "英文源"
    return "其他"


def normalize_status(status: str) -> str:
    s = str(status or "").strip()
    if s in CANONICAL_STATUSES:
        return s
    if "无权限" in s:
        return "无权限"
    if "仅人工" in s or s == "manual_only":
        return "仅人工核验"
    if "失败" in s or s.lower() == "failed":
        return "失败"
    if "未运行" in s or "未使用" in s or s.lower() == "not_run":
        return "未运行"
    if "部分" in s or s.lower() == "partial":
        return "部分成功"
    if "成功" in s or s.lower() == "success":
        return "已运行成功"
    return s or "未运行"


def _int_count(value: Any, context: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{context}: 记录数不能是布尔值")
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{context}: 有效记录数须为整数，实际 {value!r}") from exc
    if n < 0:
        raise ValueError(f"{context}: 有效记录数不能为负数: {n}")
    return n


def _rel_posix(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def _lsh_receipt_to_row(rec: dict[str, Any], path: Path, base: Path, canonical_source: str) -> dict[str, Any]:
    status_raw = str(rec.get("status") or "")
    rec_count = rec.get("record_count")
    n = int(rec_count) if isinstance(rec_count, int) and rec_count >= 0 else 0
    extra = rec.get("extra") if isinstance(rec.get("extra"), dict) else {}
    zh_records = extra.get("chinese_records")
    note_bits = []
    if isinstance(zh_records, int):
        note_bits.append(f"中文题录 {zh_records} 条")
    if rec.get("error"):
        note_bits.append(str(rec["error"])[:200])
    if status_raw == "success":
        status = "已运行成功"
    elif status_raw == "partial":
        status = "部分成功"
    elif status_raw == "failed":
        status = "失败"
    else:
        status = "未运行"
        note_bits.insert(0, "仅 dry-run 干跑或未完成正式解析，不计为已覆盖")
    return {
        "source": canonical_source,
        "category": normalize_category(canonical_source),
        "status": status,
        "record_count": n if status != "未运行" else 0,
        "evidence": _rel_posix(path, base) if status in ("已运行成功", "部分成功", "失败") else "",
        "note": "；".join(note_bits) or f"LSH 运行回执状态 {status_raw}",
        "sd_id": str(extra.get("sd_id") or ""),
    }


def collect_lsh_rows(workdir: Path) -> list[dict[str, Any]]:
    base = Path(workdir).expanduser().resolve()
    rdir = base / "receipts"
    grouped: dict[str, tuple[int, str, dict[str, Any]]] = {}
    for p in (sorted(rdir.glob("langhuan-lit-scout-harvester*.json")) if rdir.is_dir() else []):
        if not p.is_file():
            continue
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(rec, dict) or rec.get("skill") != "langhuan-lit-scout-harvester":
            continue
        db = str(rec.get("source_db") or "未标注来源导出库")
        key = normalize_source_name(db)
        status_raw = str(rec.get("status") or "")
        rank = {"success": 4, "partial": 3, "failed": 2, "dry-run": 1}.get(status_raw, 0)
        finished = str(rec.get("finished_at") or "")
        existing = grouped.get(key)
        if existing is None or (rank, finished) > (existing[0], existing[1]):
            grouped[key] = (rank, finished, _lsh_receipt_to_row(rec, p, base, key))
    rows = [item[2] for _, item in sorted(grouped.items())]
    present_zh = {r["source"] for r in rows if r["category"] == "中文源"}
    for db_name in ("CNKI", "万方", "维普"):
        if db_name not in present_zh:
            rows.append({
                "source": db_name,
                "category": "中文源",
                "status": "未运行",
                "record_count": 0,
                "evidence": "",
                "note": "本次未提供该库官方导出文件或未运行 LSH 导入（不计入已覆盖中文源）",
                "sd_id": "",
            })
    return rows


def _evidence_rel_in_workdir(p: Path, base: Path) -> str:
    """Return workdir-relative evidence path; copy external input JSON into <workdir>/evidence/ idempotently."""
    import hashlib

    resolved = p.expanduser().resolve()
    if resolved.is_relative_to(base):
        return resolved.relative_to(base).as_posix()
    data = resolved.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:10]
    dest = base / "evidence" / f"{resolved.stem}-{digest}{resolved.suffix or '.json'}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file() or dest.read_bytes() != data:
        dest.write_bytes(data)
    return dest.relative_to(base).as_posix()


def normalize_row(raw: dict[str, Any], context: str = "source row") -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{context}: 来源条目必须是对象")
    source = normalize_source_name(str(raw.get("source") or "").strip())
    if not source:
        raise ValueError(f"{context}: 缺 source 名称")
    status = normalize_status(str(raw.get("status") or ""))
    if status not in CANONICAL_STATUSES:
        raise ValueError(f"{context}: 非法状态 {status!r}")
    count = _int_count(raw.get("record_count", 0), context)
    return {
        "source": source,
        "category": normalize_category(source, raw.get("category")),
        "status": status,
        "record_count": count,
        "evidence": str(raw.get("evidence") or "").strip(),
        "note": str(raw.get("note") or raw.get("reason") or "").strip(),
        "sd_id": str(raw.get("sd_id") or "").strip(),
    }


_STATUS_RANK = {"已运行成功": 6, "部分成功": 5, "仅人工核验": 3, "无权限": 2, "未运行": 1, "失败": 0}


def merge_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for row in rows:
        src = row["source"]
        if src not in merged:
            merged[src] = dict(row)
            order.append(src)
            continue
        prev = merged[src]
        notes = [n for n in (prev.get("note", ""), row.get("note", "")) if n]
        seen_n: list[str] = []
        for n in notes:
            if n not in seen_n:
                seen_n.append(n)
        chosen = dict(row) if _STATUS_RANK.get(row["status"], 0) >= _STATUS_RANK.get(prev["status"], 0) else dict(prev)
        chosen["note"] = "；".join(seen_n)[:600]
        if not chosen.get("sd_id"):
            chosen["sd_id"] = row.get("sd_id") or prev.get("sd_id") or ""
        merged[src] = chosen
    return [merged[k] for k in order]


def build_sd_draft(
    start_num: int,
    missing_count: int,
    *,
    author: str,
    affiliations: list[str],
    topics: list[str],
    workdir: Path,
) -> str:
    sd_ids = [f"SD-{start_num + i:02d}" for i in range(max(0, missing_count))]
    aff_text = " / ".join(a for a in affiliations if a) or "<填：目标机构官方全称（含曾用名）>"
    topic_text = " + ".join(t for t in topics if t) or "<填：核心主题词>"
    lines = [
        "# 中文文献覆盖缺口 · SD 代检委托草稿",
        "",
        f"- 目标 PI：{author or '<填：PI 姓名>'}（同名消歧须核对机构与研究方向）",
        "- 生成原因：当前已确认中文源覆盖不足目标数量，需人工通过有权限的中文数据库代检并导出官方题录文件回导 LSH。",
        "- 合规说明：仅使用机构图书馆已授权账号人工检索并导出官方格式（CNKI Refworks/自定义、万方/维普 Refworks/RIS/自定义），禁止爬取网页或绕过登录限制。",
        "",
    ]
    for sid in sd_ids:
        lines += [
            f"## {sid}：中文题录补采委托",
            "",
            f"- 建议数据库：CNKI / 万方 / 维普 中尚未成功覆盖的库",
            f"- CNKI 高级检索式：AU = '{author or '<填姓名>'}' * AF = '({aff_text})' * SU = '({topic_text})'（可按字段代码调整）",
            f"- 万方/维普检索式：作者=({author or '<填姓名>'}) 并且 作者单位=({aff_text}) 并且 主题=({topic_text})",
            "- 建议导出字段：题名、全部作者、作者单位、来源期刊、发表年、摘要、关键词、基金、DOI",
            "- 建议导出格式：Refworks（CNKI）或 RIS（万方/维普/NoteExpress），UTF-8 或 GBK 文本",
            f"- 回导方式：运行 LSH `agent_run.py --input <导出文件> --source-db <CNKI/万方/维普> --parse-only --workdir {workdir}` 生成 LSH 回执后重跑本覆盖矩阵",
            "",
        ]
    return "\n".join(lines)


def build_coverage(
    workdir: Path,
    *,
    source_json_files: Iterable[Path] = (),
    extra_json_files: Iterable[Path] = (),
    manual_specs: Iterable[str] = (),
    min_zh: int = 2,
    min_en: int = 1,
    sd_author: str = "",
    sd_affiliations: Optional[list[str]] = None,
    sd_topics: Optional[list[str]] = None,
    existing_sd_max: int = 0,
) -> tuple[dict[str, Any], str, str]:
    base = Path(workdir).expanduser().resolve()
    rows: list[dict[str, Any]] = collect_lsh_rows(base)

    for jf in source_json_files:
        p = Path(jf)
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("source_reports"), list):
            raise ValueError(f"--source-json 文件缺少 source_reports 数组: {p}")
        evidence_rel = _evidence_rel_in_workdir(p, base)
        for item in data["source_reports"]:
            norm = normalize_row(item, context=p.name)
            if norm["status"] in ("已运行成功", "部分成功", "失败"):
                if not norm["evidence"]:
                    norm["evidence"] = evidence_rel
                else:
                    cand = Path(norm["evidence"])
                    resolved_ev = (cand if cand.is_absolute() else (p.parent / cand)).resolve()
                    if resolved_ev.is_file():
                        norm["evidence"] = _evidence_rel_in_workdir(resolved_ev, base)
            rows.append(norm)

    for jf in extra_json_files:
        p = Path(jf)
        data = json.loads(p.read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else (data.get("sources") if isinstance(data, dict) else None)
        if not isinstance(items, list):
            raise ValueError(f"--extra-source-json 须为数组或含 sources 数组的对象: {p}")
        for item in items:
            norm = normalize_row(item, context=p.name)
            if norm["evidence"]:
                cand = Path(norm["evidence"])
                resolved_ev = (cand if cand.is_absolute() else (p.parent / cand)).resolve()
                if resolved_ev.is_file() and not resolved_ev.is_relative_to(base):
                    norm["evidence"] = _evidence_rel_in_workdir(resolved_ev, base)
            elif norm["status"] in ("已运行成功", "部分成功"):
                norm["evidence"] = _evidence_rel_in_workdir(p, base)
            rows.append(norm)

    for spec in manual_specs:
        parts = [p.strip() for p in str(spec).split("|")]
        if len(parts) not in (5, 6):
            raise ValueError(f"--manual-source 需为 '源名|类别|状态|记录数|说明[|SD编号]'，实际 {spec!r}")
        sd = parts[5] if len(parts) == 6 else ""
        rows.append(normalize_row({
            "source": parts[0], "category": parts[1], "status": parts[2],
            "record_count": int(parts[3]), "note": parts[4], "sd_id": sd,
        }, context="--manual-source"))

    merged = merge_rows(rows)
    if not any(r["source"] == "ResearchGate" for r in merged):
        merged.append({
            "source": "ResearchGate",
            "category": "其他",
            "status": "仅人工核验",
            "record_count": 0,
            "evidence": "",
            "note": "ResearchGate 无官方公开 API、自动抓取违反 ToS（自动化来源中不可用）；仅作人工核验渠道",
            "sd_id": "",
        })
    zh_ok = sorted(r["source"] for r in merged if r["category"] == "中文源" and r["status"] in ("已运行成功", "部分成功"))
    en_ok = sorted(r["source"] for r in merged if r["category"] == "英文源" and r["status"] in ("已运行成功", "部分成功"))
    meets = len(zh_ok) >= min_zh and len(en_ok) >= min_en

    sd_md = ""
    sd_ids: list[str] = []
    if len(zh_ok) < min_zh:
        needed = min_zh - len(zh_ok)
        sd_ids = [f"SD-{existing_sd_max + 1 + i:02d}" for i in range(needed)]
        sd_md = build_sd_draft(
            existing_sd_max + 1,
            needed,
            author=sd_author,
            affiliations=sd_affiliations or [],
            topics=sd_topics or [],
            workdir=base,
        )
        unmet_zh = [r for r in merged if r["category"] == "中文源" and r["status"] not in ("已运行成功", "部分成功")]
        for idx, r in enumerate(unmet_zh):
            sid = sd_ids[idx % len(sd_ids)]
            if not r["sd_id"]:
                r["sd_id"] = sid
            elif sid not in r["sd_id"]:
                r["sd_id"] = f"{r['sd_id']}、{sid}"

    bad_or_missing = [
        f"{r['source']}（{r['status']}{'：' + r['note'] if r['note'] else ''}）"
        for r in merged if r["status"] not in ("已运行成功", "部分成功")
    ]
    gap_bits = []
    if len(zh_ok) < min_zh:
        gap_bits.append(f"中文源已覆盖 {len(zh_ok)}/{min_zh} 个，未达标")
    if len(en_ok) < min_en:
        gap_bits.append(f"英文源已覆盖 {len(en_ok)}/{min_en} 个，未达标")
    if bad_or_missing:
        gap_bits.append("未成功/未用源：" + "；".join(bad_or_missing[:8]))
    gap_text = "；".join(gap_bits)
    summary_text = (
        f"已覆盖中文源 {len(zh_ok)} 个（{'、'.join(zh_ok) or '无'}）、英文源 {len(en_ok)} 个"
        f"（{'、'.join(en_ok) or '无'}）；"
        + ("中文文献覆盖缺口：无明显数量缺口。" if meets else f"中文文献覆盖缺口与源缺口：{gap_text or '源数量未达标'}")
        + (f"；已生成代检委托 {'、'.join(sd_ids)}" if sd_ids else "")
    )

    coverage = {
        "schema_version": 1,
        "workdir": str(base),
        "min_zh": min_zh,
        "min_en": min_en,
        "zh_ok_sources": zh_ok,
        "en_ok_sources": en_ok,
        "zh_ok_count": len(zh_ok),
        "en_ok_count": len(en_ok),
        "meets_target": meets,
        "sources": merged,
        "sd_ids": sd_ids,
        "summary_text": summary_text,
        "gap_text": gap_text,
    }
    block_md = render_evidence_block(build_receipt_rows(base), coverage)
    return coverage, block_md, sd_md


def _max_existing_sd(text: str) -> int:
    return max((int(n) for n in re.findall(r"\bSD-(\d+)\b", text)), default=0)


def run(args: argparse.Namespace) -> dict[str, Any]:
    base = Path(args.workdir).expanduser().resolve()
    report_path = getattr(args, "report", None)
    report_text = ""
    if report_path and Path(report_path).is_file():
        report_text = Path(report_path).read_text(encoding="utf-8")

    coverage, _, sd_md = build_coverage(
        base,
        source_json_files=getattr(args, "source_json", []) or [],
        extra_json_files=getattr(args, "extra_source_json", []) or [],
        manual_specs=getattr(args, "manual_source", []) or [],
        min_zh=int(getattr(args, "min_zh", 2)),
        min_en=int(getattr(args, "min_en", 1)),
        sd_author=getattr(args, "sd_author", "") or "",
        sd_affiliations=getattr(args, "sd_affiliation", None) or [],
        sd_topics=getattr(args, "sd_topic", None) or [],
        existing_sd_max=_max_existing_sd(report_text),
    )

    raw_out = args.out if getattr(args, "out", None) else Path("output/coverage.json")
    out = Path(raw_out).expanduser()
    if not out.is_absolute():
        out = base / out
    out = out.resolve()
    write_json_atomic(out, coverage)

    sd_file = ""
    if sd_md:
        sd_path = out.parent / "chinese-coverage-sd.md"
        sd_path.parent.mkdir(parents=True, exist_ok=True)
        sd_path.write_text(sd_md, encoding="utf-8")
        sd_file = _rel_posix(sd_path, base)

    record_pcs_receipt(
        base,
        status="success",
        mode="coverage",
        phase="来源覆盖与技能回执汇总",
        inputs=[str(p) for p in (getattr(args, "source_json", []) or []) + (getattr(args, "extra_source_json", []) or [])],
        outputs=[str(out)] + ([sd_file] if sd_file else []),
        record_count=len(coverage["sources"]),
        note=coverage["summary_text"],
    )
    block_md = render_evidence_block(build_receipt_rows(base), coverage)

    md_file = ""
    if getattr(args, "markdown_out", None):
        mp = Path(args.markdown_out).expanduser()
        if not mp.is_absolute():
            mp = base / mp
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(block_md + "\n", encoding="utf-8")
        md_file = str(mp.resolve())

    report_updated = False
    backup_rel = ""
    if report_path:
        report_info = update_report_evidence_block(report_path, base, coverage)
        report_updated = bool(report_info["updated"])
        backup_rel = str(report_info.get("backup") or "")

    strict = bool(getattr(args, "strict", False))
    exit_code = 1 if (strict and not coverage["meets_target"]) else 0
    return {
        "ok": exit_code == 0,
        "meets_target": coverage["meets_target"],
        "zh_ok_count": coverage["zh_ok_count"],
        "en_ok_count": coverage["en_ok_count"],
        "sources_total": len(coverage["sources"]),
        "out": str(out),
        "markdown_out": md_file,
        "sd_file": sd_file,
        "sd_ids": coverage["sd_ids"],
        "report": str(Path(report_path).expanduser().resolve()) if report_path else "",
        "report_updated": report_updated,
        "backup": backup_rel,
        "summary": coverage["summary_text"],
        "exit_code": exit_code,
    }


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = build_arg_parser().parse_args(argv)
    summary = run(args)
    print(json.dumps(summary, ensure_ascii=False))
    return int(summary["exit_code"])


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="生成来源覆盖矩阵、首页证据区块与中文代检 SD 草稿")
    parser.add_argument("--workdir", type=Path, default=Path("."))
    parser.add_argument("--source-json", type=Path, action="append", default=[], help="含 source_reports 的采集结果 JSON（可多次）")
    parser.add_argument("--extra-source-json", type=Path, action="append", default=[], help="覆盖行数组 JSON（可多次）")
    parser.add_argument("--manual-source", action="append", default=[], help="源名|类别|状态|记录数|说明[|SD编号]")
    parser.add_argument("--min-zh", type=int, default=2)
    parser.add_argument("--min-en", type=int, default=1)
    parser.add_argument("--sd-author", default="")
    parser.add_argument("--sd-affiliation", action="append", default=[])
    parser.add_argument("--sd-topic", action="append", default=[])
    parser.add_argument("--out", type=Path, default=None, help="coverage.json 输出路径（默认 <workdir>/output/coverage.json）")
    parser.add_argument("--markdown-out", type=Path, default=None, help="单独写出首页区块 Markdown 路径")
    parser.add_argument("--report", type=Path, default=None, help="可选：将首页证据区块幂等写入该报告（自动备份）")
    parser.add_argument("--strict", action="store_true", help="未达到 --min-zh/--min-en 目标时退出码为 1（默认 0 仅出矩阵）")
    return parser


if __name__ == "__main__":
    _sys.exit(main())
