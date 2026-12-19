"""多源文献元数据补全与降级（OpenAlex → Crossref → PubMed / Semantic Scholar，单源失败不阻断）。

解决的问题（反馈 P1 外部源限流/失败、ResearchGate 静默缺失）：
- 所有 HTTP 请求走 `agentkit.source_http.get_json`（缓存 + `Retry-After` 解析 + **最大睡眠预算**，429 超预算立即降级不睡 15 分钟）；
- 支持 `--doi`（按降级链补全，或 `--try-all-sources` 多源交叉核对）、`--query`（多源检索合并去重）、`--author-id`（OpenAlex filter 作者作品主源 + Crossref 补缺失摘要）；
- 每个数据源（含未启用/跳过原因、429/403/超时失败原因）都写入 `source_reports`；
  ResearchGate 固定写「仅人工核验」并说明不可用原因，绝不静默从来源清单消失；
- 单源失败不阻断：只要还有源成功或报告已生成，默认进程退出码 0（`partial=True` 标明部分失败），加 `--strict` 时任何源失败即退出码 1。

所有网络函数支持注入 `transport(url, headers, timeout) -> RawResponse` 与 `sleeper`，离线可测。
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
    scripts = here.parent
    if str(scripts) not in _sys.path:
        _sys.path.insert(0, str(scripts))


_bootstrap()

import argparse
import json
import re
import time
import urllib.parse
from typing import Any, Callable, Optional

from agentkit.cache import CacheManager
from agentkit.openalex import OpenAlexClient, summarize_work
from agentkit.receipt import write_json_atomic
from agentkit.source_http import SourceError, get_json

Transport = Callable[..., Any]

S2_FIELDS = "title,abstract,year,authors,venue,externalIds,citationCount,url"


def _clean_doi(value: str) -> str:
    s = str(value or "").strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):]
    return s.strip().lower()


def _strip_tags(text: Any) -> str:
    if not text:
        return ""
    return re.sub(r"<[^>]+>", " ", str(text)).replace("  ", " ").strip()


def _crossref_item_to_work(item: dict[str, Any]) -> dict[str, Any]:
    titles = item.get("title") or []
    title = str(titles[0]) if titles else ""
    authors = []
    for a in item.get("author") or []:
        if not isinstance(a, dict):
            continue
        name = " ".join(x for x in (a.get("given"), a.get("family")) if x).strip() or a.get("name") or ""
        affs = [af.get("name") for af in (a.get("affiliation") or []) if isinstance(af, dict) and af.get("name")]
        authors.append({"name": name, "position": None, "institutions": affs})
    issued = (item.get("issued") or {}).get("date-parts") or []
    year = issued[0][0] if issued and issued[0] and isinstance(issued[0][0], int) else None
    doi = _clean_doi(item.get("DOI") or "")
    return {
        "doi": doi,
        "title": title,
        "abstract": _strip_tags(item.get("abstract")),
        "year": year,
        "journal": (item.get("container-title") or [""])[0] if item.get("container-title") else "",
        "authors": authors,
        "affiliations": sorted({i for a in authors for i in (a.get("institutions") or [])}),
        "cited_by_count": item.get("is-referenced-by-count"),
        "url": item.get("URL") or (f"https://doi.org/{doi}" if doi else ""),
    }


def _s2_item_to_work(item: dict[str, Any]) -> dict[str, Any]:
    ext = item.get("externalIds") or {}
    doi = _clean_doi(ext.get("DOI") or "")
    authors = [
        {"name": a.get("name") or "", "position": None, "institutions": []}
        for a in (item.get("authors") or []) if isinstance(a, dict)
    ]
    return {
        "doi": doi,
        "title": item.get("title") or "",
        "abstract": item.get("abstract") or "",
        "year": item.get("year"),
        "journal": item.get("venue") or "",
        "authors": authors,
        "affiliations": [],
        "cited_by_count": item.get("citationCount"),
        "url": item.get("url") or (f"https://doi.org/{doi}" if doi else ""),
    }


def _pubmed_summary_to_work(item: dict[str, Any], pmid: str) -> dict[str, Any]:
    doi = ""
    for aid in item.get("articleids") or []:
        if isinstance(aid, dict) and str(aid.get("idtype")) == "doi":
            doi = _clean_doi(aid.get("value") or "")
    authors = [{"name": a.get("name") or "", "position": None, "institutions": []} for a in (item.get("authors") or []) if isinstance(a, dict)]
    pubdate = str(item.get("pubdate") or "")
    ym = re.search(r"(\d{4})", pubdate)
    return {
        "doi": doi,
        "title": _strip_tags(item.get("title")),
        "abstract": "",
        "year": int(ym.group(1)) if ym else None,
        "journal": item.get("source") or "",
        "authors": authors,
        "affiliations": [],
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
    }


def _merge_works(pool: dict[str, dict[str, Any]], works: list[dict[str, Any]], source_name: str) -> None:
    for w in works:
        if not isinstance(w, dict):
            continue
        doi = _clean_doi(w.get("doi") or "")
        title_key = re.sub(r"\W+", "", str(w.get("title") or "").casefold())
        key = f"doi:{doi}" if doi else (f"title:{title_key}" if title_key else "")
        if not key:
            continue
        w_copy = dict(w)
        w_copy["doi"] = doi
        if key not in pool:
            w_copy["sources"] = [source_name]
            pool[key] = w_copy
        else:
            cur = pool[key]
            if source_name not in cur["sources"]:
                cur["sources"].append(source_name)
            if len(str(w_copy.get("abstract") or "")) > len(str(cur.get("abstract") or "")):
                cur["abstract"] = w_copy["abstract"]
            if not cur.get("doi") and doi:
                cur["doi"] = doi


def run_enrichment(
    args: argparse.Namespace,
    *,
    transport: Optional[Transport] = None,
    sleeper: Optional[Callable[[float], None]] = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    out_path = Path(args.out).expanduser()
    workdir = Path(args.workdir).expanduser().resolve() if args.workdir else out_path.expanduser().resolve().parent
    if not out_path.is_absolute():
        out_path = workdir / out_path
    out_path = out_path.resolve()
    if not out_path.is_relative_to(workdir):
        raise ValueError(f"--out 须位于 --workdir 内: {out_path}")
    workdir.mkdir(parents=True, exist_ok=True)

    cache = None if args.no_cache else CacheManager(workdir / ".cache" / "enrich-cache.sqlite")
    timeout = float(args.timeout)
    max_wait = float(args.max_wait)
    max_retries = int(args.max_retries)
    started = clock()
    deadline = started + float(args.deadline)

    def http_get_json(url: str, source: str):
        kwargs: dict[str, Any] = {}
        if sleeper is not None:
            kwargs["sleeper"] = sleeper
        rem_budget = max(0.0, min(max_wait, deadline - clock()))
        return get_json(
            url, source=source,
            headers={"User-Agent": "langhuan-pcs/0.1 (bibliographic metadata lookup)"},
            timeout=timeout,
            max_wait_seconds=rem_budget,
            max_retries=max_retries,
            transport=transport, cache=cache, **kwargs,
        )

    def _batch_outcome(label: str, found: list[dict[str, Any]], errs: list[tuple[str, Optional[int]]], ok_note: str) -> tuple[list[dict[str, Any]], str]:
        """Return (found, extra_note) on full/partial success; raise SourceError if every target failed."""
        if errs and not found:
            first_status = next((sc for _, sc in errs if sc is not None), None)
            detail = "、".join(f"{d}({sc})" if sc else d for d, sc in errs[:3])
            raise SourceError(label.lower(), f"全部 {len(errs)} 个请求失败：{detail}", status_code=first_status, retryable=True)
        if errs:
            detail = "、".join(f"{d}({sc})" if sc else d for d, sc in errs[:3])
            return found, f"PARTIAL:{ok_note}（部分请求失败 {len(errs)} 个：{detail}）"
        return found, ok_note

    pool: dict[str, dict[str, Any]] = {}
    reports: list[dict[str, Any]] = []
    attempted_auto: list[str] = []
    failed_sources: list[dict[str, Any]] = []

    def budget_left() -> bool:
        return clock() < deadline

    def record(src: str, status: str, count: int, note: str) -> None:
        cat = "其他" if src == "ResearchGate" else "英文源"
        reports.append({
            "source": src, "category": cat, "status": status,
            "record_count": count, "evidence": "", "note": note[:500], "sd_id": "",
        })

    def run_source(src: str, fn: Callable[[], tuple[list[dict[str, Any]], str]]) -> bool:
        if not budget_left():
            record(src, "未运行", 0, f"总时间预算 {args.deadline}s 已耗尽，跳过该源")
            return False
        attempted_auto.append(src)
        try:
            items, extra_note = fn()
            _merge_works(pool, items, src)
            partial = extra_note.startswith("PARTIAL:")
            st = "部分成功" if partial else "已运行成功"
            clean_note = extra_note[len("PARTIAL:"):] if partial else extra_note
            record(src, st, len(items), clean_note or f"{src} 返回 {len(items)} 条元数据")
            return not partial
        except SourceError as exc:
            reason = f"{exc.status_code and 'HTTP ' + str(exc.status_code) or ''} {exc.message}".strip()
            failed_sources.append({"source": src, "status_code": exc.status_code, "reason": exc.message})
            record(src, "失败", 0, f"{reason}（已自动降级到后续可用源）")
        except Exception as exc:
            msg = f"{type(exc).__name__}: {str(exc)[:160]}"
            failed_sources.append({"source": src, "status_code": None, "reason": msg})
            record(src, "失败", 0, f"{msg}（单源异常已隔离，不影响其他源）")
        return False

    dois = [_clean_doi(d) for d in (args.doi or []) if str(d).strip()]
    limit = int(args.limit)

    if args.author_id:
        client = OpenAlexClient(
            timeout=timeout, max_wait_seconds=max_wait, max_retries=max_retries,
            transport=transport, sleeper=sleeper, cache=cache,
        )

        def oa_author():
            r = client.author_works(args.author_id, max_pages=int(args.max_pages))
            note = f"OpenAlex author.id 过滤取得 {r['fetched']}/{r['total_count']} 条"
            return r["works"], (f"PARTIAL:{note}（达到 max_pages 或配额阈值，未全量）" if r["partial"] else note)

        run_source("OpenAlex", oa_author)
        if not args.skip_crossref_abstract_fill:
            missing = [w["doi"] for w in list(pool.values()) if not w.get("abstract") and w.get("doi")][: int(args.enrich_limit)]

            def cr_fill():
                filled: list[dict[str, Any]] = []
                errs = []
                for d in missing:
                    try:
                        data = http_get_json(f"https://api.crossref.org/works/{urllib.parse.quote(d, safe='')}", "crossref").data
                        msg = data.get("message") if isinstance(data, dict) else None
                        if isinstance(msg, dict):
                            filled.append(_crossref_item_to_work(msg))
                    except SourceError as exc:
                        errs.append(f"{d}:{exc.status_code}")
                note = f"为 {len(filled)}/{len(missing)} 篇缺摘要作品补到 Crossref 元数据"
                return filled, (f"PARTIAL:{note}（部分补全失败 {', '.join(errs[:3])}）" if errs and filled else (note if not errs else "PARTIAL:" + note + f"，失败 {', '.join(errs[:3])}"))

            if missing:
                run_source("Crossref", cr_fill)

    elif dois:
        remaining = list(dois)

        def oa_dois():
            found, errs = [], []
            for d in list(remaining):
                try:
                    data = http_get_json(f"https://api.openalex.org/works/doi:{urllib.parse.quote(d, safe='/')}", "openalex").data
                    if isinstance(data, dict) and data.get("id"):
                        found.append(summarize_work(data))
                        if not args.try_all_sources and d in remaining:
                            remaining.remove(d)
                except SourceError as exc:
                    errs.append((d, exc.status_code))
            note = f"OpenAlex 按 DOI 命中 {len(found)}/{len(dois)} 篇（单条端点 0 credits）"
            return _batch_outcome("openalex", found, errs, note)

        run_source("OpenAlex", oa_dois)

        if remaining or args.try_all_sources:
            def cr_dois():
                found, errs = [], []
                targets = list(dois) if args.try_all_sources else list(remaining)
                for d in targets:
                    try:
                        data = http_get_json(f"https://api.crossref.org/works/{urllib.parse.quote(d, safe='')}", "crossref").data
                        msg = data.get("message") if isinstance(data, dict) else None
                        if isinstance(msg, dict) and msg.get("title"):
                            found.append(_crossref_item_to_work(msg))
                            if not args.try_all_sources and d in remaining:
                                remaining.remove(d)
                    except SourceError as exc:
                        errs.append((d, exc.status_code))
                note = f"Crossref 按 DOI 命中 {len(found)}/{len(targets)}"
                return _batch_outcome("crossref", found, errs, note)

            run_source("Crossref", cr_dois)

        if (remaining or args.try_all_sources) and args.enable_s2:
            def s2_dois():
                found, errs = [], []
                targets = list(dois) if args.try_all_sources else list(remaining)
                for d in targets:
                    try:
                        fields_q = urllib.parse.urlencode({"fields": S2_FIELDS})
                        data = http_get_json(f"https://api.semanticscholar.org/graph/v1/paper/DOI:{urllib.parse.quote(d, safe='')}?{fields_q}", "s2").data
                        if isinstance(data, dict) and data.get("title"):
                            found.append(_s2_item_to_work(data))
                            if not args.try_all_sources and d in remaining:
                                remaining.remove(d)
                    except SourceError as exc:
                        errs.append((d, exc.status_code))
                note = f"S2 按 DOI 命中 {len(found)}/{len(targets)}"
                return _batch_outcome("semanticscholar", found, errs, note)

            run_source("Semantic Scholar", s2_dois)

        if remaining or args.try_all_sources:
            def pm_dois():
                found, errs = [], []
                targets = list(dois) if args.try_all_sources else list(remaining)
                for d in targets:
                    try:
                        es_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode(
                            {"db": "pubmed", "term": f"{d}[DOI]", "retmode": "json", "retmax": 3}
                        )
                        er = http_get_json(es_url, "pubmed").data
                        ids = ((er.get("esearchresult") or {}).get("idlist") or []) if isinstance(er, dict) else []
                        if ids:
                            sum_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?" + urllib.parse.urlencode(
                                {"db": "pubmed", "id": ",".join(ids[:3]), "retmode": "json"}
                            )
                            sr = http_get_json(sum_url, "pubmed").data
                            res = (sr.get("result") or {}) if isinstance(sr, dict) else {}
                            for pid in ids[:3]:
                                if isinstance(res.get(pid), dict):
                                    found.append(_pubmed_summary_to_work(res[pid], pid))
                            if not args.try_all_sources and d in remaining:
                                remaining.remove(d)
                    except SourceError as exc:
                        errs.append((d, exc.status_code))
                note = f"PubMed 按 DOI 补到 {len(found)} 条"
                return _batch_outcome("pubmed", found, errs, note)

            run_source("PubMed", pm_dois)

    elif args.query:
        q = args.query.strip()
        if args.allow_openalex_search:
            def oa_search():
                client = OpenAlexClient(timeout=timeout, max_wait_seconds=max_wait, max_retries=max_retries, transport=transport, sleeper=sleeper, cache=cache)
                r = client.search_works(q, per_page=limit, allow_search=True)
                return r["works"], f"OpenAlex search 命中 {len(r['works'])}/{r['count']}（10 credits）"

            run_source("OpenAlex", oa_search)
        else:
            record("OpenAlex", "未运行", 0, "OpenAlex search 端点每次计 10 credits，未加 --allow-openalex-search 故不自动执行（可用 --author-id filter 低成本替代）")

        def cr_query():
            url = "https://api.crossref.org/works?" + urllib.parse.urlencode({"query.bibliographic": q, "rows": limit})
            data = http_get_json(url, "crossref").data
            items = (data.get("message") or {}).get("items") or [] if isinstance(data, dict) else []
            return [_crossref_item_to_work(x) for x in items if isinstance(x, dict)], f"Crossref 检索返回 {len(items)} 条"

        run_source("Crossref", cr_query)

        if args.enable_s2:
            def s2_query():
                url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode({"query": q, "limit": limit, "fields": S2_FIELDS})
                data = http_get_json(url, "s2").data
                items = (data.get("data") or []) if isinstance(data, dict) else []
                return [_s2_item_to_work(x) for x in items if isinstance(x, dict)], f"S2 检索返回 {len(items)}/{data.get('total', len(items))} 条"

            run_source("Semantic Scholar", s2_query)

        def pm_query():
            es_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode(
                {"db": "pubmed", "term": q, "retmode": "json", "retmax": limit}
            )
            er = http_get_json(es_url, "pubmed").data
            ids = ((er.get("esearchresult") or {}).get("idlist") or []) if isinstance(er, dict) else []
            if not ids:
                return [], "PubMed 检索返回 0 条"
            sum_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?" + urllib.parse.urlencode(
                {"db": "pubmed", "id": ",".join(ids[:limit]), "retmode": "json"}
            )
            sr = http_get_json(sum_url, "pubmed").data
            res = (sr.get("result") or {}) if isinstance(sr, dict) else {}
            items = [_pubmed_summary_to_work(res[i], i) for i in ids[:limit] if isinstance(res.get(i), dict)]
            return items, f"PubMed 检索返回 {len(items)} 条"

        run_source("PubMed", pm_query)

    # ResearchGate 固定入表：绝不静默缺失
    record("ResearchGate", "仅人工核验", 0, "ResearchGate 无官方公开 API、自动抓取违反 ToS（自动化来源中不可用）；仅作人工浏览器核验渠道")

    # 按状态优先级排序 reports：失败/部分失败与未运行放在显眼前部或保留执行顺序均可，保留执行顺序并显式给 failed_sources
    attempted_real = len(attempted_auto)
    failed_count = sum(1 for r in reports if r["status"] == "失败")
    success_count = sum(1 for r in reports if r["status"] in ("已运行成功", "部分成功"))
    all_failed = attempted_real > 0 and success_count == 0
    overall_status = "success" if failed_count == 0 and not all_failed else ("partial" if not all_failed else "failed")
    partial_flag = failed_count > 0

    result = {
        "schema_version": 1,
        "ok": not all_failed,
        "status": overall_status,
        "partial": partial_flag,
        "works": list(pool.values()),
        "merged_unique_count": len(pool),
        "source_reports": reports,
        "failed_sources": failed_sources,
        "summary": {
            "attempted_automated_sources": attempted_real,
            "succeeded_sources": success_count,
            "failed_sources_count": failed_count,
            "merged_unique_count": len(pool),
            "note": "单源失败已隔离并全部列入 source_reports；ResearchGate 固定标仅人工核验",
        },
    }
    write_json_atomic(out_path, result)
    strict = bool(args.strict)
    exit_code = 1 if (strict and overall_status != "success") else 0
    return {
        "ok": not all_failed or not strict,
        "status": overall_status,
        "partial": partial_flag,
        "merged_unique_count": len(pool),
        "failed_sources": failed_sources,
        "source_reports_count": len(reports),
        "out": str(out_path),
        "exit_code": exit_code,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="多源文献元数据补全与自动降级（单源 429/超时隔离，失败进覆盖报告）")
    p.add_argument("--doi", action="append", default=[], help="DOI（可多次，如 10.1038/xxx）")
    p.add_argument("--query", default="", help="题录/主题检索词（多源检索模式）")
    p.add_argument("--author-id", default="", help="OpenAlex author.id（作者作品主源 + Crossref 补摘要模式）")
    p.add_argument("--try-all-sources", action="store_true", help="DOI 模式仍查询所有启用源做交叉核对（默认已由前源解决的不重复请求）")
    p.add_argument("--allow-openalex-search", action="store_true", help="允许 OpenAlex search（10 credits/次，默认关）")
    p.add_argument("--enable-s2", action="store_true", help="启用 Semantic Scholar（无 key 公共池常 429，默认关；开启后 429 自动降级入表）")
    p.add_argument("--skip-crossref-abstract-fill", action="store_true")
    p.add_argument("--enrich-limit", type=int, default=10)
    p.add_argument("--limit", type=int, default=10, help="检索模式每源返回条数上限（默认 10）")
    p.add_argument("--max-pages", type=int, default=2)
    p.add_argument("--timeout", type=float, default=20.0)
    p.add_argument("--max-wait", type=float, default=8.0, help="单源退避睡眠预算秒数（默认 8，防 429 卡死）")
    p.add_argument("--max-retries", type=int, default=1)
    p.add_argument("--deadline", type=float, default=120.0, help="全部来源总时间预算秒数（默认 120）")
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--strict", action="store_true", help="有任何源非完全成功（partial/failed）时进程退出码 1")
    p.add_argument("--out", type=Path, required=True, help="输出 JSON（须在 --workdir 内）")
    p.add_argument("--workdir", type=Path, default=None)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = build_arg_parser().parse_args(argv)
    if not (args.doi or args.query or args.author_id):
        print(json.dumps({"ok": False, "error": "--doi / --query / --author-id 须至少给一个"}, ensure_ascii=False))
        return 2
    try:
        summary = run_enrichment(args)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return int(summary["exit_code"])


if __name__ == "__main__":
    _sys.exit(main())
