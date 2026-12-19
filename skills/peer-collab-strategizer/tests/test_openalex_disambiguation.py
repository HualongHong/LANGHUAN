from __future__ import annotations

import json
import urllib.parse
from pathlib import Path

from agentkit.fetch import RawResponse

import build_coverage_matrix
import fetch_openalex
from disambiguation import check_orcid_empty_shell, rank_author_candidates


def _resp(payload, status=200, headers=None):
    return RawResponse(status=status, headers=headers or {}, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _oa_author(aid: str, name: str, affs: list[str], topics: list[str], works: int = 30, orcid: str = "") -> dict:
    return {
        "id": f"https://openalex.org/{aid}",
        "display_name": name,
        "orcid": f"https://orcid.org/{orcid}" if orcid else None,
        "works_count": works,
        "cited_by_count": works * 5,
        "last_known_institutions": [{"display_name": a} for a in affs],
        "topics": [{"display_name": t} for t in topics],
    }


def _oa_work(wid: str, title: str) -> dict:
    return {
        "id": f"https://openalex.org/{wid}", "display_name": title,
        "doi": f"https://doi.org/10.1/{wid.lower()}", "publication_year": 2024,
        "authorships": [{"author_position": "first", "author": {"display_name": "谭芳林"}, "institutions": [{"display_name": "福建省林业科学研究院"}]}],
    }


def _shell_transport_factory():
    calls: list[str] = []

    def transport(url: str, headers: dict, timeout: float) -> RawResponse:
        calls.append(url)
        parsed = urllib.parse.urlsplit(url)
        qs = urllib.parse.parse_qs(parsed.query)
        if parsed.netloc == "pub.orcid.org":
            assert parsed.path.endswith("/works")
            return _resp({"group": []})  # ORCID confirmed works=0 empty shell
        if parsed.netloc == "api.openalex.org":
            if parsed.path.startswith("/authors/orcid:"):
                # 空壳 ORCID 在 OpenAlex 也没有直接映射 -> 404，触发姓名+机构候选降级
                return _resp({"error": "not found"}, status=404)
            if parsed.path == "/authors":
                assert "search" in qs
                return _resp({
                    "meta": {"count": 3},
                    "results": [
                        _oa_author("A5001", "Fanglin Tan", ["Institute of Rice Research"], ["rice rotation"], works=90),
                        _oa_author("A6001", "Tan Fanglin", ["Fujian Academy of Forestry", "福建省林业科学研究院"], ["Spartina alterniflora", "wetland restoration"], works=45, orcid="0000-0002-9999-9999"),
                        _oa_author("A5003", "Tan Fanglin", ["Other University"], ["economics"], works=120),
                    ],
                })
            if parsed.path == "/works":
                f = qs.get("filter", [""])[0]
                assert "author.id:A6001" in f, f"作品查询必须使用 author.id，实际 filter={f}"
                assert f.startswith("author.id:")
                return _resp({
                    "meta": {"count": 1, "next_cursor": None},
                    "results": [_oa_work("W_GOOD", "互花米草除治区乡土植被恢复")],
                })
        raise AssertionError(f"unexpected URL: {url}")

    return transport, calls


def test_empty_shell_orcid_auto_downgrade_saves_calls_and_disambiguates(tmp_path: Path):
    transport, calls = _shell_transport_factory()
    args = fetch_openalex.build_arg_parser().parse_args([
        "--orcid", "0000-0002-5119-7494",
        "--name", "Tan Fanglin",
        "--affiliation", "Fujian Academy of Forestry",
        "--affiliation", "福建省林业科学研究院",
        "--topic", "Spartina alterniflora",
        "--out", str(tmp_path / "oa.json"),
        "--workdir", str(tmp_path),
    ])
    summary = fetch_openalex.run(args, transport=transport, sleeper=lambda s: (_ for _ in ()).throw(AssertionError(f"unexpected sleep {s}")))
    assert summary["ok"] is True and summary["orcid_empty_shell"] is True and summary["needs_selection"] is False
    assert summary["works_fetched"] == 1

    orcid_calls = [u for u in calls if "pub.orcid.org" in u]
    assert len(orcid_calls) == 1, f"空壳 ORCID 预检后不得继续拉 ORCID 详情/分页 works，实际调用 {orcid_calls}"

    saved = json.loads((tmp_path / "oa.json").read_text(encoding="utf-8"))
    assert saved["orcid_check"]["empty_shell"] is True
    assert saved["orcid_check"]["works_count"] == 0
    assert "空壳" in saved["candidate_table"] and "空壳降级" in saved["candidate_table"]
    shell_rows = [r for r in saved["candidate_table"].splitlines() if "0000-0002-5119-7494" in r]
    assert shell_rows and "空壳降级" in shell_rows[0]
    assert saved["author_id"] == "A6001"
    decisions = {c["openalex_id"]: c["decision"] for c in saved["candidates"] if c.get("openalex_id")}
    assert "A5001" in decisions and decisions.get("A5001") in ("同名排除", "低置信候选", "备选待核")
    # 低置信水稻候选不能排在主候选之前
    assert saved["candidates"][0]["openalex_id"] == "A6001"


def test_orcid_api_429_over_budget_is_error_not_misjudged_empty_shell():
    sleeps = []

    def transport(url, headers, timeout):
        return _resp({}, status=429, headers={"Retry-After": "900"})

    info = check_orcid_empty_shell("0000-0001-2345-6789", transport=transport, sleeper=sleeps.append, max_wait=10)
    assert info["status"] == "error" and info["empty_shell"] is False and info["works_count"] is None
    assert sleeps == []


def test_openalex_429_failure_writes_source_reports_into_coverage(tmp_path: Path):
    def transport(url, headers, timeout):
        return _resp({"message": "rate limit"}, status=429, headers={"Retry-After": "900"})

    args = fetch_openalex.build_arg_parser().parse_args([
        "--author-id", "A12345", "--out", str(tmp_path / "oa_fail.json"),
        "--workdir", str(tmp_path), "--max-wait", "10",
    ])
    summary = fetch_openalex.run(args, transport=transport, sleeper=lambda s: None)
    assert summary["ok"] is False and summary["exit_code"] == 1
    saved = json.loads((tmp_path / "oa_fail.json").read_text(encoding="utf-8"))
    oa_reports = [r for r in saved["source_reports"] if r["source"] == "OpenAlex"]
    assert oa_reports and oa_reports[0]["status"] == "失败" and "429" in oa_reports[0]["note"]

    # 失败采集 JSON 直接喂给覆盖矩阵生成器，OpenAlex 在首页矩阵中标为「失败」并写明原因
    cov, block, _ = build_coverage_matrix.build_coverage(tmp_path, source_json_files=[tmp_path / "oa_fail.json"])
    oa_rows = [r for r in cov["sources"] if r["source"] == "OpenAlex"]
    assert oa_rows and oa_rows[0]["status"] == "失败" and "429" in oa_rows[0]["note"]
    assert "| OpenAlex | 英文源 | 失败 |" in block
    assert "未成功/未用源" in cov["summary_text"] or "OpenAlex（失败" in cov["summary_text"]


def test_rank_author_candidates_disambiguates_three_same_name_people():
    cands = [
        {"openalex_id": "A1", "display_name": "林强", "affiliations": ["A 大学经济学系"], "topics": ["macroeconomics"], "orcid": "", "works_count": 50},
        {"openalex_id": "A2", "display_name": "林强", "affiliations": ["福建省林业科学研究院"], "topics": ["互花米草", "湿地植被恢复"], "orcid": "", "works_count": 40},
        {"openalex_id": "A3", "display_name": "林强", "affiliations": ["B 材料学院"], "topics": ["合金"], "orcid": "", "works_count": 80},
    ]
    ranked = rank_author_candidates(cands, {
        "name": "林强", "affiliations": ["福建省林业科学研究院"], "topics": ["互花米草"],
    })
    assert ranked[0]["openalex_id"] == "A2" and ranked[0]["decision"] == "主候选"
    others = [r for r in ranked if r["openalex_id"] != "A2"]
    assert all("不符" in r["reason"] or "未达" in r["reason"] for r in others)
