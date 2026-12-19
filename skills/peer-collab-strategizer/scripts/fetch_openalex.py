"""fetch_openalex.py — 已测 OpenAlex 作者作品采集入口（支持 ORCID 空壳降级、候选消歧、缓存与源状态报告）。

用法示例：
    python scripts/fetch_openalex.py --author-id A5112741499 --year-from 2020 --out work/openalex.json
    python scripts/fetch_openalex.py --orcid 0000-0002-5119-7494 --name 谭芳林 --affiliation 福建省林业科学研究院 --out work/oa.json
    python scripts/fetch_openalex.py --name Tan Fanglin --affiliation "Fujian Academy of Forestry" --out work/oa.json

契约：
- 所有写入位于 ``--workdir``（缺省取 ``--out`` 父目录）内：缓存 ``.cache/openalex-cache.sqlite``、结果 ``--out``。
- 空壳 ORCID 降级：``--orcid`` 先查公开 works 数，确认为 0 时标记 ``empty_shell`` 与 ``decision=空壳降级``，
  **不再拉取该 ORCID 的 works 列表**，直接转 OpenAlex 作者/作品聚合；ORCID API 本身报错时不误判为空壳。
- OpenAlex 查询失败（如 429 超出最大等待预算、超时）：写出含 ``error`` 与 ``source_reports``（状态「失败」）的
  结果 JSON 到 ``--out``，stdout 打印单个 JSON 摘要，进程退出码 1（有明确结果文件，非未处理崩溃）；
  部分分页成功则标「部分成功」并正常产出已获取作品，退出码 0。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path

_sys.dont_write_bytecode = True


def _bootstrap() -> None:
    here = Path(__file__).resolve()
    for cand in (here.parents[3] / "libs", here.parents[1]):
        if (cand / "agentkit").is_dir() and str(cand) not in _sys.path:
            _sys.path.insert(0, str(cand))
    scripts = Path(__file__).resolve().parent
    if str(scripts) not in _sys.path:
        _sys.path.insert(0, str(scripts))


_bootstrap()

import argparse
import json
from datetime import datetime, timezone
from typing import Any, Optional

from agentkit.cache import CacheManager
from agentkit.openalex import OpenAlexClient, OpenAlexFilterError
from agentkit.receipt import write_json_atomic
from agentkit.source_http import SourceError

from disambiguation import check_orcid_empty_shell, rank_author_candidates, score_author_candidate


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _compact_err(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, SourceError):
        return exc.to_dict()
    return {
        "source": "openalex", "status_code": None,
        "reason": f"{type(exc).__name__}: {exc}", "retryable": False, "retry_after": None,
    }


def run(args: argparse.Namespace, *, transport=None, sleeper=None, orcid_transport=None) -> dict[str, Any]:
    out_path = Path(args.out).expanduser()
    if not out_path.is_absolute():
        out_path = (Path(args.workdir).expanduser() if args.workdir else Path.cwd()) / out_path
    out_path = out_path.resolve()
    workdir = Path(args.workdir).expanduser().resolve() if args.workdir else out_path.parent.resolve()
    if not out_path.is_relative_to(workdir):
        raise ValueError(f"--out 必须位于 --workdir 内（数据安全边界）: {out_path} 不在 {workdir} 下")
    workdir.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cache_dir = workdir / ".cache"
    cache = None
    if not args.no_cache:
        cache = CacheManager(cache_dir / "openalex-cache.sqlite")

    client = OpenAlexClient(
        timeout=float(args.timeout),
        max_wait_seconds=float(args.max_wait),
        max_retries=int(args.max_retries),
        transport=transport,
        sleeper=sleeper,
        cache=cache,
        mailto=args.mailto or None,
    )

    source_reports: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    selected_author: Optional[dict[str, Any]] = None
    works: list[dict[str, Any]] = []
    orcid_info: Optional[dict[str, Any]] = None
    notes: list[str] = []
    error_info: Optional[dict[str, Any]] = None
    total_count: Optional[int] = None
    partial = False

    # 1. ORCID 空壳预检与降级（可选 --no-orcid-check 关闭）
    if args.orcid and not args.no_orcid_check:
        orcid_info = check_orcid_empty_shell(
            args.orcid,
            timeout=min(float(args.timeout), 15.0),
            max_wait=min(float(args.max_wait), 10.0),
            transport=orcid_transport if orcid_transport is not None else transport,
            sleeper=sleeper,
        )
        if orcid_info["status"] == "ok":
            oa_orcid_note = orcid_info["reason"]
            source_reports.append({
                "source": "ORCID", "category": "其他",
                "status": "已运行成功", "record_count": int(orcid_info["works_count"] or 0),
                "evidence": "", "note": f"{oa_orcid_note}（ORCID 属作者标识库，不计作文献库）", "sd_id": "",
            })
        else:
            source_reports.append({
                "source": "ORCID", "category": "其他",
                "status": "失败", "record_count": 0,
                "evidence": "", "note": f"ORCID works 预检失败（不误判空壳）：{orcid_info['reason']}", "sd_id": "",
            })

    if orcid_info and orcid_info.get("empty_shell"):
        candidates.append({
            "name": args.name or orcid_info["orcid"],
            "orcid": orcid_info["orcid"],
            "openalex_id": "",
            "works_count": 0,
            "affiliations": list(args.affiliation or []),
            "topics": [],
            "empty_shell": True,
            "from_orcid": True,
        })

    # 2. 解析目标 OpenAlex 作者
    author_id = args.author_id
    try:
        if orcid_info and orcid_info.get("empty_shell"):
            notes.append("ORCID 空壳已自动降级，跳过 ORCID works 拉取，直接转 OpenAlex 交叉采集")
            # 空壳 ORCID 对应的 OpenAlex 映射仍可作为候选之一，但需经消歧评分而非盲信
            if not author_id:
                try:
                    mapped = client.get_author_by_orcid(args.orcid)
                    mapped["from_orcid_mapping"] = True
                    candidates.append(mapped)
                except SourceError as exc:
                    notes.append(f"ORCID→OpenAlex 映射未命中（{exc.message}），转姓名+机构检索")

        if not author_id and args.orcid and not (orcid_info and orcid_info.get("empty_shell")):
            try:
                selected_author = client.get_author_by_orcid(args.orcid)
                author_id = selected_author["openalex_id"]
            except SourceError as exc:
                notes.append(f"OpenAlex ORCID 解析未命中（{exc.message}），尝试姓名检索")
                if not args.name:
                    raise

        if not author_id and args.name:
            target_profile = {
                "name": args.name,
                "affiliations": args.affiliation or [],
                "topics": args.topic or [],
            }
            found = client.search_authors(args.name, affiliation=(args.affiliation[0] if args.affiliation else None))
            raw_candidates = found.get("authors") or []
            # 合并空壳映射候选并统一打分排序
            merged_pool: list[dict[str, Any]] = list(raw_candidates)
            for c in candidates:
                if not any(c.get("openalex_id") and c.get("openalex_id") == x.get("openalex_id") for x in merged_pool):
                    merged_pool.append(c)
            ranked = rank_author_candidates(merged_pool, target_profile)
            candidates = ranked
            best = ranked[0] if ranked else None
            margin_ok = (
                len(ranked) < 2
                or ranked[0]["confidence"] - ranked[1]["confidence"] >= 15
                or ranked[0]["decision"] != ranked[1]["decision"]
            )
            if best and best["openalex_id"] and best["confidence"] >= 60 and best["decision"] in ("主候选", "备选待核") and (args.auto_pick or margin_ok):
                selected_author = best
                author_id = best["openalex_id"]
                notes.append(f"从 {len(ranked)} 个候选中按姓名+机构+主题选定 {author_id}（置信度 {best['confidence']}）")
            else:
                # 不硬选低置信或模糊候选
                result = _payload(
                    ok=True, status="needs_selection", partial=False, args=args,
                    selected_author=None, candidates=ranked, works=[], total_count=0,
                    orcid_info=orcid_info, source_reports=source_reports, notes=notes,
                    error_info=None, needs_selection=True, workdir=workdir,
                )
                result["source_reports"] = [
                    {
                        "source": "OpenAlex", "category": "英文源", "status": "部分成功",
                        "record_count": 0, "evidence": "",
                        "note": f"已返回 {len(ranked)} 个候选作者但未达自动选定阈值（needs_selection=True），请指定 --author-id", "sd_id": "",
                    }
                ] + source_reports
                write_json_atomic(out_path, result)
                return {
                    "ok": True,
                    "status": "needs_selection",
                    "partial": False,
                    "needs_selection": True,
                    "author_id": "",
                    "orcid_empty_shell": bool(orcid_info and orcid_info.get("empty_shell")),
                    "out": str(out_path),
                    "candidates": len(ranked),
                    "candidate_table": result["candidate_table"],
                    "works_fetched": 0,
                    "total_count": 0,
                    "error": None,
                    "exit_code": 0,
                }
    except (SourceError, OpenAlexFilterError, ValueError) as exc:
        error_info = _compact_err(exc)
        notes.append(f"作者解析失败：{error_info['reason']}")

    # 保证空壳 ORCID 预检行始终出现在最终候选消歧表中（即使姓名检索覆盖过 candidates 列表）
    if orcid_info and orcid_info.get("empty_shell"):
        shell_iid = orcid_info["orcid"].lower()
        if not any(str(c.get("orcid") or "").lower() == shell_iid and not c.get("openalex_id") for c in candidates):
            from disambiguation import score_author_candidate as _sac
            candidates.append(_sac({
                "name": args.name or shell_iid, "orcid": shell_iid, "openalex_id": "",
                "works_count": 0, "affiliations": list(args.affiliation or []), "empty_shell": True,
            }, {"name": args.name or "", "affiliations": list(args.affiliation or []), "orcid": shell_iid}))
        # 重新排序保持主候选在前、空壳降级在其后
        candidates = sorted(candidates, key=lambda c: (0 if c.get("decision") == "主候选" else (1 if c.get("decision") == "备选待核" else 2), -int(c.get("confidence") or 0)))

    # 3. 拉取选定作者作品（支持 author.id 过滤 URL 与分页预算）
    if author_id and error_info is None:
        try:
            fetched = client.author_works(
                author_id,
                year_from=args.year_from,
                year_to=args.year_to,
                per_page=int(args.per_page),
                max_pages=int(args.max_pages),
            )
            works = fetched["works"]
            total_count = fetched["total_count"]
            partial = bool(fetched["partial"])
            notes.append(f"OpenAlex author.id={author_id} 取回 {fetched['fetched']}/{total_count} 条（缓存页 {fetched['from_cache_pages']}）")
        except (SourceError, OpenAlexFilterError, ValueError) as exc:
            error_info = _compact_err(exc)
            notes.append(f"OpenAlex 作品拉取失败：{error_info['reason']}")

    oa_status = "已运行成功"
    if error_info is not None:
        oa_status = "失败" if not works else "部分成功"
    elif partial or args.name and not author_id:
        oa_status = "部分成功" if works or candidates else "失败"

    source_reports.insert(0, {
        "source": "OpenAlex",
        "category": "英文源",
        "status": oa_status,
        "record_count": len(works),
        "evidence": "",
        "note": "；".join(notes)[:500] or f"OpenAlex 获取 {len(works)} 条作品",
        "sd_id": "",
    })

    if selected_author:
        profile_for_score = {
            "name": args.name or selected_author.get("display_name") or "",
            "affiliations": args.affiliation or selected_author.get("affiliations") or [],
            "topics": args.topic or selected_author.get("topics") or [],
            "orcid": args.orcid or selected_author.get("orcid") or "",
        }
        scored_selected = score_author_candidate(selected_author, profile_for_score)
        if not candidates:
            candidates = [scored_selected]
        elif not any(c.get("openalex_id") and c.get("openalex_id") == scored_selected.get("openalex_id") for c in candidates):
            candidates = [scored_selected] + candidates

    final_ok = error_info is None or bool(works)
    final_status = "failed" if not final_ok else ("partial" if partial else "success")
    result = _payload(
        ok=final_ok, status=final_status, partial=partial, args=args,
        selected_author=selected_author, candidates=candidates, works=works,
        total_count=total_count if total_count is not None else len(works),
        orcid_info=orcid_info, source_reports=source_reports, notes=notes,
        error_info=error_info, needs_selection=False, workdir=workdir,
    )
    write_json_atomic(out_path, result)

    return {
        "ok": final_ok,
        "status": final_status,
        "partial": partial,
        "needs_selection": False,
        "author_id": result.get("author_id") or "",
        "orcid_empty_shell": bool(orcid_info and orcid_info.get("empty_shell")),
        "works_fetched": len(works),
        "total_count": result["total_count"],
        "out": str(out_path),
        "error": error_info,
        "exit_code": 0 if final_ok else 1,
    }


def _payload(
    *, ok: bool, status: str, partial: bool, args: argparse.Namespace,
    selected_author: Optional[dict[str, Any]], candidates: list[dict[str, Any]],
    works: list[dict[str, Any]], total_count: int, orcid_info: Optional[dict[str, Any]],
    source_reports: list[dict[str, Any]], notes: list[str], error_info: Optional[dict[str, Any]],
    needs_selection: bool, workdir: Path,
) -> dict[str, Any]:
    from disambiguation import candidate_table_markdown

    author_id = ""
    if selected_author and selected_author.get("openalex_id"):
        author_id = selected_author["openalex_id"]
    elif getattr(args, "author_id", None):
        author_id = str(args.author_id)
    return {
        "schema_version": 1,
        "ok": ok,
        "status": status,
        "partial": partial,
        "needs_selection": needs_selection,
        "source": "OpenAlex",
        "retrieved_at": _utc_now(),
        "workdir": str(workdir),
        "query": {
            "orcid": getattr(args, "orcid", None),
            "author_id": getattr(args, "author_id", None),
            "name": getattr(args, "name", None),
            "affiliation": getattr(args, "affiliation", None) or [],
            "topic": getattr(args, "topic", None) or [],
            "year_from": getattr(args, "year_from", None),
            "year_to": getattr(args, "year_to", None),
        },
        "author_id": author_id,
        "author": selected_author,
        "orcid_check": orcid_info,
        "candidates": candidates,
        "candidate_table": candidate_table_markdown(candidates) if candidates else "",
        "works": works,
        "total_count": total_count,
        "fetched": len(works),
        "notes": notes,
        "error": error_info,
        "source_reports": source_reports,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OpenAlex 作者/作品已测采集（空壳 ORCID 降级、候选消歧、缓存与源状态报告）")
    p.add_argument("--author-id", default=None, help="OpenAlex 作者 ID（A... 或 https://openalex.org/A...）")
    p.add_argument("--orcid", default=None, help="ORCID iD（0000-... 或完整 URL）")
    p.add_argument("--name", default=None, help="作者姓名（中文或英文，配合 --affiliation/--topic 消歧）")
    p.add_argument("--affiliation", action="append", default=[], help="机构名称或别名（可多次，消歧依据）")
    p.add_argument("--topic", action="append", default=[], help="主题词（可多次，消歧与相关性依据）")
    p.add_argument("--auto-pick", action="store_true", help="候选达到基础阈值时允许自动选第一候选（默认仍需明显优势或高置信）")
    p.add_argument("--no-orcid-check", action="store_true", help="跳过 ORCID works 预检（默认开启空壳预检）")
    p.add_argument("--year-from", type=int, default=None)
    p.add_argument("--year-to", type=int, default=None)
    p.add_argument("--per-page", type=int, default=200)
    p.add_argument("--max-pages", type=int, default=3, help="最大翻页数上限（默认 3 页×200，防无限拉取）")
    p.add_argument("--timeout", type=float, default=20.0)
    p.add_argument("--max-wait", type=float, default=15.0, help="退避睡眠总预算秒数，超预算立即 fail-soft（默认 15）")
    p.add_argument("--max-retries", type=int, default=2)
    p.add_argument("--mailto", default=None, help="OpenAlex polite pool 邮箱（也可用 AGENTKIT_OPENALEX_MAILTO 环境变量）")
    p.add_argument("--no-cache", action="store_true", help="禁用磁盘缓存（默认启用 <workdir>/.cache/openalex-cache.sqlite）")
    p.add_argument("--out", type=Path, required=True, help="结果 JSON 输出路径（须位于 --workdir 内）")
    p.add_argument("--workdir", type=Path, default=None, help="运行基准目录（默认 --out 所在目录；缓存与证据都在其内）")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if not (args.author_id or args.orcid or args.name):
        parser.error("须至少提供 --author-id / --orcid / --name 之一")
    try:
        summary = run(args)
    except (ValueError, OpenAlexFilterError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "exit_code": 2}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return int(summary["exit_code"])


if __name__ == "__main__":
    _sys.exit(main())
