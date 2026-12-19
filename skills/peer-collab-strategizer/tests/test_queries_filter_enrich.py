from __future__ import annotations

import json
import urllib.parse
from pathlib import Path

import pytest

from agentkit.fetch import FetchError, RawResponse

import build_search_queries
import enrich_works
import filter_candidates


def _resp(payload, status=200, headers=None):
    return RawResponse(status=status, headers=headers or {}, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def test_build_query_plan_short_mcp_queries_and_encoded_openalex_urls():
    plan = build_search_queries.build_query_plan(
        name_zh="谭芳林",
        affiliations=["福建省林业科学研究院"],
        topics=["互花米草", "乡土植被恢复"],
        author_id="A5112741499",
    )
    assert plan["profile"]["pinyin_provided"] is False
    for q in plan["mcp_short_queries"]:
        assert len(q) <= 24 and "水稻" not in q
    assert plan["chinese_db_queries"]["CNKI"] and plan["chinese_db_queries"]["万方"] and plan["chinese_db_queries"]["维普"]
    filter_urls = [q for q in plan["openalex_queries"] if q["kind"] == "author_works_filter"]
    assert filter_urls
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(filter_urls[0]["url"]).query)
    assert qs["filter"][0].startswith("author.id:A5112741499")
    with pytest.raises(ValueError):
        build_search_queries.build_query_plan(name_zh="谭芳林", affiliations=[], topics=["互花米草"])


def test_rice_rotation_relevance_trap_rejected_and_relevant_accepted():
    profile = {
        "name": "谭芳林",
        "name_aliases": ["Tan Fanglin", "Fanglin Tan"],
        "affiliations": ["福建省林业科学研究院", "Fujian Academy of Forestry"],
        "topics": ["互花米草", "乡土植被", "Spartina alterniflora"],
    }
    candidates = [
        {
            "title": "水稻轮作制度对土壤肥力与产量的影响",
            "abstract": "以水稻为对象研究轮作模式与氮肥利用效率。",
            "authors": [{"name": "谭芳林", "position": "first", "institutions": ["福建省林业科学研究院"]}],
            "doi": "10.1/rice",
        },
        {
            "title": "互花米草除治区乡土植被快速恢复技术",
            "abstract": "在福建沿海互花米草除治样地开展乡土植物恢复试验。",
            "authors": [{"name": "Tan, Fanglin", "position": "first", "institutions": ["Fujian Academy of Forestry"]}],
            "doi": "10.1/good",
        },
        {
            "title": "互花米草入侵机制研究",
            "abstract": "互花米草扩散动力学。",
            "authors": [{"name": "王五", "position": "first", "institutions": ["外省农业大学"]}],
            "doi": "10.1/namesake",
        },
        {
            "title": "沿海湿地乡土植物群落恢复评估",
            "abstract": "互花米草清除后乡土植被群落重建。",
            "authors": [],
            "affiliations": ["福建省林业科学研究院"],
            "doi": "10.1/noauthorfield",
        },
    ]
    out = filter_candidates.filter_candidates(candidates, profile, min_score=45)
    accepted_dois = {w["doi"] for w in out["accepted"]}
    rejected_dois = {w["doi"] for w in out["rejected_low_relevance"]}

    assert "10.1/good" in accepted_dois
    assert "10.1/noauthorfield" in accepted_dois  # 未给作者字段但标题/摘要/机构强匹配不误杀
    assert "10.1/rice" in rejected_dois and "10.1/namesake" in rejected_dois
    rice_item = next(w for w in out["rejected_low_relevance"] if w["doi"] == "10.1/rice")
    assert any("零命中" in r for r in rice_item["relevance"]["reasons"])

    only_bad = filter_candidates.filter_candidates([candidates[0]], profile)
    assert only_bad["accepted"] == []
    assert only_bad["summary"]["no_reliable_result"] is True
    assert only_bad["summary"]["status_message"].startswith("无可靠结果")


def test_enrich_doi_openalex_429_fallbacks_to_crossref_and_records_rg(tmp_path: Path):
    calls = []
    sleeps = []

    def transport(url, headers, timeout):
        calls.append(url)
        if "api.openalex.org" in url:
            return _resp({}, status=429, headers={"Retry-After": "900"})
        if "api.crossref.org" in url:
            return _resp({"message": {
                "DOI": "10.1/good", "title": ["互花米草生态治理"],
                "author": [{"given": "Fanglin", "family": "Tan"}],
                "issued": {"date-parts": [[2024]]},
            }})
        raise AssertionError(f"unexpected fallback call {url}")

    args = enrich_works.build_arg_parser().parse_args([
        "--doi", "10.1/good", "--out", str(tmp_path / "enrich.json"), "--workdir", str(tmp_path), "--max-wait", "5",
    ])
    summary = enrich_works.run_enrichment(args, transport=transport, sleeper=sleeps.append)
    assert summary["ok"] is True and summary["partial"] is True and summary["exit_code"] == 0
    assert summary["merged_unique_count"] == 1 and sleeps == []  # 429 退避 900s 超预算不睡眠，立即降级
    assert any(f["source"] == "OpenAlex" and f["status_code"] == 429 for f in summary["failed_sources"])

    saved = json.loads((tmp_path / "enrich.json").read_text(encoding="utf-8"))
    by_source = {r["source"]: r for r in saved["source_reports"]}
    assert by_source["OpenAlex"]["status"] == "失败" and "429" in by_source["OpenAlex"]["note"]
    assert by_source["Crossref"]["status"] == "已运行成功"
    assert by_source["ResearchGate"]["status"] == "仅人工核验"
    assert saved["works"][0]["sources"] == ["Crossref"]


def test_enrich_query_s2_429_and_pubmed_timeout_isolated_and_cached(tmp_path: Path):
    call_log: list[str] = []

    def transport(url, headers, timeout):
        call_log.append(url)
        if "api.openalex.org" in url:
            return _resp({"meta": {"count": 1}, "results": [{
                "id": "https://openalex.org/W1", "display_name": "Spartina alterniflora control", "doi": "https://doi.org/10.1/oa1", "publication_year": 2024,
            }]})
        if "api.crossref.org" in url:
            return _resp({"message": {"items": [{"DOI": "10.1/cr1", "title": ["Crossref Spartina paper"], "issued": {"date-parts": [[2023]]}}]}})
        if "semanticscholar.org" in url:
            return _resp({}, status=429, headers={"Retry-After": "600"})
        if "eutils.ncbi.nlm.nih.gov" in url:
            raise FetchError("simulated PubMed timeout")
        raise AssertionError(url)

    args = enrich_works.build_arg_parser().parse_args([
        "--query", "Spartina alterniflora", "--enable-s2", "--allow-openalex-search",
        "--out", str(tmp_path / "q.json"), "--workdir", str(tmp_path), "--max-wait", "5", "--max-retries", "1",
    ])
    summary = enrich_works.run_enrichment(args, transport=transport, sleeper=lambda s: None)
    assert summary["exit_code"] == 0 and summary["status"] == "partial" and summary["partial"] is True
    failed_names = {f["source"] for f in summary["failed_sources"]}
    assert {"Semantic Scholar", "PubMed"} <= failed_names

    saved = json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))
    st_by_src = {r["source"]: r["status"] for r in saved["source_reports"]}
    assert st_by_src["Semantic Scholar"] == "失败" and st_by_src["PubMed"] == "失败"
    assert st_by_src["OpenAlex"] == "已运行成功" and st_by_src["Crossref"] == "已运行成功"
    assert st_by_src["ResearchGate"] == "仅人工核验"

    # 缓存测试：全部成功的 DOI --try-all-sources 第二次运行不新增任何 HTTP 请求
    calls2 = []

    def ok_transport(url, headers, timeout):
        calls2.append(url)
        if "api.openalex.org" in url:
            return _resp({"id": "https://openalex.org/WC", "display_name": "Cached Work", "doi": "https://doi.org/10.1/cache", "publication_year": 2024})
        if "api.crossref.org" in url:
            return _resp({"message": {"DOI": "10.1/cache", "title": ["Cached Work"], "issued": {"date-parts": [[2024]]}}})
        if "eutils.ncbi.nlm.nih.gov" in url:
            return _resp({"esearchresult": {"idlist": []}})
        raise AssertionError(url)

    cache_args = enrich_works.build_arg_parser().parse_args([
        "--doi", "10.1/cache", "--try-all-sources", "--out", str(tmp_path / "c.json"), "--workdir", str(tmp_path),
    ])
    enrich_works.run_enrichment(cache_args, transport=ok_transport, sleeper=lambda s: None)
    count_after_first = len(calls2)
    enrich_works.run_enrichment(cache_args, transport=ok_transport, sleeper=lambda s: None)
    assert len(calls2) == count_after_first, "第二次运行全部命中缓存，不应再发 HTTP 请求"

    # 未开启 allow_openalex_search 时 query 模式 OpenAlex 标未运行并说明 10 credits 成本
    no_search_args = enrich_works.build_arg_parser().parse_args([
        "--query", "Spartina", "--out", str(tmp_path / "ns.json"), "--workdir", str(tmp_path),
    ])
    # 只让 Crossref 成功、PubMed 0 条（避免走未预期分支）
    def minimal_transport(url, headers, timeout):
        if "crossref.org" in url:
            return _resp({"message": {"items": []}})
        if "eutils" in url:
            return _resp({"esearchresult": {"idlist": []}})
        raise AssertionError(f"OpenAlex search should not be called: {url}")

    enrich_works.run_enrichment(no_search_args, transport=minimal_transport, sleeper=lambda s: None)
    ns_saved = json.loads((tmp_path / "ns.json").read_text(encoding="utf-8"))
    oa_row = next(r for r in ns_saved["source_reports"] if r["source"] == "OpenAlex")
    assert oa_row["status"] == "未运行" and "10 credits" in oa_row["note"]
