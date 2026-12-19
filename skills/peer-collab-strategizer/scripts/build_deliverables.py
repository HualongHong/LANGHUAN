"""三件套交付构建器：1 页摘要（抽取式草稿）+ 完整报告副本 + JSON 证据包（附固定种子抽检底表）。

诚实性约束：
- 摘要完全从报告已有锚点标题/字段做**抽取式截短**生成并标注「草稿 · 待人工确认」，不生成新事实或新结论；
- `evidence.json` 保留八字段原值、URL/DOI、页码（若条目文本含页码提示）与行号；
- `with_url_ratio` 等指标是**可追溯标注完整度**，明确声明不等于事实准确率；另附固定种子随机抽样清单
  `audit_sample.json` 供人工/交叉核验后回填准确率（支撑反馈 §7.7 的可审计验收）；
- 所有输出写入 `--workdir` 内（默认 `<workdir>/output/bundle`），文件原子写入并记录 sha256 清单。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path

_sys.dont_write_bytecode = True

SCRIPTS_DIR = Path(__file__).resolve().parent
_HERE = Path(__file__).resolve()
for _cand in (_HERE.parents[3] / "libs", _HERE.parents[1]):
    if (_cand / "agentkit").is_dir() and str(_cand) not in _sys.path:
        _sys.path.insert(0, str(_cand))
if str(SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(SCRIPTS_DIR))

import argparse
import hashlib
import json
import random
import re
import tempfile
import os
from datetime import datetime, timezone
from typing import Any, Optional

from agentkit.receipt import write_json_atomic

import lint_report

_URL_RE = re.compile(r"https?://[^\s\)\]\}>）]+")
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s<>\"'）)\]】，。；、]+")
_PAGE_RE = re.compile(r"(?:第\s*(\d+)\s*页|Page\s+(\d+)\b|p\.\s*(\d+)\b)", re.I)
_GRADE_RE = re.compile(r"\b([ABCD])\b")


def _clean_trailing(text: str) -> str:
    return text.rstrip("，。；、,.;:）)】]\"'")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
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


def _atomic_write_text(path: Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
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


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _first_title_line(entry: lint_report.Entry) -> str:
    first = entry.lines[0].strip() if entry.lines else entry.entry_id
    parts = re.split(r"[:：]", first, maxsplit=1)
    return parts[1].strip() if len(parts) == 2 else first


def _extract_confidence(fields: dict[str, str]) -> int:
    m = re.search(r"(\d{1,3})", fields.get("置信度", ""))
    return int(m.group(1)) if m else 0


def build_evidence(report_path: Path) -> dict[str, Any]:
    raw = report_path.read_bytes()
    text = raw.decode("utf-8")
    lines = text.splitlines()
    entries = lint_report.parse_entries(lines)

    items: list[dict[str, Any]] = []
    grade_dist = {"A": 0, "B": 0, "C": 0, "D": 0, "未标注": 0}
    with_url = 0
    with_doi = 0
    manual_needed = 0

    for entry in entries:
        fields = entry.fields()
        body_text = entry.text
        urls = []
        for u in _URL_RE.findall(body_text):
            u_clean = _clean_trailing(u)
            if u_clean not in urls:
                urls.append(u_clean)
        dois = []
        for d in _DOI_RE.findall(body_text):
            d_clean = _clean_trailing(d).lower()
            if d_clean not in dois:
                dois.append(d_clean)
        page_m = _PAGE_RE.search(body_text)
        page_num = next((int(g) for g in page_m.groups() if g), None) if page_m else None
        grade_raw = fields.get("信源等级", "")
        gm = _GRADE_RE.search(grade_raw) or re.search(r"([ABCD])", grade_raw)
        grade_letter = gm.group(1) if gm else "未标注"
        grade_dist[grade_letter] = grade_dist.get(grade_letter, 0) + 1
        if urls:
            with_url += 1
        if dois:
            with_doi += 1
        needs_manual = fields.get("需人工验证", "").strip().startswith("是")
        if needs_manual:
            manual_needed += 1

        items.append({
            "entry_id": entry.entry_id,
            "line": entry.start_line,
            "title": _first_title_line(entry),
            "confirmed_section": bool(getattr(entry, "confirmed", False)),
            "fields": fields,
            "grade_letter": grade_letter,
            "confidence_pct": _extract_confidence(fields),
            "urls": urls,
            "dois": dois,
            "page": page_num,
            "needs_manual_verify": needs_manual,
            "verification_path": fields.get("验证路径", ""),
            "independence_clause": fields.get("独立性保障条款", ""),
        })

    total = len(items)
    metrics = {
        "anchor_total": total,
        "with_url_count": with_url,
        "with_url_ratio": round(with_url / total, 4) if total else 0.0,
        "with_doi_count": with_doi,
        "grade_distribution": grade_dist,
        "needs_manual_verify_count": manual_needed,
        "metrics_note": "with_url_ratio 等为可追溯标注完整度指标，不等于事实准确率；事实准确率须用 audit_sample.json 经人工/交叉核验回填后计算。",
    }
    return {
        "schema_version": 1,
        "source_report": report_path.name,
        "source_report_sha256": _sha256_bytes(raw),
        "metrics": metrics,
        "entries": items,
    }


def _score_entry(item: dict[str, Any]) -> float:
    grade_w = {"A": 30.0, "B": 20.0, "C": 8.0, "D": 0.0}.get(item.get("grade_letter", "未标注"), 5.0)
    return grade_w + min(100, item.get("confidence_pct") or 0) * 0.5 + (12.0 if item["urls"] else 0.0) - (10.0 if item["needs_manual_verify"] else 0.0)


def _extract_coverage_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip().startswith(">") and "来源覆盖" in line and "结论" in line:
            return line.strip().lstrip(">").strip()
    return "（未检测到首页覆盖结论行；请先运行 agent_run.py coverage 生成首页来源覆盖矩阵。）"


def _extract_open_ids(text: str) -> list[str]:
    ids = sorted(set(re.findall(r"\b(?:GAP|SD)-\d+\b", text)))
    return ids[:8]


def render_summary(
    report_name: str,
    evidence: dict[str, Any],
    report_text: str,
    *,
    top_k: int = 3,
    max_summary_chars: int = 1800,
) -> str:
    items = evidence["entries"]
    s_pool = [it for it in items if it["entry_id"].startswith("SWOT-S-")] or [it for it in items if it["entry_id"].startswith("S-")]
    if not s_pool:
        s_pool = [it for it in items if not it["entry_id"].startswith(("SWOT-T", "T-", "SWOT-W", "W-"))] or items
    risk_pool = [it for it in items if it["entry_id"].startswith(("SWOT-T-", "SWOT-W-", "T-", "W-"))] or items

    all_strengths = sorted(s_pool, key=_score_entry, reverse=True)
    all_risks = sorted(risk_pool, key=_score_entry, reverse=True)
    manual_items = [it for it in items if it["needs_manual_verify"]]
    coverage_line = _extract_coverage_line(report_text)
    open_ids = _extract_open_ids(report_text)

    combos = [
        (max(1, top_k), 110),
        (max(1, top_k), 80),
        (max(1, top_k - 1), 65),
        (min(2, max(1, top_k)), 45),
        (1, 40),
        (1, 24),
    ]
    last_strengths: list[dict[str, Any]] = all_strengths[:1]
    last_risks: list[dict[str, Any]] = all_risks[:1]
    for n_items, snippet_len in combos:
        strengths = all_strengths[:n_items]
        risks = all_risks[:n_items]
        last_strengths = strengths or all_strengths[:1]
        last_risks = risks or all_risks[:1]
        lines = [
            "# 合作评估一页摘要（抽取式草稿 · 待人工确认）",
            "",
            f"> 来源文件：`{report_name}`。本摘要仅从原报告锚点抽取精炼，未新增事实；最终结论以人工核验后的完整报告为准。",
            "",
            "## 来源覆盖与技能运行",
            "",
            coverage_line[: max(40, snippet_len * 2)],
            "",
            "## 最强合作点",
            "",
        ]
        for it in strengths:
            src = it["urls"][0] if it["urls"] else (f"DOI:{it['dois'][0]}" if it["dois"] else "见正文锚点")
            lines.append(f"- **{it['entry_id']}**（信源 {it['grade_letter']}，置信度 {it['confidence_pct']}%）：{it['title'][:snippet_len]}（{src}）")
        if not strengths:
            lines.append("- 原报告未解析到可用锚点条目，请补充八字段锚点后重新生成。")
        lines += ["", "## 最大风险", ""]
        for it in risks:
            clause = f"｜独立性影响 {it['fields'].get('独立性影响评估', '见正文')}"
            lines.append(f"- **{it['entry_id']}**（置信度 {it['confidence_pct']}%）：{it['title'][:snippet_len]}{clause}")
        if not risks:
            lines.append("- 原报告未解析到风险条目。")
        lines += ["", "## 下一步", ""]
        if manual_items:
            for it in manual_items[:n_items]:
                path_hint = (it["verification_path"] or "人工核验")[: max(15, snippet_len // 2)]
                lines.append(f"- 人工核验 **{it['entry_id']}**：{path_hint}（原字段：{it['title'][: max(10, snippet_len // 2)]}）")
        else:
            lines.append("- 按完整报告验证追踪表推进人工核验与签字确认。")
        if open_ids:
            lines.append(f"- 跟进开放缺口/代检编号：{'、'.join(open_ids[: max(2, n_items * 2)])}（见完整报告缺口表）。")
        text = "\n".join(lines) + "\n"
        if len(text) <= max_summary_chars:
            return text

    minimal = (
        "# 一页摘要（待人工确认）\n\n"
        "## 最强合作点\n\n"
        + (f"- {last_strengths[0]['entry_id']}（见正文）\n" if last_strengths else "- 见完整报告\n")
        + "\n## 最大风险\n\n"
        + (f"- {last_risks[0]['entry_id']}（见正文）\n" if last_risks else "- 见完整报告\n")
        + "\n## 下一步\n\n- 人工核验开放项（见完整报告）\n"
    )
    return minimal[:max_summary_chars]


def build_bundle(
    *,
    report_path: Path,
    workdir: Path,
    out_dir: Optional[Path] = None,
    top_k: int = 3,
    max_summary_chars: int = 1800,
    audit_sample_size: int = 20,
    audit_seed: int = 20261219,
) -> dict[str, Any]:
    if int(max_summary_chars) < 300:
        raise ValueError("max_summary_chars 须 >= 300（保证一页摘要四个必需区块完整容纳）")
    report = Path(report_path).expanduser().resolve()
    if not report.is_file():
        raise FileNotFoundError(f"报告不存在: {report}")
    base = Path(workdir).expanduser().resolve()
    dest_dir = (Path(out_dir) if out_dir else base / "output" / "bundle").expanduser()
    if not dest_dir.is_absolute():
        dest_dir = base / dest_dir
    dest_dir = dest_dir.resolve()
    if not dest_dir.is_relative_to(base):
        raise ValueError(f"--out-dir 须位于 --workdir 内（写入边界）: {dest_dir} 不在 {base} 下")
    dest_dir.mkdir(parents=True, exist_ok=True)

    evidence = build_evidence(report)
    report_text = report.read_text(encoding="utf-8")

    # 固定种子抽样底表（供人工/交叉核验回填准确率）
    entries = evidence["entries"]
    rng = random.Random(audit_seed)
    sample_count = min(max(0, int(audit_sample_size)), len(entries))
    sampled = rng.sample(entries, sample_count) if sample_count else []
    audit_rows = [
        {
            "entry_id": it["entry_id"],
            "line": it["line"],
            "claim": it["title"],
            "urls": it["urls"],
            "dois": it["dois"],
            "page": it["page"],
            "human_verdict": "",  # 人工核验后填 pass / fail / unverifiable
            "human_note": "",
        }
        for it in sampled
    ]

    summary_text = render_summary(report.name, evidence, report_text, top_k=top_k, max_summary_chars=max_summary_chars)
    summary_name = "summary-1p.md"
    report_copy_name = report.name if report.name != summary_name else f"{report.stem}-full.md"
    summary_path = dest_dir / summary_name
    report_copy_path = dest_dir / report_copy_name
    evidence_path = dest_dir / "evidence.json"
    audit_path = dest_dir / "audit_sample.json"
    manifest_path = dest_dir / "bundle_manifest.json"

    _atomic_write_text(summary_path, summary_text)
    _atomic_write_bytes(report_copy_path, report.read_bytes())
    write_json_atomic(evidence_path, evidence)
    write_json_atomic(audit_path, {
        "seed": audit_seed,
        "sampling_method": "random.Random(seed).sample（固定种子可复现）",
        "verdict_rule": "关键事实抽检准确率 = human_verdict=='pass' 的条数 / 抽检有效总条数（目标 ≥95% 须人工核验后计算，不由脚本自报）",
        "items": audit_rows,
    })

    files_meta = {}
    for label, p in (
        ("summary", summary_path), ("report", report_copy_path),
        ("evidence_json", evidence_path), ("audit_sample", audit_path),
    ):
        b = p.read_bytes()
        files_meta[label] = {
            "name": p.name, "path": str(p), "bytes": len(b), "sha256": _sha256_bytes(b),
        }

    manifest = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_report": str(report),
        "source_report_sha256": evidence["source_report_sha256"],
        "summary_chars": len(summary_text),
        "max_summary_chars": max_summary_chars,
        "summary_budget_ok": len(summary_text) <= max_summary_chars,
        "top_k": top_k,
        "metrics": evidence["metrics"],
        "files": files_meta,
    }
    write_json_atomic(manifest_path, manifest)

    return {
        "ok": True,
        "out_dir": str(dest_dir),
        "summary": str(summary_path),
        "report_copy": str(report_copy_path),
        "evidence_json": str(evidence_path),
        "audit_sample": str(audit_path),
        "manifest": str(manifest_path),
        "summary_chars": len(summary_text),
        "summary_budget_ok": manifest["summary_budget_ok"],
        "anchor_total": evidence["metrics"]["anchor_total"],
        "with_url_ratio": evidence["metrics"]["with_url_ratio"],
        "files": {k: str(Path(v["path"]).name) for k, v in files_meta.items()},
        "exit_code": 0,
    }


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="生成「1 页摘要 + 完整报告 + JSON 证据包」三件套与固定种子抽检表")
    parser.add_argument("--report", type=Path, required=True, help="终稿/报告 Markdown 路径")
    parser.add_argument("--workdir", type=Path, default=None, help="基准目录（默认报告所在目录）")
    parser.add_argument("--out-dir", type=Path, default=None, help="输出目录（须在 --workdir 内，默认 <workdir>/output/bundle）")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--max-summary-chars", type=int, default=1800)
    parser.add_argument("--audit-sample-size", type=int, default=20)
    parser.add_argument("--audit-seed", type=int, default=20261219)
    args = parser.parse_args(argv)
    workdir = args.workdir.expanduser().resolve() if args.workdir else args.report.expanduser().resolve().parent
    try:
        result = build_bundle(
            report_path=args.report,
            workdir=workdir,
            out_dir=args.out_dir,
            top_k=args.top_k,
            max_summary_chars=args.max_summary_chars,
            audit_sample_size=args.audit_sample_size,
            audit_seed=args.audit_seed,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    _sys.exit(main())
