"""检索式模板生成器：为 OpenAlex / WebSearch / 学术 MCP / CNKI / 万方 / 维普 / WoS / PubMed 产出结构化检索式。

设计要点（对应反馈 P1 中文检索相关性差）：
- 把「姓名 + 机构别名 + 主题词」拆成短而准的查询组，避免一次把 7 个关键词塞给语义检索 MCP 导致跑偏；
- OpenAlex filter URL 全部经 `agentkit.openalex` 白名单构造器编码生成，不手工拼 filter 键；
- OpenAlex `search` 端点计 10 credits，单独标 `cost_credits=10`，须调用方显式决定是否执行；
- 拼音默认不臆造：未提供 `name_pinyin` 时标 `pinyin_provided=False` 并仅输出中文/显式拼音可用的查询。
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
import json
import urllib.parse
from typing import Any, Optional

from agentkit.openalex import build_works_search_url
from agentkit.receipt import write_json_atomic


def _clean_list(values: list[str] | tuple[str, ...] | None) -> list[str]:
    out: list[str] = []
    for v in values or []:
        s = " ".join(str(v or "").split())
        if s and s not in out:
            out.append(s)
    return out


def build_query_plan(
    *,
    name_zh: str,
    affiliations: list[str],
    topics: list[str],
    name_pinyin: str = "",
    org_domain: str = "",
    exclude_terms: Optional[list[str]] = None,
    year_from: Optional[int] = None,
    year_to: Optional[int] = None,
    author_id: str = "",
) -> dict[str, Any]:
    name = " ".join(str(name_zh or "").split())
    if not name:
        raise ValueError("name_zh 不能为空")
    affs = _clean_list(affiliations)
    if not affs:
        raise ValueError("至少提供一个目标机构名称或别名（affiliations）")
    tops = _clean_list(topics)
    if not tops:
        raise ValueError("至少提供一个主题词（topics）")
    excl = _clean_list(exclude_terms)
    pinyin = " ".join(str(name_pinyin or "").split())
    year_note = ""
    if year_from and year_to:
        year_note = f"{year_from}-{year_to}"

    # WebSearch 精确短语组合（多组逐步收窄，而不是一长串词）
    web_queries = [
        f'"{name}" "{affs[0]}" "{tops[0]}"',
        f'"{name}" "{affs[0]}" ("{tops[0]}"' + (f' OR "{tops[1]}"' if len(tops) > 1 else "") + ")",
    ]
    if len(affs) > 1:
        web_queries.append(f'"{name}" "{affs[1]}" "{tops[0]}"')
    if pinyin:
        web_queries.append(f'"{pinyin}" "{name}" "{affs[0]}"')
    if year_note:
        web_queries = [f"{q} {year_note}" for q in web_queries]
    for term in excl:
        # 排除词作为高级检索参考，不拼进带引号短语内
        web_queries = [f"{q} -{term}" for q in web_queries]
    if org_domain:
        clean_domain = org_domain.replace("https://", "").replace("http://", "").strip("/")
        web_queries.append(f'site:{clean_domain} "{name}" "{tops[0]}"')

    # 学术 MCP / 语义检索：短查询（2-3 个核心单元），结果须再经 filter_candidates.py 过滤
    mcp_queries = [f"{name} {tops[0]}", f"{name} {affs[0]}"]
    if pinyin:
        mcp_queries.append(f"{pinyin} {tops[0]}")

    # OpenAlex 结构化查询 URL（filter 白名单编码；作者解析免 search）
    oa_queries: list[dict[str, Any]] = [
        {
            "kind": "author_lookup",
            "url": f"https://api.openalex.org/authors?{urllib.parse.urlencode({'search': name, 'per-page': 10})}",
            "cost_credits": 10,
            "note": "作者解析端点；取回候选后必须按机构+主题消歧，再用 author.id 查作品",
        }
    ]
    if author_id:
        from agentkit.openalex import build_author_works_url

        oa_queries.append({
            "kind": "author_works_filter",
            "url": build_author_works_url(author_id, year_from=year_from, year_to=year_to),
            "cost_credits": 1,
            "note": "author.id filter 作品列表（推荐，成本远低于 search）",
        })
    for topic in tops[:3]:
        oa_queries.append({
            "kind": "topic_search",
            "url": build_works_search_url(topic, per_page=25, allow_search=True, extra_filters=None),
            "cost_credits": 10,
            "note": f"主题「{topic}」全文检索（返回后须用机构别名 {affs[:2]} 在本地过滤）；10 credits/次，须显式 allow_search 才执行",
        })

    cnki_expr = f"AU = '{name}' * AF = '({' + '.join(affs[:2])})' * SU = '({' + '.join(tops[:3])})'"
    wf_expr = f"作者=({name}) 并且 作者单位=({' + '.join(affs[:2])}) 并且 主题=({' + '.join(tops[:3])})"
    vip_expr = f"M=({name}) * 机构=({' + '.join(affs[:2])}) * 主题=({' + '.join(tops[:3])})"
    wos_expr = f"AU=({name}" + (f" OR {pinyin}" if pinyin else "") + f") AND OG=({' OR '.join(affs[:2])}) AND TS=({' OR '.join(tops[:3])})"
    pubmed_expr = f"({name}[Author]" + (f" OR {pinyin}[Author]" if pinyin else "") + ") AND (" + " OR ".join(f'"{t}"[Title/Abstract]' for t in tops[:3]) + ")"

    return {
        "schema_version": 1,
        "profile": {
            "name_zh": name,
            "name_pinyin": pinyin,
            "pinyin_provided": bool(pinyin),
            "affiliations": affs,
            "topics": tops,
            "exclude_terms": excl,
            "year_from": year_from,
            "year_to": year_to,
        },
        "websearch_queries": web_queries,
        "mcp_short_queries": mcp_queries,
        "mcp_usage_rule": "MCP/语义检索只作候选发现，返回后必须交 filter_candidates.py 做机构/作者/主题相关性过滤；低分候选进 rejected_low_relevance，不得硬塞入报告。",
        "openalex_queries": oa_queries,
        "chinese_db_queries": {
            "CNKI": {"advanced_expr": cnki_expr, "field_hint": "AU=作者, AF=作者单位, SU=主题（专业检索语法可按界面微调）"},
            "万方": {"advanced_expr": wf_expr, "field_hint": "作者 / 作者单位 / 主题 三字段组合"},
            "维普": {"advanced_expr": vip_expr, "field_hint": "维普专业检索 M/机构/主题字段，或直接用检索框分组输入"},
        },
        "english_db_queries": {"WOS": wos_expr, "PubMed": pubmed_expr},
    }


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="生成中文作者多库检索式模板与 MCP 短查询组")
    parser.add_argument("--name", required=True, help="作者中文姓名")
    parser.add_argument("--name-pinyin", default="", help="经确认的英文/拼音姓名（如 Tan Fanglin；不填不臆造）")
    parser.add_argument("--affiliation", action="append", required=True, help="机构名称/别名（可多次）")
    parser.add_argument("--org-domain", default="", help="机构官网域名（可选，生成 site: 检索式）")
    parser.add_argument("--topic", action="append", required=True, help="主题词（可多次）")
    parser.add_argument("--exclude", action="append", default=[], help="已知干扰主题排除词（可选，可多次）")
    parser.add_argument("--year-from", type=int, default=None)
    parser.add_argument("--year-to", type=int, default=None)
    parser.add_argument("--author-id", default="", help="已知 OpenAlex author.id（可选，生成低成本 filter 作品 URL）")
    parser.add_argument("--out", type=Path, default=None, help="可选：完整方案 JSON 落盘路径")
    args = parser.parse_args(argv)
    try:
        plan = build_query_plan(
            name_zh=args.name,
            name_pinyin=args.name_pinyin,
            affiliations=args.affiliation,
            topics=args.topic,
            org_domain=args.org_domain,
            exclude_terms=args.exclude,
            year_from=args.year_from,
            year_to=args.year_to,
            author_id=args.author_id,
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    if args.out:
        write_json_atomic(args.out, plan)
        print(json.dumps({"ok": True, "out": str(args.out), "web_queries": len(plan["websearch_queries"]), "mcp_short_queries": len(plan["mcp_short_queries"])}, ensure_ascii=False))
    else:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    _sys.exit(main())
