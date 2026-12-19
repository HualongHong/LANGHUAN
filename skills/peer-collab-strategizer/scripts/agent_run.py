"""Peer-Collab-Strategizer 统一非交互入口（agent_run.py）。

由宿主 Agent 通过 shell 驱动 PCS 各工具脚本，子命令：

* ``lint``            报告合规校验（包装 lint_report.py）
* ``synthesize``      Phase 4 SWOT × 合作模式草稿合成（包装 synthesize_collab.py，全参数化）
* ``export-tasks``    导出外部 Agent 核验任务包 JSON（export_verification_tasks.py）
* ``import-verdicts`` 回导核验裁决（import_verdicts.py，默认 dry-run，--apply 写回）
* ``selfcheck``       ORCID 公共 API 连通性自检（test_orcid.py，免 key，需网络）
* ``verify-receipts`` 校验工作目录内必需技能的 success 运行回执（默认 PCS + LSH）
* ``coverage``        生成来源覆盖矩阵与中文代检 SD 草稿并写入报告首页证据区块
* ``bundle``          生成 1 页摘要 + 完整报告 + JSON 证据包三件套与固定种子抽检表
* ``extract-sections`` 按页/节抽取带页码的证据片段（先出目录、受 max_chars 预算约束）

契约（agentkit.agent_entry）：stdout 仅一个 JSON 摘要（``ok`` / ``subcommand`` /
各子命令统计字段 / ``elapsed_s``，失败附 ``error`` 与 traceback 末 6 行），
被包装脚本的全部打印改道 stderr 作为日志，退出码 0=成功 / 1=失败；
argparse 参数错误（含必填缺失）退出码 2。相对路径相对 ``--workdir`` 解析，
缺省输出写入 ``<workdir>/output/``。
"""
from __future__ import annotations

import sys as _sys

# 技能目录对调用 Agent 可能只读：不写 __pycache__。
_sys.dont_write_bytecode = True

from pathlib import Path  # noqa: E402

def _bootstrap_agentkit() -> None:
    """定位 agentkit 包所在目录并加入 sys.path（zip vendor 副本优先，monorepo libs/ 兜底）。"""
    here = Path(__file__).resolve()
    for candidate in (here.parents[3] / "libs", here.parents[1]):
        if (candidate / "agentkit").is_dir() and str(candidate) not in _sys.path:
            _sys.path.insert(0, str(candidate))


_bootstrap_agentkit()

import agentkit  # noqa: F401

import argparse  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402

from agentkit.agent_entry import abs_under, resolve_path, run_entry  # noqa: E402

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _forward(buf: io.StringIO) -> None:
    """被包装脚本的 stdout 捕获内容转 stderr（日志通道）。"""
    text = buf.getvalue()
    if text:
        sys.stderr.write(text)


def _input_path(value, workdir: Path) -> Path:
    """输入文件路径：按 cwd → workdir 顺序解析首个存在者（只读，不归属 workdir）。"""
    return resolve_path(value, [Path.cwd(), workdir])


def run_lint(args: argparse.Namespace) -> dict:
    import lint_report

    workdir = Path(args.workdir).expanduser().resolve()
    total_err = total_warn = 0
    files = []
    issues: list[dict] = []
    for raw in args.reports:
        path = _input_path(raw, workdir)
        if not path.is_file():
            print(f"{path}:0 [ERROR] IO 文件不存在或不可读", file=sys.stderr)
            total_err += 1
            files.append({"file": str(path), "errors": 1, "warns": 0})
            issues.append(lint_report.finding_to_dict(str(path), (0, lint_report.ERROR, "IO", "文件不存在或不可读")))
            continue
        res = lint_report.analyze_file(
            str(path),
            workdir=workdir,
            require_skills=getattr(args, "require_skill", None) or (),
            require_coverage=bool(getattr(args, "require_coverage", False)),
            strict_receipt=bool(getattr(args, "strict_receipt", False)),
            min_zh=int(getattr(args, "min_zh", 2)),
        )
        findings = res["findings"]
        n_err = sum(1 for f in findings if f[1] == lint_report.ERROR)
        n_warn = sum(1 for f in findings if f[1] == lint_report.WARN)
        total_err += n_err
        total_warn += n_warn
        for line, level, rule, msg in findings:
            print(f"{path}:{line} [{level}] {rule} {msg}", file=sys.stderr)
        files.append({
            "file": str(path),
            "errors": n_err,
            "warns": n_warn,
            "max_ids": {k: f"{k}-{v:02d}" for k, v in sorted(res["max_num"].items())},
            "receipts": res["receipts"],
            "coverage": res["coverage"],
        })
        issues.extend(lint_report.finding_to_dict(str(path), f) for f in findings)

    max_inline = getattr(args, "max_findings", 50)
    if max_inline is None:
        inline_issues = issues
    elif max_inline <= 0:
        inline_issues = []
    else:
        inline_issues = issues[:max_inline]
    if getattr(args, "json_out", None):
        from agentkit.receipt import write_json_atomic

        out_json = abs_under(args.json_out, workdir)
        write_json_atomic(out_json, {
            "ok": total_err == 0,
            "errors": total_err,
            "warns": total_warn,
            "issues_total": len(issues),
            "files": files,
            "issues": issues,
        })
    print(f"lint 汇总: ERROR={total_err} WARN={total_warn}（{len(files)} 个文件）", file=sys.stderr)
    return {
        "subcommand": "lint",
        "files": files,
        "errors": total_err,
        "warns": total_warn,
        "issues_total": len(issues),
        "issues": inline_issues,
        "issues_truncated": len(inline_issues) < len(issues),
        "exit_code": 1 if total_err else 0,
    }


def run_synthesize(args: argparse.Namespace) -> dict:
    import synthesize_collab

    ns = argparse.Namespace(
        self_team=args.self_team,
        peer_team=args.peer_team,
        tech_directions=args.tech_directions,
        gap_start=args.gap_start,
        phase1=_input_path(args.phase1, args.workdir),
        phase2=_input_path(args.phase2, args.workdir),
        phase3=_input_path(args.phase3, args.workdir),
        output=abs_under(args.output, args.workdir),
        model=args.model,
        max_tokens=args.max_tokens,
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        stats = synthesize_collab.run(ns)
    _forward(buf)
    stats["subcommand"] = "synthesize"
    stats["exit_code"] = 0
    return stats


def run_export_tasks(args: argparse.Namespace) -> dict:
    import export_verification_tasks

    report = _input_path(args.report, args.workdir)
    package = export_verification_tasks.build_task_package(
        str(report), only_confirmed=not args.all)
    if args.output:
        out = abs_under(args.output, args.workdir)
    else:
        out = abs_under(Path("output") / f"verification-tasks-{report.stem}.json", args.workdir)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    meta = package["metadata"]
    print(f"已导出 {meta['total_tasks']} 条核验任务 → {out}（filter={meta['filter']}）",
          file=sys.stderr)
    return {
        "subcommand": "export-tasks",
        "report": str(report),
        "output": str(out),
        "filter": meta["filter"],
        "entries": meta["total_tasks"],
        "exit_code": 0,
    }


def run_import_verdicts(args: argparse.Namespace) -> dict:
    import import_verdicts

    report = _input_path(args.report, args.workdir)
    verdicts = _input_path(args.verdicts, args.workdir)
    argv = ["import_verdicts.py", str(report), str(verdicts)]
    if args.apply:
        argv.append("--apply")
    if args.tasks:
        argv += ["--tasks", str(_input_path(args.tasks, args.workdir))]
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = import_verdicts.main(argv)
    _forward(buf)
    if rc != 0:
        raise RuntimeError(f"import_verdicts 失败，退出码 {rc}")
    return {
        "subcommand": "import-verdicts",
        "report": str(report),
        "verdicts": str(verdicts),
        "dry_run": not args.apply,
        "exit_code": rc,
    }


def run_selfcheck(args: argparse.Namespace) -> dict:
    import test_orcid

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = test_orcid.main(["--iid", args.iid])
    _forward(buf)
    return {
        "subcommand": "selfcheck",
        "orcid_ok": rc == 0,
        "iid": args.iid,
        "exit_code": rc,
    }


def run_verify_receipts(args: argparse.Namespace) -> dict:
    import skill_receipts

    skills = list(args.require_skill) if args.require_skill else [skill_receipts.PCS_SKILL, skill_receipts.LSH_SKILL]
    result = skill_receipts.verify_workdir_receipts(Path(args.workdir).expanduser().resolve(), skills)
    result["subcommand"] = "verify-receipts"
    return result


def run_coverage(args: argparse.Namespace) -> dict:
    import build_coverage_matrix

    workdir = Path(args.workdir).expanduser().resolve()
    ns = argparse.Namespace(
        workdir=workdir,
        source_json=[_input_path(p, workdir) for p in (args.source_json or [])],
        extra_source_json=[_input_path(p, workdir) for p in (args.extra_source_json or [])],
        manual_source=list(args.manual_source or []),
        min_zh=args.min_zh,
        min_en=args.min_en,
        sd_author=args.sd_author,
        sd_affiliation=list(args.sd_affiliation or []),
        sd_topic=list(args.sd_topic or []),
        out=abs_under(args.out or Path("output/coverage.json"), workdir),
        markdown_out=abs_under(args.markdown_out, workdir) if args.markdown_out else None,
        report=_input_path(args.report, workdir) if args.report else None,
        strict=bool(args.strict),
    )
    result = build_coverage_matrix.run(ns)
    result["subcommand"] = "coverage"
    return result


def run_bundle(args: argparse.Namespace) -> dict:
    import build_deliverables

    workdir = Path(args.workdir).expanduser().resolve()
    report = _input_path(args.report, workdir)
    out_dir = abs_under(args.out_dir or Path("output/bundle"), workdir)
    result = build_deliverables.build_bundle(
        report_path=report,
        workdir=workdir,
        out_dir=out_dir,
        top_k=args.top_k,
        max_summary_chars=args.max_summary_chars,
        audit_sample_size=args.audit_sample_size,
        audit_seed=args.audit_seed,
    )
    try:
        import skill_receipts

        skill_receipts.record_pcs_receipt(
            workdir,
            status="success",
            mode="orchestration",
            phase="交付三件套",
            inputs=[report],
            outputs=[result["summary"], result["report_copy"], result["evidence_json"]],
            record_count=result["anchor_total"],
            note=f"三件套构建完成，摘要 {result['summary_chars']} 字",
        )
    except Exception as exc:
        sys.stderr.write(f"[receipt] 写入 PCS bundle 回执失败: {exc}\n")
    result["subcommand"] = "bundle"
    return result


def run_extract_sections(args: argparse.Namespace) -> dict:
    import extract_evidence_sections

    workdir = Path(args.workdir).expanduser().resolve()
    ns = argparse.Namespace(**vars(args))
    ns.input = _input_path(args.input, workdir)
    ns.out = abs_under(args.out, workdir) if args.out else None
    ns.workdir = workdir
    result = extract_evidence_sections.run(ns)
    result.setdefault("exit_code", 0)
    result["subcommand"] = "extract-sections"
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent_run.py",
        description="PCS 统一非交互入口：stdout 仅 JSON 摘要，日志走 stderr")
    parser.add_argument("--workdir", type=Path, default=Path("."),
                        help="相对路径解析与运行时写入的基准目录（默认当前目录）")
    parser.add_argument("--quiet", action="store_true", help="日志仅 WARNING 及以上")
    sub = parser.add_subparsers(dest="subcommand", metavar="<subcommand>")

    p = sub.add_parser("lint", help="报告合规校验（包装 lint_report.py，支持回执/覆盖强制门禁）")
    p.add_argument("reports", nargs="+", type=Path, help="待校验报告 .md（可多个）")
    p.add_argument("--require-skill", action="append", default=[], help="强制要求指定技能已运行成功且回执有效（可多次）")
    p.add_argument("--require-coverage", action="store_true", help="强制要求首页来源覆盖矩阵完整")
    p.add_argument("--strict-receipt", action="store_true", help="缺回执表时报 ERROR")
    p.add_argument("--min-zh", type=int, default=2, help="中文源目标数量（默认 2）")
    p.add_argument("--max-findings", type=int, default=50, help="stdout 摘要内联 issues 上限（默认 50；0 表示不内联）")
    p.add_argument("--json-out", type=Path, default=None, help="完整未截断 lint JSON 落盘路径（相对 workdir）")
    p.set_defaults(func=run_lint)

    p = sub.add_parser("verify-receipts", help="校验工作目录内必需技能的 success 运行回执（默认双技能）")
    p.add_argument("--require-skill", action="append", default=[], help="必需技能名（缺省同时要求 PCS 与 LSH）")
    p.set_defaults(func=run_verify_receipts)

    p = sub.add_parser("coverage", help="从 LSH 回执与采集 JSON 生成来源覆盖矩阵并写入报告首页证据区块")
    p.add_argument("--source-json", type=Path, action="append", default=[], help="含 source_reports 的采集结果 JSON（可多次）")
    p.add_argument("--extra-source-json", type=Path, action="append", default=[], help="覆盖行数组 JSON（可多次）")
    p.add_argument("--manual-source", action="append", default=[], help="源名|类别|状态|记录数|说明[|SD编号]")
    p.add_argument("--min-zh", type=int, default=2)
    p.add_argument("--min-en", type=int, default=1)
    p.add_argument("--sd-author", default="")
    p.add_argument("--sd-affiliation", action="append", default=[])
    p.add_argument("--sd-topic", action="append", default=[])
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--markdown-out", type=Path, default=None)
    p.add_argument("--report", type=Path, default=None, help="目标报告路径（幂等更新首页区块并自动备份）")
    p.add_argument("--strict", action="store_true", help="中文/英文源数量未达标时返回非零退出码")
    p.set_defaults(func=run_coverage)

    p = sub.add_parser("bundle", help="生成「1 页摘要 + 完整报告 + JSON 证据包」三件套与固定种子抽检表")
    p.add_argument("report", type=Path, help="终稿/报告 Markdown 路径")
    p.add_argument("--out-dir", type=Path, default=None, help="输出目录（须在 workdir 内，默认 output/bundle）")
    p.add_argument("--top-k", type=int, default=3)
    p.add_argument("--max-summary-chars", type=int, default=1800)
    p.add_argument("--audit-sample-size", type=int, default=20)
    p.add_argument("--audit-seed", type=int, default=20261219)
    p.set_defaults(func=run_bundle)

    p = sub.add_parser("extract-sections", help="PDF/长文先出目录或按页/节抽取带页码的证据片段（受字符预算约束）")
    p.add_argument("--input", required=True, help="本地文本/Markdown/HTML/JSON/PDF 路径（不读 stdin）")
    p.add_argument("--toc", action="store_true", help="只输出目录索引")
    p.add_argument("--query", action="append", default=[], help="查询关键词（可多次）")
    p.add_argument("--section", default="", help="限定节标题子串")
    p.add_argument("--top-k", type=int, default=3)
    p.add_argument("--max-chars", type=int, default=3000)
    p.add_argument("--context-chars", type=int, default=350)
    p.add_argument("--out", type=Path, default=None, help="结果 JSON 落盘路径（须在 workdir 内）")
    p.set_defaults(func=run_extract_sections)

    p = sub.add_parser("synthesize", help="Phase 4 SWOT × 合作模式草稿合成（DeepSeek API，全参数化）")
    p.add_argument("--self-team", required=True,
                   help="我方团队名称（含团队边界/PI 说明）")
    p.add_argument("--peer-team", required=True,
                   help="目标团队名称（含 PI 消歧与机构边界说明）")
    p.add_argument("--tech-directions", required=True, nargs="+",
                   help="技术方向（可多个，如：遥感生态监测 碳通量反演）")
    p.add_argument("--gap-start", required=True,
                   help="上游 GAP/VT/SD 最大编号与本阶段编号接续说明")
    p.add_argument("--phase1", required=True, type=Path, help="Phase 1 本团队画像报告路径")
    p.add_argument("--phase2", required=True, type=Path, help="Phase 2 目标团队画像报告路径")
    p.add_argument("--phase3", required=True, type=Path, help="Phase 3 学术生态位扫描报告路径")
    p.add_argument("--output", type=Path, default=Path("output/phase4-collab-draft.md"),
                   help="草稿输出路径（默认 <workdir>/output/phase4-collab-draft.md）")
    p.add_argument("--model", default="deepseek-v4-pro", help="DeepSeek 模型名")
    p.add_argument("--max-tokens", type=int, default=16384, help="max_tokens 上限")
    p.set_defaults(func=run_synthesize)

    p = sub.add_parser("export-tasks", help="导出外部 Agent 核验任务包 JSON")
    p.add_argument("report", type=Path, help="报告 Markdown 文件路径")
    p.add_argument("-o", "--output", type=Path, default=None,
                   help="输出 JSON（默认 <workdir>/output/verification-tasks-<报告名>.json）")
    p.add_argument("--all", action="store_true",
                   help="导出全部含 URL 条目（默认仅『已确认事实』小节）")
    p.set_defaults(func=run_export_tasks)

    p = sub.add_parser("import-verdicts", help="回导核验裁决（默认 dry-run，--apply 写回）")
    p.add_argument("report", type=Path, help="报告 Markdown 文件路径")
    p.add_argument("verdicts", type=Path, help="裁决文件 verdicts.json 路径")
    p.add_argument("--apply", action="store_true", help="实际写回报告（默认 dry-run）")
    p.add_argument("--tasks", type=Path, default=None,
                   help="任务包 JSON（缺省按默认过滤从报告重建映射）")
    p.set_defaults(func=run_import_verdicts)

    p = sub.add_parser("selfcheck", help="ORCID 公共 API 连通性自检（免 key，需网络）")
    p.add_argument("--iid", default="0000-0003-4284-8096",
                   help="ORCID iD（默认 0000-0003-4284-8096）")
    p.set_defaults(func=run_selfcheck)
    for subparser in sub.choices.values():
        if "workdir" not in [action.dest for action in subparser._actions]:
            subparser.add_argument("--workdir", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help(sys.stderr)
        return 2
    args.mode = args.subcommand
    captured: dict = {}

    def _wrapped(a):
        try:
            body = a.func(a)
            captured["body"] = body
            return body
        except Exception as exc:
            captured["error"] = f"{type(exc).__name__}: {exc}"
            raise

    rc = run_entry(args, _wrapped)
    if args.subcommand == "synthesize":
        try:
            import skill_receipts

            workdir = Path(args.workdir).expanduser().resolve()
            body = captured.get("body") or {}
            out_val = body.get("output") or str(abs_under(args.output, workdir))
            skill_receipts.record_pcs_receipt(
                workdir,
                status="success" if rc == 0 else "failed",
                mode="synthesize",
                phase="Phase 4",
                inputs=[_input_path(p, workdir) for p in (args.phase1, args.phase2, args.phase3)],
                outputs=[str(out_val)],
                note=f"synthesize exit_code={rc}",
                error=captured.get("error"),
            )
        except Exception as exc:
            sys.stderr.write(f"[receipt] 写入 PCS 回执失败: {exc}\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
